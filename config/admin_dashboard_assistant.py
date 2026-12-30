"""Confío IA (the AI-first pivot): its own dashboard tab.

The question: do people let Confío IA do a money job for them, and do they
come back and let it do one again? The north star is the share of people
whose first paid job through Confío IA is followed by another within 30
days.

Everything here is people, not events, unless a heading says otherwise.
People are real users (users.analytics: finished signup, no platform test
accounts) minus staff, founder accounts and anyone ever banned: the same
rule as the YC metrics, so a founder's canary or a fraud ring never reads
as traction.

Sources, all already written by the product (nothing new is tracked):
- AssistantTurn: one per answered message, with its modality and the tools
  it called ("name" or "name:denied"). Its tools say what was asked. Rows
  with screen GUIDE_SCREEN are not messages: the app opened and the model
  worded the guide's line. They are a cost, never a person using it.
- AssistantGuideEvent: the guide's line shown, and the chips tapped on it.
  A chip that asks a question is sent as the person's own message, so it is
  an AssistantTurn; one that opens a screen or picks an option is only here.
- PaymentIntent: the payment cards in the chat (any rail), with outcome.
- SponsoredBatch with a chat-trade-… request id: stock trades signed on a
  chat card (assistant/trades.py).
- SmartRelayTrade / SmartRelayPurchase: hands-off trades and Comprar
  purchases executed by a Cuenta inteligente.
- AgentTask: the shopping agent's store tasks.
"""
import logging
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Min, Q

from config.admin_dashboard_sections import ARG_TZ

logger = logging.getLogger(__name__)

WINDOW_DAYS = 30
REPEAT_DAYS = 30
DAILY_DAYS = 30
TOP_COUNTRIES = 12
TOP_REASONS = 8
# Founder accounts (users 4 and 5): left out of every count, like the YC metrics.
FOUNDER_USER_IDS_DEFAULT = '4,5'

# What a tool call says the person asked for. Tools are recorded as "name"
# or "name:outcome" (denied, answered, confirmed): the part before ":".
CATEGORIES = (
    ('payment', 'Pay someone or a QR'),
    ('shopping', 'Buy at a store'),
    ('trade', 'Buy or sell stocks, gold, bitcoin'),
    ('comprar', 'Comprar marketplace'),
    ('cuenta', 'Cuenta inteligente rules'),
    ('guide', 'Show me where / how'),
    ('human', 'Talk to the team'),
    ('info', 'Questions about their money or Confío'),
)
MONEY_CATEGORIES = ('payment', 'shopping', 'trade', 'comprar', 'cuenta')
_PAYMENT_TOOLS = {'prepare_payment', 'withdraw_payment_card', 'notify_rail'}
_TRADE_TOOLS = {'propose_stock_trade', 'trade'}
_CUENTA_TOOLS = {'propose_smart_account_rule', 'propose_target_allocation'}
_GUIDE_TOOLS = {'navigate', 'show_steps', 'act_here'}
USAGE_ROWS = (
    ('only_wrote', 'Only wrote (typed, voice, or a question chip)'),
    ('both', 'Wrote and tapped a guide chip'),
    ('only_tapped', 'Only tapped a guide chip (opened a screen, chose an option)'),
    ('used', 'Used Confío IA (the three above)'),
    ('only_refused', 'Only tapped "Ahora no"'),
    ('only_saw', 'Only saw its line when the app opened'),
)
# Cards a reply can carry that ask the person to approve something.
APPROVAL_ACTIONS = {'trade', 'relay_trade', 'trade_cap', 'trade_move', 'relay_purchase', 'purchase_cap',
                    'purchase_move', 'purchase_offer', 'comprar_purchase'}
PAID_KINDS = (
    ('card', 'Payment card in the chat'),
    ('store', 'Store purchase (shopping agent)'),
    ('chat_trade', 'Trade signed on a chat card'),
    ('handsoff_trade', 'Hands-off trade (Cuenta inteligente)'),
    ('handsoff_purchase', 'Hands-off Comprar purchase'),
)
TASK_STOPS_PAID = 'paid'
GUIDE_SCREEN = 'guide'  # a model wording a guide line, nobody wrote (until 2026-12-17: the lines are fixed now)


