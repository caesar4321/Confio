"""What Confío IA pushes about her Gmail after it was told (founder 2026-12-09: as WhatsApp, "do only what Gmail
cannot"; a push on arrival only repeated Gmail's own). Told in her conversation without a push (chat.tell), then:

- Someone waiting for her reply, or an appointment: ONE reminder 3 hours after it was told, if those 3 hours end in
  her daytime, she has not answered and «Tu día» has not told it since; else «Tu día» tells it. From 05:00 the next
  day it is only checked (no post) until a check works: answered, it is settled, so «Tu día» stops listing it.
- A payment or deadline with a date: ONE reminder on its day, after «Tu día» (DAY_HOURS), unless it was told that
  same day, or «Tu día» or the morning count (sync.nudge) told it that day.

Only what was told
in her conversation (told_at) is followed up, named as it was shown then (chat.tell keeps the sender and subject):
the mail's text is never read again. Right before, Gmail is asked only for labels and dates (format=minimal): for
a reply or an appointment, of its whole thread (under the thread consent), and a reply she sent there (from Gmail
or from Confío's card) settles it for good, as a dismissal does; for a payment, of that mail, to know it is still
there. A failed read posts nothing and waits an hour.

Never a burst: per person and run, ONE message with ONE push, at most MAX_NAMED named (the rest are named in a later
one, each after its own check), and at most PER_DAY follow-up messages a day. Only
people with something due now take one of a run's PER_RUN places.

WhatsApp's notices follow the same rules with their own schedule (whatsapp_link.followups; it shares `zone_of` and
`when_words`).
"""
import logging
import time as clock
from datetime import datetime, time, timedelta, timezone as dt_timezone

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import config, crypto, limits, session
from .errors import GmailError, MailRefused
from .models import GmailConnection, MailNeed

logger = logging.getLogger(__name__)

FIRST_AFTER = timedelta(hours=3)   # founder 2026-12-07: "3시간"
WAIT_UNTIL = timedelta(hours=8)    # past this unreminded (her night): «Tu día» tells it
WINDOW = timedelta(hours=36)  # nothing told longer ago than this is followed up or checked
DAYTIME = range(7, 22)
SETTLE_FROM = 5               # the next day's check of what is still open, before «Tu día» (8–11)
DAY_HOURS = range(11, 20)     # a date's reminder: after «Tu día»'s morning, before her evening
SETTLE = 2                    # step's number for "only check it": never posted
MAX_FOLLOWUPS = 2
REPLY_KINDS = ('reply', 'appointment')
DUE_KINDS = ('payment', 'deadline')
PER_DAY = 2      # follow-up messages per person per day, for each of Gmail and WhatsApp
MAX_NAMED = 3    # items named (and claimed) in one follow-up message
PER_RUN = 40     # people with something due, per run
CANDIDATES = 2000
RUN_SECONDS = 70  # of the task's 100: what is left waits for the next run
COOLDOWN = 3600  # seconds a need waits after a failed Gmail read


def zone_of(user):
    """The person's clock, as Confío IA's own (Viewer.tz): the zone her phone last gave us (a call's), else her
    country's; the country's standard offset only when neither is known."""
    try:
        from security.geo import country_of
        from users.cashflow import TIMEZONE_BY_PHONE_COUNTRY, resolve_timezone

        from assistant.models import VoiceSession
        country = (country_of(user) or '').upper()
        device = VoiceSession.objects.filter(user=user).exclude(tz_name='').order_by('-started_at').values_list(
            'tz_name', flat=True).first()
        if device or TIMEZONE_BY_PHONE_COUNTRY.get(country):
            zone = resolve_timezone(device, country)
            if str(zone) != 'UTC' or device == 'UTC':
                return zone
    except Exception:  # noqa: BLE001 - the fallback below is a clock too
        logger.warning('Follow-up zone unknown', exc_info=True)
    return dt_timezone(timedelta(hours=config.utc_offset(user)))


def step(told_at, followups, followed_at, now, zone) -> int:
    """1: its one reminder is due now (3 hours after it was told, those hours ending in her daytime, before
    WAIT_UNTIL); SETTLE: the next day's check, from SETTLE_FROM until one works (never posted); else 0. On her
    clock (`zone`)."""
    if told_at is None or followups >= MAX_FOLLOWUPS or now - told_at > WINDOW:
        return 0
    local = now.astimezone(zone)
    waited = now - told_at
    if (followups == 0 and FIRST_AFTER <= waited <= WAIT_UNTIL and local.hour in DAYTIME
            and (told_at + FIRST_AFTER).astimezone(zone).hour in DAYTIME):
        return 1
    last = followed_at or told_at
    if waited >= FIRST_AFTER and local.date() > last.astimezone(zone).date() and local.hour >= SETTLE_FROM:
        return SETTLE
    return 0


def when_words(then, now, zone) -> str:
    """«hace 4 h», «ayer», «anteayer», «hace 3 días»: by her calendar days, not by 24 hours."""
    days = (now.astimezone(zone).date() - then.astimezone(zone).date()).days
    if days <= 0:
        return f'hace {max(1, int((now - then).total_seconds() // 3600))} h'
    return {1: 'ayer', 2: 'anteayer'}.get(days, f'hace {days} días')


