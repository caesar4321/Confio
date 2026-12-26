"""Unique people using each community feature. Excludes internal accounts."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from assistant.fio_work import real_people
from users.models_analytics import FunnelEvent


class Command(BaseCommand):
    help = 'Community usage as a percentage of distinct tracked community visitors.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=14)

    def handle(self, *args, **options):
        days = options['days']
        if not 1 <= days <= 90:
            raise CommandError('Use 1–90 days')
        rows = FunnelEvent.objects.filter(event_name='fio_community', user__in=real_people().order_by(),
            created_at__gte=timezone.now()-timedelta(days=days))
        people = {}
        for uid, action in rows.values_list('user_id', 'properties__action').iterator():
            people.setdefault(action, set()).add(uid)
        visitors = people.get('visit', set())
        self.stdout.write(f'{days}d visitors={len(visitors)}')
        for action in ('ideas','stories','stats','story_open','compose','submitted',
                       'try_reply','done_reply','try_split','done_split','try_trip','done_trip'):
            n = len(people.get(action, set()) & visitors)
            rate = f'{100*n/len(visitors):.1f}%' if visitors else 'n/a'
            self.stdout.write(f'{action} {n} {rate}')
