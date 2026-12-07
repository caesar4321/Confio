import dataclasses
from decimal import Decimal
from contextlib import ExitStack
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from config import admin_dashboard_sections as sections
from config.admin_dashboard import confio_admin_site
from cusd_plus import metrics

UNAVAILABLE_BSC = metrics._cusd_bsc_unavailable(wired=True, address='0xcusd', source='unavailable')
UNAVAILABLE_PLUS = metrics._unavailable(True, '0xplus', 'unavailable')


SMART_SNAPSHOT = {'source': 'unconfigured', 'head_block': None, 'implementation': None,
                  'account_implementation': None, 'sponsor_bnb': None, 'prices': None}


def chain_reads(bsc=UNAVAILABLE_BSC, plus=UNAVAILABLE_PLUS):
    """No RPC in tests: every chain read the pages make, stubbed."""
    stack = ExitStack()
    for target, value in (
        ('cusd_plus.metrics.get_cusd_bsc_platform_metrics', bsc),
        ('cusd_plus.metrics.get_cusd_plus_platform_metrics', plus),
        ('cusd_plus.metrics.get_stock_router_metrics', {}),
        ('cusd_plus.gm_tvl.snapshot', None),
        ('ramps.metrics.public_fund_flow_snapshot', None),
        ('blockchain.cusd_metrics.get_cusd_platform_metrics', mock.Mock(
            circulating_cusd=None, tvl_cusd=None, source='unavailable', as_of=None)),
        ('config.admin_dashboard_smart_account._chain_snapshot', dict(SMART_SNAPSHOT)),
    ):
        stack.enter_context(mock.patch(target, return_value=value))
    return stack


class DashboardPagesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_superuser(
            username='dash-admin', email='dash@example.test', password=None)
        self.user.is_verified = lambda: True

    def staff(self, *perms):
        request = RequestFactory().get('/')
        request.user = mock.Mock(has_perm=lambda perm: perm in perms)
        return request

    def get(self, name, **query):
        request = RequestFactory().get(reverse(f'confio_admin:{name}'), query)
        request.user = self.user
        request.session = SessionStore()
        view = next(u.callback for u in confio_admin_site.get_urls() if getattr(u, 'name', None) == name)
        return view(request)

    def test_every_page_renders_with_its_tabs(self):
        pages = ['dashboard'] + [f'dash_{key}' for key, *_ in confio_admin_site.DASH_PAGES if key != 'today']
        with chain_reads():
            for name in pages:
                with self.subTest(page=name):
                    response = self.get(name)
                    self.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    for _key, label, *_ in confio_admin_site.DASH_PAGES:
                        self.assertIn(label.replace('&', '&amp;'), html)
                    self.assertNotIn('nav-sidebar', html)

    def test_model_index_is_still_reachable(self):
        response = self.get('app_list_index')
        response.render()
        self.assertEqual(response.status_code, 200)

    def test_today_reports_unknown_collateral_instead_of_passing(self):
        # "Could not read the vault" must surface, never read as healthy.
        with chain_reads():
            titles = [item['title'] for item in sections.needs_attention(sections.Window.current(), self.staff())]
        self.assertIn('cUSD (BSC): chain read unavailable', titles)
        self.assertIn('cUSD+: chain read unavailable', titles)

    def test_undercollateralised_vault_is_critical_and_listed_first(self):
        short = dataclasses.replace(UNAVAILABLE_PLUS, source='bsc', backing_ratio_bps=9_800)
        with chain_reads(plus=short):
            items = sections.needs_attention(sections.Window.current(), self.staff())
        self.assertEqual(items[0]['level'], sections.CRITICAL)
        self.assertEqual(items[0]['title'], 'cUSD+ is undercollateralised')
        self.assertIn('98.00%', items[0]['detail'])

    def test_unconfigured_vault_is_not_an_alert(self):
        unwired = dataclasses.replace(UNAVAILABLE_BSC, wired=False, source='unconfigured')
        with chain_reads(bsc=unwired):
            titles = [item['title'] for item in sections.needs_attention(sections.Window.current(), self.staff())]
        self.assertFalse([t for t in titles if t.startswith('cUSD (BSC)')])

    def test_chain_reads_are_cached_until_refresh(self):
        healthy = dataclasses.replace(UNAVAILABLE_BSC, source='bsc', backing_ratio_bps=10_000)
        with mock.patch('cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=healthy) as read:
            sections.cusd_bsc(sections.Window.current())
            sections.cusd_bsc(sections.Window.current())
            self.assertEqual(read.call_count, 1)
            sections.cusd_bsc(sections.Window.current(), refresh=True)
            self.assertEqual(read.call_count, 2)
        # Every rebuild skips the helper's own 30s cache.
        self.assertEqual(read.call_args_list, [mock.call(use_cache=False)] * 2)

    def test_pages_carry_metrics_their_partials_borrow(self):
        # cUSD+ shows the shared cUSD fee; Money's fee table shows the router fee.
        with chain_reads():
            w = sections.Window.current()
            self.assertIn('cusd_bsc_metrics', sections.cusd_plus(w))
            self.assertIn('stock_router_metrics', sections.cusd_bsc(w))

    def test_failed_chain_read_is_retried_not_cached(self):
        with mock.patch('cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=UNAVAILABLE_BSC) as read:
            sections.cusd_bsc(sections.Window.current())
            sections.cusd_bsc(sections.Window.current())
        self.assertEqual(read.call_count, 2)

    def test_unreadable_pause_flag_is_reported(self):
        partial = dataclasses.replace(UNAVAILABLE_BSC, source='bsc', backing_ratio_bps=10_000, paused=None)
        with chain_reads(bsc=partial):
            titles = [i['title'] for i in sections.needs_attention(sections.Window.current(), self.staff())]
        self.assertIn('cUSD (BSC): pause state unreadable', titles)

    def test_infinia_counts_need_the_infinia_view_permission(self):
        with chain_reads(), \
                mock.patch('payment_accounts.monitoring.stalled_count', return_value=2) as stalled, \
                mock.patch('payment_accounts.monitoring.needs_review_count', return_value=1):
            hidden = [i['title'] for i in sections.needs_attention(sections.Window.current(), self.staff())]
            stalled.assert_not_called()
            shown = [i['title'] for i in sections.needs_attention(
                sections.Window.current(), self.staff('payment_accounts.view_infiniajourney'))]
        self.assertFalse([t for t in hidden if t.startswith('Infinia')])
        self.assertIn('Infinia transfers not moving for over an hour', shown)
        self.assertIn('Infinia transfers halted for review', shown)

    def test_failed_refresh_drops_the_older_healthy_read(self):
        healthy = dataclasses.replace(UNAVAILABLE_BSC, source='bsc', backing_ratio_bps=10_000)
        # Three separate page loads, each with its own window.
        with mock.patch('cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=healthy):
            sections.cusd_bsc(sections.Window.current())
        with mock.patch('cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=UNAVAILABLE_BSC):
            sections.cusd_bsc(sections.Window.current(), refresh=True)
        with mock.patch('cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=UNAVAILABLE_BSC) as read:
            self.assertEqual(sections.cusd_bsc(sections.Window.current())['cusd_bsc_metrics'].source, 'unavailable')
        read.assert_called_once()

    def test_one_page_shows_one_read_per_vault_even_on_refresh(self):
        # Alerts and tiles on Today must describe the same chain read.
        w = sections.Window.current()
        with chain_reads(), mock.patch(
                'cusd_plus.metrics.get_cusd_bsc_platform_metrics', return_value=UNAVAILABLE_BSC) as read:
            sections.needs_attention(w, self.staff(), refresh=True)
            sections.today_money(w, refresh=True)
        read.assert_called_once()

    def test_failed_fee_ledger_reads_unavailable_not_empty(self):
        from django.template.loader import render_to_string

        html = render_to_string('admin/dash/today.html', {'fee_ledger': None, 'dash_tabs': []})
        self.assertIn('unavailable', html)
        self.assertNotIn('none yet', html)

    def _rollup_titles(self):
        with chain_reads():
            return [i['title'] for i in sections.needs_attention(sections.Window.current(), self.staff())
                    if i['title'].startswith('Funnel rollup missing')]

    def test_empty_day_is_not_a_missing_rollup(self):
        from datetime import timedelta
        from django.utils import timezone
        from users.models_analytics import FunnelEvent

        # Only an older event: the rollup's target day had nothing to roll up.
        event = FunnelEvent.objects.create(event_name='signup_completed')
        FunnelEvent.objects.filter(pk=event.pk).update(created_at=timezone.now() - timedelta(days=5))
        self.assertEqual(self._rollup_titles(), [])

    def test_day_with_events_and_no_rollup_is_flagged(self):
        from datetime import timedelta, timezone as dt_timezone
        from django.utils import timezone
        from users.models_analytics import FunnelEvent

        now = timezone.now()
        target = (now - timedelta(days=1, hours=4, minutes=30)).astimezone(dt_timezone.utc).date()
        event = FunnelEvent.objects.create(event_name='signup_completed')
        FunnelEvent.objects.filter(pk=event.pk).update(
            created_at=timezone.datetime.combine(target, timezone.datetime.min.time(), dt_timezone.utc)
            + timedelta(hours=12))
        self.assertEqual(self._rollup_titles(), [f'Funnel rollup missing for {target}'])

    def test_fresh_sponsored_batch_is_not_unresolved(self):
        from datetime import timedelta
        from django.utils import timezone
        from blockchain.models import SponsoredBatch

        with mock.patch.object(SponsoredBatch.objects, 'filter', wraps=SponsoredBatch.objects.filter) as flt:
            with chain_reads():
                sections.needs_attention(sections.Window.current(), self.staff())
        kwargs = [c.kwargs for c in flt.call_args_list if 'created_at__lt' in c.kwargs]
        self.assertEqual(len(kwargs), 1)
        self.assertLess(kwargs[0]['created_at__lt'], timezone.now() - timedelta(minutes=14))

    def test_crypto_trades_are_counted_apart_from_stocks(self):
        from blockchain.models import SponsoredBatch
        from cusd_plus.metrics import get_crypto_trade_stats, get_stock_trade_stats

        fields = {f.name for f in SponsoredBatch._meta.fields}
        self.assertIn('kind', fields)
        with mock.patch.object(SponsoredBatch.objects, 'filter', wraps=SponsoredBatch.objects.filter) as flt:
            get_crypto_trade_stats()
            get_stock_trade_stats()
        kinds = [c.kwargs.get('kind__in') for c in flt.call_args_list if 'kind__in' in c.kwargs]
        self.assertEqual(kinds, [('crypto_buy', 'crypto_sell'), ('stock_buy', 'stock_sell')])

    def test_today_trades_tile_sums_stocks_crypto_and_futures(self):
        stats = lambda v: {'total_volume': Decimal(v), 'confirmed': 1}  # noqa: E731
        flow = lambda v: {'label': '', 'cells': [{'usd': Decimal(v), 'count': 1, 'users': 1}]}  # noqa: E731
        with chain_reads(), \
                mock.patch('cusd_plus.metrics.get_stock_trade_stats', return_value=stats('199')), \
                mock.patch('cusd_plus.metrics.get_crypto_trade_stats', return_value=stats('50')), \
                mock.patch('cusd_plus.metrics.futures_flows_by_period',
                           return_value=[flow('30'), flow('5'), flow('20')]):
            money = sections.today_money(sections.Window.current())
        self.assertEqual(money['futures_flow_24h'], Decimal('55'))
        self.assertEqual(money['trades_24h_volume'], Decimal('304'))

    def test_only_didit_in_review_documents_need_attention(self):
        from security.models import IdentityVerification

        with mock.patch.object(IdentityVerification.all_documents, 'filter',
                               wraps=IdentityVerification.all_documents.filter) as flt:
            with chain_reads():
                sections.needs_attention(sections.Window.current(), self.staff())
        self.assertIn(mock.call(sections.DIDIT_IN_REVIEW), flt.call_args_list)
        self.assertNotIn(mock.call(status='pending'), flt.call_args_list)

    def test_presale_is_live_and_only_phases_are_archived(self):
        pages = {key: partials for key, _l, _b, partials, _o in confio_admin_site.DASH_PAGES}
        self.assertIn('admin/dash/_presale.html', pages['ops'])
        self.assertIn('admin/dash/_presale_phases.html', pages['archive'])
        self.assertNotIn('admin/dash/_presale.html', pages['archive'])

    def test_unsigned_presale_checkout_is_not_a_stuck_purchase(self):
        from datetime import timedelta
        from django.utils import timezone
        from presale.models import PresalePhase, PresalePurchase

        phase = PresalePhase.objects.create(phase_number=99, name='t', price_per_token=Decimal('0.2'),
                                            goal_amount=Decimal('1'), max_per_user=Decimal('1000'),
                                            min_purchase=Decimal('1'), status='active')
        from presale.bsc_flow import BSC_FUNDING_SOURCES

        purchase = PresalePurchase.objects.create(
            user=self.user, phase=phase, cusd_amount=Decimal('10'), confio_amount=Decimal('50'),
            price_per_token=Decimal('0.2'), status='processing', funding_source=sorted(BSC_FUNDING_SOURCES)[0])
        PresalePurchase.objects.filter(pk=purchase.pk).update(created_at=timezone.now() - timedelta(hours=3))
        w = sections.Window.current()
        self.assertEqual(sections.presale_awaiting_reconciliation(w), 0)
        self.assertEqual(sections.presale(w)['presale_pipeline']['abandoned_checkouts'], 1)
        PresalePurchase.objects.filter(pk=purchase.pk).update(transaction_hash='0xabc')
        self.assertEqual(sections.presale_awaiting_reconciliation(w), 1)
        # Never both: a submitted purchase is not an abandoned checkout.
        self.assertEqual(sections.presale(w)['presale_pipeline']['abandoned_checkouts'], 0)

    def test_confio_price_reports_its_source(self):
        from presale import price_utils

        cache.clear()
        with self.settings(BSC_PRESALE_VAULT_ADDRESS='0xvault'), \
                mock.patch('cusd_plus.tasks._rpc', side_effect=RuntimeError('rpc down')):
            price, source = price_utils.get_confio_price_with_source()
            self.assertIn(source, ('phase', 'floor'))
            cache.set(price_utils.LAST_KNOWN_KEY, '0.31', 60)
            self.assertEqual(price_utils.get_confio_price_with_source(), (Decimal('0.31'), 'last_known'))
            self.assertEqual(price_utils.get_confio_current_price(), Decimal('0.31'))
        cache.set(price_utils.CACHE_KEY, '0.32', 60)
        self.assertEqual(price_utils.get_confio_price_with_source(), (Decimal('0.32'), 'live'))

    def test_presale_on_without_active_phase_is_critical(self):
        from presale.models import PresalePhase, PresaleSettings

        settings_row = PresaleSettings.get_settings()
        settings_row.is_presale_active = True
        settings_row.save()
        PresalePhase.objects.filter(status='active').update(status='paused')
        with chain_reads(), mock.patch('presale.price_utils.get_confio_price_with_source',
                                       return_value=(Decimal('0.2'), 'floor')):
            items = sections.needs_attention(sections.Window.current(), self.staff())
        titles = {i['title']: i['level'] for i in items}
        self.assertEqual(titles.get('Presale is on but no phase is active'), sections.CRITICAL)
        self.assertEqual(titles.get('CONFIO price is not the live curve'), sections.WARNING)

    def test_top_countries_survive_the_gap_between_snapshot_jobs(self):
        # 03:00 UTC writes DailyMetrics, 03:15 CountryMetrics: in between the
        # newest daily date has no country rows yet.
        from datetime import date
        from users.models_analytics import CountryMetrics

        # Only yesterday's country rows exist; no date is taken from DailyMetrics.
        CountryMetrics.objects.create(date=date(2026, 10, 19), country_code='VE', mau=5, wau=3, dau=1,
                                      total_users=9, new_users_today=0)
        rows = sections.top_countries(8)
        self.assertEqual([r['country_code'] for r in rows], ['VE'])
        self.assertEqual(sections.today_growth(sections.Window.current())['top_countries_metrics'], rows)

    def test_comprar_page_shows_status_and_what_needs_action(self):
        from marketplace.models import MarketplaceCity, MarketplacePartnerAgreement
        MarketplaceCity.objects.update_or_create(
            country_code='BO', city='La Paz', defaults={'currency_code': 'BOB', 'is_live': True})
        uncapped = (2**128 - 1, 2**128 - 1, 0)
        with self.settings(MARKETPLACE_ESCROW_ADDRESS='0x' + 'e5' * 20,
                           CUSD_VAULT_ADDRESS='0x' + 'c0' * 20), \
                mock.patch('marketplace.escrow.token_limits', return_value=uncapped):
            html = self.get('dash_comprar').content.decode()
        self.assertIn('cUSD accepted · no caps', html)
        self.assertIn('La Paz, BO', html)
        self.assertIn('No active partner agreement', html)
        MarketplacePartnerAgreement.objects.create(
            partner_name='Jason', country_code='BO', share_bps=5000, started_at=timezone.now())
        with self.settings(MARKETPLACE_ESCROW_ADDRESS='0x' + 'e5' * 20,
                           CUSD_VAULT_ADDRESS='0x' + 'c0' * 20), \
                mock.patch('marketplace.escrow.token_limits', side_effect=RuntimeError('rpc down')):
            html = self.get('dash_comprar').content.decode()
        self.assertNotIn('No active partner agreement', html)
        self.assertIn('Jason BO 50% of fee', html)
        self.assertIn('cUSD limits unreadable', html)  # a failed read is unknown, never "off"

    def test_rails_table_needs_the_infinia_view_permission(self):
        self.assertEqual(sections.rails_by_period(sections.Window.current(), self.staff()), {})

    def test_rails_by_period_splits_providers_and_windows(self):
        from datetime import timedelta
        from django.utils import timezone
        from ramps.metrics import rail_flows_by_period
        from ramps.models import RampTransaction

        base = dict(actor_user=self.user, direction='off_ramp', status='COMPLETED',
                    crypto_currency='USDT BSC', crypto_amount_actual=Decimal('10'))
        now = timezone.now()
        fresh = RampTransaction.objects.create(provider='vexpay', **base)
        old = RampTransaction.objects.create(provider='koywe', **base)
        RampTransaction.objects.filter(pk=fresh.pk).update(completed_at=now - timedelta(hours=2))
        RampTransaction.objects.filter(pk=old.pk).update(completed_at=now - timedelta(days=10))
        w = sections.Window.current()
        rows = {r['label']: r['cells'] for r in rail_flows_by_period(w.periods())['withdrawals']}
        # A rail outside the public deposit figure's provider list still shows.
        self.assertEqual([c['usd'] for c in rows['VEXPay']], [Decimal('10')] * 4)
        self.assertEqual([c['count'] for c in rows['Koywe']], [0, 0, 1, 1])

    def test_ves_sends_count_their_verified_funding(self):
        # ve_send never sets crypto_amount_actual; an unfunded row proves nothing.
        from django.utils import timezone
        from ramps.metrics import rail_flows_by_period
        from ramps.models import RampTransaction

        base = dict(provider='pagoasap', actor_user=self.user, direction='off_ramp', status='COMPLETED',
                    completed_at=timezone.now())
        RampTransaction.objects.create(metadata={'ve_send': {'funded_wei': str(25 * 10**18)}}, **base)
        RampTransaction.objects.create(metadata={'ve_send': {}}, **base)
        rows = {r['label']: r['cells'] for r in
                rail_flows_by_period(sections.Window.current().periods())['withdrawals']}
        self.assertEqual(rows['Pago ASAP'][0]['usd'], Decimal('25'))
        self.assertEqual(rows['Pago ASAP'][0]['count'], 1)

    def test_investing_table_lists_every_product(self):
        table = sections.investing_by_period(sections.Window.current())['period_table']
        labels = [r['label'] for r in table['groups'][0]['rows']]
        self.assertEqual(labels, ['Stocks buys', 'Stocks sells', 'Crypto & gold buys', 'Crypto & gold sells',
                                  'Futures margin in', 'Futures margin added', 'Futures dollars back'])
        self.assertTrue(all(len(r['cells']) == 4 for r in table['groups'][0]['rows']))

    def test_arrival_without_a_link_pairs_by_person_amount_and_time(self):
        from datetime import timedelta
        from django.utils import timezone
        from ramps.metrics import tie_to_conversions

        now = timezone.now()
        arrivals = [{'user': 1, 'usd': Decimal('100'), 'at': now},   # became conversion 10
                    {'user': 2, 'usd': Decimal('50'), 'at': now}]    # stayed USDT
        conversions = [{'id': 10, 'user': 1, 'usd': Decimal('99.5'), 'at': now + timedelta(hours=1)},
                       {'id': 11, 'user': 2, 'usd': Decimal('80'), 'at': now + timedelta(hours=1)},  # direct
                       {'id': 12, 'user': 1, 'usd': Decimal('100'), 'at': now + timedelta(days=30)}]  # too late
        tied, unpaired = tie_to_conversions(arrivals, conversions)
        self.assertEqual(tied, {10})
        self.assertEqual([r['user'] for r in unpaired], [2])

    def test_every_rail_is_listed_before_its_first_operation(self):
        from ramps.metrics import rail_flows_by_period

        flows = rail_flows_by_period(sections.Window.current().periods())
        for group in ('deposits', 'withdrawals'):
            labels = [r['label'] for r in flows[group]]
            self.assertIn('Pago ASAP', labels)
            self.assertIn('Mesa de pagos', labels)
        self.assertEqual(len(flows['direct_in']), 4)

    def test_two_businesses_never_share_a_pairing_bucket(self):
        from django.utils import timezone
        from ramps.metrics import tie_to_conversions

        now = timezone.now()
        tied, unpaired = tie_to_conversions(
            [{'user': ('business', 1), 'usd': Decimal('100'), 'at': now}],
            [{'id': 5, 'user': ('business', 2), 'usd': Decimal('100'), 'at': now}])
        self.assertEqual(tied, set())
        self.assertEqual(len(unpaired), 1)

    def test_pairing_does_not_depend_on_query_order(self):
        from datetime import timedelta
        from django.utils import timezone
        from ramps.metrics import tie_to_conversions

        now = timezone.now()
        arrivals = [{'user': 1, 'usd': Decimal('100'), 'at': now},
                    {'user': 1, 'usd': Decimal('100'), 'at': now + timedelta(days=6)}]
        early = {'id': 1, 'user': 1, 'usd': Decimal('100'), 'at': now + timedelta(days=1)}
        late = {'id': 2, 'user': 1, 'usd': Decimal('100'), 'at': now + timedelta(days=6)}
        tied, unpaired = tie_to_conversions(arrivals, [late, early])
        self.assertEqual(tied, {1, 2})
        self.assertEqual(unpaired, [])


class ActivationTests(TestCase):
    def setUp(self):
        cache.clear()

    def member(self, name, *, days_ago=1, country='BO'):
        from datetime import timedelta
        from django.utils import timezone

        return get_user_model().objects.create(
            username=name, firebase_uid=f'activation-{name}', country=country,
            onboarded_at=timezone.now() - timedelta(days=days_ago))

    def test_cohort_counts_a_deposit_that_never_converted_as_funded(self):
        from datetime import timedelta
        from django.utils import timezone
        from config import admin_dashboard_growth as growth

        funded, idle = self.member('funded'), self.member('idle', country='AR')
        venezuelan = self.member('venezuelan', country='VE')
        at = timezone.now() - timedelta(hours=3)
        with mock.patch('ramps.metrics.deposit_events', return_value=[(funded.pk, at), (venezuelan.pk, at)]):
            result = growth.activation(sections.Window.current())['activation']
        week = result['cohorts'][0]
        self.assertEqual((week['all']['signups'], week['all']['funded']), (3, 2))
        self.assertEqual(result['focus_countries'], ('BO', 'VE'))
        self.assertEqual([(r['signups'], r['funded']) for r in week['focus']], [(1, 1), (1, 1)])
        self.assertEqual((week['rest']['signups'], week['rest']['funded']), (1, 0))
        self.assertEqual(result['funded_30d'], 2)
        self.assertAlmostEqual(result['funded_pct'], 200 / 3)
        self.assertIsNotNone(idle)

    def test_retention_only_counts_days_the_table_can_measure(self):
        from datetime import date, timedelta
        from django.utils import timezone
        from config import admin_dashboard_growth as growth
        from users.activity_tracking import ACTIVITY_DAY_TZ
        from users.models_analytics import UserActivityDay

        back = self.member('back', days_ago=2)
        self.member('gone', days_ago=2)
        joined = timezone.localtime(back.onboarded_at, ACTIVITY_DAY_TZ).date()
        UserActivityDay.objects.create(user=back, day=joined + timedelta(days=1), first_seen_at=timezone.now())
        w = sections.Window.current()
        with mock.patch.object(growth, 'ACTIVITY_RELIABLE_SINCE', date(2000, 1, 1)):
            d1 = growth.retention(w)['retention']['d1']
        self.assertEqual((d1['back'], d1['eligible']), (1, 2))
        with mock.patch.object(growth, 'ACTIVITY_RELIABLE_SINCE', timezone.now().date() + timedelta(days=30)):
            self.assertEqual(growth.retention(w)['retention']['d1']['eligible'], 0)

    def test_one_unknown_part_makes_customer_assets_unknown(self):
        known = mock.Mock(circulating_cusd=Decimal('10'), circulating_cusd_plus=Decimal('5'))
        self.assertEqual(sections._customer_assets(known, known, {'value_usd': 2}), Decimal('17'))
        self.assertIsNone(sections._customer_assets(known, known, None))
        blind = mock.Mock(circulating_cusd=None, circulating_cusd_plus=Decimal('5'))
        self.assertIsNone(sections._customer_assets(blind, known, {'value_usd': 2}))

    def test_chart_marks_the_day_activity_became_reliable(self):
        from datetime import date

        rows = [{'date': date(2026, 10, 28), 'dau': 1, 'wau': 1, 'mau': 1},
                {'date': date(2026, 10, 29), 'dau': 1, 'wau': 1, 'mau': 1}]
        self.assertEqual([r['reliable'] for r in sections.trend_chart(rows)], [False, True])

    def test_signup_completion_follows_one_cohort(self):
        from datetime import timedelta
        from django.utils import timezone

        old = self.member('old-account', days_ago=1)
        User = get_user_model()
        User.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=60))
        User.objects.create(username='started', firebase_uid='activation-started')
        context = sections.users_core(sections.Window.current())
        # The old account finishing now is a signup but not this cohort's rate.
        self.assertEqual(context['new_users_last_7_days'], 1)
        self.assertEqual(context['finished_signups_last_7_days'], 0)
        self.assertEqual(context['signup_completion_last_7_days'], 0)


    def test_journey_rails_need_the_infinia_view_permission(self):
        from config import admin_dashboard_growth as growth
        from payment_accounts.models import InfiniaJourney

        allowed = mock.Mock(user=mock.Mock(has_perm=lambda perm: True))
        denied = mock.Mock(user=mock.Mock(has_perm=lambda perm: False))
        with mock.patch.object(InfiniaJourney, 'objects') as journeys:
            growth.deposit_health(sections.Window.current(), denied)
            journeys.filter.assert_not_called()
            journeys.filter.return_value.order_by.return_value.aggregate.return_value = {
                'total': 0, 'completed': 0, 'failed': 0}
            growth.deposit_health(sections.Window.current(), allowed)
            journeys.filter.assert_called()

    def test_retention_activity_counts_only_real_members(self):
        from django.utils import timezone
        from config import admin_dashboard_growth as growth
        from users.activity_tracking import ACTIVITY_DAY_TZ
        from users.models_analytics import UserActivityDay

        real, robot = self.member('real-one'), self.member('robot-one')
        get_user_model().objects.filter(pk=robot.pk).update(is_platform_test_account=True)
        today = timezone.localtime(timezone.now(), ACTIVITY_DAY_TZ).date()
        for user in (real, robot):
            UserActivityDay.objects.create(user=user, day=today, first_seen_at=timezone.now())
        self.assertEqual(growth.retention(sections.Window.current())['retention']['active_7d'], 1)


class SmartAccountSectionTests(TestCase):
    """Cuenta inteligente on its own tab: empty, populated, linked."""

    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_superuser(
            username='smart-dash-admin', email='smart-dash@example.test', password=None)
        self.admin.is_verified = lambda: True
        self._addr = iter(range(1, 10_000))
        from config import admin_dashboard_smart_account as section
        self.real_snapshot = section._chain_snapshot
        self.snapshot = dict(SMART_SNAPSHOT)
        patcher = mock.patch('config.admin_dashboard_smart_account._chain_snapshot',
                             side_effect=lambda use_cache=True: dict(self.snapshot))
        self.chain_snapshot = patcher.start()
        self.addCleanup(patcher.stop)

    def address(self):
        return '0x' + format(next(self._addr), '040x')

    def page(self, name='dash_cuenta'):
        request = RequestFactory().get(reverse(f'confio_admin:{name}'))
        request.user = self.admin
        request.session = SessionStore()
        view = next(u.callback for u in confio_admin_site.get_urls() if getattr(u, 'name', None) == name)
        response = view(request)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_tab_follows_comprar_and_community_no_longer_shows_it(self):
        keys = [key for key, *_ in confio_admin_site.DASH_PAGES]
        self.assertEqual(keys.index('cuenta'), keys.index('comprar') + 1)
        tabs = confio_admin_site._dash_tabs()
        self.assertIn(('cuenta', 'Cuenta inteligente'), [(t['key'], t['label']) for t in tabs])
        community = next(p for p in confio_admin_site.DASH_PAGES if p[0] == 'community')
        self.assertFalse([p for p in community[3] if 'smart_account' in p or 'cuenta' in p])
        self.assertFalse([t for t in community[4].get('tools', ()) if t[1].startswith('smart_account_')])
        with chain_reads():
            html = self.page('dash_community')
        self.assertNotIn('Subscribe funnel', html)
        self.assertNotIn('Relay transactions', html)
        self.assertNotIn('smartaccount', html)
        self.assertIn(reverse('confio_admin:dash_cuenta'), html)

    def open_link(self, url):
        """A changelist link resolves and its filters are valid (an invalid
        filter redirects to ?e=1 instead of listing)."""
        from urllib.parse import parse_qsl, urlsplit
        from django.urls import resolve

        parts = urlsplit(url)
        request = RequestFactory().get(parts.path, dict(parse_qsl(parts.query)))
        request.user = self.admin
        request.session = SessionStore()
        match = resolve(parts.path)
        return match.func(request, *match.args, **match.kwargs)

    def member(self, name):
        from users.models import Account

        user = get_user_model().objects.create(username=name, firebase_uid=f'smart-dash-{name}')
        Account.objects.create(user=user, account_type='personal', account_index=0, bsc_address=self.address())
        return user

    def smart(self, user, status='active', plan='annual', billing='current', **fields):
        from users.models import Account
        from smart_account.models import SmartAccount

        contract = self.address()
        row = Account.objects.create(user=user, account_type='smart', account_index=0, bsc_address=contract)
        return SmartAccount.objects.create(
            owner_user=user, owner_account=Account.objects.get(user=user, account_type='personal'), account=row,
            contract_address=contract, status=status, billing_status=billing,
            plan='' if status == 'inherited' else plan, **fields)

    def event(self, account, name, *, applied=True, minutes_ago=0, **args):
        from smart_account.models import SmartAccountEvent

        now = timezone.now()
        event = SmartAccountEvent.objects.create(
            smart_account=account, address=account.contract_address, tx_hash='0x' + format(next(self._addr), '064x'),
            log_index=0, name=name, args=args, block_number=next(self._addr),
            block_time=now - timezone.timedelta(minutes=minutes_ago), applied_at=now if applied else None)
        SmartAccountEvent.objects.filter(pk=event.pk).update(created_at=now - timezone.timedelta(minutes=minutes_ago))
        return event

    def test_feature_off_and_empty_tables_render(self):
        from config.admin_dashboard_smart_account import smart_account

        with self.settings(SMART_ACCOUNT_ENABLED=False, SMART_ACCOUNT_FACTORY_ADDRESS='',
                           SMART_ACCOUNT_PAYOUT_RAILS='', SMART_ACCOUNT_PAYOUT_ADAPTER_VERIFIED=False):
            data = smart_account(sections.Window.current())['smart_account']
            html = self.page()
        self.assertFalse(data['feature']['enabled'])
        self.assertEqual(data['accounts']['subscribers'], 0)
        self.assertEqual(data['revenue']['window']['usd'], Decimal('0'))
        self.assertEqual(data['revenue']['all']['usd'], Decimal('0'))
        self.assertEqual(data['recurring']['mrr'], Decimal('0'))
        self.assertEqual(data['money']['total'], Decimal('0'))
        self.assertEqual(data['attention'], [])
        self.assertFalse(data['ops']['needs_action'])
        self.assertIsNone(data['ops']['oldest_unapplied'])
        self.assertEqual(data['beneficiaries']['claims']['list'], [])
        self.assertIn('Cuenta inteligente', html)
        self.assertIn('Factory not set', html)
        self.assertIn('No payout rail offered', html)
        self.assertIn('never scanned', html)
        self.assertIn('Subscribe funnel', html)
        self.assertIn('Nothing to act on', html)
        self.assertIn('No claim is running', html)
        self.assertIn('No payout yet', html)
        # Every admin list the tab links to exists.
        links = [link['url'] for group in data['tools'] for link in group['links']]
        self.assertGreaterEqual(len(links), 15)
        self.assertNotIn(None, links)

    def test_card_pulls_and_spenders_are_counted(self):
        from config.admin_dashboard_smart_account import smart_account
        from smart_account.models import SmartAccountCardPause, SmartAccountCardPull, SmartAccountCardSpender

        user = self.member('card-owner')
        account = self.smart(user)
        now = timezone.now()
        SmartAccountCardSpender.objects.create(address=self.address(), allowed=True, label='Tarjeta')
        SmartAccountCardSpender.objects.create(address=self.address(), allowed=False)
        SmartAccountCardPause.objects.create(pk=1, paused=True)
        event = self.event(account, 'CardPulled')
        SmartAccountCardPull.objects.create(
            smart_account=account, event=event, onchain_rule_id=0, spender=self.address(),
            usdt_out_wei=str(991 * 10 ** 16), usd_spent=Decimal('10'), tx_hash=event.tx_hash,
            block_number=event.block_number, pulled_at=now)
        data = smart_account(sections.Window.current())['smart_account']
        html = self.page()
        cards = data['automation']['cards']
        self.assertEqual((cards['pulls'], cards['pulls_usd'], cards['spenders_allowed'], cards['paused']),
                         (1, Decimal('10'), 1, True))
        self.assertIn('Card allowance', [r['label'] for r in data['automation']['rules']])
        self.assertEqual((cards['pulls_30'], cards['spenders_removed']), (1, 1))
        self.assertIn('Pulls, 7 days', html)
        self.assertIn('Cards paused', html)

    def test_a_failed_build_renders_as_unavailable(self):
        with mock.patch('config.admin_dashboard_smart_account._build', side_effect=RuntimeError('db')):
            html = self.page()
        self.assertIn('Cuenta inteligente figures are unavailable', html)

    def test_populated_section_counts_and_links(self):
        from config.admin_dashboard_smart_account import smart_account
        from smart_account.models import (
            SmartAccountBeneficiary, SmartAccountCharge, SmartAccountClaim, SmartAccountForcedSale,
            SmartAccountRelayTx, SmartAccountRule, SmartAccountRuleRun)

        now = timezone.now()
        ana, ben, cai, dan = (self.member(n) for n in ('ana', 'ben', 'cai', 'dan'))
        annual = self.smart(ana)
        monthly = self.smart(ben, status='cancel_pending', plan='monthly', billing='notice')
        self.smart(cai, status='expired')
        self.smart(dan, status='inherited')
        subscribed = self.event(annual, 'Subscribed')
        self.event(monthly, 'SubscriptionCancelled')
        fee = self.event(monthly, 'FeeCollected')
        SmartAccountCharge.objects.create(
            smart_account=annual, event=subscribed, plan='annual', period_start=now, period_end=now,
            fee_usd=Decimal('149.99'), paid_with='cusd', tx_hash=subscribed.tx_hash, charged_at=now)
        SmartAccountCharge.objects.create(
            smart_account=monthly, event=fee, plan='monthly', period_start=now, period_end=now,
            fee_usd=Decimal('14.99'), paid_with='sale', tx_hash=fee.tx_hash,
            charged_at=now - timezone.timedelta(days=20))
        SmartAccountForcedSale.objects.create(smart_account=monthly, period_end=now, status='succeeded',
                                              dollars_out=str(1499 * 10 ** 16))
        SmartAccountForcedSale.objects.create(smart_account=annual, period_end=now, status='failed')
        rule = SmartAccountRule.objects.create(smart_account=annual, kind='send', token_in=self.address(),
                                               amount=Decimal('10'), frequency='weekly', active=True, state='onchain')
        SmartAccountRule.objects.create(smart_account=annual, kind='buy', token_in=self.address(),
                                        amount=Decimal('5'), frequency='daily', active=False, state='cancelled')
        for hours, status, error in ((1, 'ok', ''), (2, 'skipped', 'insufficient_balance'),
                                     (3, 'skipped', 'insufficient_balance'), (4, 'failed', 'transaction dropped')):
            SmartAccountRuleRun.objects.create(rule=rule, scheduled_for=now - timezone.timedelta(hours=hours),
                                               status=status, error=error)
        designation = SmartAccountBeneficiary.objects.create(
            smart_account=annual, beneficiary_user=ben, beneficiary_address=self.address(),
            challenge_window_seconds=86400, state='active')
        SmartAccountBeneficiary.objects.create(
            smart_account=monthly, beneficiary_user=ana, beneficiary_address=self.address(),
            challenge_window_seconds=86400, state='pending_acceptance')
        soon = now + timezone.timedelta(days=3)
        SmartAccountClaim.objects.create(beneficiary_row=designation, initiated_at=now, executable_at=soon,
                                         initiated_tx='0x01')
        SmartAccountClaim.objects.create(beneficiary_row=designation, initiated_at=now,
                                         executable_at=now - timezone.timedelta(hours=1), initiated_tx='0x02')
        SmartAccountClaim.objects.create(beneficiary_row=designation, initiated_at=now, executable_at=now,
                                         initiated_tx='0x03', state='cancelled', cancelled_at=now)
        stuck = SmartAccountRelayTx.objects.create(smart_account=annual, kind='collect', source_id='p1',
                                                   calldata='0x', signed_tx_hash='0xaa', status='sent')
        SmartAccountRelayTx.objects.filter(pk=stuck.pk).update(created_at=now - timezone.timedelta(minutes=40))
        SmartAccountRelayTx.objects.create(smart_account=annual, kind='collect', source_id='p2',
                                           calldata='0x', signed_tx_hash='0xbb', status='dropped')
        SmartAccountRelayTx.objects.create(smart_account=annual, kind='collect', source_id='p3',
                                           calldata='0x', signed_tx_hash='0xcc', status='sent')  # fresh
        self.event(monthly, 'Withdrawn', applied=False, minutes_ago=90)
        self.event(monthly, 'Traded', applied=False, minutes_ago=5)

        with self.settings(SMART_ACCOUNT_ENABLED=True, SMART_ACCOUNT_FACTORY_ADDRESS='0x' + 'fa' * 20,
                           SMART_ACCOUNT_BENEFICIARY_ENABLED=True, SMART_ACCOUNT_PAYOUT_RAILS='bogus_rail',
                           SMART_ACCOUNT_PAYOUT_ADAPTER_VERIFIED=False, SMART_ACCOUNT_ALLOWED_USER_IDS='1,2'):
            data = smart_account(sections.Window.current())['smart_account']
            html = self.page()

        accounts = data['accounts']
        self.assertEqual({r['label']: r['n'] for r in accounts['rows']}['Active'], 1)
        self.assertEqual(accounts['own'], 3)
        self.assertEqual(accounts['subscribers'], 2)
        self.assertEqual({r['label']: r['n'] for r in accounts['plans']}, {'Annual': 1, 'Monthly': 1})
        self.assertEqual({r['label']: r['n'] for r in accounts['billing']}['Notice running'], 1)
        self.assertEqual((accounts['new_subscriptions'], accounts['cancellations']), (1, 1))
        revenue = data['revenue']
        self.assertEqual((revenue['window']['n'], revenue['window']['usd']), (1, Decimal('149.99')))
        self.assertEqual((revenue['rolling_30']['n'], revenue['rolling_30']['usd']), (2, Decimal('164.98')))
        by_paid = {r['label']: (r['window']['n'], r['rolling_30']['n']) for r in revenue['paid_with']}
        self.assertEqual(by_paid['cUSD'], (1, 1))
        self.assertEqual(by_paid['Paid by forced sale'], (0, 1))
        forced = revenue['forced']
        self.assertEqual((forced['n'], forced['succeeded'], forced['failed'], forced['dollars']),
                         (2, 1, 1, Decimal('14.99')))
        automation = data['automation']
        self.assertEqual(automation['rules_total'], 1)
        self.assertEqual({r['label']: r['n'] for r in automation['runs']},
                         {'Pending': 0, 'Sent': 0, 'Executed': 1, 'Skipped': 2, 'Failed': 1})
        self.assertEqual(automation['skip_reasons'], [('insufficient_balance', 2)])
        self.assertEqual(automation['fail_reasons'], [('transaction dropped', 1)])
        beneficiaries = data['beneficiaries']
        self.assertEqual({r['label']: r['n'] for r in beneficiaries['rows']}['Accepted'], 1)
        claims = beneficiaries['claims']
        self.assertEqual((claims['waiting'], claims['executable'], claims['cancelled'], claims['executed']),
                         (1, 1, 1, 0))
        self.assertEqual(claims['soonest'], soon)
        ops = data['ops']
        self.assertEqual((ops['stuck_relay'], ops['bad_relay'], ops['unapplied'], ops['unapplied_old']),
                         (1, 1, 2, 1))
        self.assertEqual(ops['blocked_accounts'], 1)
        self.assertGreaterEqual(ops['oldest_unapplied_minutes'], 89)
        self.assertEqual(ops['failed_sales'], 1)
        self.assertTrue(ops['needs_action'])
        feature = data['feature']
        self.assertEqual((feature['enabled'], feature['canary'], feature['rails_offered']), (True, 2, []))
        self.assertEqual(feature['rails_configured'], ['bogus_rail'])
        self.assertIn('Not final after 15 min', html)
        self.assertIn('Claims to watch', html)
        self.assertIn('executable now', html)
        self.assertEqual([c['executable'] for c in claims['list']], [True, False])
        self.assertEqual(claims['pending'], 2)
        self.assertEqual([i['title'] for i in data['attention'] if i['level'] == 'critical'],
                         ['Relay transactions not final', 'Chain events not applied', 'Forced sales failed'])
        self.assertEqual(revenue['all']['usd'], Decimal('164.98'))
        self.assertEqual({r['label']: r['all']['n'] for r in revenue['plans']}, {'Annual': 1, 'Monthly': 1})
        self.assertEqual((forced['all_n'], forced['all_failed']), (2, 1))
        self.assertEqual({r['key']: r['all'] for r in ops['relay_rows']}['dropped'], 1)
        self.assertGreaterEqual(ops['oldest_open_relay_minutes'], 39)
        # Only the renewing (active) annual subscriber recurs, at the price
        # the settings carry when the factory price is unread.
        from smart_account.offer import settings_price
        self.assertEqual(data['recurring']['mrr'], (Decimal(settings_price('annual')) / 12).quantize(Decimal('0.01')))
        self.assertEqual(data['recurring']['price_source'], 'settings')
        self.assertEqual(data['recurring']['renewing'], 1)

        urls = [r['url'] for group in (accounts['rows'], accounts['plans'], accounts['billing'],
                                       revenue['paid_with'], automation['rules'], automation['runs'],
                                       beneficiaries['rows']) for r in group]
        urls += [accounts['all_url'], accounts['events_url'], revenue['window']['url'], forced['url'],
                 forced['failed_url'], claims['pending_url'], claims['cancelled_url'], claims['executed_url'],
                 ops['stuck_relay_url'], ops['bad_relay_url'], ops['unapplied_url']]
        self.assertNotIn(None, urls)
        for url in urls:
            with self.subTest(url=url):
                response = self.open_link(url)
                self.assertEqual(response.status_code, 200)
        # The filtered lists hold the rows the counts describe.
        response = self.open_link(ops['stuck_relay_url'])
        self.assertEqual(response.context_data['cl'].result_count, 1)
        response = self.open_link(ops['unapplied_url'])
        self.assertEqual(response.context_data['cl'].result_count, 2)

    def test_funnel_counts_people_per_stage_without_preview_users(self):
        from config import admin_dashboard_growth as growth
        from users.models_analytics import FunnelEvent

        real, staff = self.member('real'), self.member('staff')
        for user, stage, plan in ((real, 'subscribe_opened', ''), (real, 'subscribe_opened', ''),
                                  (real, 'subscribed', 'annual'), (staff, 'subscribed', 'monthly')):
            FunnelEvent.objects.create(event_name='smart_account_funnel', user=user,
                                       properties={'stage': stage, 'plan': plan})
        old = FunnelEvent.objects.create(event_name='smart_account_funnel', user=real,
                                         properties={'stage': 'cancelled', 'plan': 'annual'})
        FunnelEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - timezone.timedelta(days=40))
        from config.admin_dashboard_smart_account import smart_account

        with self.settings(PAID_OFFER_PREVIEW_USER_IDS=str(staff.pk)):
            rows = {r['stage']: r for r in smart_account(sections.Window.current())['smart_account']['funnel']}
        self.assertEqual([r for r in rows], [key for key, _label in growth.SMART_FUNNEL_STAGES])
        self.assertEqual(rows['subscribe_opened']['people'], 1)
        self.assertEqual((rows['subscribed']['people'], rows['subscribed']['annual'],
                          rows['subscribed']['monthly']), (1, 1, 0))
        self.assertEqual(rows['cancelled']['people'], 0)

    def seed_everything(self):
        """Every table the tab reads, with something in it."""
        from blockchain.models import Balance, StockHoldings
        from inbox.models import SupportConversation, SupportMessage
        from smart_account.models import (
            SmartAccountBeneficiary, SmartAccountCharge, SmartAccountClaim, SmartAccountForcedSale,
            SmartAccountForcedSaleLeg, SmartAccountPagoMovilDestination, SmartAccountPayout,
            SmartAccountPreparedAction, SmartAccountRelayTx, SmartAccountRule, SmartAccountRuleRun,
            SmartAccountScanCursor, SmartAccountStandingAuthorization, SmartAccountWatch)
        from users.models import Account

        now = timezone.now()
        ana, ben, cai, dan, eva = (self.member(n) for n in ('ana', 'ben', 'cai', 'dan', 'eva'))
        annual = self.smart(ana, subscription_epoch=1)
        monthly = self.smart(ben, plan='monthly', subscription_epoch=2, last_due_notice_at=now)
        cancelling = self.smart(cai, status='cancel_pending', billing='sale_allowed', subscription_epoch=1)
        self.smart(dan, status='inherited', inherited_from_user=eva, inherited_at=now)
        self.smart(eva, subscription_epoch=1)
        for account, plan, fee, days in ((annual, 'annual', '149.99', 1), (monthly, 'monthly', '14.99', 2),
                                         (monthly, 'monthly', '14.99', 33)):
            event = self.event(account, 'FeeCollected')
            SmartAccountCharge.objects.create(
                smart_account=account, event=event, plan=plan, period_start=now, period_end=now, fee_usd=Decimal(fee),
                paid_with='cusd', tx_hash=event.tx_hash, charged_at=now - timezone.timedelta(days=days))
        sale = SmartAccountForcedSale.objects.create(smart_account=cancelling, period_end=now, status='failed',
                                                     attempts=2, last_error='quote expired\ntrace')
        SmartAccountForcedSaleLeg.objects.create(forced_sale=sale, position=0, asset=self.address(), amount_in='1')
        rule = SmartAccountRule.objects.create(smart_account=monthly, kind='payout', token_in=self.address(),
                                               payout_rail='ve_pagomovil', amount=Decimal('20'), frequency='monthly',
                                               active=True, state='onchain')
        runs = [SmartAccountRuleRun.objects.create(rule=rule, scheduled_for=now - timezone.timedelta(hours=h),
                                                   status=s) for h, s in ((1, 'ok'), (2, 'ok'), (3, 'skipped'))]
        for run, status in zip(runs, ('paid', 'review')):
            SmartAccountPayout.objects.create(rule_run=run, provider='pagoasap', rail='ve_pagomovil', status=status,
                                              fiat_amount=Decimal('9000'), fiat_currency='VES')
        destination = SmartAccountPagoMovilDestination.objects.create(
            user=ben, phone='584121234567', bank_code='0102', id_number='V12345678', holder_name='Ben', label='Ben')
        SmartAccountStandingAuthorization.objects.create(
            kind='payout', user=ben, rail='ve_pagomovil', amount_usd=Decimal('20'), frequency='monthly',
            binding_hash='0' * 64, pagomovil_destination=destination)
        designation = SmartAccountBeneficiary.objects.create(
            smart_account=annual, beneficiary_user=ben, beneficiary_address=self.address(),
            challenge_window_seconds=86400 * 90, state='active')
        SmartAccountClaim.objects.create(beneficiary_row=designation, initiated_at=now - timezone.timedelta(days=80),
                                         executable_at=now + timezone.timedelta(days=10), initiated_tx='0x10',
                                         owner_notices_sent=3)
        for n, status in enumerate(('confirmed', 'confirmed', 'reverted', 'sent')):
            SmartAccountRelayTx.objects.create(smart_account=annual, kind='collect', source_id=f's{n}', calldata='0x',
                                               signed_tx_hash=f'0x{n:064x}', status=status)
        SmartAccountScanCursor.objects.create(key='events', block_number=1_000)
        SmartAccountWatch.objects.create(smart_account=annual, user=ana, kind='asset_price_drop_pct',
                                         asset_key='stock:TSLAon', threshold=Decimal('5'), last_triggered_at=now,
                                         action={'kind': 'buy', 'asset_key': 'stock:TSLAon', 'amount_usd': '50.00'})
        personal = Account.objects.get(user=ana, account_type='personal')
        conversation = SupportConversation.objects.create(user=ana, account=personal)
        proposal = SupportMessage.objects.create(conversation=conversation, sender_type='SYSTEM', body='¿Compro?',
                                                 metadata={'rule_proposal': {'steps': []}})
        SupportMessage.objects.create(conversation=conversation, sender_type='SYSTEM', body='Tu mes',
                                      metadata={'notice': f'smart_account_monthly_review:{annual.pk}:2026-10'})
        SmartAccountPreparedAction.objects.create(
            request_id='r1', user=ana, signer_address=self.address(), target_address=annual.contract_address,
            smart_account=annual, kind='smart_rule', calls=[], calls_hash='h', consumed=True,
            payload={'proposal': {'message_id': str(proposal.pk), 'step': 0}},
            expires_at=now + timezone.timedelta(hours=1))
        for account, token, amount in ((annual, 'CUSD_BSC', '100'), (monthly, 'USDT_BSC', '25.5'),
                                       (monthly, 'CUSD_PLUS', '10')):
            Balance.objects.create(account=account.account, token=token, amount=Decimal(amount),
                                   address=account.contract_address)
        StockHoldings.objects.create(bsc_address=annual.contract_address, account=annual.account,
                                     held={'TSLAon': '1'}, scanned_at=now)
        return {'annual': annual, 'monthly': monthly}

    def test_every_block_counts_from_the_mirror(self):
        from config.admin_dashboard_smart_account import smart_account

        self.seed_everything()
        self.snapshot.update(source='chain', head_block=1_250, implementation='0x' + 'ab' * 20,
                             sponsor_bnb=Decimal('0.5'), prices={'monthly': Decimal('15'), 'annual': Decimal('120')})
        plus = dataclasses.replace(UNAVAILABLE_PLUS, p_plus=Decimal('1.05'), source='chain')
        with chain_reads(plus=plus), mock.patch('config.admin_dashboard_smart_account._chain_snapshot',
                                                return_value=dict(self.snapshot)), self.settings(
                SMART_ACCOUNT_ENABLED=True, SMART_ACCOUNT_FACTORY_ADDRESS='0x' + 'fa' * 20,
                SMART_ACCOUNT_PAYOUT_RAILS='ve_pagomovil', SMART_ACCOUNT_CARD_RULES_ENABLED=True):
            data = smart_account(sections.Window.current())['smart_account']
            html = self.page()

        # Three renewing subscribers at the factory price: 15 + 2 x 120 / 12.
        self.assertEqual(data['recurring']['mrr'], Decimal('35.00'))
        self.assertEqual(data['recurring']['arr'], Decimal('420.00'))
        self.assertEqual(data['recurring']['price_source'], 'factory')
        self.assertEqual(data['accounts']['subscribers'], 4)
        self.assertEqual({r['label']: r['n'] for r in data['accounts']['epochs']},
                         {'Never subscribed (epoch 0)': 1, 'First subscription (epoch 1)': 3,
                          'Subscribed again (epoch 2+)': 1})
        self.assertEqual(data['accounts']['later_generation'], 1)
        revenue = data['revenue']
        self.assertEqual((revenue['window']['usd'], revenue['all']['usd']), (Decimal('164.98'), Decimal('179.97')))
        self.assertEqual((revenue['forced']['all_failed'], revenue['forced']['all_legs']), (1, 1))
        self.assertEqual(revenue['forced']['fail_reasons'], [('quote expired', 1)])
        self.assertEqual((revenue['notices']['due_reminders'], revenue['notices']['sale_allowed']), (1, 1))
        money = data['money']
        self.assertEqual(money['dollars'], Decimal('125.5'))
        self.assertEqual(money['total'], Decimal('136.0'))
        self.assertEqual(money['stock_accounts'], 1)
        au = data['automation']
        payout = au['payouts'][0]
        self.assertEqual(payout['label'], 'Pago Móvil (Pago ASAP)')
        self.assertEqual(payout['total'], 2)
        self.assertEqual(au['payouts_review'], 1)
        self.assertEqual({r['label']: r['n'] for r in au['authorizations']}['Bank payout'], 1)
        self.assertEqual(au['pagomovil_destinations'], 1)
        self.assertEqual({r['label']: r['cells'] for r in au['run_kinds']}['Bank payout'], [0, 0, 2, 1, 0])
        claims = data['beneficiaries']['claims']
        self.assertEqual((claims['waiting'], claims['list'][0]['owner_notices']), (1, 3))
        self.assertIsNotNone(claims['list'][0]['url'])
        ops = data['ops']
        self.assertEqual((ops['lag_blocks'], ops['sponsor_bnb']), (250, Decimal('0.5')))
        ia = data['ia']
        self.assertEqual((ia['window']['made'], ia['window']['accepted'], ia['window']['people']), (1, 1, 1))
        self.assertEqual((ia['notes_all'], ia['watches_active'], ia['watches_with_action'],
                          ia['watches_triggered']), (1, 1, 1, 1))
        titles = [i['title'] for i in data['attention']]
        self.assertIn('Payouts in review', titles)
        self.assertIn('Accounts where a forced sale is allowed', titles)
        self.assertIn('Forced sales failed', titles)
        contracts = {c['label']: c for c in data['contracts']}
        self.assertTrue(contracts['Factory (proxy)']['url'].endswith('0x' + 'fa' * 20))
        self.assertEqual(contracts['Factory implementation']['address'], '0x' + 'ab' * 20)
        self.assertEqual({f['setting']: f['state'] for f in data['flags']}['SMART_ACCOUNT_CARD_RULES_ENABLED'], 'on')
        for text in ('$35.00', 'Pago Móvil (Pago ASAP)', '0.5000 BNB', '250 blocks', 'quote expired', 'Claims to watch'):
            self.assertIn(text, html)

    def test_chain_snapshot_reads_once_and_marks_failures_unknown(self):
        from config import admin_dashboard_smart_account as section

        self.chain_snapshot.side_effect = None
        self.chain_snapshot.return_value = {'source': 'chain', 'head_block': 7, 'prices': None}
        w = sections.Window.current()
        section.chain_snapshot(w)
        section.chain_snapshot(sections.Window.current())
        self.assertEqual(self.chain_snapshot.call_count, 1)
        section.chain_snapshot(sections.Window.current(), refresh=True)
        self.assertEqual(self.chain_snapshot.call_count, 2)

    def test_snapshot_reads_each_fact_alone_and_never_without_a_factory(self):
        factory = '0x' + 'fa' * 20
        with mock.patch('smart_account.chain.rpc') as rpc, self.settings(SMART_ACCOUNT_FACTORY_ADDRESS=''):
            self.assertEqual(self.real_snapshot()['source'], 'unconfigured')
        rpc.assert_not_called()

        def rpc_answer(method, params):
            if method == 'eth_getStorageAt':
                return '0x' + '0' * 24 + 'ab' * 20
            if method == 'eth_getBalance':
                return hex(5 * 10 ** 17)
            raise RuntimeError('node down')

        with mock.patch('smart_account.chain.rpc', side_effect=rpc_answer), \
                mock.patch('smart_account.chain.eth_call', side_effect=RuntimeError('revert')), \
                mock.patch('smart_account.offer.factory_prices', return_value=None), \
                self.settings(SMART_ACCOUNT_FACTORY_ADDRESS=factory, BSC_SPONSOR_ADDRESS='0x' + '5b' * 20):
            snap = self.real_snapshot()
        self.assertEqual(snap['source'], 'chain')
        self.assertIsNone(snap['head_block'])
        self.assertIsNone(snap['account_implementation'])
        self.assertEqual(snap['implementation'], '0x' + 'ab' * 20)
        self.assertEqual(snap['sponsor_bnb'], Decimal('0.5'))

        with mock.patch('smart_account.chain.rpc', side_effect=RuntimeError('node down')), \
                mock.patch('smart_account.chain.eth_call', side_effect=RuntimeError('node down')), \
                mock.patch('smart_account.offer.factory_prices', return_value=None), \
                self.settings(SMART_ACCOUNT_FACTORY_ADDRESS=factory, BSC_SPONSOR_ADDRESS=''):
            self.assertEqual(self.real_snapshot()['source'], 'unavailable')

    # ── free, by invitation ──────────────────────────────────────────────

    def joined(self, name, *, hours_ago):
        user = self.member(name)
        get_user_model().objects.filter(pk=user.pk).update(
            date_joined=timezone.now() - timezone.timedelta(hours=hours_ago))
        user.refresh_from_db()
        return user

    def test_free_mode_leads_with_invitations_and_use(self):
        from blockchain.models import Balance
        from config.admin_dashboard_smart_account import smart_account
        from smart_account.models import SmartAccountInvitation, SmartAccountRule

        launch = timezone.now() - timezone.timedelta(hours=2)
        ana = self.joined('ana', hours_ago=48)          # existing: no invitation needed
        self.joined('old', hours_ago=72)                # existing, never opened
        bea, cai, dan = (self.joined(n, hours_ago=1) for n in ('bea', 'cai', 'dan'))
        ana_account, bea_account = self.smart(ana), self.smart(bea)
        self.smart(dan)                                  # opened on the factory, never invited
        for account in (ana_account, bea_account):
            self.event(account, 'Subscribed', minutes_ago=30)
        SmartAccountInvitation.objects.create(invitee=bea, inviter=ana, status='used', source='send',
                                              used_at=timezone.now())
        SmartAccountInvitation.objects.create(invitee=cai, inviter=ana, status='pending', source='chosen',
                                              reserved_until=timezone.now() + timezone.timedelta(minutes=30))
        # Named by a newcomer who was never let in herself: she has none to give.
        SmartAccountInvitation.objects.create(invitee=self.joined('fio', hours_ago=1),
                                              inviter=self.joined('eve', hours_ago=1), status='pending')
        # Named, reservation over: holds nothing.
        SmartAccountInvitation.objects.create(invitee=dan, inviter=self.joined('old2', hours_ago=90),
                                              status='pending', source='referral',
                                              reserved_until=timezone.now() - timezone.timedelta(hours=1))
        Balance.objects.create(account=ana_account.account, token='CUSD_BSC', amount=Decimal('25'))
        SmartAccountRule.objects.create(smart_account=ana_account, kind='buy', token_in=self.address(),
                                        amount=Decimal('5'), frequency='weekly', active=True)

        with self.settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=launch.isoformat(), SMART_ACCOUNT_INVITES_PER_PERSON=10):
            data = smart_account(sections.Window.current())['smart_account']
            html = self.page()
        inv, usage = data['invites'], data['usage']
        self.assertTrue(inv['free'])
        self.assertEqual((inv['open_existing'], inv['open_invited'], inv['not_allowed']), (1, 1, 1))
        self.assertEqual((inv['used'], inv['used_window'], inv['pending'], inv['reserved']), (1, 1, 3, 1))
        self.assertEqual((inv['inviters'], inv['inviters_full'], inv['opened_since']), (1, 0, 2))
        self.assertEqual(inv['newcomers_named'], 4)
        self.assertGreaterEqual(inv['existing'], 2)
        self.assertEqual({r['label']: (r['used'], r['all']) for r in inv['sources']},
                         {'Their referrer': (0, 2), 'Sent them money': (1, 1), 'Typed an @usuario': (0, 1)})
        # The reserved opening holds one of ana's ten, like the used one.
        self.assertEqual([(r['username'], r['used'], r['held'], r['pending'], r['left']) for r in inv['top']],
                         [('ana', 1, 1, 0, 8), ('eve', 0, 0, 1, 0), ('old2', 0, 0, 1, 10)])
        self.assertEqual([r['can_invite'] for r in inv['top']], [True, False, True])
        self.assertIn('cannot invite', html)
        self.assertEqual(self.open_link(inv['not_allowed_url']).context_data['cl'].result_count, 1)
        self.assertEqual((usage['open'], usage['funded'], usage['ruled'], usage['in_use'], usage['idle']),
                         (3, 1, 1, 1, 2))
        self.assertIn('Accounts open without an invitation', [i['title'] for i in data['attention']])
        self.assertFalse(data['paid_live'])
        self.assertEqual({r['stage']: r['label'] for r in data['funnel']}['subscribed'], 'Account opened')
        for text in ('Free, by invitation since', 'Accounts open', 'Invitations used', 'Accounts in use',
                     'Who can open', 'Opening funnel', 'What open accounts are used for', 'Paid plan history',
                     '@ana'):
            self.assertIn(text, html)
        for text in ('MRR at current prices', 'Subscribe funnel', 'Fees collected, 7 days'):
            self.assertNotIn(text, html)
        for url in [inv['url'], inv['used_url'], inv['pending_url'], inv['top'][0]['url']] + [
                r['url'] for r in inv['sources']]:
            with self.subTest(url=url):
                self.assertEqual(self.open_link(url).status_code, 200)
        self.assertEqual(self.open_link(inv['top'][0]['url']).context_data['cl'].result_count, 2)
        self.assertEqual(self.open_link(inv['sources'][1]['url']).context_data['cl'].result_count, 1)

    def test_paid_mode_keeps_the_subscription_page(self):
        from config.admin_dashboard_smart_account import smart_account

        with self.settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=''):
            data = smart_account(sections.Window.current())['smart_account']
            html = self.page()
        self.assertFalse(data['invites']['on'])
        self.assertIsNone(data['invites']['existing'])
        for text in ('Subscribers', 'MRR at current prices', 'Subscribe funnel', 'Paid plan (invitation gate off)'):
            self.assertIn(text, html)
        self.assertNotIn('Paid plan history', html)
        self.assertNotIn('Who can open', html)

    def test_price_and_launch_time_mismatches_are_flagged(self):
        from config.admin_dashboard_smart_account import smart_account

        def titles(launch, prices):
            self.snapshot = {**SMART_SNAPSHOT, 'source': 'chain', 'prices': prices}
            cache.clear()
            with self.settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=launch):
                data = smart_account(sections.Window.current(), refresh=True)['smart_account']
            return [i['title'] for i in data['attention']]

        launch = (timezone.now() - timezone.timedelta(hours=1)).isoformat()
        zero = {'monthly': Decimal('0'), 'annual': Decimal('0')}
        paid = {'monthly': Decimal('14.99'), 'annual': Decimal('149.99')}
        self.assertIn('Factory price above zero while the account is free', titles(launch, paid))
        self.assertNotIn('Factory price above zero while the account is free', titles(launch, zero))
        self.assertIn('Factory price is zero but the invitation gate is off', titles('', zero))
        self.assertNotIn('Factory price is zero but the invitation gate is off', titles('', paid))
        self.assertIn('Invitation launch time unreadable', titles('not a date', zero))
