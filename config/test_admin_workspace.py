from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.utils import timezone
from config import admin_dashboard_assistant as fio
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings


@override_settings(LANGUAGE_CODE='en-us')
class WorkspaceTests(SimpleTestCase):
    def test_period_overview_uses_totals_and_matches_windows(self):
        table = dict(title='Rails', labels=['24h', '7 days', '30 days', 'All time'],
                     groups=[dict(rows=[dict(total=True, cells=[
                         dict(usd=n, count=n) for n in (1, 3, 5, 9)])])])
        html = render_to_string('admin/dash/_period_table.html',
                                dict(period_table=table, dash_active='money'))
        self.assertEqual(html.count('Movido ·'), 4)
        self.assertIn('Movido · 7 days', html)
        self.assertIn('3 transactions', html)
        self.assertIn('Movido · All time', html)
        self.assertNotIn('Movido ·', render_to_string('admin/dash/_period_table.html',
                                                     dict(period_table=table, dash_active='invest')))

    def test_assistant_unavailable_does_not_claim_zero(self):
        html = render_to_string('admin/dash/_assistant.html', dict(ia=dict(unavailable=True)))
        self.assertIn('Unavailable', html)
        self.assertIn('>Retry</a>', html)
        self.assertNotIn('Repeat task users', html)

    def test_overview_has_accessible_daily_values(self):
        html = render_to_string('admin/dash/_growth_chart.html', dict(
            metrics_trend_chart=[dict(label='Dec 2', reliable=False, dau=1, wau=2, mau=4)]))
        self.assertIn('Dec 2 (undercounted)', html)
        self.assertIn('Daily snapshots', html)
        self.assertNotIn('https://', html)

    def test_today_fio_payment_windows(self):
        w = SimpleNamespace(now=timezone.now())
        first = w.now - timedelta(days=fio.REPEAT_DAYS)
        jobs = [(1, first, 'card', None), (1, w.now, 'card', None),
                (2, w.now, 'store', None)]
        with patch.object(fio, '_real_ids', return_value={1, 2, 3}), \
                patch.object(fio, 'excluded_user_ids', return_value={3}), \
                patch.object(fio, 'paid_actions', return_value=jobs) as paid:
            summary = fio.today_fio(w)['today_fio']
            paid.assert_called_once_with({1, 2})
            self.assertEqual((summary['people'], summary['jobs']), (2, 3))
            self.assertEqual(summary['north']['pct'], 100)
            self.assertEqual(summary['north']['young'], 1)
            paid.return_value = []
            self.assertIsNone(fio.today_fio(w)['today_fio']['north']['pct'])
            paid.side_effect = RuntimeError()
            with self.assertLogs(fio.logger, level='ERROR'):
                self.assertIsNone(fio.today_fio(w)['today_fio'])