def posted_today(user, prefix, now, zone) -> int:
    """Follow-up messages of one kind (`prefix`, e.g. 'gmail-followup:') posted on her calendar day."""
    from inbox.models import SupportMessage
    midnight = datetime.combine(now.astimezone(zone).date(), time.min, tzinfo=zone)
    return SupportMessage.objects.filter(conversation__user=user, metadata__notice__startswith=prefix,
                                         created_at__gte=midnight).count()


def resolve(need, now=None):
    MailNeed.objects.filter(pk=need.pk, resolved_at__isnull=True).update(resolved_at=now or timezone.now())


def run(now=None) -> int:
    """One sweep. Returns how many follow-up messages were posted."""
    now = now or timezone.now()
    if not config.configured():
        return 0
    started = clock.monotonic()
    due_range = ((now - timedelta(days=1)).date(), (now + timedelta(days=1)).date())
    # Only what was told and is still open; the longest waiting first.
    needs = MailNeed.objects.select_related('connection__user').filter(
        told_at__isnull=False, resolved_at__isnull=True, dismissed=False,
        connection__status=GmailConnection.Status.ACTIVE,
    ).filter(Q(kind__in=REPLY_KINDS, followups__lt=MAX_FOLLOWUPS, told_at__gte=now - WINDOW)
             | Q(kind__in=DUE_KINDS, followups=0, due_date__range=due_range)
             ).annotate(waiting=Coalesce(F('followed_at'), F('told_at'))).order_by('waiting', 'pk')[:CANDIDATES]
    people = {}
    for need in needs:
        people.setdefault(need.connection_id, []).append(need)
    posted = places = 0
    for pending in people.values():
        if places >= PER_RUN or clock.monotonic() - started > RUN_SECONDS:
            break
        try:
            due = _due_for(pending, now)
            if not due:
                continue  # nothing due now: takes no place
            places += 1
            posted += _person(pending[0].connection, due, now)
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001 - one person never stops the run; logged by type only
            logger.warning('Gmail follow-up for connection %s failed: %s', pending[0].connection_id,
                           type(exc).__name__)
    return posted


def _due_for(pending, now):
    """(zone, [(need, number)]) of what is due now for this person, or None. No Gmail call."""
    connection = pending[0].connection
    user = connection.user
    if not (config.user_allowed(user) and config.consented(connection) and config.chat_consented(connection)):
        return None
    if cache.get(f'gmail-followup-limited:{connection.pk}'):
        return None  # over today's reads: an hour's rest, not a try every run
    zone = zone_of(user)
    local = now.astimezone(zone)
    brief_day = config.local_today(now, config.utc_offset(user))  # «Tu día»'s own clock (daily_brief)
    threads = config.thread_consented(connection)
    due = []
    for need in pending:
        if cache.get(f'gmail-followup-wait:{need.pk}'):
            continue
        if need.kind in DUE_KINDS:
            # Told this very day: that is today's word on it. «Tu día» or the morning count told it today: that was
            # its reminder.
            if (need.due_date == local.date() and local.hour in DAY_HOURS
                    and need.told_at.astimezone(zone).date() != local.date()):
                counted = need.notified_at and need.notified_at.astimezone(zone).date() == local.date()
                if counted or _brief_after(user, need, brief_day):
                    MailNeed.objects.filter(pk=need.pk, followups=0).update(followups=MAX_FOLLOWUPS, followed_at=now)
                else:
                    due.append((need, 1))
        elif crypto.unseal(need.sealed).get('to_a_list'):
            continue  # a mailing: nobody waits for her answer, so nothing to follow up
        elif threads:  # no thread read without that consent, and never a guessed follow-up
            number = step(need.told_at, need.followups, need.followed_at, now, zone)
            if number == 1 and _brief_after(user, need, brief_day):
                continue  # told before «Tu día», which listed it: no reminder on top; checked tomorrow
            if number:
                due.append((need, number))
    if any(number != SETTLE for _need, number in due) and posted_today(user, 'gmail-followup:', now, zone) >= PER_DAY:
        due = [(need, number) for need, number in due if number == SETTLE]  # never a burst: only the quiet checks
    if not due:
        return None
    due.sort(key=lambda item: item[1] == SETTLE)  # today's reminders before the checks: they spend the reads first
    return zone, due


def _brief_after(user, need, day) -> bool:
    from assistant.daily_brief import tag_for
    from inbox.models import SupportMessage
    return SupportMessage.objects.filter(conversation__user=user, metadata__notice=tag_for(day),
                                         created_at__gt=need.told_at).exists()


def _abouts(needs):
    """need pk → the sender-and-subject mark its told post carries (chat._about)."""
    from inbox.models import SupportMessage
    tags = {f'gmail-need:{need.pk}': need.pk for need in needs}
    found = SupportMessage.objects.filter(conversation__user_id=needs[0].connection.user_id,
                                          metadata__notice__in=list(tags)).values_list('metadata__notice',
                                                                                       'metadata__mail_about')
    return {tags[tag]: about for tag, about in found if about}


