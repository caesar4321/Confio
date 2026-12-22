"""What happens when a mail arrives: a waiting task's code is used; a store's mail about her task, or one that needs
her, is told in her Confío IA conversation, with at most one push an hour. Never fails the intake."""
import logging
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import codes, conf, crypto, mime
from .models import Mail, Mailbox

logger = logging.getLogger(__name__)

TASK_DAYS = 30
RECENT_TASK = timedelta(days=3)   # "about what I helped you with" only this soon after; later, just who wrote
READS_PER_DAY = 100   # model reads a day per person: how many mails arrive is in senders' hands
PUSH_GAP = timedelta(hours=1)
WHERE = 'Lo tienes en tu correo de Confío IA.'
PUSH = ('Confío IA', 'Llegó un correo a tu correo de Confío IA.')


def arrived(mail, raw: bytes):
    try:
        if codes.offer(mail):
            return   # the agent typed it in the store: nothing to tell
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - by type only
        logger.warning('Agent mail code not offered: %s', type(exc).__name__)
    # Reading it with a model is slow and paid: on its own queue, so the next code mail is never kept waiting.
    # Owed until that task has looked at it: the sweep queues it again if the queue or its worker dies.
    Mail.objects.filter(pk=mail.pk).update(tell_owed=True)
    try:
        from .tasks import tell as tell_task
        tell_task.delay(mail.pk)
    except Exception as exc:  # noqa: BLE001 - kept in her mailbox either way
        logger.warning('Agent mail tell not queued: %s', type(exc).__name__)


