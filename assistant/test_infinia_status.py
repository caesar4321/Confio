from datetime import timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.utils import timezone

from payment_accounts.models import AccountActivation, AutomaticPayin
from payment_accounts.tests import test_infinia_journeys as fixtures
from .engine import Viewer, topup_status_data


@override_settings(INFINIA_JOURNEYS_ENABLED=True, INFINIA_PAYMENT_ACCOUNTS_ENABLED=True,
    PAYMENT_BRIDGE_QUOTES_ENABLED=True, PAYMENT_BRIDGE_BSC_ENABLED=True,
    PAYMENT_BRIDGE_POLYGON_ENABLED=True, CUSD_PLUS_7702_ENABLED=True)
class HistoryTests(TestCase):
    credit = fixtures.JourneyTests.credit
    inbound = fixtures.JourneyTests.inbound
    prepared = fixtures.JourneyTests.prepared
    quote = fixtures.JourneyTests.quote

    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        fixtures.JourneyTests.setUp(self)
        AccountActivation.objects.update_or_create(confio_account=self.owner, country='PER',
                                                    asset='PEN', defaults={'status': 'active'})
        self.viewer = Viewer(self.owner.user, self.owner, 'personal', None, False, ZoneInfo('UTC'))
        mock.patch('assistant.infinia_status.step_up_enabled', return_value=True).start()

    def history(self):
        return topup_status_data(self.viewer)['infinia']

    def test_journey_once_and_same_amount_different_day(self):
        j = self.inbound()
        j.stage = 'completed'
        j.save(update_fields=['stage'])
        old = self.credit(self.local)
        old.occurred_at -= timedelta(days=19)
        old.save()
        a, b = self.history()['movimientos']
        self.assertEqual(a['monto'], b['monto'])
        self.assertIn('conversión', a['estado'])
        self.assertNotEqual(a['fecha'], b['fecha'])
        self.assertNotIn('Holder', str(self.history()))
        old.occurred_at -= timedelta(days=15)
        old.save()
        self.assertEqual(self.history()['movimientos'], [a])

    def test_hold_clock_and_return_results(self):
        entry = self.credit(self.local)
        start = timezone.now() - timedelta(hours=26)
        row, _ = AutomaticPayin.objects.update_or_create(entry=entry,
            defaults=dict(status='awaiting_face', awaiting_since=start))
        item, = self.history()['movimientos']
        self.assertIn('Face', item['estado'])
        self.assertEqual(item['limite_confirmacion'], (start + timedelta(days=1)).isoformat(timespec='minutes'))
        for state, expected in [('returning', 'en curso'), ('returned', 'completada'), ('return_failed', 'Falló')]:
            row.status = state
            row.save()
            item, = self.history()['movimientos']
            self.assertIn(expected, item['estado'])
            self.assertNotIn('limite_confirmacion', item)

    def test_no_credit_is_not_a_refund(self):
        self.credit(self.crypto)
        self.credit(self.local, provider_data={'operation': {'type': 'FX'}})
        self.assertEqual(self.history()['movimientos'], [])
        self.assertIn('24 h', self.history()['regla'])
        with mock.patch('assistant.infinia_status.step_up_enabled', return_value=False):
            self.assertNotIn('regla', self.history())

    def test_account_boundary(self):
        self.credit(self.local)
        self.owner.user_id += 1
        self.assertFalse(self.history()['disponible'])
        self.viewer.account = None
        self.assertFalse(self.history()['disponible'])

    def test_unavailable_is_not_an_empty_result(self):
        with self.assertLogs('assistant.infinia_status', level='ERROR'), mock.patch(
                'assistant.infinia_status._history', side_effect=RuntimeError):
            data = topup_status_data(self.viewer)
        self.assertTrue(data['disponible'])
        self.assertFalse(data['infinia']['disponible'])
        self.assertNotIn('movimientos', data['infinia'])

    def test_unsigned_withdrawal_and_broadcast(self):
        from payment_accounts.tests.test_activity import ActivityTests
        _, bridge = ActivityTests.outgoing(self)
        self.assertEqual(self.history()['movimientos'], [])
        bridge.source_tx_hash = '0x' + 'ab' * 32
        bridge.save()
        item, = self.history()['movimientos']
        self.assertEqual(item['tipo'], 'retiro')
        self.assertNotIn(bridge.source_tx_hash, str(item))

    def test_partial_history(self):
        for _ in range(3):
            self.credit(self.local)
        with mock.patch('assistant.infinia_status.LIMIT', 2):
            history = self.history()
        self.assertTrue(history['parcial'])
        self.assertEqual(len(history['movimientos']), 2)
