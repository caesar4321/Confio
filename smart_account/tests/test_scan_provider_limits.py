"""The event scan on free BSC endpoints: request size, and being told when it
stops (it stood still from 12-18 to 12-22-2026 and nobody knew)."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from smart_account import chain, reconcile, tasks
from smart_account.models import SmartAccountScanCursor


class LogRequestSizeTests(SimpleTestCase):
    def test_every_address_is_read_ten_at_a_time(self):
        addresses = [f'0x{i:040x}' for i in range(23)]
        with mock.patch('cusd_plus.tasks._get_logs_chunked',
                        side_effect=lambda a, b, topics, address: [{'n': x} for x in address]) as read:
            logs = chain.get_logs(addresses, 5, 9)
        self.assertEqual([len(c.kwargs['address']) for c in read.call_args_list], [10, 10, 3])
        self.assertEqual([x['n'] for x in logs], addresses)

    def test_one_failed_part_fails_the_read(self):
        with mock.patch('cusd_plus.tasks._get_logs_chunked', side_effect=[[{}], RuntimeError('down')]):
            with self.assertRaises(RuntimeError):
                chain.get_logs([f'0x{i:040x}' for i in range(11)], 5, 9)


class MirrorStuckAlertTests(TestCase):
    def setUp(self):
        cache.delete('smart_account_task_lock:reconcile_events')

    def _run(self, minutes, **scan):
        if minutes is not None:
            SmartAccountScanCursor.objects.create(key=reconcile.CURSOR_KEY, block_number=7)
            SmartAccountScanCursor.objects.update(updated_at=timezone.now() - timedelta(minutes=minutes))
        with mock.patch.object(chain, 'factory_address', return_value='0x' + '1' * 40), \
                mock.patch.object(reconcile, 'reconcile', **scan), \
                mock.patch('smart_account.infinia_payouts.mirror_payouts') as payouts, \
                mock.patch('smart_account.payouts.mirror_ramp_payouts'), \
                mock.patch('config.ops_alerts.send_ops_alert', **getattr(self, 'alert', {})) as alert:
            if scan.get('side_effect'):
                with self.assertRaises(RuntimeError):  # the scan's own error survives
                    tasks.reconcile_events()
            else:
                tasks.reconcile_events()
        payouts.assert_called_once()
        return alert

    def test_a_scan_that_stands_still_is_reported(self):
        alert = self._run(31, side_effect=RuntimeError('all endpoints failed'))
        alert.assert_called_once()
        self.assertEqual(alert.call_args.kwargs['dedupe_seconds'], 6 * 3600)

    def test_a_short_failure_is_not(self):
        self._run(5, side_effect=RuntimeError('x')).assert_not_called()

    def test_nothing_scanned_yet_is_not(self):
        self._run(None, return_value={}).assert_not_called()

    def test_a_real_scan_that_moves_clears_it(self):
        SmartAccountScanCursor.objects.create(key=reconcile.CURSOR_KEY, block_number=7)
        SmartAccountScanCursor.objects.update(updated_at=timezone.now() - timedelta(days=4))
        with mock.patch.object(chain, 'factory_address', return_value='0x' + '1' * 40), \
                mock.patch.object(chain, 'finalized_block', return_value=900_000), \
                mock.patch.object(chain, 'get_logs', return_value=[]), \
                mock.patch('config.ops_alerts.send_ops_alert') as alert:
            reconcile.scan_events()
            tasks._alert_if_mirror_stuck()
        alert.assert_not_called()
        self.assertEqual(reconcile._cursor(), 7 + reconcile.MAX_BLOCKS_PER_RUN)

    def test_a_failing_alert_does_not_stop_the_payout_mirror(self):
        self.alert = {'side_effect': ValueError('telegram')}
        self._run(31, return_value={})  # asserts the mirror ran
