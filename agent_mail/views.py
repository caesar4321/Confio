"""A file attached to a mail in her Confío IA mailbox, opened from the app with a short signed link (agentMailFileLink).

Served under /graphql/ because that is the path the app's host sends to Django (as agent_tasks/views.document). Only a
PDF or a plain image opens in the browser; anything else downloads, and nothing it holds can run on our domain."""
import logging
import re

from django.core import signing
from django.http import HttpResponse, HttpResponseNotFound
from django.views.decorators.http import require_GET

from . import conf, mime, store
from .models import Mail, Mailbox

logger = logging.getLogger(__name__)

LINK_SECONDS = 120
LINK_SALT = 'agent-mail.file'
INLINE = {'application/pdf', 'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


def link_token(mail, index) -> str:
    return signing.dumps({'m': int(mail.pk), 'i': int(index), 'u': int(mail.mailbox.user_id)}, salt=LINK_SALT)


def _mail_of(token):
    try:
        data = signing.loads(str(token or ''), salt=LINK_SALT, max_age=LINK_SECONDS)
        mail = Mail.objects.select_related('mailbox').filter(
            pk=int(data['m']), mailbox__user_id=int(data['u']), mailbox__status=Mailbox.Status.ACTIVE).first()
        return mail, int(data['i'])
    except (signing.BadSignature, KeyError, ValueError, TypeError):
        return None, 0


def safe_name(name) -> str:
    """No path, no quotes, no control characters; at most 100 characters, the extension kept."""
    value = re.sub(r'[\x00-\x1f\x7f"\\/:*?<>|]+', '_', str(name or '')).strip(' .') or 'archivo'
    if len(value) > 100:
        stem, dot, extension = value.rpartition('.')
        value = (stem[:90] + dot + extension[:9]) if dot and len(extension) <= 9 else value[:100]
    return value


@require_GET
def attachment(request, token):
    mail, index = _mail_of(token)
    if mail is None:
        return HttpResponseNotFound('Este enlace ya venció. Vuelve a tocar el archivo en Confío.')
    try:
        found = mime.attachment(store.read(mail.key, int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES'))), index)
    except Exception as exc:  # noqa: BLE001 - by type only
        logger.warning('Agent mail file not read: %s', type(exc).__name__)
        found = None
    if found is None:
        return HttpResponseNotFound('Ese archivo ya no está guardado.')
    name, mime_type, data = found
    mime_type = str(mime_type or '').lower()
    inline = mime_type in INLINE
    response = HttpResponse(data, content_type=mime_type if inline else 'application/octet-stream')
    filename = safe_name(name)
    ascii_name = filename.encode('ascii', 'replace').decode().replace('?', '_')
    from urllib.parse import quote
    response['Content-Disposition'] = (f'{"inline" if inline else "attachment"}; filename="{ascii_name}"; '
                                       f"filename*=UTF-8''{quote(filename)}")
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Referrer-Policy'] = 'no-referrer'
    if mime_type != 'application/pdf':   # Chrome's PDF viewer refuses to open under a sandbox policy
        response['Content-Security-Policy'] = "sandbox; default-src 'none'; img-src 'self'"
    return response
