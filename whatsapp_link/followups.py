"""What Confío IA pushes about WhatsApp after it arrived (founder 2026-12-07: "do only what WhatsApp cannot"; a
push on arrival only repeated WhatsApp's own notification). Told in her conversation at arrival without a push
(service.sync; only something urgent is pushed then), and afterwards only:

- Someone waiting for her answer (`waits`), still unanswered WAIT_AFTER later, in her daytime: ONE reminder that says
  how long they have waited, whether she read it on her phone, what it was about, and the replies it was told with.
  If that moment falls in her night, the next morning's «Tu día» tells it instead. Never twice.
- Something with a date (`due_at`: a cita, a delivery, a payment): ONE reminder before it, DUE_LEAD before its hour
  (the evening before, if that is in her night), or on its day when the hour is unknown (after «Tu día», only if
  «Tu día» did not go out after it was told). The newest look at the chat decides its date: a newer notice of the
  same chat (moved, cancelled) replaces it.
- Everything else is gathered in «Tu día» (assistant.daily_brief).

Right before a reminder of a wait, her chat is checked: a message of hers after it (written on her phone, any kind:
a voice note, a sticker or a reaction too; or sent from Confío's card and kept as hers), a reply sent or of unknown outcome, or a newer told message of that chat settles
it for good. A business is never waited on (service._store), only settled. Never a burst: per person and run ONE
message with ONE push, at most PER_DAY reminders of waits and DUE_PER_DAY of dates a day; only people with something
due now take one of a run's PER_RUN places.
"""
import logging
import time as clock
from datetime import datetime, time, timedelta, timezone as dt_timezone

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from assistant.gmail.followups import CANDIDATES, DAYTIME, MAX_NAMED, PER_DAY, RUN_SECONDS, posted_today, zone_of

from .models import WhatsAppDraft, WhatsAppInbox, WhatsAppLink, WhatsAppNotice

logger = logging.getLogger(__name__)

__all__ = ['run', 'answered', 'replied', 'zone_of']

WAIT_AFTER = timedelta(hours=3)   # founder 2026-12-07: "3시간"
WAIT_UNTIL = timedelta(hours=8)   # past this unreminded (her night): «Tu día» tells it
SETTLE_WINDOW = timedelta(hours=36)  # waits still checked for her answer (hourly), so «Tu día» stops listing them
DUE_LEAD = timedelta(hours=2)
DUE_AFTER_TOLD = timedelta(hours=1)  # told at arrival: never reminded right after
DUE_LAST = timedelta(minutes=15)     # closer than this to its hour: too late to be worth it
EVENING = 20                          # a reminder that would fall in her night comes the evening before, from 20:00
DAY_HOURS = range(11, 20)             # a date without an hour: after «Tu día»'s morning, before her evening
DUE_PER_DAY = 3
PER_RUN = 60  # people with something due, per run
WAIT_TAG = 'whatsapp-followup:'
DUE_TAG = 'whatsapp-due:'
PUSH_TITLE = 'Pendiente · WhatsApp'
DUE_TITLE = 'Recordatorio · WhatsApp'


def _message_time(data, fallback):
    return datetime.fromtimestamp(data['at'], tz=dt_timezone.utc) if data.get('at') else fallback


def answered(link, notice, data) -> bool:
    if replied(link, notice, data):
        return True
    # A newer message of the chat that was told and is followed up itself speaks for it.
    jid = data.get('jid') or ''
    newer = WhatsAppNotice.objects.filter(link=link, created_at__gt=notice.created_at,
                                          told_at__isnull=False).exclude(pk=notice.pk)
    return bool(jid) and any(service_unseal(other.sealed).get('jid') == jid for other in newer)


