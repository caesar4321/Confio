"""Durable private aggregate history. Page requests never write."""
import hashlib
import json
import logging
import math
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.db.transaction import atomic
from django.db.models import Count, Exists, F, OuterRef, Q

from config import analyst
from config.models import AnalystCheck as Check, AnalystReport as Report, AnalystStudy as Study

DAYS = (1, 7, 28, 60)
TABS = {'history': 'History', 'hypotheses': 'Hypotheses', 'changes': 'Improvements',
        'models': 'Model performance'}
GRACE = timedelta(hours=6)
SIZE = 10


def current(metrics, ref):
    area, name = ref.split('/', 1)
    return metrics.get(area, {}).get(name, (None, None))[1]


def require(ok):
    if not ok:
        raise ValueError('Invalid analyst record')


def version(value):
    require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,95}', value))
    return value


def register(origin, baseline, item, kind, start):
    author = item['author'] if kind == 'forecast' else kind
    if kind == 'forecast':
        require(author in origin.report['panel'])
    ref = item['ref']
    require(len(ref) <= 180 and current(baseline.metrics, ref) is not None and current(origin.metrics, ref) is not None)
    require(item['direction'] in ('up', 'down', 'flat'))
    fields = dict(origin=origin, baseline=baseline, kind=kind, author=author,
                  text=analyst.clean(item['text']), ref=ref, version=version(item['version']),
                  direction=item['direction'], started=start)
    if kind == 'forecast':
        study = Study.objects.create(**fields)
    else:
        study, created = Study.objects.get_or_create(
            kind=kind, version=fields['version'], ref=ref, defaults=fields)
        if not created:
            return False
    Check.objects.bulk_create([Check(study=study, day=day, due=start+timedelta(days=day)) for day in DAYS])
    return True


@atomic
def save(data, report, response, now, *, legacy=False):
    end = datetime.fromisoformat(report['end'])
    require(end.tzinfo and end <= now and end == end.replace(minute=0, second=0, microsecond=0))
    notes = response.get('discussion', [])
    require(isinstance(notes, list) and len(notes) <= 12)
    require(all(n['author'] in report['panel'] for n in notes))
    discussion = [dict(author=n['author'], text=analyst.clean(n['text'])) for n in notes]
    row, created = Report.objects.get_or_create(end=end, defaults=dict(
        digest=report['digest'], report=report, metrics=data['reports'], discussion=discussion))
    require(row.digest == report['digest'])
    if not created:
        return False
    forecasts = response.get('forecasts', [])
    require(isinstance(forecasts, list) and len(forecasts) <= 12)
    require(not legacy or not forecasts)
    require(len({(f['author'], f['ref']) for f in forecasts}) == len(forecasts))
    for item in forecasts:
        register(row, row, item, 'forecast', end)
    return True


def restore(payload, now):
    """Import only old reports with the original matching aggregate packet."""
    data, old = payload['packet'], payload['report']
    metrics = data['reports']
    require(set(metrics) == set(analyst.NAMES))
    for fields in metrics.values():
        for label, pair in fields.items():
            require(0 < len(label) <= 180 and isinstance(pair, list) and len(pair) == 2)
            require(all(x is None or (type(x) in (int, float) and math.isfinite(x)) for x in pair))
    base = dict(end=data['end'], reports=metrics)
    require(hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest() == data['digest'])
    rows = [dict(r, refs=[e['source']+'/'+e['label'] for e in r['evidence']]) for r in old['findings']]
    verified = analyst.validate(data, dict(old, findings=rows))
    require(verified == old)
    return save(data, verified, {'discussion': payload.get('discussion', [])}, now, legacy=True)


@atomic
def change(item, now):
    """Only compare changes against a known baseline from before the change."""
    kind = item['kind']
    require(kind in ('deployment', 'content', 'experiment'))
    start = datetime.fromisoformat(item['started'])
    require(start.tzinfo and start <= now)
    origin = analyst.live().select_for_update().get(digest=item['digest'])
    require(origin.recorded <= start)
    baseline = analyst.live().filter(end__lte=start, recorded__lte=start).order_by('-end').first()
    require(baseline and start-baseline.end <= timedelta(days=1))
    return register(origin, baseline, item, kind, start)


@atomic
def settle(now):
    """Freeze the first available reading in the six hours following each deadline."""
    pending = Check.objects.select_for_update(of=('self',)).filter(
        status='Pending', due__lte=now).select_related('study__baseline').order_by('due')[:300]
    updates = []
    readings = {}
    for check in pending:
        if check.due not in readings:
            readings[check.due] = list(analyst.live().filter(
                end__gte=check.due, end__lt=check.due+GRACE, end__lte=now).order_by('end'))
        observed = next((r for r in readings[check.due]
                         if current(r.metrics, check.study.ref) is not None), None)
        if observed is None and now < check.due + GRACE + timedelta(minutes=90):
            continue
        # Prior hour packets can arrive up to ninety minutes after their cutoff.
        # Wait out the publication window before freezing a later reading.
        if observed and observed.end > check.due and now <= observed.end + timedelta(minutes=30):
            continue
        check.observed = observed
        study = check.study
        value = current(observed.metrics, study.ref) if observed else None
        base = current(study.baseline.metrics, study.ref)
        check.status = 'Inconclusive'
        if value is not None and base is not None:
            movement = 'up' if value > base else 'down' if value < base else 'flat'
            check.status = 'Supported' if movement == study.direction else 'Contradicted'
            check.flat = movement == 'flat'
        updates.append(check)
    if updates:
        Check.objects.bulk_update(updates, ['observed', 'status', 'flat'])
    return len(updates)