def _same_mail_settled(need, about, now, zone) -> bool:
    """Another need for the same mail (as told) that she dismissed, or that was already reminded today."""
    from inbox.models import SupportMessage
    if not about:
        return False
    others = [str(tag).split(':', 1)[1] for tag in SupportMessage.objects.filter(
        conversation__user_id=need.connection.user_id, metadata__mail_about=about,
        metadata__notice__startswith='gmail-need:').values_list('metadata__notice', flat=True)]
    midnight = datetime.combine(now.astimezone(zone).date(), time.min, tzinfo=zone)
    return MailNeed.objects.filter(connection=need.connection, pk__in=[pk for pk in others if pk.isdigit()]).exclude(
        pk=need.pk).filter(Q(dismissed=True) | Q(followed_at__gte=midnight)).exists()


def _newer_in_thread(connection, now):
    """thread → the newest told, open reply or appointment need of it (chat.tell keeps the thread): an older need of
    the same thread is spoken for by the newer one."""
    newest = {}
    for need in MailNeed.objects.filter(connection=connection, kind__in=REPLY_KINDS, told_at__isnull=False,
                                        resolved_at__isnull=True, dismissed=False,
                                        told_at__gte=now - WINDOW).order_by('told_at', 'pk'):
        thread = crypto.unseal(need.sealed).get('thread')
        if thread:
            newest[thread] = need.pk
    return newest


def _person(connection, due_for, now) -> int:
    zone, due = due_for
    user = connection.user
    abouts = _abouts([need for need, _number in due])
    newest = _newer_in_thread(connection, now)
    ready, seen_about, threads, box = [], set(), {}, None
    for need, number in due:
        if len(ready) == MAX_NAMED:
            break  # the rest are named later, each after its own check
        about = abouts.get(need.pk)
        if about and about in seen_about:
            continue  # the same mail, told twice: once is enough
        if need.kind in REPLY_KINDS:
            told_thread = crypto.unseal(need.sealed).get('thread')
            if told_thread and newest.get(told_thread, need.pk) != need.pk:
                resolve(need, now)  # a newer mail of this thread was told: that one is followed up
                continue
        if need.kind in DUE_KINDS and _same_mail_settled(need, about, now, zone):
            resolve(need, now)
            continue
        try:
            limits.claim(user, 'followup')  # its own count: never the person's questions'
            box = box or session.mailbox(connection)
            marks = box.message_marks(crypto.unseal(need.sealed)['id'])
            if 'TRASH' in marks['labelIds'] or 'SPAM' in marks['labelIds']:
                resolve(need, now)  # she threw it away
                continue
            if need.kind in REPLY_KINDS:
                thread = marks.get('threadId')
                after = int(marks.get('internalDate') or 0)
                if thread and any('SENT' in m['labelIds'] and int(m.get('internalDate') or 0) > after
                                  for m in box.thread_marks(thread)):
                    resolve(need, now)
                    continue
                if thread in threads:
                    # Two needs of one thread in this run: the newer one speaks for it, the older is settled.
                    older = threads[thread]
                    resolve(older, now)
                    ready = [(n, k) for n, k in ready if n.pk != older.pk]
                threads[thread] = need
        except MailRefused as exc:
            logger.info('Gmail follow-up %s skipped: %s', need.pk, exc.code)
            if exc.code == 'rate_limited':
                cache.set(f'gmail-followup-limited:{connection.pk}', 1, COOLDOWN)
                break
            return 0  # the connection itself: nothing for this person now
        except GmailError as exc:
            # Never a guessed follow-up: nothing is posted, and this one waits an hour before it is read again.
            cache.set(f'gmail-followup-wait:{need.pk}', 1, COOLDOWN)
            logger.info('Gmail follow-up %s skipped: %s', need.pk, exc.status)
            if exc.status == 404:
                resolve(need, now)  # the mail is gone from her Gmail: nothing to follow up
            continue
        if number == SETTLE:
            # Still open the next morning: «Tu día» tells it. Checked, never posted, never checked again.
            MailNeed.objects.filter(pk=need.pk, followups=need.followups).update(followups=MAX_FOLLOWUPS,
                                                                                 followed_at=now)
            continue
        if about:
            seen_about.add(about)
        ready.append((need, number))
    from . import chat
    claimed, posted = [], None
    try:
        # Claimed before it is posted: two sweeps never post the same one. Released if the post does not happen
        # (also when the run is cut between the two).
        for need, number in ready:
            if MailNeed.objects.filter(pk=need.pk, followups=need.followups, resolved_at__isnull=True,
                                       dismissed=False).update(
                    followups=number if need.kind in REPLY_KINDS else MAX_FOLLOWUPS, followed_at=now):
                claimed.append((need, number))
        if claimed:
            posted = chat.follow_up(connection, claimed)
    finally:
        if posted is None:
            for need, _number in claimed:
                MailNeed.objects.filter(pk=need.pk, followed_at=now).update(followups=need.followups,
                                                                             followed_at=need.followed_at)
    if posted is None:
        return 0
    chat.push_follow_up(connection, len(claimed), claimed[0][0])
    return 1