def replied(link, notice, data) -> bool:
    """She answered that chat after the message the notice told: on her phone, or from a Confío card."""
    from . import service
    jid, phone = data.get('jid') or '', data.get('phone') or ''
    if not jid and not phone:
        return False
    since = _message_time(data, notice.created_at)  # the newest message the notice told
    # Anything of hers in that chat after it: a voice note, a sticker, a reaction count as much as words.
    if jid and service.answered_at(link, jid) > since.timestamp():
        return True
    if jid:
        # Hers in that chat, by each message's own time (a row's arrival can lag it, or come from history).
        mine = WhatsAppInbox.objects.filter(link=link, chat_key=service._chat_key(link, jid), from_me=True,
                                            created_at__gte=since - timedelta(days=1)).only('sealed', 'created_at')
        if any(_message_time(service._unseal(row.sealed, {}) or {}, row.created_at) > since for row in mine):
            return True
    # Sent after that message, or of unknown outcome (it may well have gone). One still sending may yet fail.
    sent = WhatsAppDraft.objects.filter(link=link, sending_at__gt=since,
                                        status__in=(WhatsAppDraft.Status.SENT, WhatsAppDraft.Status.UNKNOWN))
    for draft in sent:
        fields = service._unseal(draft.sealed, {})
        if (jid and fields.get('jid') == jid) or (phone and fields.get('phone') == phone):
            return True
    return False


def service_unseal(sealed):
    from . import service
    return service._unseal(sealed, {}) or {}


def _data(notice):
    from . import service
    data = service._unseal(notice.sealed, {})
    return data if isinstance(data, dict) else {}


def run(now=None) -> int:
    """One sweep. Returns how many reminders were posted."""
    from . import service
    now = now or timezone.now()
    if not service.enabled():
        return 0
    started = clock.monotonic()
    open_ = WhatsAppNotice.objects.select_related('link__user').filter(
        told_at__isnull=False, dismissed=False, link__state=WhatsAppLink.State.LINKED).exclude(link__reason='unlinking')
    # What may be due now: waits in their reminder window, and dates coming (a date without an hour is kept at its
    # noon, and reminded until her evening). Never crowded out by what is only to be settled.
    due = open_.filter(
        Q(waits=True, followups=0, resolved_at__isnull=True, told_at__gte=now - WAIT_UNTIL,
          told_at__lte=now - WAIT_AFTER)
        | Q(due_at__gte=now - timedelta(hours=12), due_at__lte=now + timedelta(days=1), reminded_at__isnull=True)
    ).order_by('told_at', 'pk')[:CANDIDATES]
    # Only to be settled when she answers (never reminded again): waits past their reminder, and a business's.
    settle = open_.filter(Q(waits=True) | Q(business=True), resolved_at__isnull=True,
                          told_at__gte=now - SETTLE_WINDOW).exclude(
        pk__in=[notice.pk for notice in due]).order_by('-told_at', '-pk')[:CANDIDATES]
    people = {}
    for notice in [*due, *settle]:
        people.setdefault(notice.link_id, []).append(notice)
    posted = places = 0
    for pending in people.values():
        if places >= PER_RUN or clock.monotonic() - started > RUN_SECONDS:
            break
        try:
            due = _due_for(pending, now)
            if not due:
                continue  # nothing due now: takes no place
            places += 1
            posted += _person(pending[0].link, due, now)
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001 - one person never stops the run; logged by type only
            logger.warning('WhatsApp follow-up for link %s failed: %s', pending[0].link_id, type(exc).__name__)
    return posted


def wait_due(notice, now, zone) -> bool:
    """A wait's one reminder is due: WAIT_AFTER after it was told, in her daytime, before WAIT_UNTIL."""
    waited = now - notice.told_at
    # Its 3 hours ended in her daytime: one told at 02:00 is «Tu día»'s, not a 07:00 push.
    return (notice.waits and notice.followups == 0 and notice.resolved_at is None
            and WAIT_AFTER <= waited <= WAIT_UNTIL and now.astimezone(zone).hour in DAYTIME
            and (notice.told_at + WAIT_AFTER).astimezone(zone).hour in DAYTIME)


def date_due(notice, now, zone) -> bool:
    """A date's one reminder is due now (whether a newer look replaced it, or «Tu día» told it, is the caller's)."""
    if notice.due_at is None or notice.reminded_at is not None:
        return False
    local = now.astimezone(zone)
    if notice.due_all_day:
        return (notice.due_at.astimezone(zone).date() == local.date() and local.hour in DAY_HOURS
                and now - notice.told_at >= WAIT_AFTER)
    start = notice.due_at - DUE_LEAD
    if start.astimezone(zone).hour not in DAYTIME:
        # Its lead falls in her night: the evening before (or this evening, for one early tomorrow).
        day = (notice.due_at.astimezone(zone) - timedelta(hours=DAYTIME.start)).date()
        start = datetime.combine(day, time(EVENING), tzinfo=zone)
        if start > notice.due_at:
            start -= timedelta(days=1)
    else:
        # A lead that leaves her too little daytime to be swept in (21:45 for 23:45): this evening, from 20:00.
        local_start = start.astimezone(zone)
        night = datetime.combine(local_start.date(), time(DAYTIME.stop), tzinfo=zone)
        if night - start < timedelta(minutes=20) and night < notice.due_at - DUE_LAST:
            start = datetime.combine(local_start.date(), time(EVENING), tzinfo=zone)
    start = max(start, notice.told_at + DUE_AFTER_TOLD)
    return start <= now < notice.due_at - DUE_LAST and local.hour in DAYTIME