def tool_name(entry):
    """The tool's name from one AssistantTurn.tools entry ('' when unreadable)."""
    if isinstance(entry, dict):
        entry = entry.get('name') or ''
    return str(entry or '')


def tool_category(name):
    """The category of one recorded tool call ('info' for anything not money, guide or human)."""
    base = name.split(':', 1)[0]
    if base in _PAYMENT_TOOLS:
        return 'payment'
    if base in _TRADE_TOOLS:
        return 'trade'
    if base.startswith('start_store_task') or base.startswith('store_'):
        return 'shopping'
    if 'comprar' in base:
        return 'comprar'
    if base in _CUENTA_TOOLS:
        return 'cuenta'
    if base in _GUIDE_TOOLS:
        return 'guide'
    if base.startswith('escalate_to_human'):
        return 'human'
    return 'info'


def _pct(part, whole):
    return part / whole * 100 if whole else None


def excluded_user_ids():
    """Staff, founder accounts and anyone ever banned: never counted."""
    from django.contrib.auth import get_user_model

    from security.models import UserBan

    user_model = get_user_model()
    from users.analytics import _users
    ids = set(user_model.objects.exclude(pk__in=_users()).values_list('pk', flat=True))
    ids |= set(UserBan.objects.values_list('user_id', flat=True))
    raw = str(getattr(settings, 'ADMIN_METRICS_EXCLUDED_USER_IDS', FOUNDER_USER_IDS_DEFAULT) or '')
    ids |= {int(part) for part in raw.split(',') if part.strip().isdigit()}
    try:
        from config.admin_dashboard_growth import preview_user_ids
        ids |= preview_user_ids()
    except Exception:  # noqa: BLE001 - the staff and bans above still apply
        logger.warning('assistant dashboard: preview ids unreadable', exc_info=True)
    return ids


def _real_ids():
    from users.analytics import get_real_users_queryset
    return set(get_real_users_queryset().values_list('id', flat=True))


def paid_actions(counted):
    """Every money job Confío IA completed, all time: [(user_id, at, kind, usd or None)]."""
    from blockchain.models import SponsoredBatch
    from payment_accounts.models import PaymentIntent
    from smart_account.models import SmartRelayPurchase, SmartRelayTrade

    out = []
    for user, at, source, usd in PaymentIntent.objects.filter(outcome='paid').order_by().values_list(
            'user_id', 'updated_at', 'source', 'total_usd'):
        out.append((user, at, 'store' if source == 'agent_checkout' else 'card', usd))
    for user, at in SponsoredBatch.objects.filter(
            client_request_id__startswith='chat-trade-', status='confirmed').order_by().values_list(
            'user_id', 'created_at'):
        out.append((user, at, 'chat_trade', None))
    for user, at, usd in SmartRelayTrade.objects.filter(status='done').order_by().values_list(
            'user_id', 'updated_at', 'amount_usd'):
        out.append((user, at, 'handsoff_trade', usd))
    for user, at, usd in SmartRelayPurchase.objects.filter(status='done').order_by().values_list(
            'user_id', 'updated_at', 'amount_usd'):
        out.append((user, at, 'handsoff_purchase', usd))
    return [row for row in out if row[0] in counted]


def repeat_payers(actions, now):
    """The north star. First-time payers whose first paid job is at least REPEAT_DAYS old (so the answer is
    known), and how many paid again within REPEAT_DAYS of it; plus those still inside their window."""
    by_user = defaultdict(list)
    for user, at, _kind, _usd in actions:
        by_user[user].append(at)
    mature = repeated = young = young_repeated = 0
    for times in by_user.values():
        times.sort()
        first = times[0]
        again = any(first < t <= first + timedelta(days=REPEAT_DAYS) for t in times[1:])
        if first <= now - timedelta(days=REPEAT_DAYS):
            mature += 1
            repeated += again
        else:
            young += 1
            young_repeated += again
    return {'payers': len(by_user), 'mature': mature, 'repeated': repeated, 'pct': _pct(repeated, mature),
            'young': young, 'young_repeated': young_repeated}


