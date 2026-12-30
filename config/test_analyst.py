from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from config import analyst

TEST_CACHE = dict(default=dict(BACKEND='django.core.cache.backends.locmem.LocMemCache', LOCATION='analyst-test'))


@override_settings(CACHES=TEST_CACHE)
class AggregateTests(TransactionTestCase):
    def test_reorged_swap(self):
        from blockchain.models import SponsoredBatch
        from django.contrib.auth import get_user_model
        end = datetime.now(timezone.utc)
        SponsoredBatch.objects.create(user=get_user_model().objects.create_user(username="analyst-fixture"),
            kind="stock_buy", status="reorged", num_calls=1, calls_json="[]", gas_limit=1, max_fee_wei="1",
            created_at=end-analyst.HOUR)
        self.assertEqual(analyst.analyst_finance.invest(end)["Failed swap batches"], [0, 1])

    def test_packet(self):
        cache.clear()
        end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        data = analyst.packet(end)
        self.assertEqual(set(data['reports']), set(analyst.NAMES))
        self.assertIsNone(data['reports']['ia']['30d repeat % (matured this week)'][1])
        self.assertEqual(data['reports']['today']['Total members now'], [None, 0])
        self.assertEqual(analyst.packet(end), data)


def fixture(end):
    data = {'end': end.isoformat(), 'digest': 'example',
            'reports': {name: {'Completed tasks': [25, 35], 'People': [22, 19]} for name in analyst.NAMES}}
    response = {'panel': ['Codex', 'Claude'], 'digest': data['digest'], 'findings': [
        dict(area=area, status='Watch', finding='More tasks were completed by fewer people.',
             alternative='A few frequent users could explain the increase.',
             next='Check how many people came back on another day.',
             refs=[area + '/Completed tasks', area + '/People']) for area in analyst.NAMES]}
    return data, response


@override_settings(CACHES=TEST_CACHE)
class AnalysisTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        self.data, self.response = fixture(self.end)
        cache.set(analyst.PREFIX+'input:'+analyst.key(self.end), self.data)
        self.user = SimpleNamespace(is_active=True, is_staff=True, is_superuser=True)

    def test_coverage_and_refs(self):
        for change in (dict(refs=['ia/People']), dict(refs=['today/Typo']), dict(finding='Total was 42'),
                       dict(next='mention @example'), dict(alternative='<script>')):
            data, response = fixture(self.end)
            response['findings'][0].update(change)
            with self.assertRaises((KeyError, ValueError)):
                analyst.validate(data, response)
        self.response['findings'].pop()
        with self.assertRaises(ValueError):
            analyst.publish(self.response, self.end)

    def test_visibility_freshness_and_replay(self):
        self.assertTrue(analyst.publish(self.response, self.end))
        self.assertFalse(analyst.publish(self.response, self.end))
        view = analyst.briefing(self.user, 'today', self.end)
        self.assertEqual(len(view['rows']), 10)
        self.assertEqual(view['rows'][0]['evidence'][0]['previous'], 25)
        self.assertEqual(len(analyst.briefing(self.user, 'ia', self.end)['rows']), 1)
        self.assertTrue(analyst.briefing(self.user, 'ia', self.end+3*analyst.HOUR)['stale'])
        with self.assertRaises(ValueError):
            analyst.publish(self.response, self.end+2*analyst.HOUR)
        with patch.object(analyst, 'latest', side_effect=RuntimeError):
            self.assertTrue(analyst.briefing(self.user, 'today', self.end)['unavailable'])
        self.user.is_superuser = False
        self.assertIsNone(analyst.briefing(self.user, 'today', self.end))

    def test_unavailable_cannot_support_a_claim(self):
        self.data['reports']['today'] = {k: [None, None] for k in self.data['reports']['today']}
        with self.assertRaises(ValueError):
            analyst.validate(self.data, self.response)
        self.response['findings'][0]['status'] = 'Insufficient evidence'
        analyst.validate(self.data, self.response)

    def test_wrong_snapshot(self):
        self.response['digest'] = 'wrong'
        with self.assertRaises(ValueError):
            analyst.publish(self.response, self.end)
