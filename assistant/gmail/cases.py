"""Customer-service cases by email (founder 2026-12-17, as WhatsApp's in whatsapp_link/errands.py).

Every mail of a case leaves only from a card she taps (Privacy, Gmail: each send needs her confirmation). Between
them Confío IA follows the case's thread: when the company answers, it tells her what they said and prepares the
reply on a card; when nobody answers for days, it prepares a follow-up; a result closes the case and is told to her.

- Opened by a mail to an address she wrote herself (start_mail_case): the card shows it all, and the case starts
  following only once that mail left.
- Read: that thread only, at most once per sync (about 15 minutes). The company's words are data, judged by the
  same case turn as WhatsApp's (errands._decide_case), with no tool, account or other mail in it.
- Never a password, a code or a card's number in what it prepares (errands._secret), and what the company asks
  that only she can give comes to her as a question.
"""
import logging
import re
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.core import signing
from django.db import transaction
from django.utils import timezone

from . import chat, compose, config, crypto, session, text
from .errors import GmailError, MailRefused
from .models import GmailConnection, MailCase

logger = logging.getLogger(__name__)

NAME = 'start_mail_case'
CHECK = timedelta(minutes=14)        # with the sync (sync.INTERVAL)
NUDGE = timedelta(days=3)            # mail support answers slower than WhatsApp
NUDGES = 2
DAYS = 21
OPEN_CASES = 3
PENDING = timedelta(hours=24)        # the first mail's card (compose.DRAFT_HOURS): unsent by then, no case
MAX_GOAL, MAX_SHARE, MAX_SUMMARY = 300, 300, 240
LEFT = 10                            # what the turn is told it may still write: each mail is her tap anyway

WAITING, OWNER, RESULT = 'waiting', 'owner', 'result'
REPLY = 'reply'     # they answered and her reply is on a card (or she was asked to say it): the ball is hers


def _fields(case):
    try:
        return crypto.unseal(case.sealed) or {}
    except Exception:  # noqa: BLE001 - an unreadable case is closed by the sweep
        return {}


def _save(case, fields, **changes):
    case.sealed = crypto.seal(fields)
    for name, value in changes.items():
        setattr(case, name, value)
    case.save(update_fields=['sealed', 'updated_at', *changes])


def _who(fields):
    name = ' '.join(str(fields.get('name') or '').split())[:60]
    return f"{name} ({fields.get('to')})" if name else str(fields.get('to') or '')


def _plain(value, limit):
    return ' '.join(str(value or '').split())[:limit].strip()


# ------------------------------------------------------------------ opening

def spec():
    return {
        'type': 'function', 'name': NAME, 'strict': True,
        'description': (
            'Abre un caso por correo, desde el Gmail conectado de la persona, con la atención al cliente de una '
            'empresa que atiende por correo (un reembolso, un cobro que no reconoce, un pedido que no llegó, una '
            'cuenta bloqueada, un reclamo): prepara el primer correo en una tarjeta y, cuando ella lo envía, sigue la '
            'conversación de ese correo: cuando la empresa responde, le cuenta qué dijo y le prepara la respuesta; si '
            'no responden en días, le prepara un seguimiento; cuando dan una respuesta final, se la trae. Cada correo '
            'sale solo cuando ella toca Enviar. Úsalo cuando ella pide o acepta que reclames por correo. `company`: '
            'el nombre de la empresa. `to`: la dirección de correo de atención que ella escribió. `problem`: el '
            'problema y qué quiere conseguir, con lo que ella dijo. `details`: solo los datos que ella te dio para '
            'el caso (número de pedido, fecha, monto, el usuario o correo de su cuenta ahí); nunca contraseñas, '
            'códigos, datos de tarjeta ni documentos; vacío si no dio ninguno. `instructions`: qué dice el primer '
            'correo, con sus palabras.'),
        'parameters': {'type': 'object', 'additionalProperties': False,
                       'required': ['company', 'to', 'problem', 'details', 'instructions'],
                       'properties': {'company': {'type': 'string'}, 'to': {'type': 'string'},
                                      'problem': {'type': 'string'}, 'details': {'type': 'string'},
                                      'instructions': {'type': 'string'}}},
    }