def _turns(since, counted):
    """(answered messages, guide lines worded by the model), real people only."""
    from assistant.models import AssistantTurn
    rows = [row for row in AssistantTurn.objects.filter(created_at__gte=since).order_by().values_list(
        'user_id', 'created_at', 'modality', 'tools', 'actions', 'error', 'latency_ms', 'cost_usd',
        'google_cost_usd', 'screen') if row[0] in counted]
    return [r for r in rows if r[9] != GUIDE_SCREEN], [r for r in rows if r[9] == GUIDE_SCREEN]


def usage(talked, guide_rows, guide_turns, since):
    """People by how they used Confío IA since `since`: wrote to it, tapped a guide chip, or only saw its line.
    guide_rows: [(user, at, event)]. "Ahora no" is an answer but not a use, so it has its own line."""
    by_event = defaultdict(set)
    for user, at, event in guide_rows:
        if at >= since:
            by_event[event].add(user)
    tapped, refused = by_event['accepted'], by_event['dismissed']
    used = talked | tapped
    saw = by_event['shown'] | {r[0] for r in guide_turns if r[1] >= since}
    return {'used': used, 'talked': talked, 'tapped': tapped, 'both': talked & tapped, 'only_wrote': talked - tapped,
            'only_tapped': tapped - talked, 'only_refused': refused - used, 'only_saw': saw - used - refused}


def today_fio(w):
    """Share the paid-job cohort without building chat, account or referral details."""
    try:
        actions = paid_actions(_real_ids() - excluded_user_ids())
        since = w.now - timedelta(days=WINDOW_DAYS)
        recent_users = Counter(user for user, at, _, _ in actions if at >= since)
        return {'today_fio': {
            'north': repeat_payers(actions, w.now), 'repeat_days': REPEAT_DAYS,
            'window_days': WINDOW_DAYS, 'people': len(recent_users),
            'jobs': sum(recent_users.values()),
        }}
    except Exception:  # noqa: BLE001 - keep the other Today sections available
        logger.exception('Fío payment summary failed')
        return {'today_fio': None}


def assistant_pivot(w):
    """The Confío IA tab's context. Never raises into the page."""
    try:
        return {'ia': _build(w)}
    except Exception:  # noqa: BLE001 - one broken query must not take the admin down
        logger.exception('assistant dashboard failed')
        return {'ia': {'unavailable': True}}


