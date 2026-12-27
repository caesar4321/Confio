"""WhatsApp in the Confío IA conversation: the assistant tells the person what arrived, offers replies, and puts
the one they choose on a card they send with a tap. It then says how it went.

Everything here is written by code, never by the chat model: the person's WhatsApp messages are third parties'
words, so they reach the conversation only inside a fixed sentence, and a reply leaves only from the card
(service.send_draft, with the hash of exactly what the card showed).

Chips are actions of types the app knows from this build on; older builds skip them (they only draw
navigate/card actions):
- {'type': 'whatsapp_reply', 'target': <notice id>, 'label': <the reply>}: tapping it prepares that reply.
- {'type': 'whatsapp_draft', 'target': <draft id>, 'label': 'Enviar por WhatsApp'}: the card itself.
"""
import logging
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import service
from .models import WhatsAppDraft, WhatsAppNotice

logger = logging.getLogger(__name__)

KIND_WORDS = {
    'payment': 'Parece un cobro o un pago.',
    'order': 'Parece sobre un pedido.',
    'delivery': 'Parece sobre una entrega.',
    'appointment': 'Parece sobre una cita.',
    'reply': 'Parece que espera tu respuesta.',
    'urgent': 'Parece urgente.',
}


def _post(user, body, tag, actions=(), quotes=None, extra=None, theirs=True):
    """A Confío IA message in the person's own thread (their personal account), once per tag. `theirs`: it tells
    something of their WhatsApp, so it goes when they unlink and the chat model never reads it
    (assistant.service); False only for our own fixed words."""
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
        existing = conversation.messages.filter(metadata__notice=tag).first()
        if existing is not None:
            return existing
        message = SupportMessage.objects.create(
            conversation=conversation, sender_type='AGENT', message_type='TEXT', body=body,
            metadata={'ai': True, 'notice': tag, **({'whatsapp': True} if theirs else {}), 'actions': list(actions),
                      **({'quotes': quotes} if quotes else {}), **(extra or {})})
        conversation.last_message_at = message.created_at
        conversation.save(update_fields=['last_message_at', 'updated_at'])
    return message