def scores():
    return Check.objects.filter(study__kind='forecast').values(
        'day', author=F('study__author'), version=F('study__version')
    ).annotate(hits=Count('pk', filter=Q(status='Supported')),
               total=Count('flat'), flat=Count('pk', filter=Q(flat=True)),
               missing=Count('pk', filter=Q(status='Inconclusive'))).order_by('author','version','day')


def assessments():
    changes = Study.objects.exclude(kind='forecast').exclude(pk=OuterRef('study_id')).filter(
        started__gt=OuterRef('study__baseline__end'), started__lte=OuterRef('observed__end'))
    return Check.objects.select_related('observed','study__baseline','study__origin').annotate(
        overlap=Exists(changes))


def memory():
    """Bounded context for new decisions, independent of cache lifetime."""
    outcomes = assessments().exclude(status='Pending').order_by('-due','-pk')

    def result(c):
        s = c.study
        return dict(day=c.day, status=c.status, ref=s.ref, text=s.text, author=s.author,
                    version=s.version, direction=s.direction, end=s.origin.end.isoformat(),
                    due=c.due.isoformat(), overlap=c.overlap, base=current(s.baseline.metrics,s.ref),
                    actual=current(c.observed.metrics,s.ref) if c.observed else None)

    return dict(models=list(scores()), reviewed=[result(c) for c in outcomes[:24]],
                changes=[result(c) for c in outcomes.exclude(study__kind='forecast')[:12]],
                open=[dict(text=s.text, author=s.author, ref=s.ref, version=s.version,
                           direction=s.direction, end=s.origin.end.isoformat())
                      for s in Study.objects.filter(checks__status='Pending').select_related('origin')
                      .distinct().order_by('-started','-pk')[:24]],
                previous=[dict(end=r.end.isoformat(), digest=r.digest, discussion=r.discussion,
                               priorities=[v['next'] for v in r.report['findings'][:3]])
                          for r in analyst.live().order_by('-end')[:5]])


def url(tab, **params):
    return '?' + urlencode(dict(analysis=tab, **params)) + '#analyst-memory'


def history(row, selected):
    item = dict(end=row.end, digest=row.digest[:10], selected=selected,
                url=url('history', report=row.digest), lead=row.report['findings'][0]['finding'])
    if selected:
        item.update(discussion=row.discussion, findings=[
            dict(f, area=analyst.NAMES[f['area']]) for f in row.report['findings']],
            metrics=[dict(ref=analyst.NAMES[k]+' · '+label, old=pair[0], new=pair[1])
                     for k, metrics in row.metrics.items() for label, pair in metrics.items()])
    return item


def study_rows(studies):
    groups = {s.pk: [] for s in studies}
    for check in assessments().filter(study_id__in=groups).order_by('day'):
        reading = check.observed
        groups[check.study_id].append(dict(
            day=check.day, status=check.status, overlap=check.overlap, due=check.due,
            at=reading.end if reading else None,
            value=current(reading.metrics, check.study.ref) if reading else None))
    return [dict(author=s.author, version=s.version, ref=s.ref, started=s.started, text=s.text,
                 direction=s.direction, base=current(s.baseline.metrics, s.ref), checks=groups[s.pk],
                 url=url('history', report=s.origin.digest)) for s in studies]


def view(request):
    user = request.user
    if not (user.is_active and user.is_staff and user.is_superuser):
        return None
    tab = request.GET.get('analysis', '')
    ctx = dict(tab=tab if tab in TABS else '', close_url='?analysis=#analyst-memory',
               tabs=[dict(label=v, key=k, url=url(k)) for k,v in TABS.items()])
    if tab not in TABS:
        return ctx
    try:
        raw = request.GET.get('page_no', '')
        page = max(1, int(raw)) if re.fullmatch('[0-9]{1,6}', raw) else 1
        start = (page-1)*SIZE
        if tab == 'models':
            data = scores()
        elif tab == 'history':
            data = Report.objects.order_by('-end')
            selected = request.GET.get('report')
            if selected:
                ctx['rows'] = [history(row, True) for row in data.filter(digest=selected[:64])]
                ctx['previous_url'] = url(tab)
                return ctx
        else:
            data = Study.objects.select_related('origin','baseline').order_by('-started','-pk')
            data = data.filter(kind='forecast') if tab == 'hypotheses' else data.exclude(kind='forecast')
        rows = list(data[start:start+SIZE+1])
        if len(rows) > SIZE:
            ctx['next_url'] = url(tab, page_no=page+1)
        if page > 1:
            ctx['previous_url'] = url(tab, page_no=page-1)
        rows = rows[:SIZE]
        if tab == 'history':
            rows = [history(r, False) for r in rows]
        elif tab != 'models':
            rows = study_rows(rows)
        ctx['rows'] = rows
    except Exception:
        logging.getLogger(__name__).warning('Analyst history unavailable')
        ctx['error'] = True
    return ctx
