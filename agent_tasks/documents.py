"""A government document of the person's: a certificate, a record, a proof of status, from an official site.

Founder, 2026-12-17: like Pickle does for 정부24, on any official Latin American government site (sites.government).
The agent finds the service and fills the form; her own details (document number, names, birth date) are typed
by code, never by a model, after she approved that list for this site on a card (reserve.fill_guest), and no
model sees them afterwards. A CAPTCHA and a sign-in are hers, in the live view: the vendor's CAPTCHA solving is
off on a state's site, and her password is never typed by us nor kept (no vault). It never pays a fee and never
files or changes anything: a second model judges each press (agent.judge, DOCUMENTING).

The result is a PDF: the file the site downloads, or the result page printed. It is encrypted (users.encryption)
and kept in the private bucket for KEEP_DAYS, then deleted (sweep). It reaches her only through a short signed
link to Confío's own server (views.document), never a bucket address.
"""
import base64
import hashlib
import logging
import re
import uuid

from django.conf import settings
from django.core import signing
from django.utils import timezone

from . import agent, browsers, conf, notes, sites
from .operate import MAX_SAME_PRESS, REFUSED, _label, _trace, count, counted
from .reserve import _hide, choose, fill_guest, type_search

logger = logging.getLogger(__name__)

KIND = 'document'
MAX_BYTES = 10 * 1024 * 1024
KEEP_DAYS = 30
DOWNLOAD_LOOKS = 8            # x 2 s: the vendor lists a file a few seconds after it lands
MAX_ESCAPES = 6
MAX_CAPTURES = 3
LINK_SECONDS = 300
LINK_SALT = 'agent-tasks.document'
PREFIX = 'agent-documents'
LOGIN = 'gov_login'           # her sign-in, on the screen (runner.BACK_TO_AGENT)
MAX_LOGINS = 3
_GIVE_UP = {'not_found': 'not_found', 'needs_payment': 'needs_payment', 'needs_filing': 'needs_filing',
            'site_down': 'site_down'}


def fetching(task):
    return getattr(task, 'kind', 'buy') == KIND


def start_url(task):
    """Where the task begins: the page she named on the site (kept on the task), else its home."""
    url = str((task.order or {}).get('start') or '')
    return url if url and sites.within(url, task.site) else f'https://{task.site}/'


def step(st, browser, reader, seen):
    """One step of a document."""
    task = st.task
    st.operating = True
    if (task.order or {}).get('guest_typed'):
        _hide(seen, task)       # her details, wherever the page echoes them, never reach a model
        seen.look = None
    else:
        seen.look = reader.picture
    _trace(st, seen)
    name, args = agent.document(task, seen, st.meter)
    if name == 'wait':
        st.delay = 2
        return st.remember('wait', 'ok')
    if name == 'captcha':
        return st.await_captcha()
    if name == 'sign_in':
        return sign_in(st)
    if name == 'close_popup':
        if count(task, 'escapes') >= MAX_ESCAPES:
            return st.remember('close_popup', 'refused: it did not close it; press its own close button or give up')
        browser.escape()
        browser.pump(1)
        return st.remember('close_popup', 'Escape pressed', counts=counted(task, 'escapes'))
    if name == 'give_up':
        why = notes.reason_text(args.get('why'))
        return st.stop(_GIVE_UP.get(args.get('reason'), 'cannot_do'), order={**(task.order or {}), 'why': why})
    if name == 'answer':
        from .manage import answer
        return answer(st, args.get('text'), seen)
    if name == 'fill_guest':
        # Approved for this page's own host: another official host of the country is asked again.
        return fill_guest(st, reader, seen, args, where=sites.host_of(seen.url, any_port=True) or task.site)
    if name == 'document_ready':
        return capture(st, browser, reader, seen, args)
    element = seen.element(args.get('ref'))
    if element is None or element.get('disabled'):
        return st.remember(f'{name}'[:30], 'refused: no such control on this page')
    label = _label(element)
    if name == 'type':
        return type_search(st, reader, seen, element, label, args.get('text'))
    if name == 'choose':
        return choose(st, reader, element, label, args.get('text'))
    if name != 'press':
        return st.remember(f'{name}'[:30], 'refused')
    return press(st, browser, reader, seen, element, label)


