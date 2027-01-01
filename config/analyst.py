"""Private model briefing. Web requests read the latest result without making model calls."""
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from django.core.cache import cache
from django.db import connection, transaction
from django.urls import reverse

from config import analyst_adoption, analyst_finance, analyst_operations

PREFIX = 'founder-analyst:v1:'
HOUR = timedelta(hours=1)
NAMES = dict(today='Activity', activation='Growth', ia='Fío', money='Money', invest='Investing',
             community='Community', comprar='Marketplace', cuenta='Smart accounts', ops='Operations',
             archive='Archive')


def today(end):
    from config.admin_dashboard_growth import ACTIVITY_RELIABLE_SINCE
    from users.activity_tracking import ACTIVITY_DAY_TZ
    from users.analytics import get_real_users_queryset
    from users.models_analytics import UserActivityDay
    last = end.astimezone(ACTIVITY_DAY_TZ).date()
    result = {'Total members now': [None, get_real_users_queryset().count()]}
    for stop in (last - timedelta(days=7), last):
        for n, label in [(1, 'DAU'), (7, 'WAU'), (30, 'MAU')]:
            start = stop - timedelta(days=n)
            users = UserActivityDay.objects.filter(day__gte=start, day__lt=stop,
                                                   user__in=get_real_users_queryset())
            active = set(users.order_by().values_list('user_id', flat=True))
            result.setdefault(label + ' · completed La Paz days', []).append(
                len(active) if start >= ACTIVITY_RELIABLE_SINCE else None)
            if n == 30:
                prior_start = start - timedelta(days=7)
                before = set(UserActivityDay.objects.filter(
                    day__gte=prior_start, day__lt=stop-timedelta(days=7),
                    user__in=get_real_users_queryset()).values_list('user_id', flat=True))
                for change, group in [('Entered MAU', active-before), ('Left MAU', before-active)]:
                    result.setdefault(change, []).append(
                        len(group) if prior_start >= ACTIVITY_RELIABLE_SINCE else None)
            if n == 7:
                existing = get_real_users_queryset().filter(pk__in=active,
                    onboarded_at__lt=datetime.combine(start, datetime.min.time(), tzinfo=ACTIVITY_DAY_TZ))
                result.setdefault('WAU joined before week', []).append(
                    existing.count() if start >= ACTIVITY_RELIABLE_SINCE else None)
    return result


def key(end):
    return end.astimezone(timezone.utc).strftime('%Y%m%d%H')


def live():
    from config.models import AnalystReport
    return AnalystReport.objects.exclude(report__has_key='recovery')


# Rebuild only dated events. Current eligibility/deletion filters still apply.
# Explicitly exclude mutable outcomes, status counts and newly introduced metrics.
DATED = {
    'today': {'DAU · completed La Paz days', 'WAU · completed La Paz days', 'MAU · completed La Paz days'},
    'activation': {'Accounts created', 'Completed signups'},
    'ia': {'User turns', 'Fío chat users', 'WhatsApp errands started', 'Mail errands started'},
    'cuenta': {'Accounts with events', 'Subscriptions (events)', 'Cancellations (events)',
               'Fees collected (events)', 'Rules created (events)', 'Rule executions (events)',
               'Payouts sent (events)', 'Cancellations undone (events)'},
    'money': {'Dated fee events', 'Dated gross fees USD', 'Infinia deposits started', 'Cobre deposits started'},
    'invest': {'Swap batches'},
    'community': {'Activity shares', 'Comments', 'Direct messages', 'Message senders'},
    'comprar': {'New interest records', 'Orders created incl drafts', 'Ledger releases'},
    'ops': {'Sponsored batches created', 'Verification records created', 'Notifications created'},
    'archive': {'P2P disputes opened', 'Reward withdrawal logs'},
}


def collect(end, *, reconstruct=False):
    reports = {}
    previous = end - 168 * HOUR
    prior = {} if reconstruct else cache.get(PREFIX + 'stock:' + key(previous), {})
    if not reconstruct and not prior:
        saved = live().filter(end=previous).values_list('metrics', flat=True).first()
        prior = {(k, label): pair[1] for k, group in (saved or {}).items() for label,pair in group.items()
                 if label.endswith(' now')}
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cursor.execute("SET LOCAL statement_timeout = '12s'")
        for load in (today, analyst_adoption.activation, analyst_adoption.ia, analyst_adoption.cuenta,
                     analyst_finance.money, analyst_finance.invest, analyst_operations.community,
                     analyst_operations.comprar, analyst_operations.ops, analyst_operations.archive):
            reports[load.__name__] = load(end)
    stocks = {}
    for area, group in reports.items():
        for label, pair in group.items():
            if len(pair) != 2 or any(x is not None and (type(x) not in (Decimal, int, float)
                                                       or not math.isfinite(x)) for x in pair):
                raise ValueError('Invalid evidence')
            group[label] = [round(float(x), 4) if isinstance(x, (Decimal, float)) else x for x in pair]
            if reconstruct:
                if label not in DATED.get(area, set()):
                    group[label] = [None, None]
            elif label.endswith(' now') and pair[0] is None:
                stocks[area, label] = pair[1]
                group[label][0] = prior.get((area, label))
    if not reconstruct:
        cache.add(PREFIX + 'stock:' + key(end), stocks, 35 * 86400)
    return reports


