"""Read-only, half-open weeks. Current real-member exclusions apply to both periods."""
from collections import Counter, defaultdict
from datetime import timedelta, timezone

from django.db.models import Count, F, Q

DAY = timedelta(days=1)
WEEK = 7 * DAY


def _weeks(end, measure):
    if end.utcoffset() is None:
        raise ValueError("Aware end required")
    end = end.astimezone(timezone.utc)
    previous, current = (measure(stop - WEEK, stop) for stop in (end - WEEK, end))
    return {key: [value, current[key]] for key, value in previous.items()}


def _during(rows, start, stop, field="created_at"):
    return rows.filter(**{field + "__gte": start, field + "__lt": stop})


def _unique(rows, field="user_id"):
    return rows.order_by().values(field).distinct().count()


def _retention(people, stop, offset):
    from config.admin_dashboard_growth import ACTIVITY_RELIABLE_SINCE
    from users.activity_tracking import ACTIVITY_DAY_TZ
    from users.models_analytics import UserActivityDay

    end = stop.astimezone(ACTIVITY_DAY_TZ).date()
    first = end - WEEK - offset * DAY
    label = f"D{offset} (last 7 full La Paz return days)"
    eligible = returned = rate = None
    if first >= ACTIVITY_RELIABLE_SINCE:
        cohort = people.filter(onboarded_at__gte=stop - (offset + 8) * DAY, onboarded_at__lt=stop)
        targets = {(pk, at.astimezone(ACTIVITY_DAY_TZ).date() + offset * DAY)
                   for pk, at in cohort.values_list("pk", "onboarded_at")
                   if first <= at.astimezone(ACTIVITY_DAY_TZ).date() < first + WEEK}
        days = UserActivityDay.objects.filter(day__gte=end - WEEK, day__lt=end)
        eligible = len(targets)
        returned = len(targets.intersection(days.values_list("user_id", "day").iterator()))
        rate = round(100 * returned / eligible, 2) if eligible else None
    return {label + " eligible": eligible, label + " back": returned, label + " %": rate}


def activation(end):
    from achievements.models import UserReferral
    from users.analytics import _users, get_real_users_queryset

    people = get_real_users_queryset().order_by()
    from ramps.metrics import deposit_events
    members = set(people.values_list('pk', flat=True))
    first = {}
    for member, at in deposit_events():
        if member in members and at is not None:
            first[member] = min(at, first.get(member, at))
    refs = UserReferral.objects.filter(deleted_at__isnull=True, referrer_user__in=people,
                                       referred_user__in=people).exclude(referrer_user_id=F("referred_user_id"))

    def measure(start, stop):
        links = _during(refs, start, stop).exclude(status='inactive')
        peers = links.filter(cohort__in=('user_driven', 'send_invite'))
        joined = dict(_during(people, start-WEEK, stop-WEEK, 'onboarded_at').values_list('id', 'onboarded_at'))
        return {
            "First depositors": sum(start <= at < stop for at in first.values()),
            "Signups with full week (previous signup week)": len(joined),
            "Funded within week (previous signup week)": sum(
                u in first and t <= first[u] < t + WEEK for u, t in joined.items()),
            "Peer referrals linked": _unique(peers, "referred_user_id"),
            "Accounts created": _during(_users(), start, stop).count(),
            "Completed signups": _during(people, start, stop, "onboarded_at").count(),
            "Referred members linked": _unique(links, "referred_user_id"),
            "Referrers with new links": _unique(links, "referrer_user_id"),
            "Referred first transactors": _unique(_during(refs, start, stop, "first_transaction_at"),
                                                  "referred_user_id"),
            **_retention(people, stop, 1), **_retention(people, stop, 7),
        }

    return _weeks(end, measure)


def _paid(people, end):
    # Same event sources and clocks as admin_dashboard_assistant.paid_actions.
    from blockchain.models import SponsoredBatch
    from payment_accounts.models import PaymentIntent
    from smart_account.models import SmartRelayPurchase, SmartRelayTrade

    history = defaultdict(list)
    for rows, clock in (
        (PaymentIntent.objects.filter(outcome="paid"), "updated_at"),
        (SponsoredBatch.objects.filter(client_request_id__startswith="chat-trade-", status="confirmed"), "created_at"),
        (SmartRelayTrade.objects.filter(status="done"), "updated_at"),
        (SmartRelayPurchase.objects.filter(status="done"), "updated_at"),
    ):
        jobs = rows.filter(user__in=people, **{clock + "__lt": end}).order_by()
        for user, at in jobs.values_list("user_id", clock).iterator():
            history[user].append(at)
    return history


