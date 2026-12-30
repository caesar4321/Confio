"""Private operator command. No model calls or database writes on the web server."""
import json
import sys
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from config import analyst


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('action', choices=['packet', 'publish', 'latest'])

    def handle(self, action, **kwargs):
        if 'locmem' in settings.CACHES['default']['BACKEND'].lower():
            raise CommandError('A shared cache is required')
        now = datetime.now(timezone.utc)
        try:
            if action == 'packet':
                last = analyst.latest(now)
                end = now.replace(minute=0, second=0, microsecond=0)
                if last and last['end'] == end.isoformat():
                    result = {'complete': True}
                else:
                    result = analyst.packet(end)
                    if not result:
                        raise CommandError('Report cache not available')
            elif action == 'publish':
                result = {'stored': bool(analyst.publish(json.loads(sys.stdin.read(48000)), now))}
            else:
                result = analyst.latest(now)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CommandError('Invalid or incomplete analyst evidence') from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
