"""Distinct-day usage and downstream referral outcomes, measured independently."""
from collections import defaultdict, Counter
from datetime import datetime, timedelta

from django.db.models import F, Q
from users.activity_tracking import ACTIVITY_DAY_TZ
from .fio_metrics import DELIVERED


def day(at):
    return at.astimezone(ACTIVITY_DAY_TZ).date()


def seconds(rows):
    first = defaultdict(dict)
    for uid, at in rows:
        key = day(at)
        first[uid][key] = min(at, first[uid].get(key, at))
    return {u: sorted(v.values())[1] for u, v in first.items() if len(v) > 1}


def referrals(second, people, edges, now):
    credited = set()
    for inviter, member, linked, joined, registered in edges:
        if (registered and linked and joined and member != inviter and member in people and inviter in people and inviter in second
                and second[inviter] < registered <= joined <= now and second[inviter] < linked <= now):
            credited.add((inviter, member))
    return len({u for u, _ in credited}), len({v for _, v in credited})


def transfer_stage(row):
    from payment_accounts.models import InfiniaJourney
    from payment_accounts.activity import display_stage
    if isinstance(row, InfiniaJourney):
        if row.direction == 'to_wallet' and row.wallet_conversion_id and row.wallet_conversion.is_deleted:
            return 'awaiting_wallet_conversion'
        return display_stage(row)
    if hasattr(row, 'stage'):
        if row.direction == 'to_bank' and row.bridge_id and row.bridge.status == 'refunded':
            return 'refunded'
        return row.stage
    return row.status.lower()


def transfers():
    from ramps.models import RampTransaction
    from ramps.metrics import _journey_mirrors
    from payment_accounts.models import InfiniaJourney, CobreJourney
    yield RampTransaction.objects.exclude(pk__in=_journey_mirrors()).filter(
        actor_business__isnull=True, actor_type='user'), 'actor_user_id', 'completed_at'
    for model in (InfiniaJourney, CobreJourney):
        rows = model.objects.filter(confio_account__account_type='personal').select_related('bridge','money_flow')
        if model is InfiniaJourney:
            rows = rows.select_related('wallet_conversion')
        yield rows, 'confio_account__user_id', 'updated_at'


def report(now, people, paid, support):
    from achievements.models import UserReferral
    from users.models_analytics import UserActivityDay, FunnelEvent
    from whatsapp_link.models import WhatsAppDraft
    from .models import FioWork, AssistantTurn

    since = now - timedelta(days=30)
    days = defaultdict(set)
    for uid, date in UserActivityDay.objects.filter(day__range=(day(now)-timedelta(days=29), day(now))).values_list('user_id','day'):
        if uid in people:
            days[uid].add(date)
    money = []
    for rows, owner, stamp in transfers():
        rows = rows.filter(**{stamp+'__range': (since, now)})
        if stamp == 'completed_at':
            money.extend((u,t) for u,t in rows.filter(status='COMPLETED').values_list(owner,stamp) if u in people)
        else:
            for row in rows.select_related('confio_account').filter(stage__in=('completed','returning_remainder')):
                uid = row.confio_account.user_id
                if uid in people and transfer_stage(row) == 'completed':
                    money.append((uid,row.updated_at))
    # The historical payment funnel also contains manual scans and pasted codes.
    from payment_accounts.models import PaymentIntent
    tasks = [(u,t) for u,t,kind,_ in paid if u in people and since <= t <= now and kind not in ('card','store')]
    tasks.extend((u,t) for u,t in PaymentIntent.objects.filter(
        Q(created_by='assistant') | Q(source='agent_checkout'), outcome='paid',
        updated_at__range=(since,now), confio_account__account_type='personal',
        confio_account__user_id=F('user_id')).values_list('user_id','updated_at') if u in people)
    # Comparison messages are counted below at reply time. Do not count the history
    # row again if an asynchronous save crossed midnight.
    tasks.extend((u,t) for u,t in FioWork.objects.exclude(kind='comparison').filter(kind__in=DELIVERED, account__user_id=F('user_id'),
        account__account_type='personal', created_at__range=(since,now)).values_list('user_id','created_at') if u in people)
    tasks.extend((u,t) for u,t in WhatsAppDraft.objects.filter(status='sent', errand__isnull=True,
        sending_at__range=(since,now)).values_list('link__user_id','sending_at') if u in people)
    for u,t,tools,error in AssistantTurn.objects.filter(conversation__user_id=F('user_id'),
            conversation__business__isnull=True, conversation__account__account_type='personal',
            conversation__account__user_id=F('user_id'), reply_message__conversation_id=F('conversation_id'),
            user_message_id__isnull=False, reply_message__created_at__range=(since,now)).values_list(
                'user_id','reply_message__created_at','tools','error'):
        if u in people and not error and any(isinstance(x,dict) and x.get('ok') is True and
                x.get('fio_result') == 'comparison' for x in tools or []):
            tasks.append((u,t))
    done = {u for u,t in tasks}
    second = seconds(tasks)
    edges = UserReferral.objects.filter(deleted_at__isnull=True, created_at__range=(since,now),
        referrer_user_id__in=second).exclude(status='inactive').values_list('referrer_user_id','referred_user_id',
            'created_at','referred_user__onboarded_at','referred_user__date_joined')
    advocates, signups = referrals(second, people, edges, now)
    stages, users = Counter(), defaultdict(set)
    for uid, props in FunnelEvent.objects.filter(event_name='whatsapp_link_funnel',
            created_at__range=(since,now)).values_list('user_id','properties'):
        if uid not in people or not isinstance(props,dict):
            continue
        stage = props.get('stage')
        if stage == 'failed' and props.get('reason') == 'timeout':
            stage = 'timeout'
        if isinstance(stage,str):
            stages[stage] += 1
            users[stage].add(uid)
    order = ('chat_requested','sheet_opened','start_tapped','refused','code_asked','code_shown','code_visible','code_copied',
             'whatsapp_opened','open_failed','returned','code_rotated','timeout','retry_timeout','failed','cancelled','linked','gone','unlinked')
    from .models import FioShare
    projects = []
    for kind in ('ledger','project','document'):
        events = [(uid,t) for uid,t in FioWork.objects.filter(kind=kind,account__user_id=F('user_id'),
            account__account_type='personal',created_at__range=(since,now)).values_list('user_id','created_at') if uid in people]
        taps = FioShare.objects.filter(kind=kind,tapped_at__range=(since,now),user_id__in=people)
        projects.append((kind,len(events),len(set(u for u,_ in events)),len(seconds(events)),taps.count()))
    from .fio_review import ledger_funnel
    return dict(wa_outcomes=wa_outcomes(people, since, now), ledger_steps=ledger_funnel(people, since, now), projects=projects, visits=sum(len(v)>1 for v in days.values()), money=len(seconds(money)), support=len(support-done),
                done=len(done), repeat=len(second), advocates=advocates, signups=signups,
                pairing=[(stage,len(users[stage]),stages[stage]) for stage in order])


