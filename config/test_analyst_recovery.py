from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from config import analyst, analyst_memory as ledger, analyst_packets as packets
from config.management.commands.analyst_recovery import FIRST, run, status
from config.test_analyst import TEST_CACHE, fixture
from config.test_analyst_memory import demo, packet


@override_settings(CACHES=TEST_CACHE)
class RecoveryTests(TestCase):
    def activate(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def setUp(self):
        cache.clear()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.activate(patch.object(packets, 'ROOT', Path(directory.name) / 'inputs'))
        self.end = FIRST + 24 * analyst.HOUR
        self.slot = analyst.key(self.end)
        self.now = self.end + 2 * analyst.HOUR
        self.data = packet(self.end)[0]
        self.answer = dict(fixture(self.end)[1], digest=self.data['digest'])

    def submit(self, action, data):
        with patch('sys.stdin', StringIO(json.dumps(data))):
            return run(action, self.slot, action == 'prepare', self.now)

    def test_capture_restores_private_original(self):
        with patch.object(analyst, 'collect', return_value=self.data['reports']) as collect:
            run('capture', None, False, self.end)
            cache.clear()
            self.assertEqual(analyst.packet(self.end), self.data)
            collect.assert_called_once()
        self.assertEqual(next(packets.ROOT.iterdir()).stat().st_mode & 0o777, 0o600)
        cache.clear()
        self.assertEqual(run('prepare', self.slot, False, self.now), dict(self.data, mode='original'))
        with self.assertRaises(ValueError):
            self.submit('prepare', packet(self.end, 27)[0])

    def test_original_and_late_isolation(self):
        data, report, response = demo(FIRST)
        ledger.save(data, report, response, self.now)
        with self.assertRaises(ValueError):
            self.submit('prepare', dict(self.data, digest='bad'))
        self.assertEqual(self.submit('prepare', self.data)['mode'], 'imported')
        self.assertEqual(run('prepare', self.slot, False, self.now)['mode'], 'imported')
        with self.assertRaises(ValueError):
            self.submit('store', dict(self.answer, forecasts=response['forecasts']))
        self.assertTrue(self.submit('store', self.answer)['stored'])
        self.assertFalse(self.submit('store', self.answer)['stored'])
        self.assertEqual(analyst.latest(self.now), report)
        self.assertEqual(status(self.now)['recovered'], [self.slot])
        self.assertEqual(len(status(self.now)['missing']), 23)
        ledger.settle(self.end + 9 * analyst.HOUR)
        self.assertEqual(ledger.Check.objects.get(day=1).status, 'Inconclusive')
        self.assertEqual(len(ledger.memory()['previous']), 1)

    def test_old_gaps_are_separate_and_legacy_must_match(self):
        cache.set(analyst.PREFIX + 'output:' + analyst.key(FIRST), {'end': self.end.isoformat()})
        self.assertEqual(status(self.now)['backlog'], [analyst.key(FIRST), analyst.key(FIRST + analyst.HOUR)])
        cache.set(analyst.PREFIX + 'output:' + analyst.key(FIRST), {'end': FIRST.isoformat()})
        self.assertEqual(status(self.now)['backlog'], [analyst.key(FIRST + analyst.HOUR)])
        self.assertEqual(status(self.now)['complete'], 0)
        self.assertEqual(len(status(FIRST + 800 * analyst.HOUR)['backlog']), 29 * 24)

    def test_no_reconstruction_in_publication_window(self):
        with self.assertRaises(ValueError):
            run('prepare', self.slot, False, self.end + 1.5 * analyst.HOUR)
        self.assertEqual(status(FIRST)['missing'], [])
        self.assertEqual(status(FIRST + analyst.HOUR)['missing'], [analyst.key(FIRST)])

    def test_reconstruction_drops_current_values_and_never_writes_stock(self):
        with patch.object(analyst, 'connection'), patch.object(analyst, 'today') as today:
            today.__name__ = 'today'
            today.return_value = {'Total members now': [None, 7], 'Events': [2, 4]}
            mutable = {
                'ops': ['Created with push marked sent'],
                'community': ['Confirmed tip senders'],
                'invest': ['Failed swap batches'],
                'money': ['Cobre failed or refunded', 'Infinia failed or refunded', 'Ramp deposit failures'],
            }
            for module, names in [(analyst.analyst_adoption, ['activation', 'ia', 'cuenta']),
                                  (analyst.analyst_finance, ['money', 'invest']),
                                  (analyst.analyst_operations, ['community', 'comprar', 'ops', 'archive'])]:
                for name in names:
                    fields = {label: [2, 4] for label in mutable.get(name, [])}
                    fields.update({'Unknown field': [2, 4], sorted(analyst.DATED[name])[0]: [2, 4]})
                    load = self.activate(patch.object(module, name, return_value=fields))
                    load.__name__ = name
            result = run('prepare', self.slot, False, self.now)
        self.assertEqual(result['mode'], 'reconstructed')
        self.assertEqual(result['reports']['today']['Total members now'], [None, None])
        for area, labels in mutable.items():
            self.assertEqual(result['reports'][area][sorted(analyst.DATED[area])[0]], [2, 4])
            for label in labels + ['Unknown field']:
                self.assertEqual(result['reports'][area][label], [None, None])
        self.assertIsNone(cache.get(analyst.PREFIX + 'stock:' + self.slot))
        self.assertEqual(run('prepare', self.slot, False, self.now), result)