def _due_for(pending, now):
    """(zone, kind, [notice]) of the one reminder due now for this person ('due' before 'wait': a date can't wait),
    or None. What is only to be settled is settled here, taking no place."""
    from . import service
    link = pending[0].link
    if link.consent_version < service.CONSENT_VERSION or service.note_pending(link):
        return None
    zone = zone_of(link.user)
    waits, dates = [], []
    for notice in pending:
        data = _data(notice)
        if date_due(notice, now, zone):
            if _superseded(link, notice, data) or (notice.due_all_day and _brief_after(link.user, notice, now, zone)):
                # A newer look at the chat decides its date; «Tu día» already told it this morning.
                WhatsAppNotice.objects.filter(pk=notice.pk, reminded_at__isnull=True).update(reminded_at=now)
            else:
                dates.append(notice)
        if wait_due(notice, now, zone) and not data.get('business'):
            waits.append(notice)
        elif notice.resolved_at is None and notice.told_at >= now - SETTLE_WINDOW and (
                data.get('business') or notice.waits):
            try:
                _settle(link, notice, data, now)  # never due: takes no place and no post
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - her reminders never wait on a check
                logger.warning('WhatsApp notice %s not settled: %s', notice.pk, type(exc).__name__)
    if dates and posted_today(link.user, DUE_TAG, now, zone) < DUE_PER_DAY:
        return zone, 'due', dates[:1]
    if waits and posted_today(link.user, WAIT_TAG, now, zone) < PER_DAY:
        return zone, 'wait', waits
    return None  # waits for the next window, or expires: never a burst


def _superseded(link, notice, data) -> bool:
    jid = data.get('jid') or ''
    newer = WhatsAppNotice.objects.filter(link=link, created_at__gt=notice.created_at,
                                          told_at__isnull=False).exclude(pk=notice.pk)
    return bool(jid) and any(_data(other).get('jid') == jid for other in newer)


def _brief_after(user, notice, now, zone) -> bool:
    from assistant.daily_brief import tag_for
    from inbox.models import SupportMessage
    return SupportMessage.objects.filter(conversation__user=user, metadata__notice=tag_for(now.astimezone(zone).date()),
                                         created_at__gt=notice.created_at).exists()


def _settle(link, notice, data, now):
    """A wait past its reminder (or a business's, never reminded) is only settled once she answers, so «Tu día»
    stops listing it. Checked at most once an hour; it never holds a place a reminder needs."""
    if not cache.add(f'wa-settle-check:{notice.pk}:{now:%Y%m%d%H}', 1, 2 * 3600):
        return
    if answered(link, notice, data):
        WhatsAppNotice.objects.filter(pk=notice.pk, resolved_at__isnull=True).update(resolved_at=now)


def _person(link, due_for, now) -> int:
    zone, kind, due = due_for
    if kind == 'due':
        return _remind_date(link, due[0], now, zone)
    ready = []
    for notice in due:
        if len(ready) == MAX_NAMED:
            break  # the rest are named later, each after its own check
        data = _data(notice)
        if answered(link, notice, data):
            WhatsAppNotice.objects.filter(pk=notice.pk, resolved_at__isnull=True).update(resolved_at=now)
            continue
        ready.append(notice)
    return _claimed_post(link, ready, now, zone, 'followups', 0, 1)


def _remind_date(link, notice, now, zone) -> int:
    return _claimed_post(link, [notice], now, zone, 'reminded_at', None, now)


