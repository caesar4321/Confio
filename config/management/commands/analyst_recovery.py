"""Collect live inputs and store separate, explicitly late history without forecasts."""
import json
import sys
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

from config import analyst, analyst_memory as ledger, analyst_packets as packets
from config.analyst import HOUR, PREFIX, key
from config.models import AnalystReport

FIRST = datetime(2026, 12, 30, 21, tzinfo=timezone.utc)


def status(now):
    hour = now.replace(minute=0, second=0, microsecond=0)
    slots = [hour - n * HOUR for n in range(30 * 24, 0, -1) if hour - n * HOUR >= FIRST]
    rows = dict(AnalystReport.objects.filter(end__in=slots).values_list('end', 'report'))
    missing = [t for t in slots if t not in rows]
    legacy = cache.get_many([PREFIX + 'output:' + key(t) for t in missing if hour-t <= 48 * HOUR])
    gaps = [t for t in missing if legacy.get(PREFIX + 'output:' + key(t), {}).get('end') != t.isoformat()]
    start = hour - 24 * HOUR
    recent = [key(t) for t in gaps if t >= start]
    return dict(at=now.isoformat(), missing=recent, complete=min(24, len(slots))-len(recent),
                backlog=[key(t) for t in gaps if t < start],
                recovered=[key(t) for t in slots[-24:] if 'recovery' in rows.get(t, {})])


def payload():
    raw = sys.stdin.read(150001)
    ledger.require(len(raw) <= 150000)
    return json.loads(raw)


def prepare(end, original):
    supplied = packets.verified(end, payload()) if original else None
    prepared = packets.read(end, 'prepared')
    if prepared:
        if supplied:
            ledger.require(prepared['mode'] in ('original', 'imported') and
                           prepared == dict(supplied, mode=prepared['mode']))
        return prepared
    data = packets.read(end, 'capture') or cache.get(PREFIX + 'input:' + key(end))
    if data:
        packets.verified(end, data)
        ledger.require(not supplied or supplied == data)
        candidate = dict(data, mode='original')
    elif supplied:
        candidate = dict(supplied, mode='imported')
    else:
        candidate = dict(packets.build(end, analyst.collect(end, reconstruct=True)), mode='reconstructed')
    saved = packets.persist(end, 'prepared', candidate)
    ledger.require(saved == candidate)
    return saved


def run(action, slot, original, now):
    ledger.require(not original or action == 'prepare')
    if action in ('capture', 'status'):
        ledger.require(slot is None)
        if action == 'status':
            return status(now)
        end = now.replace(minute=0, second=0, microsecond=0)
        data = packets.verified(end, analyst.packet(end))
        ledger.require(packets.persist(end, 'capture', data) == data)
        return dict(captured=key(end))
    end = datetime.strptime(slot, '%Y%m%d%H').replace(tzinfo=timezone.utc)
    ledger.require(key(end) == slot and FIRST <= end < now - timedelta(minutes=90))
    if now - end < 49 * HOUR:
        ledger.require(cache.get(PREFIX + 'output:' + slot, {}).get('end') != end.isoformat())
    if action == 'prepare':
        ledger.require(not AnalystReport.objects.filter(end=end).exists())
        return prepare(end, original)
    response = payload()
    ledger.require('forecasts' not in response)
    data = packets.read(end, 'prepared')
    report = analyst.validate(data, response)
    report['recovery'] = data['mode']
    lead = report['findings'][0]
    mode = data['mode']
    if mode == 'reconstructed':
        mode = 'reconstructed from surviving events using current eligibility filters'
    lead['finding'] = f"Late review ({mode}). " + lead['finding']
    return dict(stored=ledger.save(data, report, response, now, legacy=True))


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('action', choices=['capture', 'status', 'prepare', 'store'])
        parser.add_argument('slot', nargs='?')
        parser.add_argument('--original', action='store_true')

    def handle(self, action, slot, original, **kwargs):
        if 'locmem' in settings.CACHES['default']['BACKEND'].lower():
            raise CommandError('A shared cache is required')
        try:
            result = run(action, slot, original, datetime.now(timezone.utc))
        except Exception:
            raise CommandError('Analyst recovery unavailable or invalid evidence') from None
        self.stdout.write(json.dumps(result, allow_nan=False))
