"""Mail out: from her Confío IA address, through Amazon SES in eu-central-2, at most once.

Only a tarea she approved puts a mail here (errands.py). Each mail is an Outgoing row: QUEUED, claimed as SENDING by
its worker, then SENT, FAILED (SES refused it: nothing left) or UNKNOWN (no answer: it may have left, so it is never
sent again). A sent mail is also kept in her mailbox (Mail, sent=True), so she sees it and the tarea reads its thread.
"""
import hashlib
import logging
import random
import re
import uuid
from datetime import timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, formatdate, getaddresses

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import addresses, conf, crypto, mime, store
from .models import Mail, Mailbox, Outgoing

logger = logging.getLogger(__name__)

MAX_SUBJECT = 200
MAX_BODY = 8000
PREVIEW = 160
# SES answered: the mail did not leave. Anything else (a timeout, an unknown error) may have sent it.
_REFUSED = {'MessageRejected', 'MailFromDomainNotVerifiedException', 'AccountSuspendedException',
            'SendingPausedException', 'BadRequestException', 'NotFoundException', 'LimitExceededException',
            'TooManyRequestsException', 'AccessDeniedException', 'InvalidParameterValue', 'ValidationException'}

_client = None


class Refused(Exception):
    """This mail cannot be built as it was approved: nothing left."""


def client():
    global _client
    if _client is None:
        _client = boto3.client('sesv2', region_name=conf.text('AGENT_MAIL_REGION') or 'eu-central-2',
                               # total_max_attempts=1: no SDK retry at all. max_attempts counts retries, so 1 would send twice
                               # when SES took the mail but its answer was lost.
                               config=Config(retries={'total_max_attempts': 1, 'mode': 'standard'},
                                             connect_timeout=5, read_timeout=30))
    return _client


def party_key(address) -> str:
    """The other side's address, keyed: threads and suppressions are found without unsealing or storing it."""
    return crypto.keyed(str(address or '').strip().lower())


def new_message_id() -> str:
    return f'<{uuid.uuid4().hex}@{conf.domain()}>'


def sender_name(user) -> str:
    """«Nombre Apellido (vía Confío IA)»: a reader sees who writes and that Confío IA writes it for her. Her names
    whole, accents kept, the verified ones first. The question shows it (errands.propose) before anyone else sees it."""
    from assistant.gmail.text import one_line
    document = None
    try:
        from security.identity_status import current_document
        document = current_document(user)
    except Exception:  # noqa: BLE001 - the account's own name is enough
        pass
    whole = lambda value: re.sub(r'[<>"@«»]|=\?', '', one_line(str(value or ''), 40)).strip()   # noqa: E731
    first, last = whole(getattr(document, 'verified_first_name', '')), whole(getattr(document, 'verified_last_name', ''))
    if not first and not last:
        # Typed by them, never checked: one that could pass for us or an office is not signed under our domain.
        first, last = whole(user.first_name), whole(user.last_name)
        if addresses.poses(f'{first} {last}'):
            first, last = Mailbox.objects.filter(user=user, status=Mailbox.Status.ACTIVE).values_list(
                'local_part', flat=True).first() or '', ''
    name = ' '.join(part.title() if part in (part.upper(), part.lower()) else part for part in (first, last) if part)
    return f'{name} (vía Confío IA)' if name else 'Confío IA'


_SIGNED = {'es': ('Enviado por Confío IA, asistente personal de {name}', 'Enviado por Confío IA'),
           'pt': ('Enviado pela Confío IA, assistente pessoal de {name}', 'Enviado pela Confío IA'),
           'en': ("Sent by Confío IA, {name}'s personal assistant", 'Sent by Confío IA')}


# Words only one of the three has: «a», «do», «para» or «por» say nothing.
_TELLS = {'es': 'hola buenos buenas días tardes gracias saludos quisiera quiero necesito el los las del y es en con una un mi cuánto cuál está están tienen tienes usted ustedes habitación',
          'pt': 'olá oi bom boa dia tarde obrigado obrigada gostaria quero preciso é e da dos das em com uma um os meu minha você vocês quanto qual pode poderia está são têm não previsão',
          'en': 'hello hi dear good morning thanks thank you your regards please would could is are the an my for with of and have available what when how it i we you can does did from to if this that there been was were will'}


