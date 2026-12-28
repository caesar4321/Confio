"""Count a share cohort from preview through a first user-initiated task, without exposing content."""
from collections import Counter, defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo
from assistant.fio_metrics import DELIVERED
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.db.models import Min, Q

from assistant.fio_work import real_people
from assistant.models import FioShare, FioWork


def funnel(days):
    from achievements.models import UserReferral
    from users.models_analytics import FunnelEvent, UserActivityDay
    now = timezone.now()
    since = now - timedelta(days=days)
    people = real_people().order_by()
    shares = FioShare.objects.filter(user__in=people, created_at__gte=since)
    result = defaultdict(Counter)
    def add(kind, key):
        result[kind][key] += 1
        result['all'][key] += 1
    valid = {}
    for s in shares.iterator():
        add(s.kind, 'previews')
        if s.tapped_at:
            add(s.kind, 'taps')
            valid[s.token] = s
    clicks = set()
    events = FunnelEvent.objects.filter(event_name='referral_link_clicked', created_at__gte=since,
        properties__utm_medium='fio').filter(Q(user=None) | Q(user__in=people))
    for props, at in events.values_list('properties','created_at').iterator():
        row = valid.get(str(props.get('utm_term')))
        if row and row.tapped_at <= at and row.kind == props.get('utm_campaign'):
            add(row.kind, 'clicks')
            clicks.add(row.token)
    referred = {}
    refs = UserReferral.objects.filter(referred_user__in=people, deleted_at__isnull=True,
        referred_user__date_joined__gte=since, attribution_data__utm_medium='fio').select_related('referred_user')
    for ref in refs.order_by('created_at').iterator():
        meta = ref.attribution_data
        row = valid.get(str(meta.get('utm_term')))
        uid, joined = ref.referred_user_id, ref.referred_user.date_joined
        if (uid in referred or not row or row.kind != meta.get('utm_campaign')
                or row.user_id != ref.referrer_user_id or row.user_id == uid
                or not row.tapped_at <= joined <= row.tapped_at + timedelta(days=30)
                or ref.created_at > joined + timedelta(days=7)):
            continue
        add(row.kind, 'onboarded')
        if row.token in clicks:
            add(row.kind, 'onboarded_with_click')
        referred[uid] = (row.kind, joined)
    # A scheduled digest alone is not activation.
    work = FioWork.objects.filter(user__in=people, created_at__gte=since).filter(kind__in=DELIVERED)
    first = dict(work.values_list('user_id').annotate(first=Min('created_at')))
    reshares = set(shares.filter(user_id__in=referred,tapped_at__isnull=False).values_list('user_id',flat=True))
    days_seen = set(UserActivityDay.objects.filter(user_id__in=referred, day__gte=since.date())
                    .values_list('user_id', 'day'))
    for uid,(kind,joined) in referred.items():
        if uid in first and joined <= first[uid] <= joined + timedelta(days=7):
            add(kind, 'first_work_7d')
        if uid in reshares:
            add(kind, 'resharers')
        zone = ZoneInfo('America/La_Paz')
        d7 = joined.astimezone(zone).date()+timedelta(days=7)
        if d7 < now.astimezone(zone).date():
            add(kind, 'd7_eligible')
            if (uid, d7) in days_seen:
                add(kind, 'd7_active')
    result['all']['workers'] = len(first)
    result['all']['sharers'] = len({s.user_id for s in valid.values()})
    return result


class Command(BaseCommand):
    help = 'Fío share cohorts. Anonymous clicks are unverified, taps are not deliveries.'
    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=28)

    def handle(self, *args, days, **kwargs):
        if not 1 <= days <= 90:
            raise CommandError('Choose 1–90 days')
        fields = 'previews taps clicks onboarded onboarded_with_click first_work_7d resharers d7_eligible d7_active'.split()
        counts = funnel(days)
        self.stdout.write('kind ' + ' '.join(fields))
        for kind, row in sorted(counts.items()):
            self.stdout.write(kind+' '+' '.join(str(row[k]) for k in fields))
        self.stdout.write('workers %d sharers %d' % (counts['all']['workers'], counts['all']['sharers']))
        self.stdout.write('Tap ≠ delivery. Anonymous clicks may include tests. New users only. D7 uses mature cohorts.')