def _quote(text, limit=220):
    """A third party's words for the «» quote: one line, and never a « or » that would close it early."""
    text = ' '.join(str(text or '').replace('«', '"').replace('»', '"').split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _name(value):
    """The chat's name (a sender can choose it): quoted like their words, never posing as Confío or WhatsApp."""
    name = ' '.join(str(value or '').replace('«', '').replace('»', '').split())
    name = re.sub(r'conf[ií]o|whats\s*app', '', name, flags=re.I)
    name = ' '.join(name.split())[:40]
    return name or 'Alguien'


def tell(link, notice, replies):
    """The assistant tells the person about one important message, with replies to choose from."""
    data = service._unseal(notice.sealed, {})
    # A chat that keeps writing is one thread: "siguió escribiendo", answered with what it says now.
    earlier = any(service._unseal(other.sealed, {}).get('jid') == data.get('jid') for other in WhatsAppNotice.objects.filter(
        link=link, created_at__gte=service._context_since()).exclude(pk=notice.pk).order_by('-created_at')[:20])
    verb = 'siguió escribiendo' if earlier else 'te escribió'
    lines = [f'«{_name(data.get("chat"))}» {verb} por WhatsApp:', f'«{_quote(data.get("preview"))}»']
    lines.append(KIND_WORDS.get(notice.kind, 'Parece importante.') + ' ¿Qué le respondo?')
    # The notice drawn as a card on builds that know it (sender, the message as a chat bubble, what it seems);
    # the body above stays for older builds and for the assistant's own reading of the conversation.
    actions = [{'type': 'whatsapp_notice', 'target': str(notice.pk), 'label': 'siguió' if earlier else ''}]
    actions += [{'type': 'whatsapp_reply', 'target': str(notice.pk), 'label': reply} for reply in replies[:3]]
    # Always a way to say it in her own words: the assistant writes the full reply, on a card she confirms.
    actions.append({'type': 'whatsapp_other', 'target': str(notice.pk), 'label': 'Otro…'})
    merged = False
    try:
        if earlier:
            merged = _merge(link, notice, data, lines, actions)
        if merged or _post(link.user, '\n'.join(lines), f'whatsapp-notice:{notice.pk}', actions,
                           quotes=[_quote(data.get('preview'))]) is not None:
            WhatsAppNotice.objects.filter(pk=notice.pk, told_at__isnull=True).update(told_at=timezone.now())
    except Exception as exc:  # noqa: BLE001 - the notice is kept either way (the WhatsApp screen shows it)
        logger.warning('WhatsApp notice %s not posted to the chat: %s', notice.pk, type(exc).__name__)
    return merged


MERGE_WINDOW = timedelta(minutes=30)
MERGE_QUOTES = 4


def _merge(link, notice, data, lines, actions) -> bool:
    """A chat that writes again before she answered (2026-11-26: «Háblame que necesitas para hoy», then 5 minutes
    later «Pásame el pedido xfavor», two posts and two pushes): the open post of that chat becomes this one, its
    words added to what it already quoted, when it is still the last thing in her conversation, unread, under
    MERGE_WINDOW old, and she has not answered that chat since. True when it merged (no new post, no new push)."""
    from assistant.service import lock_user
    from inbox.schema import get_or_create_support_conversation
    from users.models import Account

    from .followups import replied
    personal = Account.objects.filter(user=link.user, account_type='personal', account_index=0,
                                      deleted_at__isnull=True).first()
    if personal is None:
        return False
    with transaction.atomic():
        lock_user(link.user)
        conversation = get_or_create_support_conversation(link.user, personal, None)
        last = conversation.messages.order_by('-created_at', '-pk').first()
        tag = str(((last.metadata or {}).get('notice') or '') if last else '')
        if not tag.startswith('whatsapp-notice:') or last.created_at < timezone.now() - MERGE_WINDOW:
            return False
        # Only while she has not seen it: a post she read gets no unread mark when it grows (unread counts by
        # created_at), and no push either: what is new would arrive silently.
        from inbox.models import SupportConversationState
        seen = SupportConversationState.objects.filter(conversation=conversation, user=link.user,
                                                       last_seen_at__gte=last.created_at).exists()
        if seen:
            return False
        previous = WhatsAppNotice.objects.filter(link=link, pk=tag.split(':', 1)[1]).first() \
            if tag.split(':', 1)[1].isdigit() else None
        if previous is None or previous.pk == notice.pk:
            return False
        before = service._unseal(previous.sealed, {}) or {}
        if not data.get('jid') or before.get('jid') != data.get('jid') or replied(link, previous, before):
            return False
        quotes = list((last.metadata or {}).get('quotes') or [_quote(before.get('preview'))])
        quotes = (quotes + [_quote(data.get('preview'))])[-MERGE_QUOTES:]
        verb = 'te escribió' if ' te escribió ' in (last.body.split('\n', 1)[0] + ' ') else 'siguió escribiendo'
        body = [f'«{_name(data.get("chat"))}» {verb} por WhatsApp:'] + [f'«{quote}»' for quote in quotes] + lines[2:]
        label = 'siguió' if verb == 'siguió escribiendo' else ''
        actions = [dict(action, label=label) if action['type'] == 'whatsapp_notice' else action for action in actions]
        # The card (new builds) draws the notice's own words, not this text: it shows what the post now quotes.
        joined = '\n'.join(filter(None, [str(before.get('preview') or ''), str(data.get('preview') or '')]))
        WhatsAppNotice.objects.filter(pk=notice.pk).update(sealed=service._seal({**data, 'preview': joined[-600:]}))
        last.body = '\n'.join(body)
        last.metadata = {**(last.metadata or {}), 'notice': f'whatsapp-notice:{notice.pk}', 'actions': actions,
                         'quotes': quotes, 'merged': [*((last.metadata or {}).get('merged') or []), previous.pk]}
        last.save(update_fields=['body', 'metadata'])
    return True


def follow_up(link, items, now, zone):
    """ONE reminder for everyone still waiting for her answer 3 hours later (whatsapp_link.followups): [notice], each
    named with how long they have waited and whether she read it on her phone. The replies the first was told with,
    and "Otro…": answered right here. Plain text, never the notice card (that card draws the original message and
    hides this text). Tagged like every WhatsApp post: it goes with the link."""
    from assistant.gmail.followups import when_words

    from .followups import seen_words

    def line(notice):
        data = service._unseal(notice.sealed, {})
        seen = {'leído': ', lo leíste en tu teléfono', 'no abierto': ', todavía no lo abriste'}.get(
            seen_words(notice, link), '')
        return _name(data.get('chat')), f'«{_quote(data.get("preview"), 160)}»', \
            f'{when_words(notice.created_at, now, zone)}{seen}'

    first = items[0]
    if len(items) == 1:
        name, quote, when = line(first)
        lines = [f'«{name}» sigue esperando tu respuesta (te escribió {when}):', quote, '¿Qué le respondo?']
    else:
        lines = ['Siguen esperando tu respuesta en WhatsApp:']
        for notice in items:
            name, quote, when = line(notice)
            lines.append(f'• «{name}» ({when}): {quote}')
        lines.append(f'¿Qué le respondo a «{_name(service._unseal(first.sealed, {}).get("chat"))}»?')
    replies = (service._unseal(first.sealed, {}) or {}).get('replies') or []
    actions = [{'type': 'whatsapp_reply', 'target': str(first.pk), 'label': reply}
               for reply in replies[:3] if isinstance(reply, str) and reply]
    actions.append({'type': 'whatsapp_other', 'target': str(first.pk), 'label': 'Otro…'})
    tag = 'whatsapp-followup:' + ','.join(f'{notice.pk}.1' for notice in items)
    return _post(link.user, '\n'.join(lines), tag[:200], actions)


REMIND_WHAT = {
    'appointment': 'tu cita con «{name}»',
    'delivery': 'la entrega de «{name}»',
    'order': 'lo de tu pedido con «{name}»',
    'payment': 'el pago con «{name}»',
}


def remind(link, notice, now, zone):
    """ONE reminder before what a chat set a date for (whatsapp_link.followups): what and when, on her clock, and
    what they wrote. "Otro…" writes to them from here."""
    from .followups import due_when
    data = service._unseal(notice.sealed, {})
    what = REMIND_WHAT.get(notice.kind, 'lo que quedaste con «{name}»').format(name=_name(data.get('chat')))
    lines = [f'Te recuerdo: {what} es {due_when(notice, now, zone)}.',
             f'Te escribió: «{_quote(data.get("preview"), 160)}»', '¿Quieres que le escriba algo?']
    actions = [{'type': 'whatsapp_other', 'target': str(notice.pk), 'label': 'Otro…'}]
    return _post(link.user, '\n'.join(lines), f'whatsapp-due:{notice.pk}', actions)


def prepare(user, text=None, *, notice_id=None, chat=None, phone=None, instructions=None):
    """A reply on a card in the conversation: from a chip (notice_id + its text), from "Otro" (notice_id + what she
    wants to say: the assistant writes the full reply), or from the chat model's tool (the chat's name as the
    assistant wrote it, or a number). Returns the draft as service.present."""
    if notice_id is None and chat and not phone:
        notice = _notice_by_chat(user, chat)
        if notice is None:
            raise service.LinkRefused('chat')
        notice_id = notice.pk
    draft = service.create_draft(user, notice_id=notice_id, phone=phone, body=text, instructions=instructions)
    to = _name(draft.get('chat')) if draft.get('chat') else (draft.get('phone') or 'ese chat')
    try:
        card = _post(user, f'Esta es tu respuesta para «{to}». Revísala y toca Enviar:', f'whatsapp-draft:{draft["id"]}',
                     [{'type': 'whatsapp_draft', 'target': draft['id'], 'label': 'Enviar por WhatsApp'}])
    except Exception:
        card = None
    if card is None:
        # No card to send it from: no draft either (nothing may wait unseen).
        WhatsAppDraft.objects.filter(pk=draft['id'], status=WhatsAppDraft.Status.DRAFT).delete()
        raise service.LinkRefused('unavailable')
    return draft


def _notice_by_chat(user, chat):
    """The newest important message from the chat the assistant named (its name as WhatsApp shows it)."""
    wanted = ' '.join(str(chat or '').split()).casefold()
    if not wanted:
        return None
    notices = WhatsAppNotice.objects.filter(link__user=user).order_by('-created_at')[:30]
    named = [(notice, (service._unseal(notice.sealed, {}).get('chat') or '').casefold()) for notice in notices]
    for notice, name in named:
        if name == wanted:
            return notice
    # Only a longer name holding what was said ("Farmacia" for "Farmacia Central"), and only when one chat does:
    # never a short name inside a longer request ("Ana" for "Ana María").
    close = {name: notice for notice, name in named if name and wanted in name}
    return next(iter(close.values())) if len(close) == 1 else None


def outcome(draft_id):
    """After a send: the assistant says how it went, once."""
    draft = WhatsAppDraft.objects.select_related('link__user').filter(pk=draft_id).first()
    if draft is None or draft.status == WhatsAppDraft.Status.SENDING:
        return
    if draft.status == WhatsAppDraft.Status.SENT:
        body = 'Listo, lo envié desde tu WhatsApp.'
    elif draft.status == WhatsAppDraft.Status.DRAFT:
        if not draft.reason:
            return
        body = (service.REASONS.get(draft.reason) or service.REASONS['whatsapp']) + ' No se envió.'
    else:
        body = service.REASONS.get(draft.reason) or service.REASONS['unknown']
    try:
        # Tagged by the send's moment: a draft refused, then sent, says both.
        _post(draft.link.user, body, f'whatsapp-sent:{draft.pk}:{draft.sending_at and draft.sending_at.timestamp()}')
    except Exception as exc:  # noqa: BLE001 - the card shows how it went either way
        logger.warning('WhatsApp send outcome not posted: %s', type(exc).__name__)


def erase(user):
    """Everything WhatsApp the assistant said in the person's conversation: gone with the link (unlinked from
    Confío or the phone, or the account leaving), as the consent says."""
    from inbox.models import SupportMessage
    try:
        SupportMessage.objects.filter(conversation__user=user, metadata__whatsapp=True).delete()
        # An answer that told her what her kept messages said (assistant.service tags it): its words go. The line
        # stays, so the thread and the turn that points at it keep their shape.
        from assistant.models import FioWork
        FioWork.objects.filter(user=user, kind__in=('group', 'search', 'deal', 'quote')).delete()
        for mark in ('whatsapp_read', 'whatsapp_follow'):  # the answer that read them, and the one right after it
            # The earlier pieces of an answer sent in pieces (assistant/split.py) say the same line, still pieces.
            SupportMessage.objects.filter(conversation__user=user, metadata__lead_part=True,
                                          **{f'metadata__{mark}': True}).update(
                body=READ_ERASED, metadata={'ai': True, 'actions': [], 'whatsapp_erased': True, 'lead_part': True})
            SupportMessage.objects.filter(conversation__user=user, **{f'metadata__{mark}': True}).update(
                body=READ_ERASED, metadata={'ai': True, 'actions': [], 'whatsapp_erased': True})
    except Exception as exc:  # noqa: BLE001 - retried by the next unlink path; logged by type only
        logger.error('WhatsApp chat posts not erased: %s', type(exc).__name__)


PAIRING_ENDED = (
    'El código de WhatsApp venció antes de que se vinculara. Pasa seguido: lo difícil es encontrar dónde escribirlo.\n\n'
    'Cuando pidas otro código en Confío, WhatsApp te manda un aviso al teléfono: «Ingresa el código». Tócalo, '
    'confirma el dispositivo (Confío aparece como «Chrome») y escribe ahí el código.\n\n'
    'Si no te llega el aviso, en WhatsApp: en Android toca los tres puntos ⋮ de arriba, en iPhone entra en «Ajustes» o '
    '«Configuración». Luego «Dispositivos vinculados» → «Vincular un dispositivo» → «Vincular con el número de '
    'teléfono», que está debajo de la cámara.\n\n'
    'Para intentarlo otra vez, toca «WhatsApp, correo y calendario» aquí en Confío IA. ¿Dónde te quedaste? Dime qué '
    'ves y te ayudo.')
PAIRING_ENDED_PUSH = 'Tu WhatsApp no llegó a vincularse. Te dejé cómo hacerlo en Confío IA.'


def pairing_ended(link):
    """The code lapsed with no link (2026-12: most people never found where to type it): the assistant says how,
    once a day. Our own words only, so the assistant reads them back when she answers where she got stuck. True
    when it was posted now."""
    from inbox.models import SupportMessage
    tag = f'whatsapp-pairing-ended:{link.user_id}:{timezone.localdate().isoformat()}'
    if SupportMessage.objects.filter(conversation__user=link.user, metadata__notice=tag).exists():
        return False
    from assistant.fio_help import pairing_tip
    return _post(link.user, pairing_tip(link) + PAIRING_ENDED, tag, [{'type': 'whatsapp_link', 'target': 'retry',
                                                  'label': 'Intentar otra vez'}], theirs=False) is not None


READ_ERASED = 'Borré esta respuesta porque hablaba de tus mensajes de WhatsApp y lo desvinculaste.'

CONSENT_CHANGED = ('Cambié cómo leo tu WhatsApp: ahora entiendo la conversación completa de cada chat (guardo los '
                   'últimos 30 días, también lo que tú respondes), para avisarte mejor y que me preguntes por ellos. '
                   'Hasta que lo revises no leo nada. Revísalo en «WhatsApp, correo y calendario» → WhatsApp → '
                   'Revisar.')


GROUPS_OFFER = (
    'Novedad: ahora también puedo leer tus grupos de WhatsApp y contarte lo que pasó sin que los abras: qué se '
    'decidió, fechas, pagos y lo que te dijeron a ti. Te lo resumo cuando me preguntes («¿qué pasó en el grupo '
    'Familia?») y en «Tu día».\n\n'
    'Hoy no los leo. Si quieres, dime «lee mis grupos»: desde ese momento guardo cifrado, hasta 30 días, el texto '
    'de todos tus grupos. No te mando notificaciones por ellos, no escribo en ninguno y lo apagas cuando quieras.')


def offer_groups(link):
    """Once per pairing: Confío IA tells a linked person it can read her groups if she asks. Our own fixed words
    (the chat model reads them, so her "sí" makes sense to it); no push. True when it was posted now."""
    from inbox.models import SupportMessage
    tag = f'whatsapp-groups-offer:{link.pk}:{link.grant}'
    if SupportMessage.objects.filter(conversation__user=link.user, metadata__notice=tag).exists():
        return False
    return _post(link.user, GROUPS_OFFER, tag, theirs=False) is not None


def ask_consent(link, version):
    """Once per version: the assistant tells a linked person the text changed and nothing is read until they
    review it (the Revisar chip opens the WhatsApp screen on builds that know it). True when it was posted now."""
    from inbox.models import SupportMessage
    tag = f'whatsapp-consent:{link.pk}:{version}'
    if SupportMessage.objects.filter(conversation__user=link.user, metadata__notice=tag).exists():
        return False
    posted = _post(link.user, CONSENT_CHANGED, tag, [{'type': 'whatsapp_consent', 'target': str(version),
                                                       'label': 'Revisar'}])
    return posted is not None