def packet(end):
    token = PREFIX + 'input:' + key(end)
    saved = cache.get(token)
    if saved:
        return saved
    from config.analyst_packets import read, build
    data = read(end, 'capture') or build(end, collect(end))
    cache.add(token, data, 3 * 3600)
    return cache.get(token)


def clean(text):
    if (not isinstance(text, str) or not 5 <= len(text.strip()) <= 280 or
            re.search(r'[<>@/\\{}\d]|https?:|www\.|\w+\.\w+|\w{32}', text, re.I) or not text.isprintable()):
        raise ValueError('Use short plain prose without identifiers, links or digits. Cite metrics separately.')
    return text.strip()


def validate(data, response):
    if data['digest'] != response['digest']:
        raise ValueError('Evidence mismatch')
    rows = response['findings']
    if len(rows) != len(NAMES) or {r['area'] for r in rows} != set(NAMES):
        raise ValueError('One finding per report is required, ordered by priority')
    checked = []
    for r in rows:
        area = r['area']
        if r['status'] not in ('Investigate', 'Watch', 'Insufficient evidence', 'Stable'):
            raise ValueError('Invalid status')
        refs = r['refs']
        if not isinstance(refs, list) or not 1 <= len(refs) <= 5 or len(set(refs)) != len(refs):
            raise ValueError('Cite up to five distinct area/label references')
        evidence = []
        for ref in refs:
            source, name = ref.split('/', 1)
            old, new = data['reports'][source][name]
            evidence.append(dict(source=source, label=name, previous=old, current=new))
        if area not in {e['source'] for e in evidence}:
            raise ValueError('Cite this report directly')
        if r['status'] != 'Insufficient evidence' and not any(
                e['current'] is not None and e['source'] == area for e in evidence):
            raise ValueError('No current evidence')
        checked.append(dict(area=area, status=r['status'], evidence=evidence,
                            **{k: clean(r[k]) for k in ('finding', 'alternative', 'next')}))
    panel = response['panel']
    if not isinstance(panel, list) or not panel or panel[0] != 'Codex' or not set(panel) <= {
            'Codex', 'Claude', 'Gemini'} or len(panel) != len(set(panel)):
        raise ValueError('List only participating models')
    return dict(end=data['end'], digest=data['digest'], panel=panel, findings=checked)


def latest(now):
    saved = live().filter(end__lte=now).order_by('-end').values_list('report', flat=True).first()
    # During cutover a more recent briefing can still exist only in the old cache.
    floor = datetime.fromisoformat(saved['end']) if saved else now - 49 * HOUR
    keys = [PREFIX + 'output:' + key(now - n * HOUR) for n in range(49)
            if key(now - n * HOUR) > key(floor)]
    if not keys:
        return saved
    try:
        available = cache.get_many(keys)
    except Exception:
        if saved:
            return saved
        raise
    return next((available[k] for k in keys if k in available), saved)


def publish(response, now):
    data = next((d for i in range(2) if (d := cache.get(PREFIX + 'input:' + key(now - i * HOUR)))
                 and d['digest'] == response['digest']), None)
    if not data:
        raise ValueError('Missing or expired evidence')
    report = validate(data, response)
    end = datetime.fromisoformat(data['end'])
    if not 0 <= (now - end).total_seconds() <= 5400:
        raise ValueError('Stale evidence')
    from config.analyst_memory import save
    return save(data, report, response, now)


def briefing(user, area, now):
    if not user.is_active or not user.is_superuser or not user.is_staff:
        return None
    try:
        report = latest(now)
        if not report:
            return {'waiting': True}
        end = datetime.fromisoformat(report['end'])
        rows = []
        for r in report['findings']:
            k = r['area']
            if area != 'today' and area != k:
                continue
            url = reverse('confio_admin:dashboard' if k == 'today' else 'confio_admin:dash_' + k)
            rows.append(dict(r, name=NAMES[k], url=url,
                             snapshot=any(e['label'].endswith(' now') for e in r['evidence']),
                             missing=any(None in (e['previous'], e['current']) for e in r['evidence'])))
        return dict(rows=rows, end=end, panel=report['panel'], stale=now-end > 2*HOUR,
                    start=end-168*HOUR, prior=end-336*HOUR)
    except Exception:
        logging.getLogger(__name__).warning('Founder briefing unavailable')
        return {'unavailable': True}