def sign_in(st):
    """The site's sign-in is hers, in the live view. Asked this many times, it does not let her through: stop."""
    task = st.task
    if count(task, 'gov_logins') >= MAX_LOGINS:
        return st.stop('sign_in')
    if not task.shows_screen:
        return st.stop('captcha_app')
    return st.hand_over(LOGIN, counts=counted(task, 'gov_logins'))


def press(st, browser, reader, seen, element, label):
    task = st.task
    did = f'press "{label}"'
    if _judged(st, seen, element, label, did) is REFUSED:
        return None
    where = st.fingerprint(seen.url)
    if sum(entry.get('at') == where and entry.get('did') == did[:120] for entry in (task.history or [])[-8:]) \
            >= MAX_SAME_PRESS:
        return st.remember(did, 'refused: already pressed twice here; do something else')
    st.save(history=[*(task.history or []), {'did': did[:120], 'result': 'pressed', 'at': where}][-st.HISTORY_KEPT:],
            steps=task.steps + 1, failures=0)
    refused = reader.click(element)
    if refused:
        st.save(history=(task.history or [])[:-1])
        return st.remember(did, f'refused: {refused}')
    browser.pump(2)
    return None


def _judged(st, seen, element, label, did):
    """Consulting and downloading her own document are safe; paying, filing or changing anything is not."""
    try:
        verdict, why = agent.judge(st.task, seen, element, st.meter)
    except agent.AgentUnavailable:
        verdict, why = 'unsure', 'the check could not run'
    if verdict == 'safe':
        return None
    if verdict == 'unsure':
        st.remember(did, f'refused: it is not clear what it does ({why}). Find a control that only consults or '
                         'downloads, or give up.')
    else:
        st.remember(did, f'refused: {verdict} ({why}). Never pay, file or change anything: if the document needs it, '
                         'call give_up with needs_payment or needs_filing.')
    return REFUSED


# ------------------------------------------------------------------ the document itself

def capture(st, browser, reader, seen, args):
    """The PDF she asked for: the page printed, or the file a judged press on this page downloaded. Kept, and the
    task ends with it."""
    task = st.task
    if count(task, 'captures') >= MAX_CAPTURES:
        return st.stop('cannot_do')
    counts = counted(task, 'captures')
    if not sites.within(seen.url, task.site):
        return st.remember('document_ready', 'refused: this page is not on the government site', counts=counts)
    name = document_name(args.get('name'))
    if args.get('how') == 'download':
        element = seen.element(args.get('ref'))
        if element is None or element.get('disabled'):
            return st.remember('document_ready', 'refused: no such control on this page', counts=counts)
        label = _label(element)
        if _judged(st, seen, element, label, f'press "{label}"') is REFUSED:
            return None
        # Only a file this press downloads: one already there (a page may download by itself) is never hers.
        before = _listing(task)
        if before is None:
            return st.remember('document_ready', 'the downloads could not be read; try again', counts=counts)
        refused = reader.click(element)
        if refused:
            return st.remember('document_ready', f'refused: {refused}', counts=counts)
        browser.pump(2)
        data = _downloaded(st, browser, {item['id'] for item in before})
        if data is UNREAD:
            return st.remember('document_ready', 'the downloads could not be read; try again', counts=counts)
        if data is None:
            return st.remember('document_ready', 'no PDF was downloaded by that press: if the document opened on the '
                                                 'page, call document_ready with how=page', counts=counts)
    else:
        if seen.secret:
            return st.remember('document_ready', 'refused: a password field is on this page', counts=counts)
        try:
            printed = browser.call('Page.printToPDF', {'printBackground': True, 'preferCSSPageSize': True},
                                   seconds=60)
            data = base64.b64decode(str((printed or {}).get('data') or ''))
        except Exception as exc:  # noqa: BLE001 - by type: the page could not be printed
            logger.warning('document %s: print failed: %s', task.internal_id, type(exc).__name__)
            data = None
        if not data:
            return st.remember('document_ready', 'the page could not be saved; try again or download it',
                               counts=counts)
    if not _is_pdf(data):
        return st.remember('document_ready', 'refused: that file is not a PDF', counts=counts)
    kept = keep(st, data, name)
    order = {**(st.task.order or {}), 'document': kept, 'document_pending': None}
    return st.stop('document', order=order, counts=counts,
                   body=notes.say(notes.DOCUMENT_READY, task).replace('{name}', name))