def _claimed_post(link, notices, now, zone, field, before, after) -> int:
    """Claimed before it is posted: two sweeps never post the same one. Released if the post does not happen (also
    when the run is cut between the two)."""
    from . import chat, service
    claimed, posted = [], None
    try:
        for notice in notices:
            ready = {field: before} if before is not None else {f'{field}__isnull': True}
            if field == 'reminded_at':
                ready['due_at'] = notice.due_at  # a newer look moved or cancelled it meanwhile: not this date
            stamp = {field: after, 'followed_at': now} if field == 'followups' else {field: after}
            if WhatsAppNotice.objects.filter(pk=notice.pk, dismissed=False, link__state=WhatsAppLink.State.LINKED,
                                             **ready).update(**stamp):
                claimed.append(notice)
        if claimed:
            posted = (chat.follow_up(link, claimed, now, zone) if field == 'followups'
                      else chat.remind(link, claimed[0], now, zone))
    finally:
        if posted is None:
            for notice in claimed:
                undo = {field: before, 'followed_at': notice.followed_at} if field == 'followups' else {field: None}
                WhatsAppNotice.objects.filter(pk=notice.pk).update(**undo)
    if posted is None:
        return 0
    if not _still_linked(link):
        chat.erase(link.user)  # unlinked while it was being posted: it goes too
        return 0
    title, words = push_words(claimed, now, zone, link) if field == 'followups' else due_push(claimed[0], now, zone)
    service._notify(link.user, words, {'kind': 'messages'}, title=title)
    if not _still_linked(link):
        service._forget_pushes(link.user_id, kind='messages')  # unlinked while it was being told: it goes too
    return 1


def seen_words(notice, link) -> str:
    """Whether she read it on her phone: 'leído', 'no abierto', or '' when this phone has not told us of reads."""
    from . import service
    if notice.seen_at is not None:
        return 'leído'
    return 'no abierto' if service.reads_known(link) else ''


def push_words(notices, now, zone, link):
    """(title, words) of a wait's reminder: how long, whether she read it, and what it was about."""
    from assistant.gmail.followups import when_words

    from . import service
    if len(notices) == 1:
        notice = notices[0]
        data = _data(notice)
        name = service._push_name(data.get('chat'))
        words = f'{name} te escribió {when_words(notice.created_at, now, zone)} y espera tu respuesta'
        seen = seen_words(notice, link)
        if seen == 'leído':
            words += ' (lo leíste)'
        elif seen == 'no abierto':
            words += ' (aún no lo abriste)'
        said = _about(data)
        return PUSH_TITLE, f'{words}: «{said}»' if said else words
    names = list(dict.fromkeys(service._push_name(_data(n).get('chat')) for n in notices))
    who = f'{names[0]} y {names[1]}' if len(names) == 2 else (
        f'{names[0]}, {names[1]} y {len(names) - 2} más' if len(names) > 2 else names[0])
    return PUSH_TITLE, f'{who} esperan tu respuesta.' if len(names) > 1 else f'{who} espera tu respuesta.'


DUE_WHAT = {
    'appointment': 'Tu cita con {name}',
    'delivery': 'La entrega de {name}',
    'order': 'Lo de tu pedido con {name}',
    'payment': 'El pago con {name}',
}


def due_when(notice, now, zone) -> str:
    """«hoy a las 15:00», «mañana a las 07:30», «hoy»: on her clock."""
    then = notice.due_at.astimezone(zone)
    days = (then.date() - now.astimezone(zone).date()).days
    day = {0: 'hoy', 1: 'mañana'}.get(days, f'el {then:%d/%m}')
    return day if notice.due_all_day else f'{day} a las {then:%H:%M}'


def due_push(notice, now, zone):
    from . import service
    data = _data(notice)
    what = DUE_WHAT.get(notice.kind, 'Lo que quedaste con {name}').format(name=service._push_name(data.get('chat')))
    words = f'{what} es {due_when(notice, now, zone)}'
    said = _about(data)
    return DUE_TITLE, f'{words}: «{said}»' if said else words


def _about(data) -> str:
    """What it was about, for the lock screen: its words when a push may show them, else the classifier's summary
    (never a digit: a message with a security word and a digit is never shown, service.push_snippet)."""
    from . import service
    return service.push_snippet(data, 90) or service._shown(str(data.get('summary') or ''), 90)


def _still_linked(link) -> bool:
    return WhatsAppLink.objects.filter(pk=link.pk, grant=link.grant, state=WhatsAppLink.State.LINKED).exclude(
        reason='unlinking').exists()