def _jobs(history, start, stop):
    counts = Counter()
    eligible = repeated = 0
    for user, times in history.items():
        counts.update(user for at in times if start <= at < stop)
        first = min(times)
        if start <= first + 30 * DAY < stop:
            eligible += 1
            repeated += any(first < at <= first + 30 * DAY for at in times)
    return {"Paid jobs": sum(counts.values()), "Payers": len(counts),
            "Payers with 2+ jobs this week": sum(n >= 2 for n in counts.values()),
            "First payers reaching day 30": eligible, "Repeated by day 30 (matured this week)": repeated,
            "30d repeat % (matured this week)": round(100 * repeated / eligible, 2) if eligible else None}


def ia(end):
    from agent_mail.models import MailErrand
    from assistant.models import AssistantTurn, FioWork, FioEntry
    from assistant.fio_metrics import DELIVERED
    from assistant.fio_retention import seconds
    from config.admin_dashboard_assistant import GUIDE_SCREEN, excluded_user_ids
    from users.analytics import get_real_users_queryset
    from whatsapp_link.models import WhatsAppErrand

    people = get_real_users_queryset().order_by()
    people = people.exclude(pk__in=excluded_user_ids())
    history = _paid(people, end)
    launch = FioEntry.objects.filter(kind='metrics_v2', user=None).order_by('created_at').values_list(
        'created_at', flat=True).first()
    delivered = FioWork.objects.filter(user__in=people, account__user_id=F('user_id'),
                                      account__account_type='personal', kind__in=DELIVERED)
    turns = AssistantTurn.objects.filter(user__in=people, user_message__isnull=False).exclude(screen=GUIDE_SCREEN)
    wa = WhatsAppErrand.objects.filter(link__user__in=people)
    mail = MailErrand.objects.filter(mailbox__user__in=people)

    def measure(start, stop):
        rows = _during(turns, start, stop)
        single = set(rows.order_by().values("user_id").annotate(n=Count("pk")).filter(n=1)
                     .values_list("user_id", flat=True))
        work = list(_during(delivered, start, stop).values_list('user_id', 'created_at'))
        done = {u for u, _ in work}
        measured = launch and launch <= start
        prior = _during(turns, start - WEEK, start).order_by().values("user_id")
        return {
            "Single turn users": len(single),
            "Single turn users with delivered work record that week": len(single & done) if measured else None,
            "Members with delivered work records": len(done) if measured else None,
            "Work records on multiple La Paz days (members)": len(seconds(work)) if measured else None,
            "Chat users joined before week": _unique(rows.filter(user__onboarded_at__lt=start)),
            "Fío chat users": _unique(rows), "User turns": rows.count(),
            "Chat users also active prior week": _unique(rows.filter(user_id__in=prior)),
            "Turns with errors": rows.exclude(error="").count(),
            "WhatsApp errands started": _during(wa, start, stop).count(),
            "Mail errands started": _during(mail, start, stop).count(),
            "WhatsApp errands ended": _during(wa, start, stop, "finished_at").count(),
            "Mail errands ended": _during(mail, start, stop, "finished_at").count(),
            **_jobs(history, start, stop),
        }

    from agent_mail.activation import rates
    from whatsapp_link.models import WhatsAppLink
    result = _weeks(end, measure)
    mailboxes = rates(people.values('pk'))[0]
    result['Non-retired addresses now'] = [None, mailboxes['total']]
    result['Addresses ever received now'] = [None, mailboxes['received']]
    result['Addresses ever sent (accepted) now'] = [None, mailboxes['sent']]
    result['WhatsApp linked now'] = [None, WhatsAppLink.objects.filter(user__in=people, state='linked').count()]
    return result


def cuenta(end):
    from smart_account.models import SmartAccountEvent
    from users.analytics import get_real_users_queryset

    rows = SmartAccountEvent.objects.filter(smart_account__owner_user__in=get_real_users_queryset())
    names = {"Subscriptions": "Subscribed", "Cancellations": "SubscriptionCancelled",
             "Cancellations undone": "CancelUndone", "Fees collected": "FeeCollected",
             "Rules created": "RuleCreated", "Rule executions": "RuleExecuted", "Payouts sent": "PayoutSent"}

    def measure(start, stop):
        events = _during(rows, start, stop, "block_time")
        counts = events.aggregate(**{name: Count("pk", filter=Q(name=name)) for name in names.values()})
        return {"Accounts with events": _unique(events, "smart_account_id"),
                **{label + " (events)": counts[name] for label, name in names.items()}}

    return _weeks(end, measure)