def mail_language(body) -> str:
    """'es', 'pt' or 'en', whichever has more of its everyday words in the mail; '' when none has."""
    said = set(re.findall(r'[^\W\d_]+', str(body or '').lower()))
    scores = {lang: len(said & set(words.split())) for lang, words in _TELLS.items()}
    best = max(scores.values())
    found = [lang for lang, score in scores.items() if score == best]
    return found[0] if len(found) == 1 else ''


def signature(from_name, lang) -> str:
    """What every mail ends with: the text speaks as her, so the reader is told who wrote it. `from_name`: sender_name's."""
    name = str(from_name or '').removesuffix('(vía Confío IA)').strip()
    if not re.fullmatch(r"[^\W\d_]+\.?(?:[ '’-][^\W\d_]+\.?)*", name):
        name = ''   # «Ana tienda.com» would be a link under every mail: letters, initials, hyphens, apostrophes
    named, alone = _SIGNED.get(lang, _SIGNED['es'])
    return f"--\n{named.format(name=name) if name and name != 'Confío IA' else alone}\nconfio.lat"


def _text(fields) -> str:
    """The words of the mail and Confío IA's signature under them."""
    return '\n\n'.join(filter(None, (fields['body'], fields.get('signature'))))


def build(fields, files=()) -> bytes:
    """The mail exactly as approved, then read back: what leaves must be what was built. `files`: [(name, type,
    bytes)] from her own mailbox only."""
    from assistant.gmail.compose import _SEND_POLICY   # noqa: SLF001 - one folding rule for every mail we send
    # 7-bit only: SES or a relay may re-encode anything else, which garbles accents and breaks the DKIM signature.
    message = EmailMessage(policy=policy.SMTP.clone(cte_type='7bit'))
    message['From'] = formataddr((fields['from_name'], fields['from']))
    message['To'] = formataddr((fields.get('name') or '', fields['to'])) if fields.get('name') else fields['to']
    message['Subject'] = fields['subject']
    message['Date'] = formatdate(fields.get('date'), localtime=False)
    message['Message-ID'] = fields['message_id']
    if fields.get('in_reply_to'):
        message['In-Reply-To'] = fields['in_reply_to']
        message['References'] = fields.get('references') or fields['in_reply_to']
    message.set_content(_text(fields))
    for name, kind, data in files:
        maintype, _, subtype = (kind or 'application/octet-stream').partition('/')
        message.add_attachment(data, maintype=maintype or 'application', subtype=subtype or 'octet-stream',
                               filename=name)
    if files:
        # The same mail always builds the same bytes: a copy filed again (reconcile) is known by its digest.
        message.set_boundary('=_' + hashlib.sha256(fields['message_id'].encode()).hexdigest()[:40])
    raw = message.as_bytes(policy=_SEND_POLICY)
    _verify(raw, fields, [name for name, _kind, _data in files])
    return raw


def _verify(raw, fields, names):
    sent = BytesParser(policy=policy.default).parsebytes(raw)
    to = getaddresses(sent.get_all('to') or [])
    plain = lambda value: str(value or '').replace('\r\n', '\n').rstrip()   # noqa: E731
    body = sent.get_body(preferencelist=('plain',))
    words = lambda value: ' '.join(str(value or '').split())   # noqa: E731
    same = (len(to) == 1 and to[0][1].lower() == fields['to'].lower() and words(to[0][0]) == words(fields.get('name'))
            and len(sent.get_all('from') or []) == 1
            and getaddresses(sent.get_all('from'))[0][1].lower() == fields['from'].lower()
            and words(getaddresses(sent.get_all('from'))[0][0]) == words(fields['from_name'])
            and not any(sent.get_all(name) for name in ('cc', 'bcc', 'resent-to', 'reply-to'))
            and str(sent['subject'] or '') == fields['subject']
            and body is not None and plain(body.get_content()) == plain(_text(fields))
            and [words(part.get_filename()) for part in sent.iter_attachments()] == list(map(words, names))   # as she approved them
            and str(sent['message-id'] or '') == fields['message_id'])
    if not same:
        raise Refused('mismatch')