_NAME_WORDS = re.compile(r"[^A-Za-zÁÉÍÓÚÜÑáéíóúüñÇçÃÕãõÂÊÔâêô ]")


def document_name(value):
    """What the card calls it, from the model's words: letters only (no number, address or link a page could slip
    in), at most 60 characters; else "documento"."""
    words = ' '.join(_NAME_WORDS.sub(' ', str(value or '')).split())[:60].strip()
    return words if sum(ch.isalpha() for ch in words) >= 4 else 'documento'


def _is_pdf(data):
    return isinstance(data, (bytes, bytearray)) and 1000 <= len(data) <= MAX_BYTES and bytes(data[:5]) == b'%PDF-'


def _listing(task):
    try:
        return browsers.provider(task.provider).downloads(task.session_id)
    except browsers.BrowserUnavailable as exc:
        logger.warning('document %s: downloads not listed: %s', task.internal_id, exc)
        return None


def _downloaded(st, browser, before):
    """The PDF this session downloaded after `before` (the ids listed before the press), or None. Each file read is
    deleted at the vendor: Confío keeps its own encrypted copy only."""
    task = st.task
    vendor = browsers.provider(task.provider)
    read_any = False
    for _ in range(DOWNLOAD_LOOKS):
        listed = _listing(task)
        read_any = read_any or listed is not None
        for item in listed or []:
            if item['id'] in before:
                continue
            before.add(item['id'])
            data = None
            # Any file is read (a certificate is often served as octet-stream with no .pdf name); _is_pdf decides.
            if not (item['size'] and item['size'] > MAX_BYTES):
                try:
                    data = vendor.download(item['id'], max_bytes=MAX_BYTES)
                except browsers.BrowserUnavailable as exc:
                    logger.warning('document %s: download not read: %s', task.internal_id, exc)
            try:
                vendor.delete_download(item['id'])
            except browsers.BrowserUnavailable as exc:
                logger.warning('document %s: vendor copy not deleted: %s', task.internal_id, exc)
            if _is_pdf(data):
                return data
        browser.pump(2)
    return None if read_any else UNREAD   # a vendor outage is not "the site gave no file"


UNREAD = object()
PURGE_SETTLE = 600   # seconds after the task ends during which a late-synced file may still appear at the vendor


def purge(task):
    """Delete everything the task's browser sessions downloaded, at the vendor (the sweep, after the task ends).
    The sessions are forgotten only once a listing a while after the end finds nothing."""
    from .models import AgentTask
    sessions = list((task.order or {}).get('vendor_sessions') or [])
    if not sessions:
        return
    vendor = browsers.provider(task.provider)
    waited = (timezone.now() - task.updated_at).total_seconds()
    left = False
    try:
        for session in sessions:
            for item in vendor.downloads(session):
                vendor.delete_download(item['id'])
                left = True
    except browsers.BrowserUnavailable as exc:
        if waited <= 7 * 86400:
            raise   # the sessions stay for the next sweep
        logger.error('document %s: vendor downloads never purged, given up: %s', task.internal_id, exc)
        left = False
    # Forgotten once a late listing is empty; a vendor that keeps listing deleted files is let go after a week.
    if (not left and waited > PURGE_SETTLE) or waited > 7 * 86400:
        fresh = AgentTask.objects.filter(pk=task.pk).values_list('order', flat=True).first() or {}
        AgentTask.objects.filter(pk=task.pk).update(order={**fresh, 'vendor_sessions': []})