def _build(w):
    from agent_tasks.models import AgentTask
    from assistant.models import AssistantGuideEvent
    from django.contrib.auth import get_user_model
    from payment_accounts.models import PaymentIntent
    from smart_account.models import SmartAccount, SmartRelayPurchase, SmartRelayTrade

    since = w.now - timedelta(days=WINDOW_DAYS)
    since_7 = w.now - timedelta(days=7)
    excluded = excluded_user_ids()
    counted = _real_ids() - excluded

    turns, guide_turns = _turns(since, counted)
    guide_rows = [r for r in AssistantGuideEvent.objects.filter(
        created_at__gte=since, event__in=('shown', 'accepted', 'dismissed')).order_by().values_list(
        'user_id', 'created_at', 'event') if r[0] in counted]
    talked, talked_7 = set(), set()
    asked = defaultdict(set)              # category -> people
    denied = Counter()                    # tool -> refusals
    calls = Counter()                     # category -> calls
    prepared = set()                      # people shown something to approve
    voice = errors = 0
    latencies, cost, google_cost = [], Decimal(0), Decimal(0)
    daily = defaultdict(lambda: {'people': set(), 'tapped': set(), 'turns': 0, 'voice': 0, 'money': set()})
    for user, at, modality, tools, actions, error, latency, turn_cost, turn_google, _screen in turns:
        talked.add(user)
        if at >= since_7:
            talked_7.add(user)
        day = at.astimezone(ARG_TZ).date()
        daily[day]['people'].add(user)
        daily[day]['turns'] += 1
        if str(modality or '').upper() == 'VOICE_NOTE':
            voice += 1
            daily[day]['voice'] += 1
        if error:
            errors += 1
        if latency:
            latencies.append(latency)
        cost += Decimal(turn_cost or 0)
        google_cost += Decimal(turn_google or 0)
        for entry in tools or []:
            name = tool_name(entry)
            if not name:
                continue
            category = tool_category(name)
            calls[category] += 1
            asked[category].add(user)
            if category in MONEY_CATEGORIES:
                daily[day]['money'].add(user)
            if name.endswith(':denied'):
                denied[name.split(':', 1)[0]] += 1
        if any(isinstance(a, dict) and a.get('type') in APPROVAL_ACTIONS for a in actions or []):
            prepared.add(user)
    money = set().union(*(asked[c] for c in MONEY_CATEGORIES)) if asked else set()
    for user, at, event in guide_rows:
        if event == 'accepted':
            daily[at.astimezone(ARG_TZ).date()]['tapped'].add(user)
    used_30, used_7 = usage(talked, guide_rows, guide_turns, since), usage(talked_7, guide_rows, guide_turns, since_7)
    used = used_30['used']
    guide_cost = sum((Decimal(r[7] or 0) for r in guide_turns), Decimal(0))
    cost += guide_cost
    google_cost += sum((Decimal(r[8] or 0) for r in guide_turns), Decimal(0))

    intents = PaymentIntent.objects.filter(created_at__gte=since).order_by()
    card_rows = [r for r in intents.values_list('user_id', 'created_by', 'source', 'state', 'outcome', 'total_usd')
                 if r[0] in counted]
    prepared |= {r[0] for r in card_rows}
    tasks = [t for t in AgentTask.objects.filter(created_at__gte=since).order_by().values_list(
        'user_id', 'country', 'state', 'reason', 'checkout_at', 'payment_intent_id', 'payment_intent__outcome',
        'cost_usd', 'google_cost_usd') if t[0] in counted]
    prepared |= {t[0] for t in tasks}
    relay_trades = [r for r in SmartRelayTrade.objects.filter(created_at__gte=since).order_by().values_list(
        'user_id', 'status', 'amount_usd') if r[0] in counted]
    relay_purchases = [r for r in SmartRelayPurchase.objects.filter(created_at__gte=since).order_by().values_list(
        'user_id', 'status', 'amount_usd') if r[0] in counted]
    prepared |= {r[0] for r in relay_trades} | {r[0] for r in relay_purchases}
    # A QR scanned or a code pasted in the chat is a money job asked without a tool call.
    money = (money | prepared) & talked

    actions_all = paid_actions(counted)
    actions_30 = [a for a in actions_all if a[1] >= since]
    paid_30 = {a[0] for a in actions_30}
    per_user_30 = Counter(a[0] for a in actions_30)
    for user, at, _kind, _usd in actions_30:
        daily[at.astimezone(ARG_TZ).date()].setdefault('paid', 0)
        daily[at.astimezone(ARG_TZ).date()]['paid'] += 1
    paid_usd_30 = sum((Decimal(a[3]) for a in actions_30 if a[3] is not None), Decimal(0))
    north = repeat_payers(actions_all, w.now)

    # Each step is a subset of the one before: people who used Confío IA in the window.
    funnel_steps = [
        ('Used Confío IA (wrote or tapped a chip)', used),
        ('Wrote to it', talked),
        ('Asked it for a money job', money),
        ('Got something to approve', prepared & money),
        ('Confío IA paid for them', paid_30 & money),
        ('Paid 2+ times', {u for u, n in per_user_30.items() if n >= 2} & money),
    ]
    top = len(used) or 1
    funnel = []
    previous = None
    for label, people in funnel_steps:
        count = len(people)
        funnel.append({'label': label, 'count': count, 'of_top': _pct(count, top) if used else None,
                       'of_previous': _pct(count, previous) if previous else None,
                       'bar': min(100, round(count / top * 100)) if used else 0})
        previous = count

    # New signups: does Confío IA reach them, and does it do a money job for them?
    user_model = get_user_model()
    signups = [(pk, at) for pk, at in user_model.objects.filter(onboarded_at__gte=since).order_by().values_list(
        'id', 'onboarded_at') if pk in counted]
    from assistant.models import AssistantTurn
    first_turn = dict(AssistantTurn.objects.filter(user_id__in=[pk for pk, _ in signups]).exclude(
        screen=GUIDE_SCREEN).order_by().values(
        'user_id').annotate(first=Min('created_at')).values_list('user_id', 'first'))
    signup_ids = {pk for pk, _ in signups}
    talked_first_day = {pk for pk, at in signups if pk in first_turn and first_turn[pk] - at <= timedelta(days=1)}
    cohort = {
        'signups': len(signups),
        'used': len(signup_ids & (set(first_turn) | used)),
        'tapped': len(signup_ids & used_30['tapped']),
        'talked': len(signup_ids & set(first_turn)),
        'talked_first_day': len(talked_first_day),
        'money': len(signup_ids & money),
        'paid': len(signup_ids & {a[0] for a in actions_all}),
    }
    for key in ('used', 'tapped', 'talked', 'talked_first_day', 'money', 'paid'):
        cohort[f'{key}_pct'] = _pct(cohort[key], cohort['signups'])

    days = []
    for offset in range(DAILY_DAYS - 1, -1, -1):
        day = (w.now - timedelta(days=offset)).astimezone(ARG_TZ).date()
        row = daily.get(day) or {'people': set(), 'tapped': set(), 'turns': 0, 'voice': 0, 'money': set()}
        days.append({'day': day, 'used': len(row['people'] | row['tapped']), 'people': len(row['people']),
                     'tapped': len(row['tapped']), 'turns': row['turns'], 'voice': row['voice'],
                     'money': len(row['money']), 'paid': row.get('paid', 0)})
    peak = max((d['used'] for d in days), default=0) or 1
    for d in days:
        d['bar'] = round(d['used'] / peak * 100)

    intents_mix = [{'key': key, 'label': label, 'people': len(asked.get(key, ())), 'calls': calls.get(key, 0),
                    'money': key in MONEY_CATEGORIES} for key, label in CATEGORIES]

    def card_group(rows):
        return {
            'created': len(rows),
            'signed': sum(1 for r in rows if r[3] == 'submitted'),
            'paid': sum(1 for r in rows if r[4] == 'paid'),
            'failed': sum(1 for r in rows if r[4] in ('failed', 'refunded')),
            'dropped': sum(1 for r in rows if r[3] in ('expired', 'cancelled')),
            'paid_usd': sum((Decimal(r[5]) for r in rows if r[4] == 'paid' and r[5] is not None), Decimal(0)),
            'people': len({r[0] for r in rows}),
        }
    card_kinds = (('assistant', 'Prepared by Confío IA'), ('scan', 'Scanned QR'), ('share', 'Shared QR'),
                  ('paste', 'Pasted code'))
    cards = [dict(card_group([r for r in card_rows if r[1] == key and r[2] != 'agent_checkout']), label=label)
             for key, label in card_kinds]
    cards.append(dict(card_group([r for r in card_rows if r[2] == 'agent_checkout']), label='Store checkouts'))
    cards_total = dict(card_group(card_rows), label='All payment cards')

    task_countries = Counter(t[1] or '—' for t in tasks)
    shopping = {
        'started': len(tasks),
        'people': len({t[0] for t in tasks}),
        'checkout': sum(1 for t in tasks if t[4]),
        'card': sum(1 for t in tasks if t[5]),
        'paid': sum(1 for t in tasks if t[6] == 'paid'),
        'active': sum(1 for t in tasks if t[2] in AgentTask.ACTIVE),
        'cost': sum((Decimal(t[7] or 0) for t in tasks), Decimal(0)),
        'cost_google': sum((Decimal(t[8] or 0) for t in tasks), Decimal(0)),
        'countries': [{'country': c, 'tasks': n,
                       'checkout': sum(1 for t in tasks if (t[1] or '—') == c and t[4]),
                       'paid': sum(1 for t in tasks if (t[1] or '—') == c and t[6] == 'paid')}
                      for c, n in task_countries.most_common()],
        'reasons': Counter(t[3] or t[2] for t in tasks if t[2] in ('stopped', 'cancelled')).most_common(TOP_REASONS),
    }
    shopping['cost_per_task'] = (shopping['cost'] / shopping['started']) if shopping['started'] else None

    trade_status = Counter(r[1] for r in relay_trades)
    purchase_status = Counter(r[1] for r in relay_purchases)
    chat_trades_30 = sum(1 for a in actions_30 if a[2] == 'chat_trade')
    trades = {
        'asked_people': len(asked.get('trade', ())),
        'proposals': calls.get('trade', 0),
        'denied': denied.get('propose_stock_trade', 0),
        'chat_signed': chat_trades_30,
        'handsoff': sorted(trade_status.items()),
        'handsoff_done': trade_status.get('done', 0),
        'handsoff_failed': trade_status.get('failed', 0),
        'handsoff_waiting': sum(n for s, n in trade_status.items() if s.startswith('waiting')),
    }
    cuenta = {
        'active': SmartAccount.objects.filter(status__in=('active', 'cancel_pending')).exclude(
            owner_user_id__in=excluded).count(),
        'purchases': sorted(purchase_status.items()),
        'purchases_done': purchase_status.get('done', 0),
    }

    latencies.sort()

    def percentile(p):
        return latencies[min(len(latencies) - 1, int(len(latencies) * p))] if latencies else None
    quality = {
        'turns': len(turns),
        'voice': voice,
        'voice_pct': _pct(voice, len(turns)),
        'errors': errors,
        'error_pct': _pct(errors, len(turns)),
        'handoffs': calls.get('human', 0),
        'p50_s': (percentile(0.5) or 0) / 1000 if latencies else None,
        'p95_s': (percentile(0.95) or 0) / 1000 if latencies else None,
        'cost': cost,
        # Who bills it: Google (Gemini, on the Cloud credit) and OpenAI (everything else: models, voice, searches).
        'cost_google': google_cost,
        'cost_openai': cost - google_cost,
        # Wording the guide's line when the app opens, inside `cost`.
        'cost_guide': guide_cost,
        'cost_per_person': (cost / len(used)) if used else None,
        'denied': denied.most_common(TOP_REASONS),
    }

    countries = Counter()
    country_of = dict(user_model.objects.filter(id__in=talked).values_list('id', 'country'))
    by_country = defaultdict(lambda: {'talked': 0, 'money': 0, 'paid': 0})
    for user in talked:
        row = by_country[country_of.get(user) or '—']
        row['talked'] += 1
        row['money'] += user in money
        row['paid'] += user in paid_30
    for code, row in by_country.items():
        countries[code] = row['talked']
    country_rows = [dict(by_country[c], country=c, paid_pct=_pct(by_country[c]['paid'], by_country[c]['talked']))
                    for c, _n in countries.most_common(TOP_COUNTRIES)]

    from assistant.fio_retention import report
    outcomes = report(w.now, counted, actions_30, asked['info'] | asked['guide'])
    kinds_30 = Counter(a[2] for a in actions_30)
    return {
        'outcomes': outcomes, 'window_days': WINDOW_DAYS,
        'repeat_days': REPEAT_DAYS,
        'used_30': len(used),
        'used_7': len(used_7['used']),
        'usage': [{'label': label, 'n30': len(used_30[key]), 'n7': len(used_7[key]), 'total': key == 'used'}
                  for key, label in USAGE_ROWS],
        'tapped_30': len(used_30['tapped']),
        'talked_30': len(talked),
        'talked_7': len(talked_7),
        'money_30': len(money),
        'money_pct': _pct(len(money), len(talked)),
        'paid_people_30': len(paid_30),
        'paid_actions_30': len(actions_30),
        'paid_usd_30': paid_usd_30,
        'north': north,
        'funnel': funnel,
        'cohort': cohort,
        'days': days,
        'intents': intents_mix,
        'cards': cards,
        'cards_total': cards_total,
        'shopping': shopping,
        'trades': trades,
        'cuenta': cuenta,
        'quality': quality,
        'countries': country_rows,
        'paid_kinds': [{'label': label, 'count': kinds_30.get(key, 0)} for key, label in PAID_KINDS],
        'excluded': len(excluded),
        'retention': chat_retention(w, counted),
        'depth': depth(turns),
        'connections': connections(w, counted, excluded),
        'recent': recent(counted),
    }


