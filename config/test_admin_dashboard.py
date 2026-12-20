import dataclasses
from decimal import Decimal
from contextlib import ExitStack
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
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

    def test_a_complete_day_is_not_scanned_again_until_refresh(self):
        from datetime import timedelta, timezone as dt_timezone
        from django.utils import timezone
        from users.models_analytics import FunnelEvent

        target = (timezone.now() - timedelta(days=1, hours=4, minutes=30)).astimezone(dt_timezone.utc).date()
        self.assertEqual(self._rollup_titles(), [])  # complete: remembered
        noon = timezone.datetime.combine(target, timezone.datetime.min.time(), dt_timezone.utc) + timedelta(hours=12)
        event = FunnelEvent.objects.create(event_name='x', source_type='referral_link')
        FunnelEvent.objects.filter(pk=event.pk).update(created_at=noon)  # a backfill, later
        self.assertEqual(self._rollup_titles(), [])
        with chain_reads():
            titles = [i['title'] for i in sections.needs_attention(sections.Window.current(), self.staff(),
                                                                    refresh=True)]
        self.assertIn(f'Funnel rollup missing for {target}', titles)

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

    def test_day_whose_referral_funnel_alone_failed_is_flagged(self):
        from datetime import timedelta, timezone as dt_timezone
        from django.utils import timezone
        from users.models_analytics import FunnelDailyRollup, FunnelEvent

        now = timezone.now()
        target = (now - timedelta(days=1, hours=4, minutes=30)).astimezone(dt_timezone.utc).date()
        noon = timezone.datetime.combine(target, timezone.datetime.min.time(), dt_timezone.utc) + timedelta(hours=12)
        for source_type in ('referral_link', 'send_invite'):
            event = FunnelEvent.objects.create(event_name='x', source_type=source_type)
            FunnelEvent.objects.filter(pk=event.pk).update(created_at=noon)
        FunnelDailyRollup.objects.create(date=target, event_name='x', source_type='send_invite', count=1, unique_users=0)
        self.assertEqual(self._rollup_titles(), [f'Funnel rollup missing for {target}'])
        with chain_reads():
            detail = [i['detail'] for i in sections.needs_attention(sections.Window.current(), self.staff())
                      if i['title'].startswith('Funnel rollup missing')][0]
        self.assertIn('referral_link', detail)
        self.assertNotIn('send_invite', detail)
        FunnelDailyRollup.objects.create(date=target, event_name='x', source_type='referral_link', count=1, unique_users=0)
        self.assertEqual(self._rollup_titles(), [])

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