def _bucket():
    return conf.get('AGENT_TASKS_DOCUMENT_BUCKET') or getattr(settings, 'AWS_VERIFICATION_BUCKET', '')


def _s3():
    import boto3
    from security.s3_utils import _build_s3_client_params
    region = getattr(settings, 'AWS_S3_REGION', 'eu-central-2') or 'eu-central-2'
    return boto3.client('s3', **_build_s3_client_params(region))


def keep(st, data, name):
    """Encrypted in the private bucket under an unguessable key: {key, bucket, name, size, sha256, kept_at}. The key
    is written on the task before the upload (document_pending), so an object whose task then fails is still found
    and deleted (forget, sweep)."""
    from security.s3_utils import upload_object
    from users.encryption import encrypt_data
    task = st.task
    earlier = (task.order or {}).get('document_pending') or {}
    if earlier.get('key'):
        # An upload that never became her document (a failed step, tried again): deleted before another is written.
        _s3().delete_object(Bucket=earlier.get('bucket') or _bucket(), Key=earlier['key'])
    pending = {'key': f'{PREFIX}/{task.user_id}/{uuid.uuid4().hex}.pdf.enc', 'bucket': _bucket()}
    st.save(order={**(task.order or {}), 'document_pending': pending})
    sealed = encrypt_data(base64.b64encode(bytes(data)).decode()).encode()
    upload_object(key=pending['key'], body=sealed, content_type='application/octet-stream',
                  bucket=pending['bucket'] or None)
    return {**pending, 'name': name, 'size': len(data), 'sha256': hashlib.sha256(bytes(data)).hexdigest(),
            'kept_at': timezone.now().isoformat()}


def read(task):
    """(bytes, name) of the task's document, or None (none kept, or deleted)."""
    from users.encryption import decrypt_data
    kept = (task.order or {}).get('document') or {}
    if not kept.get('key') or kept.get('deleted'):
        return None
    sealed = _s3().get_object(Bucket=kept.get('bucket') or _bucket(), Key=kept['key'])['Body'].read()
    data = base64.b64decode(decrypt_data(sealed.decode()))
    return (data, kept.get('name') or 'documento') if _is_pdf(data) else None


def forget(task):
    """The document (and any upload its task never recorded as kept) deleted from the bucket; the task keeps only
    that it existed."""
    order = dict(task.order or {})
    kept, pending = order.get('document') or {}, order.get('document_pending') or {}
    gone = [one for one in (kept, pending) if one.get('key') and not one.get('deleted')]
    if not gone:
        return
    s3 = _s3()
    for one in gone:
        s3.delete_object(Bucket=one.get('bucket') or _bucket(), Key=one['key'])
    from .models import AgentTask
    order['document_pending'] = None
    if kept.get('key'):
        order['document'] = {'name': kept.get('name') or '', 'deleted': True}
    AgentTask.objects.filter(pk=task.pk).update(order=order)


def link_token(task):
    return signing.dumps({'t': str(task.internal_id)}, salt=LINK_SALT)   # the task's random id only


def task_of_token(token):
    """The task a document link names, while the link is fresh, or None."""
    from .models import AgentTask
    try:
        data = signing.loads(str(token or ''), salt=LINK_SALT, max_age=LINK_SECONDS)
        return AgentTask.objects.filter(internal_id=uuid.UUID(str(data['t'])), kind=KIND).first()
    except (signing.BadSignature, KeyError, ValueError, TypeError):
        return None


def file_name(name):
    words = re.sub(r'[^\w\s-]', '', str(name or ''), flags=re.UNICODE).strip()
    return (re.sub(r'\s+', '-', words)[:60] or 'documento') + '.pdf'
