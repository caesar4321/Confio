"""Private, rolling onboarding cohorts. Only aggregate counts leave this module."""
from collections import Counter, defaultdict
from datetime import timedelta, date

from django.db.models import F
from django.utils import timezone

from .fio_work import real_people
from .models import FioEntry, FioWork, AssistantTurn

DELIVERED = ('project', 'ledger', 'document', 'split', 'trip', 'audio', 'reply', 'screen', 'quote', 'deal', 'mail', 'group', 'comparison')
DAY = timedelta(days=1)


def begin():
    # One global marker, never a user exposure. Repeated deploys cannot move it.
    return FioEntry.objects.get_or_create(user=None, kind='metrics_v2', day=date(1970, 1, 1), slot=0)[0]


def score(starts, completions, now):
    done = defaultdict(dict)
    for uid, when, key in completions:
        if uid in starts and starts[uid] <= when <= now and when < starts[uid] + 7*DAY:
            done[uid][key] = min(when, done[uid].get(key, when))
    first = {u for u, events in done.items() if min(events.values()) < starts[u]+DAY}
    second = {u for u, events in done.items() if len(events) >= 2}
    day = {u for u, at in starts.items() if at + DAY <= now}
    week = {u for u, at in starts.items() if at + 7*DAY <= now}

    def metric(n, d):
        return dict(success=len(n & d), eligible=len(d),
                    pct=round(100 * len(n & d) / len(d), 2) if d else None)

    return dict(signups=len(starts), first_24h=metric(first, day), second_7d=metric(second, week),
                second_after_first_day_7d=metric(second, first & week),
                pending_24h=len(starts)-len(day), pending_7d=len(starts)-len(week))


def activation(now=None, days=28):
    from whatsapp_link.models import WhatsAppDraft
    from agent_mail.models import Outgoing
    from agent_tasks.models import AgentTask
    now = now or timezone.now()
    launch = FioEntry.objects.filter(kind='metrics_v2', user=None).values_list('created_at', flat=True).first()
    if not launch:
        return {'status': 'not_initialized'}
    since = max(launch, now-days*DAY)
    people = real_people().order_by()
    starts = dict(people.filter(onboarded_at__gte=since, onboarded_at__lte=now).values_list('pk', 'onboarded_at'))
    evidence = []
    counts = Counter()
    counts['welcome_users'] = FioEntry.objects.filter(user__in=people, kind='welcome_v2',
                                                       created_at__range=(since, now)).count()
    # One task per result, not one per tool call. A multi-tool chat turn counts once.
    work = FioWork.objects.filter(user__in=people, account__user_id=F('user_id'), account__account_type='personal',
                                  created_at__range=(since, now)).filter(kind__in=DELIVERED)
    for u, at, key, kind, mid in work.values_list('user_id', 'created_at', 'dedupe', 'kind', 'message_id').iterator():
        evidence.append((u, at, ('message', mid) if mid else ('work', key)))
        counts['result_'+kind] += 1
    turns = AssistantTurn.objects.filter(user__in=people, conversation__user_id=F('user_id'),
        conversation__business__isnull=True, conversation__account__account_type='personal',
        user_message_id__isnull=False, created_at__range=(since, now))
    last_request = {}
    for u, at, mid, reply_at, error, tools, actions in turns.order_by('-created_at').values_list(
            'user_id', 'created_at', 'reply_message_id', 'reply_message__created_at', 'error', 'tools', 'actions').iterator():
        next_at = last_request.get(u)
        last_request[u] = at
        if error or not mid or not reply_at:
            if at <= now-timedelta(minutes=10):
                counts['turn_error' if error else 'missing_reply'] += 1
            continue
        facts = [t for t in (tools or []) if isinstance(t, dict)]
        for t in facts:
            if str(t.get('name', '')).endswith(':denied'):
                counts['tool_denied'] += 1
            elif t.get('ok') is False:
                counts['tool_unavailable_or_failed'] += 1
        kinds = {t.get('fio_result') for t in facts if t.get('ok') is True}
        if kinds & {'comparison'}:
            evidence.append((u, reply_at, ('message', mid)))
        for a in actions or []:
            if isinstance(a, dict) and a.get('type') == 'fio_choices':
                counts['actionable_replies'] += 1
                if reply_at <= now-timedelta(minutes=30) and (not next_at or next_at > reply_at+timedelta(minutes=30)):
                    counts['choices_no_chat_followup_30m'] += 1
    # Exclude automatic follow-ups from an errand.
    drafts = WhatsAppDraft.objects.filter(link__user__in=people, status='sent', errand__isnull=True,
                                           sending_at__range=(since, now))
    evidence.extend((u, at, ('draft', pk)) for u, at, pk in drafts.values_list('link__user_id','sending_at','pk'))
    # Count outbound mail separately to avoid double counting a negotiation result.
    counts['outbound_mail'] = Outgoing.objects.filter(errand__mailbox__user__in=people, sent_at__range=(since,now)).count()
    tasks = AgentTask.objects.filter(user__in=people, created_at__range=(since, now))
    for state, reason in tasks.values_list('state','reason'):
        if state in ('stopped', 'cancelled'):
            safe = reason if reason in ('captcha','timed_out','not_found','request_unclear') else 'other'
            counts[state+'_'+safe] += 1
    counts['unfinished_import_30m'] = FioEntry.objects.filter(user__in=people, kind__in=['reply','audio','screen','receipt'],
        completed_at=None, created_at__range=(since,now-timedelta(minutes=30))).count()
    return dict(since=since.isoformat(), as_of=now.isoformat(), **score(starts, evidence, now),
                all_real_user_diagnostics=dict(counts))