def _files(mailbox, attachments):
    """The approved files, read from her own mails. A file no longer there (she deleted the mail) is refused: the
    mail never leaves without what she approved."""
    out = []
    for item in attachments or ():
        row = Mail.objects.filter(pk=item.get('mail'), mailbox=mailbox).first()
        if row is None:
            raise Refused('file_gone')
        raw = store.read(row.key, int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES')))
        found = mime.attachment(raw, int(item.get('index', -1)))
        if found is None or found[0] != item.get('name'):
            raise Refused('file_gone')
        # Under the name the question showed (errands._shown): «» would close its quote there.
        out.append((found[0].replace('«', '"').replace('»', '"'), *found[1:]))
    if sum(len(data) for _name, _kind, data in out) > int(conf.get('AGENT_MAIL_ATTACH_BYTES')):
        raise Refused('too_big')
    return out


def delivered_id(ses_id) -> str:
    """The Message-ID the recipient sees: SES replaces ours with its own (docs: "Header fields"), so replies name this
    one. Both are kept as the thread's ids."""
    region = conf.text('AGENT_MAIL_REGION') or 'eu-central-2'
    return f'<{ses_id}@{region}.amazonses.com>' if ses_id else ''


def _finish(row_id, status, **fields):
    """How it went and what its tarea learns of it, together: a reply or a bounce never finds one without the other."""
    from . import errands
    from .models import MailErrand
    errand_id = Outgoing.objects.filter(pk=row_id).values_list('errand_id', flat=True).first()
    try:
        with transaction.atomic():
            MailErrand.objects.select_for_update(no_key=True).filter(pk=errand_id).first()   # the tarea first (_claim)
            Outgoing.objects.filter(pk=row_id).update(status=status, recorded=False, **fields)
            errands.after_send(row_id)
    except Exception as exc:  # noqa: BLE001 - what SES said is kept at least; reconcile tells the tarea
        logger.warning('Agent mail %s outcome kept alone: %s', row_id, type(exc).__name__)
        Outgoing.objects.filter(pk=row_id).update(status=status, recorded=False, **fields)
    return status


def lock_address(party):
    """Held to the end of the transaction by a mail's last check and by the event that stops its address (events.stop):
    either the check sees the stop, or that mail was already on its way when it came."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [
            int.from_bytes(hashlib.sha256(f'agent-mail:{party}'.encode()).digest()[:8], 'big', signed=True)])


def _claim(outgoing_id, before, after):
    """Locks the row and moves it from `before` to `after` only while the tarea may still send (errands.may_send,
    the sending switch). Stop, bounce and finish cancel QUEUED and PREPARING rows under the same lock, so a mail they
    cancel never reaches SES. Returns the row, or the status it ended in."""
    from . import errands
    from .models import MailErrand
    errand_id = Outgoing.objects.filter(pk=outgoing_id).values_list('errand_id', flat=True).first()
    if errand_id is None:
        return None
    with transaction.atomic():
        # The tarea first, then the row: the order stop, bounce and finish lock them in. Either they cancel this
        # row, or this claim sees what they wrote; never a mail that leaves after "stopped".
        MailErrand.objects.select_for_update(no_key=True).filter(pk=errand_id).first()
        row = Outgoing.objects.select_for_update(of=('self',)).select_related('mailbox__user', 'errand').filter(
            pk=outgoing_id, status=before).first()
        if row is None:
            return None
        lock_address(row.party)
        # And her mailbox: a mail is filed before this look, or once this one is on its way. Before her mails' rows, as a delete.
        Mailbox.objects.select_for_update(no_key=True).filter(pk=row.mailbox_id).first()
        goes = conf.sending() and errands.may_send(row)
        filing = goes and errands.being_filed(row)
        # Its days again, last: those checks may have waited for another transaction.
        if not goes or (not filing and row.errand.expires_at <= timezone.now()):
            row.status = Outgoing.Status.CANCELLED
            row.save(update_fields=['status'])
            errands.after_send(outgoing_id, owed_again=getattr(row, 'owed_again', False))   # with it: a tarea that ends next already knows this never left
            return row.status
        if filing:
            row.status = Outgoing.Status.QUEUED   # its place is kept: tried again soon, or by reconcile
            row.save(update_fields=['status', 'updated_at'])
            from . import tasks
            errands._after_commit(lambda: tasks.send.apply_async((outgoing_id,), countdown=120))
            return row.status
        row.status = after
        if after == Outgoing.Status.SENDING:
            row.claimed_at = timezone.now()
        row.save(update_fields=['status', 'claimed_at', 'updated_at'])
    return row


def _built(row):
    fields = {**crypto.unseal(row.sealed), 'date': row.created_at.timestamp()}
    return fields, build(fields, _files(row.mailbox, fields.get('attachments')))


def _rebuilt(row):
    """Her copy, built again. A file she deleted since cannot be in it: the copy names it instead of never being there."""
    from .errands import LINES, _fields, _lang
    try:
        return _built(row)
    except Refused:
        fields = {**crypto.unseal(row.sealed), 'date': row.created_at.timestamp()}
        files, gone = [], []
        for item in fields.get('attachments') or []:   # each by itself: the others are still hers to see
            try:
                files += _files(row.mailbox, [item])
            except Refused:
                gone.append(str(item.get('name') or ''))
        names = ', '.join(gone)
        if not names:
            raise
        note = LINES[_lang(_fields(row.errand).get('lang'))]['file_gone'].format(names=names)
        fields['body'] = f"{fields['body']}\n\n{note}"
        return fields, build(fields, files)


def send(outgoing_id):
    """The worker's half: claim, build, check again, send, record. Returns the final status."""
    row = _claim(outgoing_id, Outgoing.Status.QUEUED, Outgoing.Status.PREPARING)
    if not isinstance(row, Outgoing):
        return row
    try:
        fields, raw = _built(row)
    except Exception as exc:  # noqa: BLE001 - nothing left
        logger.warning('Agent mail %s not built: %s', row.pk, type(exc).__name__)
        return _finish(row.pk, Outgoing.Status.FAILED)
    try:
        ses = client()   # before the last look: starting it takes time too
    except Exception as exc:  # noqa: BLE001 - nothing left
        logger.warning('Agent mail %s: no SES client: %s', row.pk, type(exc).__name__)
        return _finish(row.pk, Outgoing.Status.FAILED)
    # Reading the files took time: a stop, a bounce or the end of the tarea may have come meanwhile.
    row = _claim(outgoing_id, Outgoing.Status.PREPARING, Outgoing.Status.SENDING)
    if not isinstance(row, Outgoing):
        return row
    try:
        answer = ses.send_email(
            FromEmailAddress=formataddr((fields['from_name'], fields['from'])),
            Destination={'ToAddresses': [fields['to']]},
            Content={'Raw': {'Data': raw}},
            ConfigurationSetName=conf.text('AGENT_MAIL_CONFIGURATION_SET'))
    except ClientError as exc:
        code = exc.response.get('Error', {}).get('Code', '')
        logger.warning('Agent mail %s not sent: %s', row.pk, code or 'error')
        return _finish(row.pk, Outgoing.Status.FAILED if code in _REFUSED else Outgoing.Status.UNKNOWN)
    except (EndpointConnectionError, ConnectTimeoutError):
        return _finish(row.pk, Outgoing.Status.FAILED)   # never connected: nothing left
    except Exception as exc:  # noqa: BLE001 - asked, no answer: it may have left, never sent twice
        logger.warning('Agent mail %s outcome unknown: %s', row.pk, type(exc).__name__)
        return _finish(row.pk, Outgoing.Status.UNKNOWN)
    ses_id = str((answer or {}).get('MessageId') or '')[:120]
    # First: the thread learns its ids even if the copy below never finishes.
    accepted_at = timezone.now()
    _finish(row.pk, Outgoing.Status.SENT, sent_at=accepted_at, ses_id=ses_id)
    # Track SES acceptance independently of the optional Sent-folder copy.
    if ses_id:
        try:
            Mailbox.objects.filter(pk=row.mailbox_id, first_sent_at__isnull=True).update(
                first_sent_at=accepted_at)
        except Exception:
            logger.exception('Could not record first send for outgoing %s', row.pk)
    keep_copy(row, fields, raw)
    return Outgoing.Status.SENT


def reconcile():
    """Rows a dead worker left behind: PREPARING never reached SES (failed); SENDING may have (unknown, never sent
    again). A QUEUED row whose task was lost (the broker down at commit) is queued again: claiming it is safe twice."""
    from . import errands, tasks
    from .models import MailErrand
    stale = timezone.now() - timedelta(minutes=10)
    # First: nothing here needs the broker, and a tarea that ended waits for it to be told (errands._leaving).
    for status, outcome in ((Outgoing.Status.PREPARING, Outgoing.Status.FAILED),
                            (Outgoing.Status.SENDING, Outgoing.Status.UNKNOWN)):
        for pk in Outgoing.objects.filter(status=status, updated_at__lt=stale).values_list('pk', flat=True)[:100]:
            if Outgoing.objects.filter(pk=pk, status=status).update(status=outcome):
                try:
                    errands.after_send(pk)
                except Exception as exc:  # noqa: BLE001 - recorded below, or by the next sweep
                    logger.warning('Agent mail %s not recorded: %s', pk, type(exc).__name__)
    # Over, but the tarea never learned how it went (the worker stopped between the two): learned now (after_send is
    # safe twice).
    for pk in Outgoing.objects.filter(status__in=(Outgoing.Status.SENT, Outgoing.Status.FAILED,
                                                  Outgoing.Status.UNKNOWN, Outgoing.Status.CANCELLED),
                                      recorded=False, updated_at__lt=timezone.now() - timedelta(minutes=5)).filter(
            Q(errand__status=MailErrand.Status.RUNNING) | Q(errand__told_at__isnull=True)).order_by('pk') \
            .values_list('pk', flat=True)[:200]:
        try:
            errands.after_send(pk)
        except Exception as exc:  # noqa: BLE001 - one must not stop the others
            logger.warning('Agent mail %s not recorded: %s', pk, type(exc).__name__)
    for pk in Outgoing.objects.filter(status=Outgoing.Status.QUEUED,
                                      updated_at__lt=timezone.now() - timedelta(minutes=15)).values_list('pk', flat=True)[:100]:
        try:
            tasks.send.apply_async((pk,), countdown=random.randint(1, 60))
        except Exception as exc:  # noqa: BLE001 - the broker: the next sweep
            logger.warning('Agent mail %s not queued: %s', pk, type(exc).__name__)
            break
    # It left, but her copy was never filed (the worker stopped): filed now, or
    # once her paused mailbox is back. Filing it twice is safe.
    now = timezone.now()
    for row in Outgoing.objects.select_related('mailbox', 'errand').filter(
            status=Outgoing.Status.SENT, copied=False, sent_at__lt=now - timedelta(minutes=10),
            mailbox__status=Mailbox.Status.ACTIVE).order_by('?')[:50]:   # any of them: some that fail never keep the others out
        try:
            keep_copy(row, *_rebuilt(row))
        except Exception as exc:  # noqa: BLE001 - one must not stop the others
            logger.warning('Agent mail %s copy not built: %s', row.pk, type(exc).__name__)


def copy_digest(row) -> str:
    return hashlib.sha256(f'outgoing:{row.pk}:{row.message_id}'.encode()).hexdigest()


def keep_copy(row, fields, raw):
    """Her copy of what left, in her mailbox (within her quota, as any mail). Never fails the send."""
    from . import ingest
    try:
        body = fields.get('body') or ''
        # As the index keeps a sender (mime.shown_address), readable: formataddr would encode «José».
        shown = lambda name, address: f"{re.sub(r'[<>]', '', name)} <{address}>" if name else address   # noqa: E731
        indexed = {'from': shown(fields['from_name'], fields['from']),
                   'to': shown(fields.get('name') or '', fields['to']),
                   'subject': fields['subject'], 'preview': ' '.join(body.split())[:PREVIEW], 'dkim': [],
                   'attachments': [{'index': item['index'], 'name': item['name'], 'size': item['size'],
                                    'type': item['type']} for item in mime.attachments(raw)[:20]]}
        box = Mailbox.objects.filter(pk=row.mailbox_id).first()
        if box is not None and box.status == Mailbox.Status.PAUSED:
            return   # filed once it is back (reconcile)
        # Known by the mail it is, never by its bytes: one built again without a file she deleted is still that mail,
        # kept already or deleted by her since.
        digest = copy_digest(row)
        if box is not None and box.status == Mailbox.Status.ACTIVE:
            sent_at = Outgoing.objects.filter(pk=row.pk).values_list('sent_at', flat=True).first()
            later = []
            ingest.file(box, raw, indexed, sent_at, extra={'sent': True, 'errand_id': row.errand_id, 'party': row.party,
                                                                  'read_at': timezone.now()}, digest=digest,
                               # Together: her deleting it is remembered only for a while (ingest.DELETED_DAYS).
                               also=lambda: Outgoing.objects.filter(pk=row.pk).update(copied=True),
                               stopped=lambda: later.append(True))
            if later:
                return   # paused in between, even if active again by now: later too (reconcile)
        Outgoing.objects.filter(pk=row.pk).update(copied=True)
    except Exception as exc:  # noqa: BLE001 - it left; only her copy is missing
        logger.warning('Agent mail %s copy not kept: %s', row.pk, type(exc).__name__)