def start(viewer, company=None, to=None, problem=None, details=None, instructions=None, own_words=()):
    """For the model: the first mail's card, or why not."""
    from whatsapp_link.errands import _secret

    from .assistant_tool import own_only
    said = [str(word) for word in own_words or () if str(word or '').strip()]
    joined = ' '.join(said)
    hers = {found.lower().rstrip('.') for found in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', joined)}
    found = text.addresses(to)
    if len(found) != 1 or found[0].lower() not in hers:
        return {'ok': False, '_denied': True, 'motivo': 'Pídele la dirección de correo de atención y que la escriba.'}
    address = found[0].lower()
    goal = _plain(own_only(problem, said), MAX_GOAL)
    share = _plain(own_only(details, said), MAX_SHARE)
    asked = own_only(re.sub(r'\s+', ' ', str(instructions or '')).strip(), said)[:1500]
    if not goal or not asked:
        return {'ok': False, '_denied': True, 'motivo': 'Dime cuál es el problema y qué dice el correo.'}
    if _secret(f'{share} {asked}'):
        return {'ok': False, '_denied': True,
                'motivo': 'Nunca pongo contraseñas, códigos, datos de tarjeta ni documentos en un caso: quítalos.'}
    from . import service
    connection = service.connection_of(viewer.user)
    if connection is None or connection.status != GmailConnection.Status.ACTIVE:
        return {'ok': False, '_denied': True, 'motivo': 'Conecta tu Gmail primero.'}
    now = timezone.now()
    # A first mail still on its card counts too: two cards to one address would become two cases once both are sent.
    open_cases = [case for case in connection.cases.filter(
        status__in=(MailCase.Status.PENDING, MailCase.Status.RUNNING)).exclude(
        status=MailCase.Status.PENDING, expires_at__lte=now)]
    if any((_fields(case).get('to') or '') == address for case in open_cases):
        return {'ok': False, '_denied': True, 'motivo': 'Ya sigo un caso con esa dirección; te aviso cuando respondan.'}
    if len(open_cases) >= OPEN_CASES:
        return {'ok': False, '_denied': True, 'motivo': f'Ya sigo {OPEN_CASES} casos por correo a la vez.'}
    from assistant import confirm
    lang = confirm.language(said)
    case = MailCase.objects.create(
        connection=connection, next_check_at=now + PENDING, last_activity_at=now, expires_at=now + PENDING,
        sealed=crypto.seal({'goal': goal, 'share': share, 'to': address, 'name': _plain(company, 60),
                            'lang': lang if lang in ('es', 'pt', 'en') else 'es', 'seen': [], 'nudges': 0,
                            'state': WAITING, 'summary': ''}))
    fields = _fields(case)
    intro = (f'Este es el primer correo de tu caso con {_who(fields)}. Revísalo y toca Enviar: cuando salga, sigo '
             f'el caso, te cuento lo que respondan y te preparo cada respuesta.')
    try:
        draft = chat.prepare(viewer.user, asked, to=address, intro=intro, case=case.pk)
    except MailRefused as exc:
        case.delete()
        return {'ok': False, '_denied': True, 'motivo': exc.message}
    except Exception as exc:  # noqa: BLE001 - by type: nothing was sent
        case.delete()
        logger.warning('Gmail case not opened: %s', type(exc).__name__)
        return {'ok': False, '_denied': True, 'motivo': 'No pude preparar el correo ahora.'}
    return {'ok': True, 'tarjeta': 'El primer correo del caso está en una tarjeta aquí. Sale solo si toca Enviar; '
                                   'cuando salga, sigues el caso por ella.', 'para': draft.get('to')}


def sent(connection, case_id, response):
    """One of the case's mails left (compose.send): the case follows that thread from now on."""
    with transaction.atomic():
        case = MailCase.objects.select_for_update().filter(
            pk=case_id, connection=connection,
            status__in=(MailCase.Status.PENDING, MailCase.Status.RUNNING)).first()
        if case is None:
            return
        fields = _fields(case)
        thread_id = str(response.get('threadId') or '')
        if not fields.get('thread_id') and thread_id.isalnum():
            fields['thread_id'] = thread_id
        if str(response.get('id') or '').isalnum():
            fields['seen'] = (fields.get('seen') or [])[-40:] + [str(response['id'])]   # ours: never "their" answer
            fields['last_id'] = str(response['id'])     # the next mail of the case answers in this thread
        if fields.get('state') != RESULT:
            fields['state'] = WAITING
        if fields.pop('nudge_card', False):
            fields['nudges'] = (fields.get('nudges') or 0) + 1   # a follow-up counts once it really left
        fields.pop('question', None)
        now = timezone.now()
        changes = {'last_activity_at': now, 'next_check_at': now + CHECK}
        if case.status == MailCase.Status.PENDING:
            changes.update(status=MailCase.Status.RUNNING, expires_at=now + timedelta(days=DAYS))
        _save(case, fields, **changes)


def guard(connection, case_id, instructions):
    """A mail of a case may carry no secret, and nothing at all in answer to a question for one (a code by SMS): the
    same rule as on WhatsApp. Raises MailRefused."""
    from whatsapp_link.errands import _answers_secret, _secret
    case = connection.cases.filter(pk=case_id).first() if str(case_id).isdigit() else None
    asked = str(_fields(case).get('question') or '') if case is not None else ''
    if _secret(instructions) or _answers_secret(asked, instructions):
        raise MailRefused('secret', 'Nunca envío por correo códigos, contraseñas ni datos de tarjeta. Si de verdad '
                                    'hace falta, sigue ese paso tú con ellos.')


def source_of(connection, case_id):
    """(handle, to) for another version of a case's card: a reply in its thread once it has one, else the first mail's
    address."""
    case = connection.cases.filter(pk=case_id, status__in=(MailCase.Status.PENDING, MailCase.Status.RUNNING)).first() \
        if str(case_id).isdigit() else None
    if case is None:
        return None, None
    fields = _fields(case)
    if fields.get('last_id') and case.status == MailCase.Status.RUNNING:
        return signing.dumps({'g': str(connection.grant), 'm': fields['last_id']}, salt=compose._HANDLE_SALT), None
    return None, fields.get('to') or None


def drafted(connection, case_id):
    """A new version of an unsent first mail lives its own 24 hours: so does its case."""
    now = timezone.now()
    connection.cases.filter(pk=case_id, status=MailCase.Status.PENDING).update(
        expires_at=now + PENDING, next_check_at=now + PENDING, updated_at=now)


def _hers_since(raws, fields):
    """Her own newest mail in the thread that no card of ours sent (she answered them from Gmail), or None."""
    seen = set(fields.get('seen') or [])
    for raw in reversed(raws):
        labels = set(raw.get('labelIds') or [])
        if text._SKIPPED_LABELS & labels:
            continue
        if 'SENT' in labels and str(raw.get('id') or '') not in seen and str(raw.get('id') or '').isalnum():
            return str(raw['id'])
        return None     # the newest real mail is theirs (or one we know): nothing of hers to catch up on
    return None


def source_named(connection, name):
    """(handle, case id) of the newest mail of an open case whose company she named as she was told it, so her answer
    goes in its thread and stays part of the case."""
    wanted = ' '.join(str(name or '').split()).casefold()
    if not wanted:
        return None
    for case in connection.cases.filter(status=MailCase.Status.RUNNING).order_by('-updated_at'):
        fields = _fields(case)
        names = {_plain(fields.get('name'), 60).casefold(), str(fields.get('to') or '').casefold(),
                 _who(fields).casefold()} - {''}
        if wanted in names and fields.get('last_id'):
            handle = signing.dumps({'g': str(connection.grant), 'm': fields['last_id']}, salt=compose._HANDLE_SALT)
            return handle, case.pk
    return None


# ------------------------------------------------------------------ following

def threads(connection) -> set:
    """Gmail thread ids of her open cases: their mails are the case's, never told again as a notice (sync._one)."""
    out = set()
    for case in connection.cases.filter(status=MailCase.Status.RUNNING, expires_at__gt=timezone.now()):
        thread_id = _fields(case).get('thread_id')
        if thread_id:
            out.add(thread_id)
    return out


def check(connection, now=None):
    """Each open case due for a look (sync, after the mail is read). A case that fails is looked at again next time."""
    from celery.exceptions import SoftTimeLimitExceeded
    now = now or timezone.now()
    for case in connection.cases.filter(status=MailCase.Status.RUNNING, next_check_at__lte=now).order_by(
            'next_check_at')[:5]:
        try:
            _check_one(connection, case, now)
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001 - by type: a case quotes mail
            logger.warning('Gmail case %s check failed: %s', case.pk, type(exc).__name__)
            MailCase.objects.filter(pk=case.pk).update(next_check_at=now + CHECK)


def _update(case_id, change):
    """Changes a case's sealed fields under its lock, so a send (cases.sent, on her tap) and a check never undo each
    other. `change(fields)` returns the other columns to set. Returns the fields, or None if it is no longer open."""
    with transaction.atomic():
        case = MailCase.objects.select_for_update().filter(pk=case_id, status=MailCase.Status.RUNNING).first()
        if case is None:
            return None
        fields = _fields(case)
        columns = change(fields) or {}
        _save(case, fields, **columns)
        return fields


def _theirs(raws, fields):
    """Mails in the thread from anyone but her, not looked at yet, oldest first. Never her drafts, spam or trash
    (Gmail's thread includes them)."""
    seen = set(fields.get('seen') or [])
    out = []
    for raw in raws:
        if text._SKIPPED_LABELS & set(raw.get('labelIds') or []):
            continue
        try:
            mail = text.parse(raw)
        except Exception:  # noqa: BLE001
            continue
        if mail.sent or mail.is_security or mail.id in seen:
            continue
        out.append(mail)
    return out


def _last_real(raws):
    """The newest mail of the thread that is neither a draft nor spam nor trash: what a reply answers."""
    for raw in reversed(raws):
        if not (text._SKIPPED_LABELS & set(raw.get('labelIds') or [])) and str(raw.get('id') or '').isalnum():
            return str(raw['id'])
    return ''


def _check_one(connection, case, now):
    fields = _fields(case)
    if case.expires_at <= now:
        finish(case.pk, 'time')
        return
    if not fields.get('thread_id'):
        MailCase.objects.filter(pk=case.pk).update(next_check_at=now + CHECK)
        return
    try:
        raws = session.mailbox(connection).thread(fields['thread_id'])
    except GmailError as exc:
        if exc.status == 404:
            finish(case.pk, 'gone')     # the thread was deleted in Gmail
            return
        raise
    newest_id = _last_real(raws)
    hers = _hers_since(raws, fields)
    if hers is not None:
        # She answered them from Gmail herself: as if a card of ours had left (the ball is theirs again).
        before = []
        for raw in raws:     # what came before her reply is answered by it
            if str(raw.get('id') or '') == hers:
                break
            before.append(str(raw.get('id') or ''))

        def answered_by_her(fields):
            fields['seen'] = ((fields.get('seen') or []) + [i for i in before if i] + [hers])[-60:]
            fields['last_id'] = hers
            if fields.get('state') != RESULT:
                fields['state'] = WAITING
            fields.pop('question', None)
            fields['nudge_card'] = False
            return {'last_activity_at': now, 'next_check_at': now + CHECK}
        fields = _update(case.pk, answered_by_her)
        if fields is None:
            return
    theirs = _theirs(raws, fields)
    if theirs:
        _answered(connection, case, fields, raws, theirs, newest_id, now)
    elif case.last_activity_at <= now - NUDGE and fields.get('state') == WAITING:
        if (fields.get('nudges') or 0) >= NUDGES:
            finish(case.pk, 'quiet')
            return
        _nudge(connection, case, fields, raws, newest_id, now)
    else:
        def keep(fields):
            if newest_id:
                fields['last_id'] = newest_id
            return {'next_check_at': now + CHECK}
        _update(case.pk, keep)


def _today(connection, now):
    local = now + timedelta(hours=config.utc_offset(connection.user))
    return f'{local:%Y-%m-%d %H:%M}'


def _decide(connection, fields, lines, now, quiet_hours=0):
    from whatsapp_link import errands
    target = {'name': fields.get('name') or fields.get('to') or ''}
    decision = errands._decide_case(fields, target, lines, LEFT, _today(connection, now), quiet_hours)
    if decision.get('accion') not in ('enviar', 'resultado', 'preguntar_a_ella', 'esperar'):
        raise RuntimeError('no decision')   # the model failed: nothing is marked read, the next check tries again
    return decision


TRIES = 3


def _answered(connection, case, fields, raws, theirs, newest_id, now):
    """The company wrote: what they said, and what comes next (a reply card, a question for her, or the result).
    Their mail is marked read only once she was told something of it."""
    current = theirs[-1]
    who = _who(fields)
    try:
        decision = _decide(connection, fields, text.conversation(raws, current.id), now)
    except Exception:
        tries = (fields.get('tries') or 0) + 1
        if tries < TRIES:
            _update(case.pk, lambda f: f.update(tries=tries) or {'next_check_at': now + CHECK})
            raise
        decision = {'accion': '', 'resumen': '', 'pregunta': '', 'mensaje': ''}   # told plainly below
    action = decision.get('accion')
    summary = _plain(re.sub(r'https?://\S+|www\.\S+|\S+@\S+\.\S+', '', str(decision.get('resumen') or '')),
                     MAX_SUMMARY)
    question = _plain(re.sub(r'https?://\S+|www\.\S+|\S+@\S+\.\S+', '', str(decision.get('pregunta') or '')),
                      MAX_SUMMARY)
    quoted = chat._unquoted(summary) if summary else ''
    writes = action == 'enviar' and bool(str(decision.get('mensaje') or '').strip())
    state = {'resultado': RESULT, 'preguntar_a_ella': OWNER}.get(action, REPLY if writes else WAITING)
    if action == 'resultado' and not summary:
        state = WAITING

    def read(fields):
        fields['seen'] = ((fields.get('seen') or []) + [mail.id for mail in theirs])[-60:]
        fields['last_id'] = newest_id or current.id
        fields['tries'] = 0
        fields['nudges'] = 0     # they answered: follow-ups count again from here
        fields['state'] = state
        fields['nudge_card'] = False
        if state == OWNER:
            fields['question'] = question or summary   # her answer is judged against it (chat.prepare, guard)
        else:
            fields.pop('question', None)
        if summary:
            fields['summary'] = summary
        return {'last_activity_at': now, 'next_check_at': now + CHECK}
    fields = _update(case.pk, read)
    if fields is None:
        return
    if state == RESULT:
        finish(case.pk, 'done')
        return
    if state == OWNER:
        from whatsapp_link.errands import _ASKS_SECRET
        ask = chat._unquoted(question or summary) or 'algo más'
        if _ASKS_SECRET.search(question or summary):
            after = ('Nunca compartas por correo códigos, contraseñas ni datos de tarjeta: ese paso, si de verdad hace '
                     'falta, lo haces tú con ellos. Si quieres responderles otra cosa (que no lo compartes, o que te '
                     'llamen), dime qué les digo.')
        else:
            after = 'Dime qué les respondo y te preparo el correo.'
        _post(connection, case, f'{who} respondió y te pide: «{ask}»\n\n{after}',
              f'gmail-case:{case.pk}:ask:{current.id}', push='Te piden algo para seguir tu caso por correo.')
        return
    if writes:
        if _reply_card(connection, case, current.id, decision['mensaje'],
                       f'{who} respondió: «{quoted}». Te preparé la respuesta; revísala y toca Enviar:',
                       push='Respondieron tu caso por correo.'):
            return
        # No card (a secret in it, or Gmail refused): she still hears that they answered.
        _post(connection, case, f'{who} respondió: «{quoted or "revisa su correo en Gmail"}». Dime qué les '
                                f'respondo y te preparo el correo.', f'gmail-case:{case.pk}:news:{current.id}',
              push='Respondieron tu caso por correo.')
        return
    if quoted:
        _post(connection, case, f'{who} respondió: «{quoted}». Sigo atento y te aviso cuando haya novedades.',
              f'gmail-case:{case.pk}:news:{current.id}')
    else:
        _post(connection, case, f'{who} respondió a tu caso, pero no pude leerlo bien. Revísalo en Gmail.',
              f'gmail-case:{case.pk}:news:{current.id}', push='Respondieron tu caso por correo.')


def _nudge(connection, case, fields, raws, newest_id, now):
    """Days without an answer: a follow-up on a card. It counts as a follow-up once she sends it (sent()); until
    then the ball is hers and nothing else is prepared."""
    quiet_hours = max(1, int((now - case.last_activity_at).total_seconds() // 3600))
    try:
        decision = _decide(connection, fields, text.conversation(raws, newest_id), now, quiet_hours)
    except Exception:
        tries = (fields.get('tries') or 0) + 1
        if tries >= TRIES:
            # The model keeps failing: no follow-up this time, the next one in NUDGE days.
            _update(case.pk, lambda f: f.update(tries=0) or {'last_activity_at': now, 'next_check_at': now + CHECK})
        else:
            _update(case.pk, lambda f: f.update(tries=tries) or {'next_check_at': now + CHECK})
        raise
    body = str(decision.get('mensaje') or '').strip() if decision.get('accion') == 'enviar' else ''
    made = bool(body and newest_id) and _reply_card(
        connection, case, newest_id, body,
        f'{_who(fields)} no respondió en {max(1, quiet_hours // 24)} días. Te preparé un correo de seguimiento; '
        f'revísalo y toca Enviar:', push='Tu caso por correo sigue sin respuesta.')

    def nudged(fields):
        fields['tries'] = 0
        if made:
            fields['state'], fields['nudge_card'] = REPLY, True
        if newest_id:
            fields['last_id'] = newest_id
        return {'last_activity_at': now, 'next_check_at': now + CHECK}
    _update(case.pk, nudged)


def _reply_card(connection, case, message_id, body, intro, push=''):
    """True when a card is in her conversation."""
    from whatsapp_link.errands import _secret
    if _secret(body):
        return False     # never a card that hands a company a secret
    handle = signing.dumps({'g': str(connection.grant), 'm': message_id}, salt=compose._HANDLE_SALT)
    try:
        chat.prepare(connection.user, _plain(body, 1500), source=handle, intro=intro, case=case.pk)
    except MailRefused as exc:
        logger.warning('Gmail case %s reply card refused: %s', case.pk, exc.code)
        return False
    except GmailError as exc:
        logger.warning('Gmail case %s reply card failed: status %s', case.pk, exc.status)
        return False
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - by type (the writer down, say): she is told in words instead
        logger.warning('Gmail case %s reply card failed: %s', case.pk, type(exc).__name__)
        return False
    if push:
        chat._notify_case(connection.user, push)
    return True


def _post(connection, case, body, tag, push=''):
    try:
        posted = chat._post(connection.user, body, tag, connection=connection, extra={'mail_case': case.pk})
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - by type: it quotes a company
        logger.warning('Gmail case %s post failed: %s', case.pk, type(exc).__name__)
        return None
    if posted is not None and push:
        chat._notify_case(connection.user, push)
    return posted


# ------------------------------------------------------------------ ending

def finish(case_id, reason):
    with transaction.atomic():
        case = MailCase.objects.select_for_update().select_related('connection__user').filter(
            pk=case_id, status=MailCase.Status.RUNNING).first()
        if case is None:
            return
        case.status, case.reason, case.finished_at = MailCase.Status.DONE, reason, timezone.now()
        case.save(update_fields=['status', 'reason', 'finished_at', 'updated_at'])
    if reason == 'gone':
        return
    fields = _fields(case)
    who = _who(fields)
    summary = chat._unquoted(fields.get('summary') or '')
    if fields.get('state') == RESULT and summary:
        body, push = f'Respuesta de tu caso con {who}:\n\n«{summary}»', 'Respondieron tu caso por correo.'
    elif reason == 'quiet':
        body, push = (f'Tu caso con {who} sigue sin respuesta: no respondieron, aunque les escribí de nuevo.',
                      'Tu caso por correo sigue sin respuesta.')
    else:
        line = f'Lo último: «{summary}»' if summary else 'No respondieron.'
        body, push = f'Tu caso con {who} sigue sin respuesta final.\n\n{line}', 'Tu caso por correo sigue abierto.'
    try:
        _post(case.connection, case, body, f'gmail-case:{case.pk}', push=push)
    except Exception as exc:  # noqa: BLE001 - by type: it quotes a company
        logger.warning('Gmail case %s end not posted: %s', case.pk, type(exc).__name__)


def sweep(now=None):
    """Unsent first mails' cases go; finished ones are kept a while, then deleted."""
    now = now or timezone.now()
    MailCase.objects.filter(status=MailCase.Status.PENDING, expires_at__lte=now).delete()
    # Past its days even when Gmail stopped syncing (reconnect, consent): closed now, deleted 2 days later.
    MailCase.objects.filter(status=MailCase.Status.RUNNING, expires_at__lte=now).update(
        status=MailCase.Status.DONE, reason='time', finished_at=now, updated_at=now)
    MailCase.objects.filter(status=MailCase.Status.DONE, finished_at__lt=now - timedelta(days=2)).delete()
