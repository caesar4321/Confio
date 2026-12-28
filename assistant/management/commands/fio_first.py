"""Compare first-week cohorts without mixing the invite gate, staff or anonymous visits."""
from collections import defaultdict, Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from assistant.fio_metrics import DELIVERED
from django.core.management.base import BaseCommand
from django.utils import timezone

from assistant.fio_work import real_people
from assistant.models import AssistantTurn, FioEntry, FioWork, FioShare


def report(now):
    people = real_people().order_by()
    exposures = FioEntry.objects.filter(kind__in=['new','returning'],user__in=people)
    launch = exposures.order_by('created_at').values_list('created_at',flat=True).first()
    # Until the mobile release, print a rolling mature baseline only.
    boundary = launch or now
    groups = {'before_new': dict(people.filter(onboarded_at__gte=boundary-timedelta(days=21),
              onboarded_at__lt=boundary-timedelta(days=7)).values_list('id','onboarded_at'))}
    for kind in ('new','returning'):
        groups[kind] = dict(exposures.filter(kind=kind,created_at__gte=now-timedelta(days=28))
                            .values_list('user_id','created_at'))
    for name, starts in groups.items():
        if not starts:
            yield name, {'users':0}
            continue
        counts = Counter(users=len(starts))
        zone = ZoneInfo('America/La_Paz')
        def within(model, key='created_at'):
            # Dynamic field names are internal constants. No free text in this report.
            rows = model.objects.filter(user_id__in=starts, **{key+'__gte':min(starts.values())})
            if model is AssistantTurn:
                rows = rows.filter(user_message__isnull=False,reply_message__isnull=False,error='')
            if model is FioWork:
                rows = rows.filter(kind__in=DELIVERED)
            for uid, at in rows.values_list('user_id', key).iterator():
                if starts[uid] <= at < starts[uid]+timedelta(days=7):
                    yield uid, at
        days = defaultdict(set)
        for uid,at in within(AssistantTurn):
            days[uid].add(at.astimezone(zone).date())
        mature = {uid for uid,at in starts.items() if at+timedelta(days=7)<=now}
        counts['eligible_7d'] = len(mature)
        counts['chat_7d'] = sum(bool(days[u]) for u in mature)
        counts['chat_multiple_days_7d'] = sum(len(days[u])>1 for u in mature)
        if name == 'returning' and mature:
            prior = defaultdict(set)
            rows = AssistantTurn.objects.filter(user_id__in=mature,
                created_at__gte=min(starts.values())-timedelta(days=7),
                created_at__lt=max(starts.values()), user_message__isnull=False,
                reply_message__isnull=False, error='')
            for uid, at in rows.values_list('user_id', 'created_at').iterator():
                if starts[uid]-timedelta(days=7) <= at < starts[uid]:
                    prior[uid].add(at.astimezone(zone).date())
            counts['prior_chat_7d'] = len(prior)
            counts['prior_chat_multiple_days_7d'] = sum(len(v)>1 for v in prior.values())
        if name != 'before_new':
            minute = {u for u,at in starts.items() if at+timedelta(seconds=60)<=now}
            work = list(within(FioWork))
            counts['eligible_60s'] = len(minute)
            counts['work_60s'] = len({u for u,t in work if u in minute and (t-starts[u]).total_seconds()<=60})
            counts['work_7d'] = len({u for u,_ in work} & mature)
            counts['preview_7d'] = len({u for u,_ in within(FioShare)} & mature)
            counts['share_tap_7d'] = len({u for u,_ in within(FioShare,'tapped_at')} & mature)
        yield name, dict(counts)


class Command(BaseCommand):
    help = 'Fío first tasks. Before = onboarding, after = first exposure. No historical work backfill.'

    def add_arguments(self, parser):
        parser.add_argument('--start-tracking', action='store_true')
        parser.add_argument('--activation-only', action='store_true')

    def handle(self, *args, **kwargs):
        import json
        from assistant.fio_metrics import activation, begin
        if kwargs.get('start_tracking'):
            begin()
        self.stdout.write(json.dumps(activation(), sort_keys=True))
        if kwargs.get('activation_only'):
            return
        for name, values in report(timezone.now()):
            self.stdout.write(f'{name}: {values}')