def tell_later(mail_id):
    """The queued half of arrived(): tell her about this mail if it deserves it. None: it could not be looked at now."""
    from . import store
    if not conf.configured():
        return None   # switched off while it waited in the queue
    mail = Mail.objects.select_related('mailbox__user').filter(
        pk=mail_id, told_at__isnull=True, code_used_at__isnull=True, mailbox__status='active').first()
    if mail is None or mail.mailbox.user is None:
        # Paused for now: still owed once it is back (the sweep asks again).
        return None if Mail.objects.filter(pk=mail_id, told_at__isnull=True, code_used_at__isnull=True,
                                           mailbox__status='paused').exists() else False
    try:
        # Filed while the task was between checking the mailbox and asking her: offered now, not told.
        if codes.offer(mail):
            return False
        raw = store.read(mail.key, int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES')))
        return tell(mail, raw, _task_of(mail))
    except Exception as exc:  # noqa: BLE001 - kept in her mailbox either way
        logger.warning('Agent mail not told: %s', type(exc).__name__)
        return None


def _task_of(mail):
    """Her recent agent task whose store signed this mail (DKIM), or None."""
    from agent_tasks.models import AgentTask
    dkim = crypto.unseal(mail.sealed).get('dkim') or []
    if not dkim:
        return None
    since = timezone.now() - timedelta(days=TASK_DAYS)
    for task in AgentTask.objects.filter(user_id=mail.mailbox.user_id, created_at__gte=since).order_by('-created_at')[:20]:
        if codes.signed_by(dkim, task.site):
            Mail.objects.filter(pk=mail.pk, task__isnull=True).update(task=task)
            return task
    return None


def _claim_read(user_id):
    """True, False (the day's are used), or None: no counter, so no paid call now."""
    key = f'agent-mail:reads:{user_id}:{timezone.now().date().isoformat()}'
    try:
        cache.add(key, 0, 2 * 86400)
        count = cache.incr(key)
    except Exception:  # noqa: BLE001 - the cache
        return None
    return isinstance(count, int) and count <= READS_PER_DAY


def _told_today(user) -> int:
    from inbox.models import SupportMessage
    # A tarea's questions and results (errands._post) are answers she asked for: they never use up these notices.
    return SupportMessage.objects.filter(conversation__user=user, metadata__agent_mail=True,
                                         created_at__gte=timezone.now() - timedelta(days=1)) \
        .exclude(metadata__notice__startswith='agent-mail-errand:').count()


def _site_name(site) -> str:
    return str(site or '').lower().removeprefix('www.')


def words(mail, raw: bytes, task):
    """The lines to tell, or None. Built only from cleaned fields, as Gmail's notices (assistant/gmail/chat.tell)."""
    from assistant.gmail import chat as gmail_chat
    from assistant.gmail import config as gmail_config
    from assistant.gmail import reader
    from assistant.gmail import text
    parsed = mime.parse(raw, mail.received_at)
    sender = gmail_chat.sender_name(parsed)
    subject = gmail_chat._unquoted(text.strict_line(text.mask_codes(f"{parsed.subject or ''}\n{parsed.body or ''}").partition('\n')[0], 120, numbers=True)) \
        or 'sin asunto'   # noqa: SLF001
    if parsed.claims_confio:
        # Says it is Confío: never read by a model. Confío never writes to this address.
        return [f'Llegó a tu correo de Confío IA un correo que dice ser de Confío («{sender}»). Confío no te escribe '
                'a esa dirección.', WHERE]
    if parsed.is_security:
        # A code or an access link (a sign-in, Gmail's forwarding confirmation): never read by a model, never repeated.
        return [f'«{sender}» envió un código o un enlace de acceso a tu correo de Confío IA.', WHERE]
    need = None
    may_read = _claim_read(mail.mailbox.user_id)
    if may_read is None and (task is None or parsed.to_a_list):
        raise RuntimeError('no read counter')   # not judged yet, never «nothing to tell»: still owed (tell_later)
    if may_read:
        offset = gmail_config.utc_offset(mail.mailbox.user)
        parsed.utc_offset = offset
        need = reader.detect(parsed, gmail_config.local_today(offset=offset))
    if not need and (task is None or parsed.to_a_list):
        return None   # a newsletter, an advertisement (also from a store she used): kept, not told
    if task is not None and task.created_at >= timezone.now() - RECENT_TASK:
        lines = [f'{_site_name(task.site)} escribió a tu correo de Confío IA sobre lo que te ayudé a hacer: «{subject}»']
    elif task is not None:
        lines = [f'{_site_name(task.site)} escribió a tu correo de Confío IA: «{subject}»']
    else:
        lines = [f'«{sender}» escribió a tu correo de Confío IA: «{subject}»']
    if need and need.get('summary'):
        lines.append(f'Según el correo: {gmail_chat._unquoted(need["summary"])}')   # noqa: SLF001
    if need and need.get('kind') in gmail_chat.KIND_WORDS:
        lines.append(gmail_chat.KIND_WORDS[need['kind']])
    lines.append(WHERE)
    return lines


def tell(mail, raw: bytes, task=None):
    user = mail.mailbox.user
    if user is None or _told_today(user) >= int(conf.get('AGENT_MAIL_TELLS_PER_DAY')):
        return False
    lines = words(mail, raw, task)
    if not lines:
        return False
    if post(user, '\n'.join(lines), f'agent-mail:{mail.pk}', mail):
        Mail.objects.filter(pk=mail.pk).update(told_at=timezone.now())
        push(user)
        return True
    # Paused, or mail switched off, while it was read: still owed (tell_later).
    return None if not conf.configured() or Mailbox.objects.filter(
        pk=mail.mailbox_id, status=Mailbox.Status.PAUSED).exists() else False


def post(user, body, tag, mail):
    """A Confío IA message in her own (personal) thread, once per tag, with a card to open the mail."""
    from assistant.service import lock_user
    from inbox.models import SupportMessage
    from inbox.schema import get_or_create_support_conversation
    from users.models import Account
    personal = Account.objects.filter(user=user, account_type='personal', account_index=0,
                                      deleted_at__isnull=True).first()
    if personal is None:
        return None
    with transaction.atomic():
        lock_user(user)
        conversation = get_or_create_support_conversation(user, personal, None)
        if conversation.messages.filter(metadata__notice=tag).exists():
            return None
        if _told_today(user) >= int(conf.get('AGENT_MAIL_TELLS_PER_DAY')):
            return None   # counted again under her lock: two workers never both pass the day's limit
        # Her mailbox locked as deleting locks it: a mail she deletes is gone here, or deleted after the notice (as
        # any mail she deletes once told).
        live = Mailbox.objects.select_for_update().filter(pk=mail.mailbox_id, status=Mailbox.Status.ACTIVE).first()
        if live is None or not conf.configured() or not Mail.objects.filter(pk=mail.pk).exists():
            return None   # she deleted it, her mailbox closed, or mail was switched off
        message = SupportMessage.objects.create(
            conversation=conversation, sender_type='AGENT', message_type='TEXT', body=body,
            metadata={'ai': True, 'notice': tag, 'agent_mail': True,
                      'actions': [{'type': 'agent_mail_open', 'target': str(mail.pk), 'label': 'Ver correo'}]})
        conversation.last_message_at = message.created_at
        conversation.save(update_fields=['last_message_at', 'updated_at'])
    return message


def push(user):
    """Nobody else tells her this mail came (unlike Gmail): one push, at most one an hour, fixed words."""
    if not cache.add(f'agent-mail:push:{user.pk}', 1, int(PUSH_GAP.total_seconds())):
        return
    try:
        from notifications.models import NotificationType
        from notifications.utils import create_notification
        create_notification(user=user, notification_type=NotificationType.SYSTEM, title=PUSH[0], message=PUSH[1],
                            data={'type': 'agent_mail'})
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail push failed: %s', type(exc).__name__)
