"""Who connects WhatsApp / Gmail and who asks the assistant for money moves
(read-only, aggregate counts only).

Run on prod:
    ssh confio-prod 'cd /opt/confio && myvenv/bin/python manage.py shell' < scripts/ops/assistant_connect_usage.py

Denominator: real users active in the last 30 days (User.last_activity_at,
reliable since 2026-10-29). Founder accounts (users 4 and 5) are left out.
"What they asked for" comes from AssistantNeed (tagged nightly, one per
message); "what the assistant offered" from AssistantTurn.actions.
"""
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from users.models_analytics import FunnelEvent
from assistant.models import AssistantConnectionRequest, AssistantNeed, AssistantTurn, GmailConnection
from users.analytics import get_real_users_queryset
from whatsapp_link.models import WhatsAppLink, WhatsAppLinkRecord

NOW = timezone.now()
SINCE = NOW - timedelta(days=30)
FOUNDERS = {4, 5}
NAMED = ('do', 'form', 'walk', 'navigate')
MONEY = ('send_family', 'top_up', 'withdraw', 'pay_qr', 'receive_abroad', 'invest_stocks', 'business_payroll', 'cash',
         'crypto_deposit')

real = get_real_users_queryset().filter(is_active=True).exclude(id__in=FOUNDERS)
REAL = set(real.values_list('id', flat=True))
active = set(real.filter(last_activity_at__gte=SINCE).values_list('id', flat=True))
n = len(active)


def pct(a, b=None):
    b = n if b is None else b
    return f"{100.0 * a / b:5.1f}%" if b else '   n/a'


def line(label, users):
    users = set(users) & REAL  # real enabled accounts only: no robots, no founders
    inside = len(users & active)
    print(f"  {label:<46}{len(users):>6}  of active30d: {inside:>5} {pct(inside)}")


print(f"Real accounts (onboarded, enabled): {len(REAL)}   active in 30 days: {n}")

print('\nWhatsApp')
line('has a link row now (any state)', WhatsAppLink.objects.values_list('user_id', flat=True))
line('ever linked (record)', WhatsAppLinkRecord.objects.values_list('user_id', flat=True))
line('linked now', WhatsAppLink.objects.filter(state='linked').exclude(reason='unlinking').values_list('user_id', flat=True))
print('  link rows by state:', dict(Counter(WhatsAppLink.objects.filter(user_id__in=REAL).values_list('state', flat=True))))
print('  records ended by:', dict(Counter(e or 'open' for e in WhatsAppLinkRecord.objects.filter(user_id__in=REAL).values_list('ended_by', flat=True))))
first = WhatsAppLinkRecord.objects.filter(user_id__in=REAL).order_by('linked_at').values_list('linked_at', flat=True).first()
print(f"  first link: {first:%Y-%m-%d}" if first else '  no link yet')

# Every step of a link since the funnel was added (whatsapp_link/service._track and the screen): a cancelled
# pairing deletes its row, so only these events show it.
steps = FunnelEvent.objects.filter(event_name='whatsapp_link_funnel', user_id__in=REAL)
if steps.exists():
    since = steps.order_by('created_at').values_list('created_at', flat=True).first()
    print(f"  funnel since {since:%Y-%m-%d} (users, events; sheet_opened = opened while not linked):")
    order = ('sheet_opened', 'refused', 'code_asked', 'code_shown', 'code_copied', 'whatsapp_opened', 'linked', 'cancelled',
             'failed', 'unlinked', 'gone')
    seen, waits = {}, {}
    for user_id, properties in steps.values_list('user_id', 'properties').iterator():
        properties = properties if isinstance(properties, dict) else {}
        stage = str(properties.get('stage') or '?')[:24]
        # Why it ended: a reason code, or who ended it (confio = the person, in the app; restart = asked again;
        # note / account = Confío undid it).
        detail = properties.get('reason') if stage in ('failed', 'gone', 'refused') else (
            properties.get('ended_by') if stage in ('cancelled', 'unlinked') else '')
        key = f"{stage}:{str(detail or '')[:24]}" if detail else stage
        users, count = seen.setdefault(key, (set(), [0]))
        users.add(user_id)
        count[0] += 1
        by_person = stage == 'linked' or properties.get('ended_by') == 'confio'
        if stage in ('linked', 'cancelled') and by_person and isinstance(properties.get('seconds'), int):
            waits.setdefault(stage, []).append(properties['seconds'])
    for key in sorted(seen, key=lambda k: (order.index(k.split(':')[0]) if k.split(':')[0] in order else 99, k)):
        print(f"    {key:<28}{len(seen[key][0]):>6}{seen[key][1][0]:>7}")
    for stage, values in sorted(waits.items()):
        values.sort()
        print(f"    seconds on the code screen before {stage}: median {values[len(values) // 2]}, n={len(values)}")
else:
    print('  funnel: no step recorded yet')

print('\nGmail / calendar')
for feature in ('gmail', 'calendar'):
    rows = AssistantConnectionRequest.objects.filter(feature=feature, user__isnull=False)
    line(f'{feature}: said "Sí, avísame"', rows.filter(answer='yes').values_list('user_id', flat=True))
    line(f'{feature}: said "Solo miraba"', rows.filter(answer='no').values_list('user_id', flat=True))
    line(f'{feature}: place given (ready, not removed)',
         rows.filter(ready_at__isnull=False, removed_at__isnull=True).values_list('user_id', flat=True))
line('Gmail connected (any status)', GmailConnection.objects.values_list('user_id', flat=True))
print('  Gmail connections by status:', dict(Counter(GmailConnection.objects.filter(user_id__in=REAL).values_list('status', flat=True))))

print('\nAssistant, last 30 days')
turns = AssistantTurn.objects.filter(created_at__gte=SINCE, user_id__in=REAL)
talkers = set(turns.values_list('user_id', flat=True))
line('had an assistant turn (guide steps included)', talkers)
writers = set(turns.filter(user_message__isnull=False).values_list('user_id', flat=True))
line('sent a message (text or voice)', writers)
needs = AssistantNeed.objects.filter(message_at__gte=SINCE, user_id__in=REAL)
tagged = set(needs.values_list('user_id', flat=True))
money = set(needs.filter(category__in=MONEY).values_list('user_id', flat=True))
line('had a message tagged (nightly)', tagged)
line('asked for a money move', money)
print('    = ' + ', '.join(MONEY))
print(f"  money askers, % of tagged users: {pct(len(money), len(tagged))}")
print('  users per category (% of tagged users):')
per = Counter()
for user_id, category in set(needs.values_list('user_id', 'category')):
    per[category] += 1
for category, count in per.most_common():
    print(f"    {category:<22}{count:>6} {pct(count, len(tagged))}")

print('\n  what the assistant offered (users with at least one such action, % of users who sent a message):')
kinds = {}
for user_id, actions in turns.exclude(actions=[]).values_list('user_id', 'actions').iterator():
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict):
            continue
        kind = str(action.get('type') or '?')
        # Targets can carry a username, a pet name, an amount or a row id after the
        # colon: only the name before it is printed, and only for these kinds.
        name = action.get('destination') or action.get('target') or '' if kind in NAMED else ''
        key = f"{kind}:{str(name).split(':')[0].split('=')[0][:32]}"
        kinds.setdefault(key, set()).add(user_id)
for key, users in sorted(kinds.items(), key=lambda kv: -len(kv[1]))[:40]:
    print(f"    {key:<44}{len(users):>6} {pct(len(users), len(writers))}")