COHORT_WEEKS = 6
RECENT_ROWS = 25
DEPTH_BUCKETS = ((1, 1, '1 message'), (2, 3, '2–3'), (4, 9, '4–9'), (10, 29, '10–29'), (30, None, '30 or more'))


def chat_retention(w, counted):
    """Weekly cohorts by the week of a person's first message to Confío IA: how many wrote again in each of the
    following weeks. Plus how many of last week's people came back this week."""
    from assistant.models import AssistantTurn

    start = w.now - timedelta(days=7 * (COHORT_WEEKS + 1))
    messages = AssistantTurn.objects.exclude(screen=GUIDE_SCREEN)
    first = {u: at for u, at in messages.order_by().values('user_id').annotate(
        first=Min('created_at')).values_list('user_id', 'first') if u in counted}
    active = defaultdict(set)                        # week index (0 = this week) -> people
    for user, at in messages.filter(created_at__gte=start).order_by().values_list('user_id', 'created_at'):
        if user in counted:
            active[int((w.now - at).days // 7)].add(user)
    cohorts = []
    for week in range(COHORT_WEEKS, 0, -1):
        end = w.now - timedelta(days=7 * (week - 1))
        begin = end - timedelta(days=7)
        people = {u for u, at in first.items() if begin <= at < end}
        # This cohort is week index week-1; the weeks after it are week-2 … 0 (this week).
        later = [len(people & active.get(week - 2 - k, set())) for k in range(week - 1)]
        cohorts.append({'week_start': begin, 'people': len(people),
                        'later': [{'n': n, 'pct': _pct(n, len(people))} for n in later]})
    last_week, this_week = active.get(1, set()), active.get(0, set())
    return {'cohorts': cohorts, 'max_later': COHORT_WEEKS - 1,
            'came_back': len(last_week & this_week), 'last_week': len(last_week),
            'came_back_pct': _pct(len(last_week & this_week), len(last_week))}


def depth(turns):
    """How many messages each person sent in the window, bucketed."""
    per = Counter(row[0] for row in turns)
    out = []
    for low, high, label in DEPTH_BUCKETS:
        n = sum(1 for c in per.values() if c >= low and (high is None or c <= high))
        out.append({'label': label, 'people': n, 'pct': _pct(n, len(per))})
    return out


def connections(w, counted, team):
    """The errands' reach: WhatsApp linked as a device and the Confío IA mailbox (Gmail linking closed 2026-12),
    each figure as {'real', 'team'}
    (the rest of this tab counts real people only; the team's connections are shown beside them, never mixed
    in). Google's 100-account count is one number for everyone: a grant is a hashed Google account, not a
    person here. Each block on its own: a missing app or table leaves only that block empty."""
    since = w.now - timedelta(days=WINDOW_DAYS)

    def pair(rows, test=lambda r: True):
        return {'real': sum(1 for r in rows if r[0] in counted and test(r)),
                'team': sum(1 for r in rows if r[0] in team and test(r))}

    def by_owner(pairs):
        """[(owner, status)] -> [(status, real, team)]."""
        real, mine = Counter(), Counter()
        for owner, status in pairs:
            if owner in counted:
                real[status] += 1
            elif owner in team:
                mine[status] += 1
        return [(st, real.get(st, 0), mine.get(st, 0)) for st in sorted(set(real) | set(mine))]

    out = {}
    try:
        from whatsapp_link.models import WhatsAppDraft, WhatsAppLink, WhatsAppNotice
        links = [r for r in WhatsAppLink.objects.order_by().values_list('user_id', 'state', 'linked_at', 'id')
                 if r[0] in counted or r[0] in team]
        owner = {r[3]: r[0] for r in links}    # a handful of links: never an IN of every real user
        notices = [(owner[link],) for link in WhatsAppNotice.objects.filter(
            created_at__gte=since, link_id__in=list(owner)).values_list('link_id', flat=True)]
        out['whatsapp'] = {
            'linked': pair(links, lambda r: r[1] == 'linked'),
            'linked_30': pair(links, lambda r: r[2] is not None and r[2] >= since),
            'notices_30': pair(notices),
            'drafts': by_owner((owner[link], status) for link, status in WhatsAppDraft.objects.filter(
                link_id__in=list(owner)).values_list('link_id', 'status')),
        }
    except Exception:  # noqa: BLE001
        logger.info('assistant dashboard: WhatsApp unavailable', exc_info=True)
    try:
        from agent_mail.models import Mail, Mailbox
        from django.db.models import Count, Q
        # Every app user can have one: no IN of them all, the database groups and Python keeps the counted people.
        boxes = [r for r in Mailbox.objects.exclude(status='retired').order_by()
                 .values_list('user_id', 'status', 'shown_at').iterator(chunk_size=5000)
                 if r[0] in counted or r[0] in team]
        per_box = list(Mail.objects.filter(received_at__gte=since, sent=False).order_by()
                       .values('mailbox__user_id').annotate(
                           mails=Count('id'), forwarded=Count('id', filter=Q(forwarded=True)),
                           task=Count('id', filter=Q(task__isnull=False)),
                           codes=Count('id', filter=Q(code_used_at__isnull=False)),
                           told=Count('id', filter=Q(told_at__isnull=False)),
                           opened=Count('id', filter=Q(read_at__isnull=False))))

        def boxes_with(test):
            return pair([(row['mailbox__user_id'],) for row in per_box if test(row)])

        def mails(field):
            return {side: sum(row[field] for row in per_box if row['mailbox__user_id'] in people)
                    for side, people in (('real', counted), ('team', team))}
        from agent_mail.activation import rates
        out['mailbox'] = {
            'activation': rates(counted),
            'active': pair(boxes, lambda r: r[1] == 'active'),
            'shown': pair(boxes, lambda r: r[1] == 'active' and r[2] is not None),
            'receiving_30': boxes_with(lambda row: row['mails']),
            'forwarding_30': boxes_with(lambda row: row['forwarded']),
            'busy_30': boxes_with(lambda row: row['mails'] >= 10),
            'mails_30': mails('mails'),
            'forwarded_30': mails('forwarded'),
            'task_mails_30': mails('task'),
            'codes_30': mails('codes'),
            'told_30': mails('told'),
            'opened_30': mails('opened'),
            'paused': pair(boxes, lambda r: r[1] == 'paused'),
        }
    except Exception:  # noqa: BLE001
        logger.info('assistant dashboard: mailbox unavailable', exc_info=True)
    try:
        from assistant.gmail.models import GmailConnection, GmailGrant, MailDraft
        conns = [r for r in GmailConnection.objects.order_by().values_list(
            'user_id', 'status', 'can_calendar', 'connected_at', 'id') if r[0] in counted or r[0] in team]
        owner = {r[4]: r[0] for r in conns}
        out['gmail'] = {
            'connected': pair(conns, lambda r: str(r[1]).upper() == 'ACTIVE'),
            'calendar': pair(conns, lambda r: str(r[1]).upper() == 'ACTIVE' and r[2]),
            'connected_30': pair(conns, lambda r: r[3] is not None and r[3] >= since),
            'grants': GmailGrant.objects.count(),
            'grant_cap': 100,
            'drafts': by_owner((owner[c], status) for c, status in MailDraft.objects.filter(
                connection_id__in=list(owner)).values_list('connection_id', 'status')),
        }
    except Exception:  # noqa: BLE001
        logger.info('assistant dashboard: Gmail unavailable', exc_info=True)
    return out


def recent(counted):
    """The latest money-job asks and the latest errors, for reading the conversations themselves."""
    from django.urls import NoReverseMatch, reverse

    from assistant.models import AssistantTurn

    def user_url(pk):
        try:
            return reverse('confio_admin:users_user_change', args=[pk])
        except NoReverseMatch:
            return ''

    def turn_url(pk):
        try:
            return reverse('confio_admin:assistant_assistantturn_change', args=[pk])
        except NoReverseMatch:
            return ''

    asks, errors = [], []
    for pk, user, at, tools, error, modality in AssistantTurn.objects.order_by('-created_at').values_list(
            'id', 'user_id', 'created_at', 'tools', 'error', 'modality')[:5000]:
        if user not in counted:
            continue
        names = [tool_name(t) for t in tools or []]
        want_ask = len(asks) < RECENT_ROWS and any(tool_category(n) in MONEY_CATEGORIES for n in names)
        want_error = bool(error) and len(errors) < RECENT_ROWS
        if not (want_ask or want_error):
            continue
        # Admin links only for the rows kept: reversing two URLs per scanned turn cost over a second.
        row = {'at': at, 'user_id': user, 'user_url': user_url(user), 'turn_url': turn_url(pk),
               'tools': ', '.join(names) or '—', 'voice': str(modality or '').upper() == 'VOICE_NOTE',
               'error': error}
        if want_ask:
            asks.append(row)
        if want_error:
            errors.append(row)
        if len(asks) >= RECENT_ROWS and len(errors) >= RECENT_ROWS:
            break
    return {'asks': asks, 'errors': errors}