class ReferralCohortTests(TestCase):
    """Referral links Confío drives itself (users.TrackedReferralAccount: the
    founder, UGC creators, official accounts) are their own cohorts, never
    counted as user-driven referrals."""

    def setUp(self):
        from users.funnel import clear_tracked_referral_cache

        cache.clear()
        clear_tracked_referral_cache()
        self.addCleanup(clear_tracked_referral_cache)
        # Tasks close the DB connection when done, which would end the test's transaction.
        patcher = mock.patch('users.tasks.connection.close')
        patcher.start()
        self.addCleanup(patcher.stop)

    def user(self, name):
        return get_user_model().objects.create(username=name, firebase_uid=f'cohort-{name}')

    def track(self, username='maria.ugc', kind='ugc_creator', **extra):
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        user = get_user_model().objects.filter(username=username).first() or self.user(username)
        account = TrackedReferralAccount.objects.create(user=user, kind=kind, **extra)
        clear_tracked_referral_cache()
        return account

    def track_seeded(self):
        self.track('julianmoonluna', 'creator', cohort='creator_julianmoonluna')
        self.track('confio4world', 'official')
        self.track('confio4brasil', 'official')

    def cohort(self, code, at=None, **props):
        from users.funnel import derive_rollup_cohort

        return derive_rollup_cohort('referral_link_clicked', 'referral_link', {'referral_code': code, **props}, at=at)

    def click(self, code=None, at=None, **extra):
        from users.models_analytics import FunnelEvent

        event = FunnelEvent.objects.create(
            event_name=extra.pop('event_name', 'referral_link_clicked'), source_type='referral_link',
            properties=extra.pop('properties', None) or ({'referral_code': code} if code else {}), **extra)
        if at is not None:
            FunnelEvent.objects.filter(pk=event.pk).update(created_at=at)
        return event

    def referral(self, code, name):
        from achievements.models import UserReferral

        return UserReferral.objects.create(referred_user=self.user(name), referrer_identifier=code)

    # --- classification

    def test_tracked_accounts_have_their_own_cohorts(self):
        self.track_seeded()
        self.assertEqual(self.cohort('julianmoonluna'), 'creator_julianmoonluna')
        self.assertEqual(self.cohort('confio4world'), 'official_confio4world')
        self.assertEqual(self.cohort('@CONFIO4BRASIL'), 'official_confio4brasil')
        self.assertEqual(self.cohort('SOMEFRIEND'), 'user_driven')
        self.assertEqual(self.cohort('CONFIO4WORLD', utm_source='tiktok_ads'), 'paid_ads')

    def test_new_ugc_creator_is_tracked_without_code_change(self):
        from achievements.models import UserReferral

        self.assertEqual(self.cohort('MARIA.UGC'), 'user_driven')
        account = self.track('Maria.UGC')
        self.assertEqual(account.cohort, 'ugc_mariaugc')
        self.assertEqual(self.cohort('MARIA.UGC'), 'ugc_mariaugc')
        self.assertEqual(UserReferral(referrer_identifier='@maria.ugc')._derive_cohort(), 'ugc_mariaugc')

    def test_tracked_accounts_cannot_rename_and_referrals_match_by_user(self):
        from achievements.models import UserReferral
        from users.funnel import clear_tracked_referral_cache
        from users.schema import UpdateUsername

        account = self.track('maria.ugc')
        info = mock.Mock()
        info.context.user = account.user
        result = UpdateUsername.mutate(None, info, 'maria_new')  # a valid name: only the lock refuses it
        self.assertFalse(result.success)
        self.assertIn('enlaces de invitación', result.error)
        self.assertEqual(get_user_model().objects.get(pk=account.user_id).username, 'maria.ugc')

        # Renamed some other way (staff): referrals still follow the user.
        referral = UserReferral.objects.create(referred_user=self.user('friend'), referrer_user=account.user,
                                               referrer_identifier='maria.ugc')
        get_user_model().objects.filter(pk=account.user_id).update(username='maria.new')
        clear_tracked_referral_cache()
        self.assertEqual(self.cohort('MARIA.NEW'), 'ugc_mariaugc')
        self.assertEqual(referral._derive_cohort(), 'ugc_mariaugc')

    def test_deactivation_ends_tracking_from_then_on_only(self):
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.funnel import clear_tracked_referral_cache

        account = self.track()
        before = self.referral('maria.ugc', 'early-friend')
        self.assertEqual(before.cohort, 'ugc_mariaugc')
        account.is_active = False
        account.save()
        clear_tracked_referral_cache()
        self.assertIsNotNone(account.deactivated_at)
        earlier = account.deactivated_at - timedelta(days=3)
        self.assertEqual(self.cohort('MARIA.UGC', at=earlier), 'ugc_mariaugc')
        self.assertEqual(self.cohort('MARIA.UGC'), 'user_driven')
        before.save()  # an unrelated later save keeps the label it earned
        self.assertEqual(UserReferral.objects.get(pk=before.pk).cohort, 'ugc_mariaugc')
        self.assertEqual(self.referral('maria.ugc', 'late-friend').cohort, 'user_driven')
        account.is_active = True
        account.save()
        self.assertIsNone(account.deactivated_at)

    def test_paid_channel_column_wins_over_a_tracked_code(self):
        from users.funnel import classify_funnel_events

        self.track_seeded()
        rows = [{'event_name': 'referral_link_clicked', 'source_type': 'referral_link', 'channel': 'tiktok_ads',
                 'properties': {'referral_code': 'CONFIO4WORLD'}, 'user_id': None, 'created_at': timezone.now()}]
        self.assertEqual(classify_funnel_events(rows), ['paid_ads'])

    def test_long_usernames_get_unique_32_char_cohorts(self):
        first = self.track('a' * 40)
        second = self.track('a' * 41)
        self.assertEqual(len(first.cohort), 32)
        self.assertLessEqual(len(second.cohort), 32)
        self.assertNotEqual(first.cohort, second.cohort)

    def test_unreadable_list_keeps_stored_cohorts_and_fails_batch_writers(self):
        from django.db import ProgrammingError, connection, transaction
        from achievements.models import UserReferral
        from users.models_analytics import TrackedReferralAccount
        from users.tasks import rebuild_funnel_rollup_day

        self.track()
        referral = self.referral('maria.ugc', 'ugc-friend')

        def broken(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute('SELECT * FROM no_such_table_for_this_test')

        from users.funnel import clear_tracked_referral_cache
        clear_tracked_referral_cache()
        with transaction.atomic():
            with mock.patch.object(TrackedReferralAccount.objects, 'values_list', side_effect=broken):
                referral.save()  # can't classify now: keeps the label it has
                self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')
                self.click('MARIA.UGC')
                with self.assertRaises(ProgrammingError):
                    rebuild_funnel_rollup_day(timezone.now().date())
            self.user('still-writable')  # the outer transaction is still usable

    # --- admin

    def admin_form(self, data, instance=None, superuser=True):
        from django.contrib import admin as django_admin
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        model_admin = TrackedReferralAccountAdmin(TrackedReferralAccount, django_admin.site)
        request = RequestFactory().get('/')
        request.user = get_user_model()(is_superuser=superuser, is_staff=True)
        form_class = model_admin.get_form(request, instance)
        return form_class(data, instance=instance)

    def test_admin_form_adds_by_user_and_rejects_duplicates(self):
        user = self.user('Maria.UGC')
        form = self.admin_form({'user': user.pk, 'kind': 'ugc_creator', 'is_active': True, 'note': ''})
        self.assertTrue(form.is_valid(), form.errors)
        account = form.save()
        self.assertEqual(account.cohort, 'ugc_mariaugc')
        self.assertNotIn('cohort', form.fields)

        duplicate = self.admin_form({'user': user.pk, 'kind': 'official', 'is_active': True, 'note': ''})
        self.assertFalse(duplicate.is_valid())
        self.assertIn('user', duplicate.errors)

        edit = self.admin_form({'is_active': False, 'note': 'ended', 'deactivated_at': ''}, instance=account)
        self.assertTrue(edit.is_valid(), edit.errors)
        self.assertEqual(set(edit.fields), {'is_active', 'deactivated_at', 'inactive_periods', 'note', 'opened_version'})  # superuser
        future = self.admin_form({'is_active': False, 'note': '',
                                  'deactivated_at_0': '2999-01-01', 'deactivated_at_1': '00:00:00'},
                                 instance=account)
        self.assertFalse(future.is_valid())

        nameless = self.user('inversor_ab12')
        self.assertFalse(self.admin_form({'user': nameless.pk, 'kind': 'ugc_creator',
                                          'is_active': True, 'note': ''}).is_valid())
        # "Active" is read-only on add: an account is always added active.
        other = self.user('other.ugc')
        added = self.admin_form({'user': other.pk, 'kind': 'ugc_creator', 'is_active': False, 'note': ''})
        self.assertTrue(added.is_valid(), added.errors)
        self.assertTrue(added.save().is_active)

    def test_admin_relabels_on_add_and_reactivation_only_after_commit(self):
        from django.contrib import admin as django_admin
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        model_admin = TrackedReferralAccountAdmin(TrackedReferralAccount, django_admin.site)
        self.assertFalse(model_admin.has_delete_permission(None))
        account = self.track()

        def save(change, changed, active):
            account.is_active = active
            form = mock.Mock(changed_data=changed)
            with mock.patch('users.tasks.relabel_tracked_referral_history.apply_async') as apply_async, \
                    mock.patch.object(model_admin, 'message_user'):
                with self.captureOnCommitCallbacks(execute=False) as callbacks:
                    model_admin.save_model(mock.Mock(), account, form, change)
                apply_async.assert_not_called()
                for callback in callbacks:
                    callback()
            return apply_async

        added = save(False, ['user', 'kind'], True)
        added.assert_called_once()
        self.assertEqual(added.call_args.kwargs['args'], [[account.pk]])
        from users.funnel import TRACKED_RELABEL_DELAY_SECONDS
        self.assertEqual(added.call_args.kwargs['countdown'], TRACKED_RELABEL_DELAY_SECONDS)
        save(True, ['is_active'], False).assert_called_once()  # catches other processes' stale saves
        save(True, ['is_active'], True).assert_called_once()   # reactivating counts the gap
        save(True, ['note'], True).assert_not_called()

    def test_relabel_task_runs_on_the_analytics_queue_and_admin_is_on_the_confio_site(self):
        from django.conf import settings
        from users.models_analytics import TrackedReferralAccount

        self.assertEqual(settings.CELERY_TASK_ROUTES['users.relabel_tracked_referral_history'],
                         {'queue': 'analytics'})
        self.assertIn(TrackedReferralAccount, confio_admin_site._registry)

    def test_assistant_does_not_offer_a_new_name_to_a_tracked_account(self):
        from assistant.here import propose_username

        account = self.track('maria_ugc')
        belt = mock.Mock()
        belt.viewer.user = account.user
        with mock.patch('assistant.here._add') as add:
            result = propose_username(belt, 'maria_nueva')
        self.assertFalse(result['ok'])
        self.assertIn('enlaces de invitación', result['motivo'])
        add.assert_not_called()

    # --- dashboard

    def test_funnel_rows_split_tracked_accounts(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup

        self.track_seeded()
        self.track()
        clicks = {'JULIANMOONLUNA': 1, 'CONFIO4WORLD': 2, 'CONFIO4BRASIL': 3, 'MARIA.UGC': 5, 'SOMEFRIEND': 4}
        for code, n in clicks.items():
            for _ in range(n):
                self.click(code)
        self.click()  # no referral code: 'unknown', still a user/other referral
        self.click('CONFIO4WORLD', channel='tiktok_ads')  # the Worker's ?source=tiktok_ads
        w = sections.Window.current()
        FunnelDailyRollup.objects.create(date=w.today_arg - timedelta(days=1), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='official_confio4world',
                                         count=10, unique_users=0)

        context = sections.funnels(w)
        rows = {row['label']: row['link_clicks'] for row in context['referral_cohort_breakdown']}
        self.assertEqual(rows, {
            'Paid ads': 1,
            'Creator @julianmoonluna': 1,
            'UGC creator @maria.ugc': 5,
            'Official @confio4brasil': 3,
            'Official @confio4world': 12,
            'User-driven / other referrals': 5,
        })
        self.assertEqual(context['referral_funnel_stats']['link_clicked_total'], 27)
        self.assertEqual(context['referral_trend_brand_labels'], ['Creator', 'UGC creator', 'Official'])
        today, yesterday = context['referral_daily_trend'][0], context['referral_daily_trend'][1]
        self.assertEqual([g['clicks'] for g in today['brand']], [1, 5, 5])
        self.assertEqual((today['user_clicks'], today['paid_clicks']), (5, 1))
        self.assertEqual(([g['clicks'] for g in yesterday['brand']], yesterday['user_clicks']), ([0, 0, 10], 0))

        from django.template.loader import render_to_string
        html = render_to_string('admin/dash/_referral_funnel.html', context)
        self.assertIn('UGC creator @maria.ugc', html)
        self.assertIn('UGC creator Clicks', html)
        self.assertIn('Official Deposits', html)

    def test_raw_first_deposit_goes_to_the_referrers_cohort(self):
        self.track()
        ugc = self.referral('maria.ugc', 'ugc-friend')
        peer = self.referral('somefriend', 'peer-friend')
        self.click(event_name='first_deposit', user=ugc.referred_user)
        self.click(event_name='first_deposit', user=peer.referred_user)

        rows = {row['label']: row['first_deposits']
                for row in sections.funnels(sections.Window.current())['referral_cohort_breakdown']}
        self.assertEqual(rows['UGC creator @maria.ugc'], 1)
        self.assertEqual(rows['User-driven / other referrals'], 1)

    def test_deactivated_account_keeps_its_history_row(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache
        from users.tasks import rollup_funnel_events

        account = self.track()
        self.track('ended.ugc')
        three_days_ago = timezone.now() - timedelta(days=3)
        for _ in range(7):
            self.click('MARIA.UGC', at=three_days_ago)
        rollup_funnel_events(three_days_ago.date().isoformat())
        account.is_active = False
        account.save()
        clear_tracked_referral_cache()
        self.click('MARIA.UGC')
        rows = {row['label']: row['link_clicks']
                for row in sections.funnels(sections.Window.current())['referral_cohort_breakdown']}
        self.assertEqual(rows['UGC creator @maria.ugc (inactive)'], 7)
        self.assertEqual(rows['User-driven / other referrals'], 1)

        from users.models_analytics import TrackedReferralAccount
        TrackedReferralAccount.objects.filter(user__username='ended.ugc').update(
            is_active=False, deactivated_at=timezone.now())
        rows = {row['label'] for row in sections.funnels(sections.Window.current())['referral_cohort_breakdown']}
        self.assertNotIn('UGC creator @ended.ugc (inactive)', rows)  # nothing in 90 days

    # --- relabel

    def test_relabel_rebuilds_whole_days_and_only_retags_referrals(self):
        from datetime import timedelta
        from achievements.models import ReferralRewardEvent, UserReferral
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history, rollup_funnel_events

        # Midday, so the 90-day cutoff and its day are fixed whatever the clock says.
        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        clock = mock.patch('django.utils.timezone.now', return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        two_days_ago = now - timedelta(days=2)
        self.click('MARIA.UGC', at=two_days_ago)
        # An hour after the 90-day cutoff, on the cutoff's own day: that day's
        # earlier raw rows are already pruned.
        boundary = now - timedelta(days=90) + timedelta(hours=1)
        self.click('MARIA.UGC', at=boundary)
        for at in (boundary, two_days_ago):
            rollup_funnel_events(at.date().isoformat())
        FunnelDailyRollup.objects.create(
            date=boundary.date(), event_name='signup_completed', source_type='referral_link',
            cohort='user_driven', count=40, unique_users=0)  # the pruned part of that day
        referral = self.referral('maria.ugc', 'ugc-friend')
        self.assertEqual(referral.cohort, 'user_driven')
        reward_events = ReferralRewardEvent.objects.count()

        account = self.track()
        with mock.patch.object(UserReferral, 'save', side_effect=AssertionError('no save()')):
            result = relabel_tracked_referral_history([account.pk])

        self.assertEqual((result['referrals_relabeled'], result['days_rebuilt']), (1, 1))
        referral.refresh_from_db()
        self.assertEqual(referral.cohort, 'ugc_mariaugc')
        self.assertEqual(ReferralRewardEvent.objects.count(), reward_events)
        by_day = dict(FunnelDailyRollup.objects.filter(event_name='referral_link_clicked')
                      .values_list('date', 'cohort'))
        self.assertEqual(by_day[two_days_ago.date()], 'ugc_mariaugc')
        self.assertEqual(by_day[boundary.date()], 'user_driven')
        self.assertTrue(FunnelDailyRollup.objects.filter(count=40).exists())

    def test_relabel_all_days_rebuilds_every_whole_day(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        self.track_seeded()
        day = timezone.now() - timedelta(days=4)
        self.click('JULIANMOONLUNA', at=day, channel='tiktok_ads')  # filed as creator by the old rule
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='creator_julianmoonluna',
                                         count=1, unique_users=0)
        self.assertEqual(relabel_tracked_referral_history(None, all_days=True)['days_rebuilt'], 1)
        self.assertEqual(list(FunnelDailyRollup.objects.values_list('cohort', flat=True)), ['paid_ads'])

    def test_raw_rows_on_a_rolled_up_day_are_not_counted_twice(self):
        from datetime import datetime, time, timedelta, timezone as dt_timezone
        from users.tasks import rollup_funnel_events

        self.track_seeded()
        w = sections.Window.current()
        yesterday = datetime.combine(w.today_arg - timedelta(days=1), time(12), tzinfo=dt_timezone.utc)
        self.click('CONFIO4WORLD', at=yesterday)
        rollup_funnel_events(yesterday.date().isoformat())
        self.click('CONFIO4WORLD', at=yesterday)  # arrived after the rollup: raw only, day already rolled
        rows = {row['label']: row['link_clicks'] for row in sections.funnels(w)['referral_cohort_breakdown']}
        self.assertEqual(rows['Official @confio4world'], 1)

    def test_utc_day_ahead_of_argentina_folds_into_today(self):
        import dataclasses
        from datetime import timedelta

        self.track_seeded()
        w = sections.Window.current()
        # 01:00 UTC on the next UTC day is still "today" in Argentina.
        late = timezone.now().replace(hour=1, minute=0, second=0, microsecond=0)
        w = dataclasses.replace(w, today_arg=late.date() - timedelta(days=1))
        self.click('CONFIO4WORLD', at=late)
        context = sections.funnels(w)
        self.assertEqual(context['referral_daily_trend'][0]['date'], w.today_arg)
        self.assertEqual(context['referral_daily_trend'][0]['brand'][-1]['clicks'], 1)

    def test_paid_referral_deposit_stays_paid_even_for_a_tracked_code(self):
        from achievements.models import UserReferral

        self.track_seeded()
        referral = UserReferral.objects.create(
            referred_user=self.user('ad-friend'), referrer_identifier='confio4world',
            attribution_data={'utm_source': 'tiktok_ads'})
        self.click(event_name='first_deposit', user=referral.referred_user)
        rows = {row['label']: row['first_deposits']
                for row in sections.funnels(sections.Window.current())['referral_cohort_breakdown']}
        self.assertEqual((rows['Paid ads'], rows['Official @confio4world']), (1, 0))

    def test_cohort_collision_retries_with_the_next_name(self):
        from django.db import IntegrityError, models
        from users.models_analytics import TrackedReferralAccount

        first = self.track('maria.ugc')
        user = self.user('mariaugc')
        real_save = models.Model.save
        calls = []

        def racing_save(instance, *args, **kwargs):
            if isinstance(instance, TrackedReferralAccount) and not calls:
                calls.append(instance.cohort)
                raise IntegrityError('duplicate cohort (a concurrent add)')
            return real_save(instance, *args, **kwargs)

        with mock.patch.object(models.Model, 'save', racing_save):
            second = TrackedReferralAccount.objects.create(user=user, kind='ugc_creator')
        self.assertEqual(first.cohort, 'ugc_mariaugc')
        self.assertEqual(calls, ['ugc_mariaugc_2'])
        self.assertEqual(second.cohort, 'ugc_mariaugc_3')

    def test_migration_seed_keeps_labels_and_moves_only_user_driven(self):
        import importlib
        from achievements.models import UserReferral
        from users.models_analytics import TrackedReferralAccount

        seed = importlib.import_module('users.migrations.0069_tracked_referral_account').seed
        for name in ('julianmoonluna', 'confio4world'):
            self.user(name)
        peer = UserReferral.objects.create(referred_user=self.user('f1'), referrer_identifier='@confio4world')
        paid = UserReferral.objects.create(referred_user=self.user('f2'), referrer_identifier='confio4world',
                                           attribution_data={'utm_medium': 'paid'})
        UserReferral.objects.filter(pk=peer.pk).update(cohort='user_driven')
        UserReferral.objects.filter(pk=paid.pk).update(cohort='paid_ads')
        seed(self._migration_apps(), None)
        self.assertEqual(dict(TrackedReferralAccount.objects.values_list('user__username', 'cohort')),
                         {'julianmoonluna': 'creator_julianmoonluna', 'confio4world': 'official_confio4world'})
        self.assertEqual(UserReferral.objects.get(pk=peer.pk).cohort, 'official_confio4world')
        self.assertEqual(UserReferral.objects.get(pk=paid.pk).cohort, 'paid_ads')

    def test_deactivation_and_reactivation_through_the_relabel(self):
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        current = [now]
        clock = mock.patch('django.utils.timezone.now', side_effect=lambda: current[0])
        clock.start()
        self.addCleanup(clock.stop)
        account = self.track()
        days = {n: now - timedelta(days=n) for n in (10, 6, 3)}
        referrals = {}
        for n, at in days.items():
            self.click('MARIA.UGC', at=at)
            referrals[n] = self.referral('maria.ugc', f'friend-{n}')
            UserReferral.objects.filter(pk=referrals[n].pk).update(created_at=at, referrer_user=account.user,
                                                                   cohort='ugc_mariaugc')
        from users.tasks import rollup_funnel_events
        for at in days.values():
            rollup_funnel_events(at.date().isoformat())  # the nightly run has done these days

        def labels():
            relabel_tracked_referral_history([account.pk])
            clicks = dict(FunnelDailyRollup.objects.filter(event_name='referral_link_clicked')
                          .values_list('date', 'cohort'))
            stored = dict(UserReferral.objects.filter(pk__in=[r.pk for r in referrals.values()])
                          .values_list('pk', 'cohort'))
            return ([clicks[days[n].date()] for n in (10, 6, 3)],
                    [stored[referrals[n].pk] for n in (10, 6, 3)])

        # Ended 8 days ago (back-dated): the two later days become user referrals.
        account.is_active = False
        account.deactivated_at = now - timedelta(days=8)
        account.save()
        clear_tracked_referral_cache()
        ended = ['ugc_mariaugc', 'user_driven', 'user_driven']
        self.assertEqual(labels(), (ended, ended))

        # Back 4 days ago (clock moved): the gap stays user referrals, day 3 is theirs again.
        current[0] = now - timedelta(days=4)
        account.is_active = True
        account.save()
        current[0] = now
        self.assertEqual(len(account.inactive_periods), 1)
        clear_tracked_referral_cache()
        back = ['ugc_mariaugc', 'user_driven', 'ugc_mariaugc']
        self.assertEqual(labels(), (back, back))

    def test_known_untracked_referrer_is_never_matched_by_name(self):
        from achievements.models import UserReferral

        self.track('maria')
        old_maria = self.user('maria_before')  # was named "maria" when she referred
        referral = UserReferral.objects.create(referred_user=self.user('her-friend'), referrer_user=old_maria,
                                               referrer_identifier='maria')
        self.assertEqual(referral.cohort, 'user_driven')

    def test_deleted_tracked_users_name_is_not_theirs_any_more(self):
        from users.funnel import clear_tracked_referral_cache

        account = self.track('maria')
        get_user_model().all_objects.filter(pk=account.user_id).update(deleted_at=timezone.now())
        clear_tracked_referral_cache()
        self.assertEqual(self.cohort('MARIA'), 'user_driven')

    def test_unclassified_referrals_get_a_cohort_on_the_nightly_run(self):
        from achievements.models import UserReferral
        from users.tasks import rollup_funnel_events

        self.track()
        referral = self.referral('maria.ugc', 'friend')
        UserReferral.objects.filter(pk=referral.pk).update(cohort='')
        rollup_funnel_events()
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')

    def test_referral_with_source_type_but_no_code_uses_the_identifier(self):
        from achievements.models import UserReferral

        self.track()
        tracked = UserReferral.objects.create(referred_user=self.user('f1'), referrer_identifier='maria.ugc',
                                              attribution_data={'source_type': 'referral_link'})
        peer = UserReferral.objects.create(referred_user=self.user('f2'), referrer_identifier='somefriend',
                                           referrer_user=self.user('somefriend'),
                                           attribution_data={'source_type': 'referral_link'})
        self.assertEqual((tracked.cohort, peer.cohort), ('ugc_mariaugc', 'user_driven'))

    def test_attach_and_signup_rows_follow_the_known_referrer_not_the_name(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track('maria')
        old_maria = self.user('maria_before')  # was "maria" when she referred
        friend = self.user('her-friend')
        UserReferral.objects.create(referred_user=friend, referrer_user=old_maria, referrer_identifier='maria')
        rows = [{'event_name': name, 'source_type': 'referral_link', 'channel': '', 'user_id': friend.pk,
                 'properties': {'referral_code': 'MARIA'}, 'created_at': timezone.now()}
                for name in ('referral_attached', 'signup_completed')]
        click = {**rows[0], 'event_name': 'referral_link_clicked', 'user_id': None}
        self.assertEqual(classify_funnel_events([*rows, click]), ['user_driven', 'user_driven', 'ugc_maria'])

    def test_clearing_the_end_date_keeps_the_stored_one(self):
        from datetime import timedelta

        account = self.track()
        ended = timezone.now() - timedelta(days=5)
        account.is_active = False
        account.deactivated_at = ended
        account.save()
        account.deactivated_at = None  # cleared in the form, still inactive
        account.save()
        account.refresh_from_db()
        self.assertEqual(account.deactivated_at, ended)
        account.is_active = True
        account.deactivated_at = None  # reactivated with the date cleared
        account.save()
        account.refresh_from_db()
        self.assertEqual(account.inactive_periods[0][0], ended.isoformat())

    def test_relabel_skips_days_the_nightly_rollup_has_not_done(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        clock = mock.patch('django.utils.timezone.now', return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        account = self.track()
        self.click('MARIA.UGC', at=now - timedelta(days=1))
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 0)
        self.assertFalse(FunnelDailyRollup.objects.exists())

    def test_relabel_moves_rows_filed_under_a_cohort_that_no_longer_matches(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        account = self.track('maria')
        referral = UserReferral.objects.create(referred_user=self.user('f'), referrer_identifier='maria',
                                               referrer_user=self.user('someone_else'))
        UserReferral.objects.filter(pk=referral.pk).update(cohort='ugc_maria')  # an earlier rule's label
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup

        now = self._relabel_clock()
        day = now - timedelta(days=4)
        self.click(event_name='first_deposit', user=referral.referred_user, at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='first_deposit', source_type='referral_link',
                                         cohort='ugc_maria', count=1, unique_users=1)
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 1)
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'user_driven')
        self.assertEqual(FunnelDailyRollup.objects.get(event_name='first_deposit').cohort, 'user_driven')

    def test_relabel_all_days_runs_without_tracked_accounts(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        day = timezone.now() - timedelta(days=4)
        self.click('SOMEFRIEND', at=day, channel='tiktok_ads')
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven',
                                         count=1, unique_users=0)
        self.assertEqual(relabel_tracked_referral_history(None, all_days=True)['days_rebuilt'], 1)
        self.assertEqual(list(FunnelDailyRollup.objects.values_list('cohort', flat=True)), ['paid_ads'])

    def test_unlisted_cohort_counts_with_user_driven(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup

        w = sections.Window.current()
        FunnelDailyRollup.objects.create(date=w.today_arg - timedelta(days=2), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='ugc_removed', count=3,
                                         unique_users=0)
        context = sections.funnels(w)
        rows = {row['label']: row['link_clicks'] for row in context['referral_cohort_breakdown']}
        self.assertEqual(rows['User-driven / other referrals'], 3)

    def test_username_locks_in_admin_and_bulk_command_while_active(self):
        from io import StringIO
        from django.core.management import call_command
        from django.test import RequestFactory
        from users.admin import UserAdmin

        account = self.track('maria_ugc')
        admin = UserAdmin(get_user_model(), confio_admin_site)
        request = RequestFactory().get('/')
        self.assertIn('username', admin.get_readonly_fields(request, account.user))
        get_user_model().objects.filter(pk=account.user_id).update(username='bad name!')
        with mock.patch('users.management.commands.normalize_usernames.generate_compliant_username',
                        return_value='renamed'):
            call_command('normalize_usernames', stdout=StringIO())
        self.assertEqual(get_user_model().objects.get(pk=account.user_id).username, 'bad name!')

        account.is_active = False
        account.save()  # partnership over: they may rename again
        request = RequestFactory().get('/')  # the lock is read once per request
        self.assertNotIn('username', admin.get_readonly_fields(request, account.user))

    def test_admin_rejects_deleted_and_case_duplicate_users(self):
        from django.core.exceptions import ValidationError
        from users.models_analytics import TrackedReferralAccount

        deleted = self.user('gone.ugc')
        get_user_model().all_objects.filter(pk=deleted.pk).update(deleted_at=timezone.now())
        form = self.admin_form({'user': deleted.pk, 'kind': 'ugc_creator', 'is_active': True, 'note': ''})
        self.assertIn('This user is deleted', str(form.errors.get('user')))  # the admin can't pick one
        with self.assertRaisesMessage(ValidationError, 'This user is deleted.'):  # nor can anything else
            TrackedReferralAccount(user=get_user_model().all_objects.get(pk=deleted.pk)).full_clean()
        lower = self.user('maria.dup')
        self.user('Maria.Dup')
        form = self.admin_form({'user': lower.pk, 'kind': 'ugc_creator', 'is_active': True, 'note': ''})
        self.assertIn('could not be told apart', str(form.errors.get('user')))

    def test_relabel_command_checks_ids(self):
        from io import StringIO
        from django.core.management import CommandError, call_command

        account = self.track()
        with self.assertRaises(CommandError):
            call_command('relabel_tracked_referrals', '--account-id', str(account.pk + 999), stdout=StringIO())
        out = StringIO()
        call_command('relabel_tracked_referrals', '--account-id', str(account.pk), '--all-days', stdout=out)
        self.assertIn("'accounts': 1", out.getvalue())

    def test_nightly_rollup_surfaces_an_unreadable_list(self):
        from django.db import ProgrammingError, connection
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount
        from users.tasks import rollup_funnel_events

        def broken(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute('SELECT * FROM no_such_table_for_this_test')

        now = self._relabel_clock()  # a fixed noon: the run's "yesterday" is the click's day
        self.click('SOMEFRIEND', at=now - __import__('datetime').timedelta(days=1))
        clear_tracked_referral_cache()
        with mock.patch.object(TrackedReferralAccount.objects, 'values_list', side_effect=broken):
            with self.assertRaises(ProgrammingError):
                rollup_funnel_events()

    def test_share_taps_go_by_the_signed_in_sharer(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track_seeded()
        founder = get_user_model().objects.get(username='julianmoonluna')
        peer = self.user('peerx')
        UserReferral.objects.create(referred_user=peer, referrer_user=founder, referrer_identifier='julianmoonluna')
        brand = get_user_model().objects.get(username='confio4world')
        UserReferral.objects.create(referred_user=brand, referrer_user=peer, referrer_identifier='peerx')
        taps = [{'event_name': 'referral_whatsapp_share_tapped', 'source_type': 'referral_link', 'channel': '',
                 'user_id': user.pk, 'properties': {'referral_code': code}, 'created_at': timezone.now()}
                for user, code in ((peer, 'PEERX'), (brand, 'CONFIO4WORLD'))]
        self.assertEqual(classify_funnel_events(taps), ['user_driven', 'official_confio4world'])

    def test_inactive_without_an_end_date_is_not_tracked(self):
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        account.is_active = False
        account.save(update_fields=['is_active'])  # a partial save still writes the end date
        self.assertIsNotNone(TrackedReferralAccount.objects.get(pk=account.pk).deactivated_at)
        TrackedReferralAccount.objects.filter(pk=account.pk).update(deactivated_at=None)  # a raw update
        clear_tracked_referral_cache()
        with self.assertLogs('users.funnel', 'ERROR'):
            self.assertEqual(self.cohort('MARIA.UGC', at=timezone.now() - __import__('datetime').timedelta(days=30)),
                             'user_driven')

    def test_admin_reactivation_keeps_the_gap_and_warns_about_old_names(self):
        from datetime import timedelta
        from django.contrib.messages.storage.fallback import FallbackStorage
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        ended = timezone.now() - timedelta(days=3)
        account.is_active = False
        account.deactivated_at = ended
        account.save()
        form = self.admin_form({'is_active': True, 'note': '', 'deactivated_at_0': '', 'deactivated_at_1': ''},
                               instance=account)
        self.assertTrue(form.is_valid(), form.errors)
        model_admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        request = RequestFactory().post('/')
        request.user = get_user_model()(is_superuser=False, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('users.tasks.relabel_tracked_referral_history.apply_async'):
            model_admin.save_model(request, form.save(commit=False), form, True)
        account.refresh_from_db()
        self.assertEqual((account.is_active, account.inactive_periods[0][0]), (True, ended.isoformat()))
        self.assertTrue(any('older name' in str(m) for m in request._messages))

    def test_inactive_periods_are_validated(self):
        from django.core.exceptions import ValidationError

        account = self.track()
        for bad in ([['not a date', 'x']], [['2026-01-02T00:00:00+00:00', '2026-01-01T00:00:00+00:00']],
                    [['2026-01-01T00:00:00', '2026-01-02T00:00:00']]):
            account.inactive_periods = bad
            with self.assertRaises(ValidationError):
                account.clean()

    def test_numeric_referral_code_does_not_stop_the_rollup(self):
        from datetime import timedelta
        from users.tasks import rebuild_funnel_rollup_day

        self.track()
        day = timezone.now() - timedelta(days=2)
        self.click(at=day, properties={'referral_code': 12345})
        self.assertGreater(rebuild_funnel_rollup_day(day.date()), 0)

    def test_admin_can_still_deactivate_when_the_user_was_deleted(self):
        account = self.track()
        get_user_model().all_objects.filter(pk=account.user_id).update(deleted_at=timezone.now())
        account.refresh_from_db()
        form = self.admin_form({'is_active': False, 'note': 'account closed', 'deactivated_at_0': '',
                                'deactivated_at_1': '', 'inactive_periods': '[]'}, instance=account)
        self.assertTrue(form.is_valid(), form.errors)

    def test_dateless_inactive_row_stays_untracked_through_edits(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False)
        account.refresh_from_db()
        account.note = 'edited'
        account.save()
        self.assertIsNone(TrackedReferralAccount.objects.get(pk=account.pk).deactivated_at)
        clear_tracked_referral_cache()
        month_ago = timezone.now() - timedelta(days=30)
        self.assertEqual(self.cohort('MARIA.UGC', at=month_ago), 'user_driven')
        account.is_active = True  # back on: the dateless span stays untracked
        account.save()
        clear_tracked_referral_cache()
        self.assertEqual(self.cohort('MARIA.UGC', at=month_ago), 'user_driven')
        self.assertEqual(self.cohort('MARIA.UGC'), 'ugc_mariaugc')

    def test_share_taps_cannot_borrow_a_tracked_code(self):
        from users.funnel import classify_funnel_events

        self.track_seeded()
        peer = self.user('peer')
        founder = get_user_model().objects.get(username='julianmoonluna')
        taps = [{'event_name': 'referral_whatsapp_share_tapped', 'source_type': 'referral_link', 'channel': '',
                 'user_id': user_id, 'properties': {'referral_code': code}, 'created_at': timezone.now()}
                for user_id, code in ((peer.pk, 'JULIANMOONLUNA'), (founder.pk, 'OLDNAME'), (None, 'CONFIO4WORLD'))]
        self.assertEqual(classify_funnel_events(taps),
                         ['user_driven', 'creator_julianmoonluna', 'unknown'])  # an anonymous share isn't real

    def test_referral_relabel_leaves_other_funnels_alone(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import rebuild_funnel_rollup_day

        day = (timezone.now() - timedelta(days=3)).date()
        FunnelDailyRollup.objects.create(date=day, event_name='wallet_created', source_type='organic',
                                         cohort='organic', count=9, unique_users=0)
        self.click('SOMEFRIEND', at=timezone.now() - timedelta(days=3))
        rebuild_funnel_rollup_day(day, source_type='referral_link')
        self.assertEqual(FunnelDailyRollup.objects.get(event_name='wallet_created').count, 9)
        self.assertTrue(FunnelDailyRollup.objects.filter(source_type='referral_link').exists())

    def test_username_lock_fails_closed(self):
        from django.db import DatabaseError
        from users.models_analytics import TrackedReferralAccount

        user = self.user('someone')
        with mock.patch.object(TrackedReferralAccount.objects, 'filter', side_effect=DatabaseError('down')):
            with self.assertLogs('users.models_analytics', 'ERROR'):
                self.assertTrue(TrackedReferralAccount.locks_username(user.pk))

    def test_superuser_can_clear_inactive_periods(self):
        account = self.track()
        form = self.admin_form({'is_active': True, 'note': '', 'deactivated_at_0': '', 'deactivated_at_1': '',
                                'inactive_periods': ''}, instance=account)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        account.refresh_from_db()
        self.assertEqual(account.inactive_periods, [])

    def test_relabel_action_queues_the_selected_accounts(self):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        model_admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        request = RequestFactory().post('/')
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('users.tasks.relabel_tracked_referral_history.apply_async') as queued, \
                self.captureOnCommitCallbacks(execute=True):
            model_admin.relabel_history(request, TrackedReferralAccount.objects.filter(pk=account.pk))
        self.assertEqual(queued.call_args.kwargs['args'], [[account.pk]])

    def test_dashboard_without_tracked_accounts_renders(self):
        from django.template.loader import render_to_string

        self.click('SOMEFRIEND')
        context = sections.funnels(sections.Window.current())
        self.assertEqual(context['referral_trend_brand_labels'], [])
        html = render_to_string('admin/dash/_referral_funnel.html', context)
        self.assertIn('User-driven / other referrals', html)

    def test_dashboard_says_so_when_the_list_is_unreadable(self):
        from django.template.loader import render_to_string

        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=RuntimeError('down')):
            context = sections.funnels(sections.Window.current())
        self.assertIn('could not be read', render_to_string('admin/dash/_referral_funnel.html', context))

    def test_paid_channel_column_wins_over_a_property_channel(self):
        from users.funnel import classify_funnel_events

        self.track_seeded()
        row = {'event_name': 'referral_link_clicked', 'source_type': 'referral_link', 'channel': 'tiktok_ads',
               'user_id': None, 'properties': {'referral_code': 'CONFIO4WORLD', 'click_channel': 'other'},
               'created_at': timezone.now()}
        self.assertEqual(classify_funnel_events([row]), ['paid_ads'])

    def test_sign_in_keeps_a_tracked_accounts_name(self):
        from users.web3auth_schema import normalize_username_on_sign_in

        account = self.track('maria_ugc')
        get_user_model().objects.filter(pk=account.user_id).update(username='bad name!')
        user = get_user_model().objects.get(pk=account.user_id)
        normalize_username_on_sign_in(user, 'seed@example.com')
        self.assertEqual(get_user_model().objects.get(pk=user.pk).username, 'bad name!')
        other = self.user('other')
        get_user_model().objects.filter(pk=other.pk).update(username='bad name 2!')
        other.refresh_from_db()
        normalize_username_on_sign_in(other, 'seed2@example.com')
        self.assertNotEqual(get_user_model().objects.get(pk=other.pk).username, 'bad name 2!')

    def test_anonymous_send_invite_share_keeps_its_source(self):
        from users.funnel import classify_funnel_events

        self.track_seeded()
        rows = [{'event_name': 'whatsapp_share_tapped', 'source_type': 'send_invite', 'channel': '',
                 'user_id': None, 'properties': {}, 'created_at': timezone.now()},
                {'event_name': 'referral_link_clicked', 'source_type': 'referral_link', 'channel': '',
                 'user_id': None, 'properties': {'referral_code': 'CONFIO4WORLD'}, 'created_at': timezone.now()}]
        self.assertEqual(classify_funnel_events(rows), ['send_invite', 'official_confio4world'])

    def test_active_row_with_a_leftover_end_date_is_tracked(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(
            deactivated_at=timezone.now() - timedelta(days=5))  # ticked back on by a raw update
        clear_tracked_referral_cache()
        with self.assertLogs('users.funnel', 'ERROR'):
            self.assertEqual(self.cohort('MARIA.UGC'), 'ugc_mariaugc')
        self.assertTrue(TrackedReferralAccount.locks_username(account.user_id))

        account.refresh_from_db()
        account.save()  # an end date on a row that never went inactive: nothing ended
        account.refresh_from_db()
        self.assertEqual((account.deactivated_at, account.inactive_periods), (None, []))

    def test_rollup_retries_the_day_it_resolved(self):
        from datetime import timedelta, timezone as dt_timezone
        from django.db import DatabaseError, OperationalError
        from users.tasks import rollup_funnel_events

        self.assertEqual((rollup_funnel_events.max_retries, rollup_funnel_events.default_retry_delay), (3, 300))
        day = self._relabel_clock() - timedelta(days=1)  # a fixed noon: no straddling midnight
        self.click('SOMEFRIEND', at=day)
        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=OperationalError('blip')), \
                mock.patch.object(rollup_funnel_events, 'retry', side_effect=DatabaseError('retrying')) as retry:
            with self.assertRaises(DatabaseError):
                rollup_funnel_events.apply(throw=True)  # the nightly run: no date given
        retry.assert_called_once()
        self.assertEqual(retry.call_args.kwargs['kwargs'], {'target_date_str': day.astimezone(dt_timezone.utc).date().isoformat(), 'nightly': True})
        self.assertEqual(retry.call_args.kwargs['countdown'], 300)

    def test_unreadable_list_still_shows_totals(self):
        self.click('CONFIO4WORLD')
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=RuntimeError('down')):
            context = sections.funnels(sections.Window.current())
        self.assertEqual(context['referral_funnel_stats']['link_clicked_total'], 1)
        self.assertNotIn('referral_cohort_breakdown', context)
        self.assertIn('invite_funnel_raw_url', context)

    def test_unknown_kind_gets_a_trend_column(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(kind='partner')
        self.click('MARIA.UGC')
        context = sections.funnels(sections.Window.current())
        self.assertEqual(context['referral_trend_brand_labels'], ['partner'])
        self.assertEqual(context['referral_daily_trend'][0]['brand'][0]['clicks'], 1)

    def test_update_username_fails_closed(self):
        from django.db import DatabaseError
        from users.models_analytics import TrackedReferralAccount
        from users.schema import UpdateUsername

        user = self.user('plainuser')
        info = mock.Mock()
        info.context.user = user
        with mock.patch.object(TrackedReferralAccount.objects, 'filter', side_effect=DatabaseError('down')), \
                self.assertLogs('users.models_analytics', 'ERROR'):
            result = UpdateUsername.mutate(None, info, 'plainuser2')
        self.assertFalse(result.success)
        self.assertIn('Inténtalo de nuevo', result.error)  # not a false 'your links use it'

    def test_dashboard_raw_days_follow_the_known_referrer_like_the_rollup(self):
        from achievements.models import UserReferral

        self.track('maria')
        friend = self.user('her-friend')
        UserReferral.objects.create(referred_user=friend, referrer_user=self.user('maria_before'),
                                    referrer_identifier='maria')
        self.click(event_name='referral_attached', user=friend, properties={'referral_code': 'MARIA'})
        rows = {row['label']: row['referral_attached']
                for row in sections.funnels(sections.Window.current())['referral_cohort_breakdown']}
        self.assertEqual((rows['UGC creator @maria'], rows['User-driven / other referrals']), (0, 1))

    def test_unreadable_list_hides_the_split_tables(self):
        from django.template.loader import render_to_string

        self.click('SOMEFRIEND')
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=RuntimeError('down')):
            html = render_to_string('admin/dash/_referral_funnel.html',
                                    sections.funnels(sections.Window.current()))
        self.assertNotIn('Referral Cohort Split (90d)', html)
        self.assertNotIn('Referral Daily Trend', html)

    def test_note_edit_on_an_active_row_with_a_leftover_date(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        left = timezone.now() - timedelta(days=5)
        TrackedReferralAccount.objects.filter(pk=account.pk).update(deactivated_at=left)
        account.refresh_from_db()
        local = timezone.localtime(left)
        # As the admin renders it: to the second.
        form = self.admin_form({'is_active': True, 'note': 'just a note',
                                'deactivated_at_0': local.date().isoformat(),
                                'deactivated_at_1': local.strftime('%H:%M:%S')}, instance=account, superuser=False)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        account.refresh_from_db()
        self.assertEqual((account.note, account.deactivated_at, account.inactive_periods), ('just a note', None, []))

    def test_non_superuser_can_end_a_row_with_bad_stored_periods(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(inactive_periods=[['bad', 'x']])
        account.refresh_from_db()
        form = self.admin_form({'is_active': False, 'note': 'ended', 'deactivated_at_0': '',
                                'deactivated_at_1': ''}, instance=account, superuser=False)
        self.assertTrue(form.is_valid(), form.errors)

    def test_deposit_lands_with_its_attach_row(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track()
        rows = []
        for name, data in (('payee', {'source_type': 'send_invite'}),
                           ('adpayee', {'source_type': 'send_invite', 'utm_medium': 'paid'})):
            referral = UserReferral.objects.create(referred_user=self.user(name), referrer_identifier='maria.ugc',
                                                   attribution_data=data)
            for event in ('referral_attached', 'first_deposit'):
                rows.append({'event_name': event, 'source_type': 'referral_link', 'channel': '',
                             'user_id': referral.referred_user_id, 'created_at': timezone.now(),
                             'properties': {'referral_code': 'MARIA.UGC', **data}})
        self.assertEqual(classify_funnel_events(rows), ['ugc_mariaugc', 'ugc_mariaugc', 'paid_ads', 'paid_ads'])

    def test_share_taps_cannot_be_moved_into_paid_ads(self):
        from users.funnel import classify_funnel_events

        self.track_seeded()
        founder = get_user_model().objects.get(username='julianmoonluna')
        tap = {'event_name': 'referral_whatsapp_share_tapped', 'source_type': 'referral_link',
               'channel': 'tiktok_ads', 'user_id': founder.pk, 'created_at': timezone.now(),
               'properties': {'referral_code': 'JULIANMOONLUNA', 'utm_medium': 'paid'}}
        self.assertEqual(classify_funnel_events([tap]), ['creator_julianmoonluna'])

    def test_new_active_row_with_a_date_ends_nothing(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = TrackedReferralAccount.objects.create(
            user=self.user('fresh.ugc'), kind='ugc_creator', deactivated_at=timezone.now() - timedelta(days=3))
        self.assertEqual((account.deactivated_at, account.inactive_periods), (None, []))

    def test_leftover_future_date_blocks_no_unrelated_edit(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        future = timezone.now() + timedelta(days=3)
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False, deactivated_at=future)
        account.refresh_from_db()
        local = timezone.localtime(future)
        posted = {'deactivated_at_0': local.date().isoformat(), 'deactivated_at_1': local.strftime('%H:%M:%S')}
        note_only = self.admin_form({'is_active': False, 'note': 'note', **posted}, instance=account, superuser=False)
        self.assertTrue(note_only.is_valid(), note_only.errors)
        note_only.save()
        account.refresh_from_db()
        self.assertEqual(account.deactivated_at, future)  # kept to the microsecond

        back_on = self.admin_form({'is_active': True, 'note': 'note', 'deactivated_at_0': '',
                                   'deactivated_at_1': ''}, instance=account)
        self.assertTrue(back_on.is_valid(), back_on.errors)
        back_on.save()
        account.refresh_from_db()
        # Never tracked while inactive with a future date: that span stays so (no backwards period).
        self.assertEqual(len(account.inactive_periods), 1)
        self.assertEqual(account.inactive_periods[0][0], '2000-01-01T00:00:00+00:00')

    def test_inactive_referral_puts_all_the_users_rows_in_unknown(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track()
        referral = self.referral('maria.ugc', 'withdrawn')
        UserReferral.objects.filter(pk=referral.pk).update(status='inactive')
        rows = [{'event_name': event, 'source_type': 'referral_link', 'channel': '', 'created_at': timezone.now(),
                 'user_id': referral.referred_user_id, 'properties': {'referral_code': 'MARIA.UGC'}}
                for event in ('referral_attached', 'first_deposit')]
        self.assertEqual(classify_funnel_events(rows), ['unknown', 'unknown'])

    def test_deleted_earlier_referral_does_not_split_the_users_rows(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track()
        friend = self.user('two-referrals')
        # Live duplicates can't exist (uniq_live_referral_per_referee): an earlier, deleted one is ignored.
        old = UserReferral.objects.create(referred_user=friend, referrer_identifier='peer',
                                          referrer_user=self.user('peer'))
        UserReferral.all_objects.filter(pk=old.pk).update(deleted_at=timezone.now())
        UserReferral.objects.create(referred_user=friend, referrer_identifier='maria.ugc')
        rows = [{'event_name': event, 'source_type': 'referral_link', 'channel': '', 'created_at': timezone.now(),
                 'user_id': friend.pk, 'properties': {'referral_code': 'PEER'}}
                for event in ('referral_attached', 'signup_completed', 'first_deposit')]
        self.assertEqual(classify_funnel_events(rows), ['ugc_mariaugc'] * 3)

    def test_builtin_cohort_name_is_counted_once(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, TrackedReferralAccount

        for name, builtin in (('maria.ugc', 'user_driven'), ('ana.ugc', 'paid_ads')):
            account = self.track(name)
            TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort=builtin)
        w = sections.Window.current()
        FunnelDailyRollup.objects.create(date=w.today_arg - timedelta(days=2), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=4,
                                         unique_users=0)
        FunnelDailyRollup.objects.create(date=w.today_arg - timedelta(days=2), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='paid_ads', count=3, unique_users=0)
        context = sections.funnels(w)
        rows = context['referral_cohort_breakdown']
        self.assertEqual(sum(row['link_clicks'] for row in rows), context['referral_funnel_stats']['link_clicked_total'])

    def test_migration_unseed_folds_tracked_cohorts_back(self):
        import importlib
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.models_analytics import FunnelDailyRollup

        unseed = importlib.import_module('users.migrations.0069_tracked_referral_account').unseed
        day = (timezone.now() - timedelta(days=3)).date()
        for cohort, count in (('official_confio4world', 2), ('ugc_maria', 3), ('user_driven', 5),
                              ('creator_julianmoonluna', 7), ('creator_other', 1)):
            FunnelDailyRollup.objects.create(date=day, event_name='referral_link_clicked',
                                             source_type='referral_link', cohort=cohort, count=count, unique_users=0)
        referral = self.referral('somebody', 'f')
        UserReferral.objects.filter(pk=referral.pk).update(cohort='ugc_maria')
        unseed(self._migration_apps(), None)
        self.assertEqual(dict(FunnelDailyRollup.objects.values_list('cohort', 'count')),
                         {'user_driven': 11, 'creator_julianmoonluna': 7})
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'user_driven')

    def test_dashboard_raw_days_match_the_rollup(self):
        from datetime import datetime, time, timedelta, timezone as dt_timezone
        from achievements.models import UserReferral
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import rollup_funnel_events

        self.track_seeded()
        w = sections.Window.current()
        day = datetime.combine(w.today_arg - timedelta(days=1), time(12), tzinfo=dt_timezone.utc)
        founder = get_user_model().objects.get(username='julianmoonluna')
        friend = self.user('dep-friend')
        UserReferral.objects.create(referred_user=friend, referrer_user=founder, referrer_identifier='julianmoonluna')
        self.click(event_name='first_deposit', user=friend, at=day)
        self.click(event_name='referral_whatsapp_share_tapped', user=founder, at=day,
                   properties={'referral_code': 'JULIANMOONLUNA'})
        self.click('CONFIO4WORLD', at=day)
        self.click(at=day, properties={'referral_code': 'CONFIO4WORLD', 'utm_source': 'tiktok_ads'})
        self.click(at=day, properties={'referral_code': 'CONFIO4WORLD', 'click_channel': 'tiktok_ads'})
        self.click(at=day, properties={'referral_code': 'CONFIO4WORLD', 'channel': False,
                                       'click_channel': 'tiktok_ads'})

        def split():
            return {row['label']: (row['share_taps'], row['link_clicks'], row['first_deposits'])
                    for row in sections.funnels(w)['referral_cohort_breakdown']}

        raw = split()
        rollup_funnel_events(day.date().isoformat())
        self.assertTrue(FunnelDailyRollup.objects.filter(date=day.date()).exists())
        self.assertEqual(split(), raw)
        self.assertEqual(raw['Creator @julianmoonluna'], (1, 0, 1))
        self.assertEqual(raw['Paid ads'][1], 3)

    def test_new_account_never_takes_a_label_from_history(self):
        from achievements.models import UserReferral

        referral = self.referral('someone', 'old-friend')
        UserReferral.objects.filter(pk=referral.pk).update(cohort='ugc_mariaugc')  # a removed account's past
        self.assertEqual(self.track('maria.ugc').cohort, 'ugc_mariaugc_2')

    def test_relabel_rebuilds_a_day_with_only_a_referred_users_rows(self):
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        clock = mock.patch('django.utils.timezone.now', return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        account = self.track()
        day = now - timedelta(days=5)
        friend = self.user('deposit-only')
        UserReferral.objects.create(referred_user=friend, referrer_user=account.user, referrer_identifier='maria.ugc')
        self.click(event_name='first_deposit', user=friend, at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='first_deposit', source_type='referral_link',
                                         cohort='user_driven', count=1, unique_users=0)
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 1)
        self.assertEqual(FunnelDailyRollup.objects.get(event_name='first_deposit').cohort, 'ugc_mariaugc')

    def test_migration_seed_matches_prod_cased_usernames(self):
        import importlib
        from users.models_analytics import TrackedReferralAccount

        seed = importlib.import_module('users.migrations.0069_tracked_referral_account').seed
        for name in ('JulianMoonLuna', 'Confio4World', 'CONFIO4BRASIL'):
            self.user(name)
        seed(self._migration_apps(), None)
        self.assertEqual(set(TrackedReferralAccount.objects.values_list('cohort', flat=True)),
                         {'creator_julianmoonluna', 'official_confio4world', 'official_confio4brasil'})

    def test_user_admin_change_page_shows_a_locked_name_read_only(self):
        from django.urls import reverse

        account = self.track('maria_ugc')
        staff = get_user_model().objects.create(username='staff_admin', firebase_uid='cohort-staff',
                                                is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        # The site also wants a 2FA-verified session; that isn't what this tests.
        with mock.patch.object(confio_admin_site, 'has_permission', return_value=True):
            page = self.client.get(reverse('confio_admin:users_user_change', args=[account.user_id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="username"')

    def _migration_apps(self):
        # The models as the migration sees them (no live save() or signals).
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection).loader.project_state(('users', '0069_tracked_referral_account')).apps

    def _relabel_clock(self):
        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        clock = mock.patch('django.utils.timezone.now', return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        return now

    def test_relabel_skips_a_row_with_a_builtin_label(self):
        from users.models_analytics import TrackedReferralAccount
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='user_driven')
        self.referral('peer-one', 'peer-friend')
        result = relabel_tracked_referral_history([account.pk])
        self.assertEqual((result['accounts'], result['referrals_relabeled']), (0, 0))

    def test_relabel_rebuilds_a_day_with_only_the_accounts_own_share_taps(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        account = self.track()
        day = now - timedelta(days=4)
        self.click(event_name='referral_whatsapp_share_tapped', user=account.user, at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_whatsapp_share_tapped',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=1)
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 1)
        self.assertEqual(FunnelDailyRollup.objects.get(event_name='referral_whatsapp_share_tapped').cohort,
                         'ugc_mariaugc')

    def test_relabel_finds_a_referral_known_only_by_its_attribution_code(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        referral = self.referral('nobody', 'attr-friend')
        UserReferral.objects.filter(pk=referral.pk).update(
            referrer_identifier='', referrer_user=None, cohort='user_driven',
            attribution_data={'properties': {'referral_code': '@Maria.UGC'}})
        account = self.track()
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')

    def test_uppercase_paid_channel_column_is_paid(self):
        from users.funnel import classify_funnel_events

        self.track()
        row = {'event_name': 'referral_link_clicked', 'source_type': 'referral_link', 'channel': 'TikTok_Ads',
               'created_at': timezone.now(), 'user_id': None,
               'properties': {'referral_code': 'MARIA.UGC', 'click_channel': 'other'}}
        self.assertEqual(classify_funnel_events([row]), ['paid_ads'])

    def test_daily_trend_shows_tracked_accounts_share_taps(self):
        account = self.track()
        self.click(event_name='referral_whatsapp_share_tapped', user=account.user,
                   properties={'referral_code': 'MARIA.UGC'})
        context = sections.funnels(sections.Window.current())
        labels = context['referral_trend_brand_labels']
        today = context['referral_daily_trend'][0]
        self.assertEqual(today['brand'][labels.index('UGC creator')]['shares'], 1)
        self.assertEqual(today['user_shares'], 0)

    @override_settings(APP_CHECK_ENFORCE=False)
    def test_sign_in_keeps_a_locked_name(self):
        from types import SimpleNamespace
        from users import web3auth_schema
        from users.web3auth_schema import Web3AuthLoginMutation

        account = self.track('maria.ugc')  # not a compliant name: sign-in would rewrite it
        get_user_model().objects.filter(pk=account.user_id).update(firebase_uid='signin-maria')
        real = web3auth_schema.normalize_username_on_sign_in

        def normalize_then_stop(user, seed):
            real(user, seed)
            raise RuntimeError('test stop after normalisation')

        claims = {'uid': 'signin-maria', 'email': 'maria@example.com', 'firebase': {'sign_in_provider': 'google.com'}}
        request = SimpleNamespace(META={}, headers={})
        with mock.patch('firebase_admin.auth.verify_id_token', return_value=claims), \
                mock.patch('security.login_restrictions.login_is_restricted', return_value=False), \
                mock.patch.object(web3auth_schema, 'normalize_username_on_sign_in',
                                  side_effect=normalize_then_stop) as normalize:
            try:
                Web3AuthLoginMutation.mutate(None, SimpleNamespace(context=request), firebase_id_token='token')
            except RuntimeError:
                pass
        normalize.assert_called_once()
        self.assertEqual(get_user_model().objects.get(pk=account.user_id).username, 'maria.ugc')

    def test_superuser_malformed_periods_are_form_errors(self):
        from datetime import timedelta

        account = self.track()
        account.is_active = False
        account.deactivated_at = timezone.now() - timedelta(days=2)
        account.save()
        local = timezone.localtime(account.deactivated_at)
        for bad in ('{"a": 1}', '"text"', '[1, 2]', '[["x", "y"]]'):
            form = self.admin_form({'is_active': False, 'note': '', 'inactive_periods': bad,
                                    'deactivated_at_0': local.date().isoformat(),
                                    'deactivated_at_1': local.strftime('%H:%M:%S')}, instance=account)
            self.assertFalse(form.is_valid(), bad)

    def _attach_row(self, user_id, code=''):
        return {'event_name': 'referral_attached', 'source_type': 'referral_link', 'channel': '',
                'created_at': timezone.now(), 'user_id': user_id,
                'properties': {'referral_code': code} if code else {}}

    def test_code_only_in_nested_properties_files_rows_and_referral_alike(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events
        from users.tasks import relabel_tracked_referral_history

        referral = self.referral('placeholder', 'nested-friend')
        UserReferral.objects.filter(pk=referral.pk).update(
            referrer_identifier='', cohort='user_driven', attribution_data={'properties': {'referral_code': 'maria.ugc'}})
        account = self.track()
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')
        self.assertEqual(classify_funnel_events([self._attach_row(referral.referred_user_id)]), ['ugc_mariaugc'])

    def test_relabel_finds_an_identifier_with_spaces(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        referral = self.referral('placeholder', 'spaced-friend')
        UserReferral.objects.filter(pk=referral.pk).update(referrer_identifier=' @Maria.UGC ', cohort='user_driven')
        account = self.track()
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')

    def test_non_dict_attribution_data_breaks_nothing(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        referral = self.referral('maria.ugc', 'legacy-friend')
        UserReferral.objects.filter(pk=referral.pk).update(attribution_data=['legacy'], cohort='')
        self.click(event_name='referral_attached', user=referral.referred_user, properties={'referral_code': 'MARIA.UGC'})
        context = sections.funnels(sections.Window.current())
        row = next(r for r in context['referral_cohort_breakdown'] if r['label'] == 'UGC creator @maria.ugc')
        self.assertEqual(row['referral_attached'], 1)
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')

    def test_relabel_rebuilds_days_even_if_one_referral_cannot_be_derived(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup

        now = self._relabel_clock()
        account = self.track()
        self.referral('maria.ugc', 'broken-friend')
        day = now - timedelta(days=4)
        self.click('MARIA.UGC', at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        with mock.patch.object(UserReferral, '_derive_cohort', side_effect=RuntimeError('bad row')), \
                mock.patch.object(UserReferral, '_derive_cohort_by_rules', side_effect=RuntimeError('bad row')), \
                self.assertLogs('users.tasks', 'ERROR'):
            result = relabel_tracked_referral_history([account.pk], all_days=True)
        self.assertEqual(result['referrals_relabeled'], 0)
        self.assertEqual(result['days_rebuilt'], 1)
        self.assertEqual(FunnelDailyRollup.objects.get().cohort, 'ugc_mariaugc')

    def test_unticking_with_a_leftover_date_ends_now(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        stale = timezone.now() - timedelta(days=60)
        TrackedReferralAccount.objects.filter(pk=account.pk).update(deactivated_at=stale)
        account.refresh_from_db()
        local = timezone.localtime(stale)
        form = self.admin_form({'is_active': False, 'note': 'ended', 'deactivated_at_0': local.date().isoformat(),
                                'deactivated_at_1': local.strftime('%H:%M:%S')}, instance=account, superuser=False)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        account.refresh_from_db()
        self.assertGreater(account.deactivated_at, timezone.now() - timedelta(minutes=1))

    def test_row_with_no_label_is_ignored(self):
        from users.funnel import tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='')
        from users.funnel import clear_tracked_referral_cache
        clear_tracked_referral_cache()
        with self.assertLogs('users.funnel', 'ERROR'):
            self.assertEqual(tracked_referral_accounts().cohort_for('MARIA.UGC'), '')
        labels = [r['label'] for r in sections.funnels(sections.Window.current())['referral_cohort_breakdown']]
        self.assertFalse(any('maria.ugc' in label for label in labels))

    def test_unreadable_periods_are_named_on_the_dashboard(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(inactive_periods=[['nope', 'nope']])
        from users.funnel import clear_tracked_referral_cache
        clear_tracked_referral_cache()
        with self.assertLogs('users.funnel', 'ERROR'):
            labels = [r['label'] for r in sections.funnels(sections.Window.current())['referral_cohort_breakdown']]
        self.assertIn('UGC creator @maria.ugc (untracked: unreadable inactive periods)', labels)

    def test_locked_account_cannot_change_case_either(self):
        from users.schema import UpdateUsername

        account = self.track('maria_ugc')
        info = mock.Mock()
        info.context.user = account.user
        result = UpdateUsername.mutate(None, info, 'Maria_UGC')
        self.assertFalse(result.success)
        self.assertIn('enlaces de invitación', result.error)

    def test_prune_still_runs_when_the_rollup_fails(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rollup_funnel_events

        old = self.click('OLD', at=timezone.now() - timedelta(days=120))
        FunnelDailyRollup.objects.create(date=(timezone.now() - timedelta(days=120)).date(),
                                         event_name='referral_link_clicked', source_type='referral_link',
                                         cohort='user_driven', count=1, unique_users=0)  # rolled up long ago
        day = timezone.now() - timedelta(days=2)
        self.click('SOMEFRIEND', at=day)
        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=RuntimeError('broken')):
            with self.assertRaises(RuntimeError):
                rollup_funnel_events.apply(args=[day.date().isoformat()], throw=True)
        self.assertFalse(FunnelEvent.objects.filter(pk=old.pk).exists())

    def test_username_lock_fails_closed_on_a_real_query_error(self):
        from django.db import connection, transaction
        from users.models_analytics import TrackedReferralAccount

        user = self.user('someone-else')

        def failing(execute, sql, params, many, context):
            if 'users_trackedreferralaccount' in sql:
                return execute('SELECT 1/0', (), many, context)  # a real error in Postgres
            return execute(sql, params, many, context)

        with transaction.atomic():
            with connection.execute_wrapper(failing), self.assertLogs('users.models_analytics', 'ERROR'):
                self.assertTrue(TrackedReferralAccount.locks_username(user.pk))
            # The caller's transaction is still usable.
            self.assertTrue(get_user_model().objects.filter(pk=user.pk).exists())

    def test_deleted_only_referral_puts_all_the_users_rows_in_unknown(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events

        self.track()
        referral = self.referral('maria.ugc', 'deleted-ref')
        UserReferral.all_objects.filter(pk=referral.pk).update(deleted_at=timezone.now())
        rows = [{**self._attach_row(referral.referred_user_id, 'MARIA.UGC'), 'event_name': event}
                for event in ('referral_attached', 'signup_completed', 'first_deposit')]
        self.assertEqual(classify_funnel_events(rows), ['unknown'] * 3)

    def test_inactive_row_with_a_future_date_is_not_tracked(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache, tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(
            is_active=False, deactivated_at=timezone.now() + timedelta(days=30))
        clear_tracked_referral_cache()
        with self.assertLogs('users.funnel', 'ERROR'):
            accounts = tracked_referral_accounts()
        self.assertEqual(accounts.cohort_for('MARIA.UGC'), '')
        self.assertEqual(accounts.cohort_for('MARIA.UGC', at=timezone.now() - timedelta(days=5)), '')

    def test_editing_a_row_with_no_label_keeps_it_unlabelled(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='')
        account.refresh_from_db()
        form = self.admin_form({'is_active': True, 'note': 'note', 'deactivated_at_0': '', 'deactivated_at_1': ''},
                               instance=account, superuser=False)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        account.refresh_from_db()
        self.assertEqual(account.cohort, '')

    def test_relabel_action_skips_ignored_rows_and_says_so(self):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='paid_ads')
        request = RequestFactory().post('/')
        request.user = get_user_model().objects.create(username='staff_two', firebase_uid='cohort-staff2',
                                                       is_staff=True, is_superuser=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        with mock.patch.object(admin, '_enqueue_relabel') as enqueue:
            admin.relabel_history(request, TrackedReferralAccount.objects.filter(pk=account.pk))
        enqueue.assert_not_called()
        self.assertIn('Not re-labeled', [str(m) for m in request._messages][0])
        self.assertIn(' carries an empty', [str(m) for m in request._messages][0])  # one account

    def test_codes_with_extra_at_signs_and_spaces_match(self):
        from achievements.models import UserReferral
        from users.funnel import _code
        from users.tasks import relabel_tracked_referral_history

        self.assertEqual(_code(' @ maria.ugc '), 'MARIA.UGC')
        referral = self.referral('placeholder', 'odd-friend')
        UserReferral.objects.filter(pk=referral.pk).update(referrer_identifier='@@ maria.ugc', cohort='user_driven')
        account = self.track()
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.objects.get(pk=referral.pk).cohort, 'ugc_mariaugc')

    def test_reactivating_over_unreadable_periods_is_refused_not_a_crash(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(
            is_active=False, deactivated_at=timezone.now() - timedelta(days=3), inactive_periods=5)
        account.refresh_from_db()
        form = self.admin_form({'is_active': True, 'note': '', 'deactivated_at_0': '', 'deactivated_at_1': ''},
                               instance=account, superuser=False)
        self.assertFalse(form.is_valid())
        self.assertIn('superuser must correct them', str(form.errors))
        account.is_active = True  # a code path without the form: no crash, left untracked
        with self.assertLogs('users.models_analytics', 'ERROR'):
            account.save()
        account.refresh_from_db()
        self.assertEqual(account.inactive_periods, 5)

    def test_relabel_command_names_ignored_accounts(self):
        from io import StringIO
        from django.core.management import call_command
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='')
        err = StringIO()
        call_command('relabel_tracked_referrals', '--account-id', str(account.pk), stdout=StringIO(), stderr=err)
        self.assertIn('Skipping account', err.getvalue())

    def test_reactivating_a_future_dated_row_keeps_that_span_untracked(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache, tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(
            is_active=False, deactivated_at=timezone.now() + timedelta(days=30))
        account.refresh_from_db()
        form = self.admin_form({'is_active': True, 'note': '', 'deactivated_at_0': '', 'deactivated_at_1': ''},
                               instance=account, superuser=False)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        clear_tracked_referral_cache()
        accounts = tracked_referral_accounts()
        self.assertEqual(accounts.cohort_for('MARIA.UGC', at=timezone.now() - timedelta(days=10)), '')
        self.assertEqual(accounts.cohort_for('MARIA.UGC', at=timezone.now() + timedelta(seconds=5)), 'ugc_mariaugc')

    def test_relabel_finds_a_day_of_legacy_clicks_with_odd_codes(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        day = now - timedelta(days=4)
        self.click(' @@maria.ugc ', at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        account = self.track()
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 1)
        self.assertEqual(list(FunnelDailyRollup.objects.values_list('cohort', flat=True)), ['ugc_mariaugc'])

    def test_non_dict_event_properties_do_not_stop_the_rollup(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rollup_funnel_events

        day = timezone.now() - timedelta(days=2)
        odd = self.click(at=day, event_name='whatsapp_share_tapped', channel='whatsapp')
        FunnelEvent.objects.filter(pk=odd.pk).update(properties=['legacy'], source_type='send_invite')
        self.click('SOMEFRIEND', at=day)
        rollup_funnel_events(day.date().isoformat())
        self.assertEqual(FunnelDailyRollup.objects.filter(date=day.date()).count(), 2)

    def test_deposit_of_a_deleted_referred_user_lands_with_its_attach(self):
        from users.funnel import classify_funnel_events

        self.track()
        rows = [{**self._attach_row(None, 'MARIA.UGC'), 'event_name': event}
                for event in ('referral_attached', 'signup_completed', 'first_deposit')]
        self.assertEqual(classify_funnel_events(rows), ['ugc_mariaugc'] * 3)

    def test_row_created_inactive_outside_the_admin_is_never_tracked(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache, tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        TrackedReferralAccount.objects.create(user=self.user('ana.ugc'), kind='ugc_creator', is_active=False)
        clear_tracked_referral_cache()
        accounts = tracked_referral_accounts()
        self.assertEqual(accounts.cohort_for('ANA.UGC', at=timezone.now() - timedelta(days=30)), '')

    def test_editing_an_ignored_row_warns_instead_of_queueing(self):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(cohort='paid_ads')
        account.refresh_from_db()
        request = RequestFactory().post('/')
        request.user = get_user_model().objects.create(username='staff_three', firebase_uid='cohort-staff3',
                                                       is_staff=True, is_superuser=False)
        request.session = {}
        request._messages = FallbackStorage(request)
        admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        form = mock.Mock(changed_data=['is_active'])
        account.is_active = False
        with mock.patch.object(admin, '_enqueue_relabel') as enqueue:
            admin.save_model(request, account, form, change=True)
        enqueue.assert_not_called()
        self.assertTrue(any('Not re-labeled' in str(m) for m in request._messages))

    def test_add_form_has_active_read_only(self):
        from django.test import RequestFactory
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount

        request = RequestFactory().get('/')
        request.user = mock.Mock(is_superuser=True)
        admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        self.assertIn('is_active', admin.get_readonly_fields(request, None))

    def test_saving_an_account_refreshes_the_cached_list_without_a_manual_clear(self):
        from users.funnel import tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        self.assertEqual(tracked_referral_accounts().cohort_for('ANA_UGC'), '')  # warm the cache
        import users.funnel as funnel
        with self.captureOnCommitCallbacks(execute=True):
            TrackedReferralAccount.objects.create(user=self.user('ana_ugc'), kind='ugc_creator')
            # Another read before the commit cached the old list: the clear on commit drops it.
            funnel._tracked_cache.update(at=__import__('time').monotonic(), accounts=funnel.TrackedAccounts())
        self.assertEqual(tracked_referral_accounts().cohort_for('ANA_UGC'), 'ugc_ana_ugc')

    def test_deposit_attribution_carries_the_code_without_attribution_data(self):
        from achievements.models import UserReferral
        from ramps.signals import _first_deposit_referral_attribution

        referral = self.referral('@Maria.UGC', 'no-data-friend')
        UserReferral.objects.filter(pk=referral.pk).update(attribution_data={})
        properties, _ = _first_deposit_referral_attribution(referral.referred_user_id)
        self.assertEqual(properties, {'referral_code': 'MARIA.UGC'})

    def test_relabel_rebuilds_days_of_a_referral_deleted_since(self):
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        account = self.track()
        friend = self.user('gone-ref')
        referral = UserReferral.objects.create(referred_user=friend, referrer_user=account.user,
                                               referrer_identifier='maria.ugc')
        day = now - timedelta(days=4)
        self.click(event_name='first_deposit', user=friend, at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='first_deposit', source_type='referral_link',
                                         cohort='ugc_mariaugc', count=1, unique_users=1)
        UserReferral.all_objects.filter(pk=referral.pk).update(deleted_at=now)
        self.assertEqual(relabel_tracked_referral_history([account.pk])['days_rebuilt'], 1)
        self.assertEqual(FunnelDailyRollup.objects.get(event_name='first_deposit').cohort, 'unknown')

    def test_relabel_rebuilds_the_other_days_when_one_fails(self):
        from datetime import timedelta
        from django.db import DatabaseError, OperationalError
        from users import tasks
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        account = self.track()
        days = [now - timedelta(days=n) for n in (3, 4, 5)]
        from users.models_analytics import FunnelDailyRollup
        for day in days:
            self.click('MARIA.UGC', at=day)
            FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                             source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        real = tasks.rebuild_funnel_rollup_day
        done = []

        def flaky(day, source_type=None):
            if day == days[1].date():
                raise OperationalError('lock wait')
            done.append(day)
            return real(day, source_type=source_type)

        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=flaky), \
                mock.patch.object(relabel_tracked_referral_history, 'retry',
                                  side_effect=DatabaseError('retrying')) as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(DatabaseError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        self.assertEqual(sorted(done), sorted([days[0].date(), days[2].date()]))
        self.assertEqual(retry.call_args.kwargs['kwargs'], {'account_ids': [account.pk], 'all_days': False})

    def test_admin_says_when_the_relabel_could_not_be_queued(self):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory
        from users.admin_analytics import TrackedReferralAccountAdmin
        from users.models_analytics import TrackedReferralAccount
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        request = RequestFactory().post('/')
        request.user = get_user_model().objects.create(username='staff_four', firebase_uid='cohort-staff4',
                                                       is_staff=True, is_superuser=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        admin = TrackedReferralAccountAdmin(TrackedReferralAccount, confio_admin_site)
        with self.assertLogs('users.admin_analytics', 'ERROR'), \
                mock.patch.object(relabel_tracked_referral_history, 'apply_async', side_effect=OSError('broker down')), \
                self.captureOnCommitCallbacks(execute=True):
            admin.relabel_history(request, TrackedReferralAccount.objects.filter(pk=account.pk))
        texts = [str(m) for m in request._messages]
        self.assertTrue(any('Could not queue' in t for t in texts))
        self.assertTrue(any(f'--account-id {account.pk}' in t for t in texts))  # runnable as written
        self.assertFalse(any('Asked for' in t for t in texts))

    def test_attach_event_uses_the_attribution_code_without_an_identifier(self):
        from achievements.models import UserReferral

        friend = self.user('attr-only')
        with mock.patch('users.funnel.emit_referral_signup_step') as emit:
            UserReferral.objects.create(referred_user=friend, referrer_identifier='',
                                        attribution_data={'referral_code': '@Maria.UGC'})
        self.assertTrue(emit.called)
        self.assertEqual(emit.call_args_list[0].kwargs['referrer_identifier'], 'MARIA.UGC')

    def test_relabel_retries_a_database_error_outside_the_day_loop(self):
        from django.db import DatabaseError, OperationalError
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=OperationalError('blip')), \
                mock.patch.object(relabel_tracked_referral_history, 'retry',
                                  side_effect=DatabaseError('retrying')) as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(DatabaseError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        self.assertEqual(retry.call_args.kwargs['kwargs'], {'account_ids': [account.pk], 'all_days': False})

    def test_signup_step_dedupe_key_keeps_its_earlier_spelling(self):
        from users.funnel import emit_referral_signup_step

        with mock.patch('users.funnel.emit_once') as emit:
            emit_referral_signup_step('referral_attached', user=self.user('dedupe-u'), referrer_identifier=' @foo')
        self.assertEqual(emit.call_args.kwargs['dedupe_key'], 'referral_attached:referral_link:@FOO')
        self.assertEqual(emit.call_args.kwargs['properties']['referral_code'], 'FOO')

    def test_relabel_retries_a_database_error_in_the_unclassified_step_after_the_days(self):
        from datetime import timedelta
        from django.db import DatabaseError, OperationalError
        from users.models_analytics import FunnelDailyRollup
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        account = self.track()
        day = now - timedelta(days=4)
        self.click('MARIA.UGC', at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        with mock.patch('users.tasks.relabel_unclassified_referrals', side_effect=OperationalError('lock timeout')), \
                mock.patch.object(relabel_tracked_referral_history, 'retry',
                                  side_effect=DatabaseError('retrying')) as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(DatabaseError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        retry.assert_called_once()
        self.assertEqual(FunnelDailyRollup.objects.get().cohort, 'ugc_mariaugc')  # the days still went

    def test_backfill_uses_the_shared_code_rule(self):
        from io import StringIO
        from django.core.management import call_command
        from achievements.models import UserReferral
        from users.models_analytics import FunnelEvent

        friend = self.user('backfill-friend')
        with mock.patch.object(UserReferral, '_emit_funnel_events'):
            UserReferral.objects.create(referred_user=friend, referrer_identifier='',
                                        attribution_data={'properties': {'referral_code': 'maria.ugc'}})
        call_command('backfill_funnel_signup_steps', '--include-historical-referrals', stdout=StringIO())
        codes = set(FunnelEvent.objects.filter(user=friend, event_name='referral_attached')
                    .values_list('properties__referral_code', flat=True))
        self.assertEqual(codes, {'MARIA.UGC'})

    def test_user_admin_says_why_the_name_is_locked(self):
        from django.urls import reverse

        account = self.track('maria_ugc')
        staff = get_user_model().objects.create(username='staff_admin2', firebase_uid='cohort-staff5',
                                                is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        with mock.patch.object(confio_admin_site, 'has_permission', return_value=True):
            page = self.client.get(reverse('confio_admin:users_user_change', args=[account.user_id]))
        self.assertContains(page, 'Username locked')

    def test_user_admin_ignores_a_posted_username_while_locked(self):
        from django.urls import reverse
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        user = self.user('maria_ugc')
        staff = get_user_model().objects.create(username='staff_admin3', firebase_uid='cohort-staff6',
                                                is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        url = reverse('confio_admin:users_user_change', args=[user.pk])
        with mock.patch.object(confio_admin_site, 'has_permission', return_value=True):
            form = self.client.get(url).context['adminform'].form  # opened before the lock
            self.assertIn('username', form.fields)
            data = {}
            for name, field in form.fields.items():
                value = form.initial.get(name, field.initial)
                if value is None:
                    continue
                if hasattr(field.widget, 'decompress'):
                    for i, part in enumerate(field.widget.decompress(value)):
                        if part is not None:
                            data[f'{name}_{i}'] = part
                elif isinstance(value, (list, tuple)):
                    data[name] = [getattr(v, 'pk', v) for v in value]
                elif isinstance(value, bool):
                    if value:
                        data[name] = 'on'
                else:
                    data[name] = getattr(value, 'pk', value)
            TrackedReferralAccount.objects.create(user=user, kind='ugc_creator')
            clear_tracked_referral_cache()
            data['username'] = 'maria_renamed'
            response = self.client.post(url, data, follow=True)
        self.assertEqual(response.redirect_chain[0][1], 302)
        self.assertContains(response, 'The username was not changed')
        user.refresh_from_db()
        self.assertEqual(user.username, 'maria_ugc')

    def test_retry_carries_keyword_arguments(self):
        from django.db import DatabaseError, OperationalError
        from users.tasks import rollup_funnel_events

        from datetime import timedelta

        now = self._relabel_clock()
        day = (now - timedelta(days=3)).date()
        self.click('SOMEFRIEND', at=now - timedelta(days=3))
        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=OperationalError('blip')), \
                mock.patch.object(rollup_funnel_events, 'retry', side_effect=DatabaseError('retrying')) as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(DatabaseError):
                rollup_funnel_events.apply(kwargs={'target_date_str': day.isoformat()}, throw=True)
        self.assertEqual(retry.call_args.kwargs['args'], [])
        self.assertEqual(retry.call_args.kwargs['kwargs'], {'target_date_str': day.isoformat(), 'nightly': False})

    def test_label_falls_back_to_the_user_id_for_a_name_without_letters(self):
        account = self.track('maria_ugc')
        account.delete()
        user = account.user
        get_user_model().objects.filter(pk=user.pk).update(username='ñ.ñ')
        user.refresh_from_db()
        from users.models_analytics import TrackedReferralAccount
        added = TrackedReferralAccount.objects.create(user=user)
        self.assertEqual(added.cohort, f'ugc_u{user.pk}')

    def test_an_end_date_seconds_ahead_is_an_ordinary_end_date(self):
        from datetime import timedelta
        from users.funnel import tracked_referral_accounts, clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        now = self._relabel_clock()
        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False, deactivated_at=now + timedelta(seconds=30))
        clear_tracked_referral_cache()
        accounts = tracked_referral_accounts()
        self.assertEqual(accounts.cohort_for('', user_id=account.user_id, at=now - timedelta(days=3)), account.cohort)

    def test_reactivating_an_end_date_seconds_ahead_keeps_the_history(self):
        from datetime import timedelta
        from users.funnel import clear_tracked_referral_cache, tracked_referral_accounts
        from users.models_analytics import TrackedReferralAccount

        now = self._relabel_clock()
        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False, deactivated_at=now + timedelta(seconds=30))
        account.refresh_from_db()
        account.is_active = True
        account.save()
        self.assertEqual(account.inactive_periods, [])  # nothing ended yet: no zero-length period
        clear_tracked_referral_cache()
        self.assertEqual(tracked_referral_accounts().cohort_for('', user_id=account.user_id, at=now - timedelta(days=3)),
                         account.cohort)

    def test_a_retried_nightly_run_still_prunes_an_empty_day(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rollup_funnel_events

        now = self._relabel_clock()
        self.click('SOMEFRIEND', at=now - timedelta(days=95))
        FunnelDailyRollup.objects.create(date=(now - timedelta(days=95)).date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        day = (now - timedelta(days=1)).date().isoformat()
        result = rollup_funnel_events.apply(kwargs={'target_date_str': day, 'nightly': True}, throw=True).get()
        self.assertNotIn('skipped', result)
        self.assertFalse(FunnelEvent.objects.exists())

    def test_model_and_backfill_milestones_share_a_dedupe_key(self):
        from io import StringIO
        from django.core.management import call_command
        from achievements.models import UserReferral
        from users.models_analytics import FunnelEvent

        friend = self.user('dedupe-friend')
        with self.captureOnCommitCallbacks(execute=True):  # emit_once writes after commit
            UserReferral.objects.create(referred_user=friend, referrer_identifier=' @foo')
        self.assertEqual(FunnelEvent.objects.filter(user=friend, event_name='referral_attached').count(), 1)
        with self.captureOnCommitCallbacks(execute=True):
            call_command('backfill_funnel_signup_steps', '--include-historical-referrals', stdout=StringIO())
        self.assertEqual(FunnelEvent.objects.filter(user=friend, event_name='referral_attached').count(), 1)

    def test_relabel_does_not_retry_a_bug_but_still_rebuilds_the_other_days(self):
        from datetime import timedelta
        from users.tasks import relabel_tracked_referral_history
        from users.models_analytics import FunnelDailyRollup

        now = self._relabel_clock()
        account = self.track()
        for days_ago in (4, 5):
            day = now - timedelta(days=days_ago)
            self.click('MARIA.UGC', at=day)
            FunnelDailyRollup.objects.create(date=day.date(), event_name='referral_link_clicked',
                                             source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        import users.tasks as tasks
        real = tasks.rebuild_funnel_rollup_day
        bad_day = (now - timedelta(days=5)).date()

        def rebuild(day, **kwargs):
            if day == bad_day:
                raise TypeError('odd row')
            return real(day, **kwargs)

        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=rebuild), \
                mock.patch.object(relabel_tracked_referral_history, 'retry') as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(TypeError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        retry.assert_not_called()
        self.assertEqual(FunnelDailyRollup.objects.get(date=(now - timedelta(days=4)).date()).cohort, 'ugc_mariaugc')

    def test_dashboard_totals_survive_a_real_sql_error_in_the_list(self):
        from users.funnel import TrackedAccounts
        from users.models_analytics import TrackedReferralAccount

        self.track()
        bad = TrackedReferralAccount.objects.extra(where=['no_such_column_for_this_test = 1'])
        with mock.patch('users.funnel.tracked_referral_accounts', return_value=TrackedAccounts()), \
                mock.patch.object(TrackedReferralAccount.objects, 'select_related',
                                  side_effect=lambda *a: bad.select_related(*a)), \
                self.assertLogs('config.admin_dashboard_sections', 'ERROR'):
            context = sections.funnels(sections.Window.current())
        self.assertIn('referral_funnel_error', context)
        # The failed read rolled back to its savepoint: the transaction still works.
        self.assertEqual(TrackedReferralAccount.objects.count(), 1)

    def test_user_admin_no_false_warning_for_a_deleted_tracked_user(self):
        from django.http import HttpResponseRedirect
        from django.contrib import messages as django_messages
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory
        from users.admin import UserAdmin

        account = self.track('maria_ugc')
        get_user_model().all_objects.filter(pk=account.user_id).update(deleted_at=timezone.now())
        admin = UserAdmin(get_user_model(), confio_admin_site)
        request = RequestFactory().post('/', {'username': 'maria_ugc'})
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('django.contrib.admin.ModelAdmin.change_view', return_value=HttpResponseRedirect('/')):
            admin.change_view(request, str(account.user_id))
        self.assertFalse([m for m in django_messages.get_messages(request) if 'not changed' in str(m)])
        request = RequestFactory().post('/', {'username': 'maria_renamed'})
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('django.contrib.admin.ModelAdmin.change_view', return_value=HttpResponseRedirect('/')):
            admin.change_view(request, str(account.user_id))
        self.assertTrue([m for m in django_messages.get_messages(request) if 'not changed' in str(m)])

    def _admin_page_data(self, url):
        """GET the change page and return what it would post back."""
        form = self.client.get(url).context['adminform'].form
        data = {}
        for name, field in form.fields.items():
            value = form.initial.get(name, field.initial)
            if value is None:
                continue
            if hasattr(field.widget, 'decompress'):
                for i, part in enumerate(field.widget.decompress(value)):
                    if part is not None:
                        data[f'{name}_{i}'] = part.isoformat() if hasattr(part, 'isoformat') else part
            elif isinstance(value, bool):
                if value:
                    data[name] = 'on'
            elif name == 'inactive_periods':
                data[name] = __import__('json').dumps(value)
                data[f'initial-{name}'] = data[name]
            else:
                data[name] = getattr(value, 'pk', value)
        return data

    def test_a_stale_admin_page_is_refused_rather_than_undoing_someone_elses_change(self):
        from django.urls import reverse
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        staff = get_user_model().objects.create(username='staff_admin4', firebase_uid='cohort-staff7',
                                                is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        url = reverse('confio_admin:users_trackedreferralaccount_change', args=[account.pk])
        with mock.patch.object(confio_admin_site, 'has_permission', return_value=True), \
                mock.patch('users.tasks.relabel_tracked_referral_history.apply_async'):
            data_a = self._admin_page_data(url)  # A opens it: active
            self.assertTrue(data_a.get('opened_version'))
            fresh = TrackedReferralAccount.objects.get(pk=account.pk)
            fresh.is_active = False
            fresh.save()  # B unticks
            data_a['note'] = 'A edits the note'
            response = self.client.post(url, data_a)
            self.assertContains(response, 'This account changed after you opened it')
            saved = TrackedReferralAccount.objects.get(pk=account.pk)
            self.assertEqual((saved.is_active, saved.note), (False, ''))
            # Reloaded, the same edit goes through.
            data_a = self._admin_page_data(url)
            data_a['note'] = 'A edits the note'
            self.assertEqual(self.client.post(url, data_a).status_code, 302)
        saved = TrackedReferralAccount.objects.get(pk=account.pk)
        self.assertEqual((saved.is_active, saved.note), (False, 'A edits the note'))

    def test_a_name_matched_referral_keeps_its_label_after_the_rename(self):
        from achievements.models import UserReferral

        account = self.track('maria_ugc')
        friend = self.user('renamed-friend')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='maria_ugc')
        self.assertEqual(referral.cohort, account.cohort)
        account.is_active = False
        account.save()
        get_user_model().objects.filter(pk=account.user_id).update(username='maria_new')
        from users.funnel import clear_tracked_referral_cache
        clear_tracked_referral_cache()
        referral.save()
        referral.refresh_from_db()
        self.assertEqual(referral.cohort, account.cohort)

    def test_user_admin_page_opened_while_locked_saves_after_the_lock_lifts(self):
        from django.contrib import messages as django_messages
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.http import HttpResponseRedirect
        from django.test import RequestFactory
        from users.admin import UserAdmin

        account = self.track('maria_ugc')
        account.is_active = False
        account.save()
        admin = UserAdmin(get_user_model(), confio_admin_site)
        request = RequestFactory().post('/', {'email': ''})  # the page had no username input
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        self.assertIn('username', admin.get_readonly_fields(request, account.user))  # the stored name is kept
        with mock.patch('django.contrib.admin.ModelAdmin.change_view', return_value=HttpResponseRedirect('/')):
            response = admin.change_view(request, str(account.user_id))
        self.assertEqual(response.status_code, 302)
        self.assertEqual([str(m) for m in django_messages.get_messages(request)], [])

    def test_backfill_filter_uses_the_shared_code_rule(self):
        from io import StringIO
        from django.core.management import call_command
        from achievements.models import UserReferral
        from users.models_analytics import FunnelEvent

        friend, other = self.user('filter-friend'), self.user('filter-other')
        with mock.patch.object(UserReferral, '_emit_funnel_events'):
            UserReferral.objects.create(referred_user=friend, referrer_identifier='',
                                        attribution_data={'referral_code': 'maria.ugc'})
            UserReferral.objects.create(referred_user=other, referrer_identifier='someone')
        with self.captureOnCommitCallbacks(execute=True):
            call_command('backfill_funnel_signup_steps', '--include-historical-referrals',
                         '--referrer-identifier', '@Maria.UGC', stdout=StringIO())
        self.assertEqual(set(FunnelEvent.objects.filter(event_name='referral_attached')
                             .values_list('user_id', flat=True)), {friend.pk})

    def test_a_programming_error_is_not_retried(self):
        from django.db import ProgrammingError
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=ProgrammingError('no table')), \
                mock.patch.object(relabel_tracked_referral_history, 'retry') as retry:
            with self.assertRaises(ProgrammingError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        retry.assert_not_called()

    def test_funnel_keeps_a_renamed_accounts_name_matched_deposit_in_its_row(self):
        from achievements.models import UserReferral
        from users.funnel import classify_funnel_events, clear_tracked_referral_cache

        account = self.track('maria_ugc')
        friend = self.user('renamed-depositor')
        UserReferral.objects.create(referred_user=friend, referrer_identifier='maria_ugc')
        account.is_active = False
        account.save()
        get_user_model().objects.filter(pk=account.user_id).update(username='maria_new')
        clear_tracked_referral_cache()
        rows = [{'event_name': 'first_deposit', 'source_type': 'referral_link', 'user_id': friend.pk,
                 'properties': {'referral_code': 'MARIA_UGC'}, 'created_at': timezone.now()}]
        self.assertEqual(classify_funnel_events(rows), [account.cohort])

    def test_trend_shows_old_paid_share_taps(self):
        from users.models_analytics import FunnelDailyRollup

        w = sections.Window.current()
        FunnelDailyRollup.objects.create(date=w.today_arg - __import__('datetime').timedelta(days=5),
                                         event_name='referral_whatsapp_share_tapped', source_type='referral_link',
                                         cohort='paid_ads', count=3, unique_users=0)
        context = sections.funnels(w)
        self.assertEqual(sum(row['paid_shares'] for row in context['referral_daily_trend']), 3)

    def test_a_partial_save_moves_the_version_the_admin_checks(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        before = TrackedReferralAccount.objects.get(pk=account.pk).updated_at
        account.is_active = False
        account.save(update_fields=['is_active'])
        self.assertGreater(TrackedReferralAccount.objects.get(pk=account.pk).updated_at, before)

    def test_profile_save_with_an_unchanged_legacy_name_succeeds_while_tracked(self):
        from users.schema import UpdateUsername

        account = self.track('maria.ugc')  # a legacy name today's rules refuse
        info = mock.Mock()
        info.context.user = account.user
        result = UpdateUsername.mutate(None, info, 'maria.ugc')
        self.assertTrue(result.success, result.error)

    def test_all_days_relabel_brings_every_referral_to_the_current_rule(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        friend = self.user('old-rule-friend')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='',
                                               attribution_data={'referral_code': 'somefriend'})
        UserReferral.objects.filter(pk=referral.pk).update(cohort='organic')  # the old rule's label
        relabel_tracked_referral_history([], all_days=True)
        referral.refresh_from_db()
        self.assertEqual(referral.cohort, 'user_driven')

    def test_user_admin_says_nothing_about_the_name_when_the_save_failed(self):
        from django.contrib import messages as django_messages
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.http import HttpResponse
        from django.test import RequestFactory
        from users.admin import UserAdmin

        account = self.track('maria_ugc')
        admin = UserAdmin(get_user_model(), confio_admin_site)
        request = RequestFactory().post('/', {'username': 'maria_renamed'})
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('django.contrib.admin.ModelAdmin.change_view', return_value=HttpResponse(status=200)):
            admin.change_view(request, str(account.user_id))  # the form came back with errors
        self.assertFalse([m for m in django_messages.get_messages(request) if 'not changed' in str(m)])

    def test_a_label_filed_after_the_partnership_is_not_kept_after_a_rename(self):
        from datetime import timedelta
        from achievements.models import UserReferral
        from users.funnel import clear_tracked_referral_cache
        from users.models_analytics import TrackedReferralAccount

        now = self._relabel_clock()
        account = self.track('maria_ugc')
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False, deactivated_at=now - timedelta(days=2))
        clear_tracked_referral_cache()
        friend = self.user('late-friend')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='maria_ugc')
        UserReferral.objects.filter(pk=referral.pk).update(cohort=account.cohort)  # filed with a stale list
        get_user_model().objects.filter(pk=account.user_id).update(username='maria_new')
        clear_tracked_referral_cache()
        referral.refresh_from_db()
        referral.save()
        referral.refresh_from_db()
        self.assertEqual(referral.cohort, 'user_driven')

    def test_other_funnels_still_roll_up_when_the_list_is_unreadable(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rebuild_funnel_rollup_day

        now = self._relabel_clock()
        day = now - timedelta(days=2)
        self.click('SOMEFRIEND', at=day)
        other = FunnelEvent.objects.create(event_name='invite_sent', source_type='send_invite')
        FunnelEvent.objects.filter(pk=other.pk).update(created_at=day)
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=RuntimeError('unreadable')):
            with self.assertRaises(RuntimeError):
                rebuild_funnel_rollup_day(day.date())
        self.assertEqual(set(FunnelDailyRollup.objects.values_list('source_type', flat=True)), {'send_invite'})

    def test_prune_keeps_raw_days_that_were_never_rolled_up(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import _prune_rolled_up_raw_events

        now = self._relabel_clock()
        self.click('A', at=now - timedelta(days=100))
        FunnelDailyRollup.objects.create(date=(now - timedelta(days=100)).date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        never = self.click('B', at=now - timedelta(days=95))
        self.click('C', at=now - timedelta(days=93))
        FunnelDailyRollup.objects.create(date=(now - timedelta(days=93)).date(), event_name='referral_link_clicked',
                                         source_type='referral_link', cohort='user_driven', count=1, unique_users=0)
        with self.assertLogs('users.tasks', 'ERROR'):
            _prune_rolled_up_raw_events(now - timedelta(days=90))
        self.assertEqual(set(FunnelEvent.objects.values_list('pk', flat=True)), {never.pk})

    def _old_rollup(self, day, source_type='referral_link'):
        from users.models_analytics import FunnelDailyRollup

        FunnelDailyRollup.objects.create(date=day, event_name='x', source_type=source_type,
                                         cohort='user_driven', count=1, unique_users=0)

    def test_prune_does_not_wait_on_a_day_only_robots_used(self):
        from datetime import timedelta
        from users.models_analytics import FunnelEvent
        from users.tasks import _prune_rolled_up_raw_events

        now = self._relabel_clock()
        robot = self.user('play-robot')
        get_user_model().objects.filter(pk=robot.pk).update(is_platform_test_account=True)
        robot_row = self.click('A', at=now - timedelta(days=95))
        FunnelEvent.objects.filter(pk=robot_row.pk).update(user=robot)
        self.click('B', at=now - timedelta(days=93))
        self._old_rollup((now - timedelta(days=93)).date())
        _prune_rolled_up_raw_events(now - timedelta(days=90))
        self.assertFalse(FunnelEvent.objects.exists())

    def test_prune_keeps_the_referral_rows_of_a_day_only_other_funnels_rolled_up(self):
        from datetime import timedelta
        from users.models_analytics import FunnelEvent
        from users.tasks import _prune_rolled_up_raw_events

        now = self._relabel_clock()
        day = now - timedelta(days=95)
        referral_row = self.click('A', at=day)
        other = FunnelEvent.objects.create(event_name='invite_sent', source_type='send_invite')
        FunnelEvent.objects.filter(pk=other.pk).update(created_at=day)
        self._old_rollup(day.date(), 'send_invite')
        with self.assertLogs('users.tasks', 'ERROR'):
            _prune_rolled_up_raw_events(now - timedelta(days=90))
        self.assertEqual(list(FunnelEvent.objects.values_list('pk', flat=True)), [referral_row.pk])

    def test_prune_keeps_nothing_past_twice_the_retention(self):
        from datetime import timedelta
        from users.models_analytics import FunnelEvent
        from users.tasks import _prune_rolled_up_raw_events

        now = self._relabel_clock()
        self.click('A', at=now - timedelta(days=200))
        _prune_rolled_up_raw_events(now - timedelta(days=90))
        self.assertFalse(FunnelEvent.objects.exists())

    def test_relabel_raises_a_non_transient_unclassified_error_after_the_days(self):
        from django.db import ProgrammingError
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        with mock.patch('users.tasks.relabel_unclassified_referrals', side_effect=ProgrammingError('bug')), \
                mock.patch.object(relabel_tracked_referral_history, 'retry') as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(ProgrammingError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        retry.assert_not_called()

    def test_an_empty_partial_save_saves_nothing(self):
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        before = TrackedReferralAccount.objects.get(pk=account.pk).updated_at
        account.note = 'not written'
        account.save(update_fields=[])
        stored = TrackedReferralAccount.objects.get(pk=account.pk)
        self.assertEqual((stored.updated_at, stored.note), (before, ''))

    def test_all_days_relabel_reaches_soft_deleted_referrals(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        friend = self.user('gone-friend')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='',
                                               attribution_data={'referral_code': 'somefriend'})
        UserReferral.all_objects.filter(pk=referral.pk).update(cohort='organic', deleted_at=timezone.now())
        relabel_tracked_referral_history([], all_days=True)
        self.assertEqual(UserReferral.all_objects.get(pk=referral.pk).cohort, 'user_driven')

    def test_an_end_date_a_little_ahead_of_the_server_is_taken_as_now(self):
        from datetime import timedelta
        from django.core.exceptions import ValidationError

        account = self.track()
        now = timezone.now()
        account.is_active = False
        account.deactivated_at = now + timedelta(seconds=30)  # the browser's "Now", its clock a little ahead
        account.full_clean()
        self.assertLessEqual(account.deactivated_at, timezone.now())
        account.deactivated_at = now + timedelta(minutes=10)
        with self.assertRaises(ValidationError):
            account.full_clean()

    def test_relabel_raises_a_real_bug_rather_than_retrying_for_a_transient_day(self):
        from datetime import timedelta
        from django.db import OperationalError
        from users.tasks import relabel_tracked_referral_history

        now = self._relabel_clock()
        account = self.track()
        for days in (2, 3):
            self.click(account.referral_code, at=now - timedelta(days=days))
            self._old_rollup((now - timedelta(days=days)).date())
        calls = iter([OperationalError('lock timeout'), KeyError('bug')])

        def rebuild(day, source_type=None):
            raise next(calls)

        with mock.patch('users.tasks.rebuild_funnel_rollup_day', side_effect=rebuild), \
                mock.patch.object(relabel_tracked_referral_history, 'retry') as retry, \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(KeyError):
                relabel_tracked_referral_history.apply(args=[[account.pk]], throw=True)
        retry.assert_not_called()

    def test_an_empty_partial_save_leaves_a_reactivation_for_the_real_save(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        TrackedReferralAccount.objects.filter(pk=account.pk).update(
            is_active=False, deactivated_at=timezone.now() - timedelta(days=2))
        account.refresh_from_db()
        account.is_active = True
        account.save(update_fields=[])
        account.save()
        account.refresh_from_db()
        self.assertEqual(len(account.inactive_periods), 1)

    def test_a_stale_copys_unrelated_partial_save_keeps_the_deactivation(self):
        from datetime import timedelta
        from users.models_analytics import TrackedReferralAccount

        account = self.track()
        stale = TrackedReferralAccount.objects.get(pk=account.pk)
        ended = timezone.now() - timedelta(hours=1)
        TrackedReferralAccount.objects.filter(pk=account.pk).update(is_active=False, deactivated_at=ended)
        stale.note = 'x'
        stale.save(update_fields=['note'])
        stored = TrackedReferralAccount.objects.get(pk=account.pk)
        self.assertEqual((stored.is_active, stored.deactivated_at, stored.inactive_periods, stored.note),
                         (False, ended, [], 'x'))

    def test_profile_save_with_a_stored_name_padded_by_spaces_succeeds_while_tracked(self):
        from users.schema import UpdateUsername

        account = self.track('maria_ugc')
        get_user_model().objects.filter(pk=account.user_id).update(username=' maria_ugc ')
        user = get_user_model().objects.get(pk=account.user_id)
        info = mock.Mock()
        info.context.user = user
        self.assertTrue(UpdateUsername.mutate(None, info, 'maria_ugc').success)

    def test_tracking_refuses_a_name_another_user_has_with_spaces_or_another_case(self):
        from django.core.exceptions import ValidationError
        from users.models_analytics import TrackedReferralAccount

        maria = self.user('maria_ugc')
        other = self.user('other-maria')
        get_user_model().objects.filter(pk=other.pk).update(username='MARIA_UGC ')
        with self.assertRaises(ValidationError):
            TrackedReferralAccount(user=maria).full_clean()

    def test_backfill_reroll_skips_the_partly_pruned_day(self):
        from datetime import timedelta
        from users.management.commands.backfill_funnel_signup_steps import dates_safe_to_reroll

        now = self._relabel_clock()
        cutoff_day = (now - timedelta(days=90)).date()
        self.assertEqual(dates_safe_to_reroll({cutoff_day - timedelta(days=1), cutoff_day,
                                               cutoff_day + timedelta(days=1)}, now),
                         [cutoff_day + timedelta(days=1)])
        today = now.date()
        self.assertEqual(dates_safe_to_reroll({today, today - timedelta(days=1)}, now), [])  # not rolled yet
        self._old_rollup(today - timedelta(days=1))
        self.assertEqual(dates_safe_to_reroll({today, today - timedelta(days=1)}, now), [today - timedelta(days=1)])

    def test_backfill_command_rerolls_only_safe_days(self):
        from datetime import timedelta
        from io import StringIO
        from django.core.management import call_command
        from achievements.models import UserReferral

        now = self._relabel_clock()
        dates = {'cutoff': now - timedelta(days=90) + timedelta(hours=1), 'safe': now - timedelta(days=5),
                 'today': now - timedelta(hours=1)}
        for key, moment in dates.items():
            friend = self.user(f'reroll-{key}')
            with mock.patch.object(UserReferral, '_emit_funnel_events'):
                referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='someone')
            UserReferral.objects.filter(pk=referral.pk).update(created_at=moment)
        out = StringIO()
        with mock.patch('users.tasks.rollup_funnel_events') as rollup, self.captureOnCommitCallbacks(execute=True):
            call_command('backfill_funnel_signup_steps', '--include-historical-referrals', '--reroll', stdout=out)
        self.assertEqual([c.args[0] for c in rollup.call_args_list], [str(dates['safe'].date())])
        self.assertIn('Not re-rolling', out.getvalue())

    def test_relabel_command_runs_again_after_a_transient_error(self):
        import io

        from django.core.management import call_command
        from django.db import OperationalError

        results = [OperationalError('blip'), {'ok': True}]

        def run(*args):
            outcome = results.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with mock.patch('users.management.commands.relabel_tracked_referrals.relabel_tracked_referral_history.run',
                        side_effect=run):
            call_command('relabel_tracked_referrals', '--all-days', stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(results, [])

    def test_user_admin_says_why_the_name_is_read_only_when_a_save_fails(self):
        from django.contrib import messages as django_messages
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.http import HttpResponse
        from django.test import RequestFactory
        from users.admin import UserAdmin

        account = self.track('maria_ugc')
        admin = UserAdmin(get_user_model(), confio_admin_site)
        request = RequestFactory().post('/', {'email': 'not-an-email'})
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        with mock.patch('django.contrib.admin.ModelAdmin.change_view', return_value=HttpResponse(status=200)):
            admin.change_view(request, str(account.user_id))
        self.assertTrue(any('Username locked' in str(m) for m in django_messages.get_messages(request)))

    def test_paid_ads_row_shows_no_share_to_click_rate(self):
        from django.template.loader import render_to_string

        html = render_to_string('admin/dash/_referral_funnel.html', {'referral_funnel_stats': {'share_taps': 1},
                                                                      'referral_cohort_breakdown': [
            {'label': 'Paid ads', 'share_taps': 3, 'link_clicks': 5, 'signup_completed': 0, 'referral_attached': 0,
             'first_deposits': 0, 'share_to_click_pct': None, 'click_to_signup_pct': 0, 'attach_to_deposit_pct': 0}]})
        self.assertIn('color:#6b7280;">–</td>', html)

    def test_re_running_a_kept_old_day_keeps_the_other_funnels_totals(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rollup_funnel_events

        now = self._relabel_clock()
        day = now - timedelta(days=100)
        self.click('SOMEFRIEND', at=day)
        FunnelDailyRollup.objects.create(date=day.date(), event_name='invite_sent', source_type='send_invite',
                                         cohort='', count=7, unique_users=0)  # its raw rows already pruned
        rollup_funnel_events.apply(args=[day.date().isoformat()], throw=True)
        self.assertEqual(sorted(FunnelDailyRollup.objects.filter(date=day.date())
                                .values_list('source_type', 'count')), [('referral_link', 1), ('send_invite', 7)])
        self.assertEqual(FunnelEvent.objects.filter(source_type='referral_link').count(), 0)  # now rolled: pruned

    def test_a_locked_name_is_refused_before_its_format_is_checked(self):
        from users.schema import UpdateUsername

        account = self.track('maria_ugc')
        info = mock.Mock()
        info.context.user = account.user
        result = UpdateUsername.mutate(None, info, 'x')  # too short too
        self.assertIn('enlaces de invitación', result.error)

    def test_a_kept_old_day_still_rolls_up_its_other_funnels_when_one_fails(self):
        from datetime import timedelta
        from users.models_analytics import FunnelDailyRollup, FunnelEvent
        from users.tasks import rollup_funnel_events

        now = self._relabel_clock()
        day = now - timedelta(days=100)
        self.click('SOMEFRIEND', at=day)
        other = FunnelEvent.objects.create(event_name='invite_sent', source_type='send_invite')
        FunnelEvent.objects.filter(pk=other.pk).update(created_at=day)
        with mock.patch('users.funnel.tracked_referral_accounts', side_effect=RuntimeError('unreadable')), \
                self.assertLogs('users.tasks', 'ERROR'):
            with self.assertRaises(RuntimeError):
                rollup_funnel_events.apply(args=[day.date().isoformat()], throw=True)
        self.assertEqual(list(FunnelDailyRollup.objects.filter(date=day.date()).values_list('source_type', flat=True)),
                         ['send_invite'])

    def test_username_lock_fails_closed_inside_a_broken_transaction(self):
        from django.db.transaction import TransactionManagementError
        from users.models_analytics import TrackedReferralAccount

        with mock.patch('django.db.transaction.Atomic.__enter__', side_effect=TransactionManagementError('broken')), \
                self.assertLogs('users.models_analytics', 'ERROR'):
            self.assertEqual(TrackedReferralAccount.username_lock_reason(1), 'unreadable')
        # A real one: a failed statement, swallowed, inside the caller's atomic block.
        from django.db import DatabaseError, connection, transaction
        with transaction.atomic():
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT * FROM no_such_table_here')
            except DatabaseError:
                pass
            with self.assertLogs('users.models_analytics', 'ERROR'):
                self.assertEqual(TrackedReferralAccount.username_lock_reason(1), 'unreadable')
            transaction.set_rollback(True)

    def test_username_lock_fails_closed_on_a_dropped_connection(self):
        from django.db import InterfaceError
        from users.models_analytics import TrackedReferralAccount

        with mock.patch('django.db.models.query.QuerySet.exists', side_effect=InterfaceError('closed')), \
                self.assertLogs('users.models_analytics', 'ERROR'):
            self.assertEqual(TrackedReferralAccount.username_lock_reason(1), 'unreadable')

    def test_the_admin_form_validates_outside_a_transaction(self):
        from django.db import connection

        maria = self.user('maria_ugc')
        with mock.patch.object(connection, 'in_atomic_block', False):  # as a script would run it
            form = self.admin_form({'user': maria.pk, 'kind': 'ugc_creator', 'is_active': True, 'note': ''})
            self.assertTrue(form.is_valid(), form.errors)

    def test_all_days_drops_a_founder_label_an_earlier_rule_gave(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        founder = self.track('julianmoonluna')
        friend = self.user('old-rule-referred')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='SOMEONE',
                                               attribution_data={'referral_code': 'JULIANMOONLUNA',
                                                                 'source_type': 'referral_link'})
        UserReferral.objects.filter(pk=referral.pk).update(cohort=founder.cohort)  # the old rule: attribution first
        relabel_tracked_referral_history([], all_days=True)
        referral.refresh_from_db()
        self.assertEqual(referral.cohort, 'user_driven')

    def test_assistant_tells_a_tracked_account_before_checking_the_format(self):
        from assistant import here

        account = self.track('maria_ugc')
        belt = mock.Mock()
        belt.viewer.user = account.user
        result = here.propose_username(belt, 'ab')  # too short too
        self.assertIn('enlaces de invitación', result['motivo'])

    def test_admin_says_a_picked_user_is_deleted(self):
        deleted = self.user('gone.pick')
        get_user_model().all_objects.filter(pk=deleted.pk).update(deleted_at=timezone.now())
        form = self.admin_form({'user': deleted.pk, 'kind': 'ugc_creator', 'is_active': True, 'note': ''})
        self.assertIn('This user is deleted', str(form.errors.get('user')))

    def test_assistant_tells_a_tracked_account_a_case_change_is_locked_too(self):
        from assistant import here

        account = self.track('maria_ugc')
        belt = mock.Mock()
        belt.viewer.user = account.user
        self.assertIn('enlaces de invitación', here.propose_username(belt, 'Maria_UGC')['motivo'])
        self.assertIn('ya es @maria_ugc', here.propose_username(belt, '@maria_ugc')['motivo'])

    def test_relabel_updates_a_soft_deleted_referrals_label(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_tracked_referral_history

        account = self.track()
        referral = self.referral('maria.ugc', 'deleted-tracked-friend')
        UserReferral.all_objects.filter(pk=referral.pk).update(cohort='user_driven', deleted_at=timezone.now())
        relabel_tracked_referral_history([account.pk])
        self.assertEqual(UserReferral.all_objects.get(pk=referral.pk).cohort, account.cohort)

    def test_a_raw_row_days_ahead_is_not_counted_today(self):
        from datetime import timedelta

        self.track_seeded()
        w = sections.Window.current()
        self.click('CONFIO4WORLD', at=timezone.now() + timedelta(days=3))  # a bad backfill or clock
        rows = {row['label']: row['link_clicks'] for row in sections.funnels(w)['referral_cohort_breakdown']}
        self.assertEqual(rows.get('Official @confio4world', 0), 0)

    def test_assistant_checks_an_empty_name_for_a_user_without_one(self):
        from assistant import here

        nameless = self.user('nameless-tmp')
        get_user_model().all_objects.filter(pk=nameless.pk).update(username='')
        nameless.refresh_from_db()
        belt = mock.Mock()
        belt.viewer.user = nameless
        self.assertNotIn('ya es', here.propose_username(belt, '@')['motivo'])

    def test_unclassified_relabel_reaches_soft_deleted_referrals(self):
        from achievements.models import UserReferral
        from users.tasks import relabel_unclassified_referrals

        friend = self.user('unclassified-gone')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='somefriend')
        UserReferral.all_objects.filter(pk=referral.pk).update(cohort='', deleted_at=timezone.now())
        relabel_unclassified_referrals()
        self.assertEqual(UserReferral.all_objects.get(pk=referral.pk).cohort, 'user_driven')

    def test_user_admin_refuses_a_look_alike_of_a_tracked_name(self):
        from users.admin import UserAdmin

        self.track('maria_ugc')
        other = self.user('plain-other')
        request = RequestFactory().get('/')
        request.user = get_user_model()(is_superuser=True, is_staff=True)
        form_class = UserAdmin(get_user_model(), confio_admin_site).get_form(request, other, fields=['username'])
        for name in ('Maria_UGC', '@maria_ugc'):
            form = form_class({'username': name}, instance=other)
            self.assertIn('tracked referral account @maria_ugc', str(form.errors.get('username')), name)
        self.assertTrue(form_class({'username': 'maria_ugc2'}, instance=other).is_valid())

    def test_relabel_keeps_a_label_a_concurrent_save_derived(self):
        from achievements.models import UserReferral
        from users.tasks import _write_cohorts

        friend = self.user('concurrent-friend')
        referral = UserReferral.objects.create(referred_user=friend, referrer_identifier='somefriend')
        stale = UserReferral.all_objects.get(pk=referral.pk)  # what the relabel read
        UserReferral.all_objects.filter(pk=referral.pk).update(
            attribution_data={'utm_source': 'facebook', 'utm_medium': 'paid'}, cohort='paid_ads')  # saved meanwhile
        self.assertEqual(_write_cohorts([(stale, 'user_driven')]), 0)
        self.assertEqual(UserReferral.all_objects.get(pk=referral.pk).cohort, 'paid_ads')
        fresh = UserReferral.all_objects.get(pk=referral.pk)
        self.assertEqual(_write_cohorts([(fresh, 'organic')]), 1)  # unchanged since read: written

    def test_cannot_track_a_name_with_a_leading_at(self):
        from django.core.exceptions import ValidationError
        from users.models_analytics import TrackedReferralAccount

        legacy = self.user('legacy-at-name')
        get_user_model().all_objects.filter(pk=legacy.pk).update(username='@legacyname')
        legacy.refresh_from_db()
        with self.assertRaises(ValidationError) as caught:
            TrackedReferralAccount(user=legacy, kind='ugc_creator').full_clean()
        self.assertIn('leading @', str(caught.exception))
