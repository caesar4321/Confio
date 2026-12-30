"""Private operator command. Only aggregate analysis records are written."""
import json
import sys
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from config import analyst, analyst_memory as ledger
from config.models import AnalystReport


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('action', choices=['packet', 'publish', 'latest', 'restore', 'change', 'memory'])

    def handle(self, action, **kwargs):
        if 'locmem' in settings.CACHES['default']['BACKEND'].lower():
            raise CommandError('A shared cache is required')
        now = datetime.now(timezone.utc)
        try:
            if action == 'packet':
                ledger.settle(now)
            if action == 'memory':
                result = ledger.memory()
            elif action == 'restore':
                result = {'stored': ledger.restore(json.loads(sys.stdin.read(150000)), now)}
            elif action == 'change':
                result = {'stored': ledger.change(json.loads(sys.stdin.read(4096)), now)}
            elif action == 'packet':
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
                ledger.settle(now)
            else:
                result = analyst.latest(now)
        except (AnalystReport.DoesNotExist, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CommandError('Invalid or incomplete analyst evidence') from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