def wa_outcomes(people, since, now):
    """People linked during the window. Count only actions during a valid link."""
    from whatsapp_link.models import WhatsAppDraft, WhatsAppLinkRecord
    from .models import FioWork
    intervals = defaultdict(list)
    for uid, start, end in WhatsAppLinkRecord.objects.filter(
            linked_at__range=(since, now)).values_list('user_id', 'linked_at', 'ended_at'):
        if uid in people:
            intervals[uid].append((start, end))
    dates = defaultdict(set)
    summaries, replies = set(), set()

    def record(uid, at, kind):
        if any(start <= at and (end is None or at < end) for start, end in intervals.get(uid, ())):
            dates[uid].add(day(at))
            if kind == 'group':
                summaries.add(uid)
            if kind == 'sent':
                replies.add(uid)

    work = FioWork.objects.filter(user_id__in=list(intervals), kind__in=['group', 'search'],
        account__account_type='personal', account__user_id=F('user_id'),
        message__metadata__whatsapp_read=True, created_at__range=(since, now))
    for event in work.values_list('user_id', 'created_at', 'kind'):
        record(*event)
    sent = WhatsAppDraft.objects.filter(link__user_id__in=list(intervals), status='sent',
        errand__isnull=True, sending_at__range=(since, now))
    for uid, at in sent.values_list('link__user_id', 'sending_at'):
        record(uid, at, 'sent')
    # Sent drafts expire. A success notice is durable and excludes errands.
    # Failures also carry whatsapp-sent tags, so never count a tag by itself.
    from inbox.models import SupportMessage
    notices = SupportMessage.objects.filter(
        conversation__user_id__in=list(intervals), conversation__account__user_id=F('conversation__user_id'),
        conversation__account__account_type='personal', conversation__business__isnull=True,
        sender_type='AGENT', metadata__ai=True, metadata__notice__startswith='whatsapp-sent:',
        body='Listo, lo envié desde tu WhatsApp.', created_at__range=(since, now))
    for uid, at, meta in notices.values_list('conversation__user_id', 'created_at', 'metadata'):
        try:
            tap = datetime.fromtimestamp(float(meta['notice'].rsplit(':', 1)[1]), tz=at.tzinfo)
        except (ValueError, OverflowError, OSError, IndexError):
            continue
        if since <= tap <= at:
            record(uid, tap, 'sent')
    return dict(linked=len(intervals), summary=len(summaries), reply=len(replies),
                reuse=sum(len(values) >= 2 for values in dates.values()))
