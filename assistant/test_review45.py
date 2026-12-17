"""Chat review 2026-12-17: the Cuenta inteligente counts in the portfolio, and
"SpaceX" finds SPCX."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from assistant import market
from assistant.engine import Viewer, _smart_account_holdings
from smart_account import assets as assets_mod


def viewer(account_type='personal', address='0xpersonal', employee=False):
    return Viewer(user=mock.Mock(pk=1, id=1), account=mock.Mock(id=1, bsc_address=address, account_index=0),
                  account_type=account_type, business_id=None, is_business_owner=not employee,
                  tz=ZoneInfo('America/La_Paz'))


def asset(name, kind, symbol, value):
    return assets_mod.Asset(key=name, kind=kind, symbol=symbol, name=name, address='0x', units=1, decimals=18,
                            value_usd=value, can_pay_fee=True)


HELD = [asset('Confío Dollar+', 'dollar', 'cUSD+', Decimal('0.33')),
        asset('Confío Dollar', 'dollar', 'cUSD', Decimal('0.10')),
        asset('American Airlines', 'stock', 'AAL', Decimal('1.82')),
        asset('Bitcoin', 'crypto', 'BTC', Decimal('1.78'))]


class SmartAccountInPortfolioTests(SimpleTestCase):
    def run_with(self, accounts, held=HELD, v=None, error=None, lookup_error=None):
        rows = mock.Mock()
        rows.order_by.return_value = accounts
        with mock.patch('smart_account.models.SmartAccount.objects.filter', return_value=rows,
                        side_effect=lookup_error) as lookup, \
                mock.patch('smart_account.assets.assets_of', side_effect=error, return_value=held) as read:
            return _smart_account_holdings(v or viewer()), read, lookup

    def own(self, status='active', address='0xSMART'):
        return SimpleNamespace(status=status, contract_address=address)

    def test_holdings_and_total_ride_along(self):
        out, read, _ = self.run_with([self.own()])
        read.assert_called_once_with('0xSMART')
        block = out['cuenta_inteligente']
        self.assertEqual([r['activo'] for r in block['saldos']], ['Confío Dollar+', 'Confío Dollar', 'AAL', 'BTC'])
        self.assertEqual(block['total_usd'], '4.03')
        self.assertIn('nunca digas que no tiene', out['nota_cuenta_inteligente'])
        self.assertIn('sin sumarlos', out['nota_cuenta_inteligente'])

    def test_every_status_with_money_counts(self):
        for status in ('active', 'cancel_pending', 'payment_due', 'expired'):
            self.assertIn('cuenta_inteligente', self.run_with([self.own(status=status)])[0], status)

    def test_never_subscribed_counts_only_with_money(self):
        self.assertEqual(self.run_with([self.own(status='none')], held=[])[0], {})
        self.assertIn('cuenta_inteligente', self.run_with([self.own(status='none')])[0])

    def test_inherited_is_shown_as_inherited(self):
        out = self.run_with([self.own(), self.own(status='inherited', address='0xHEIR')])[0]
        own, heir = out['cuenta_inteligente']
        self.assertNotIn('heredada', own)
        self.assertIn('solo puede retirar', heir['heredada'])

    def test_unpriced_asset_is_said_not_counted(self):
        held = HELD + [asset('Confío', 'confio', 'CONFIO', None)]
        out = self.run_with([self.own()], held=held)[0]
        self.assertEqual(out['cuenta_inteligente']['saldos'][-1]['valor_usd'], 'sin precio')
        self.assertEqual(out['cuenta_inteligente']['total_usd'], '4.03')
        self.assertIn('sin precio', out['nota_cuenta_inteligente'])

    def test_unreadable_is_unknown_never_empty(self):
        for error in (assets_mod.AssetsUnknown('x'), RuntimeError('rpc down')):
            out = self.run_with([self.own()], error=error)[0]
            self.assertEqual(out['cuenta_inteligente'], 'desconocido')
            self.assertIn('no digas', out['nota_cuenta_inteligente'])

    def test_failed_lookup_does_not_claim_an_account(self):
        out = self.run_with([], lookup_error=RuntimeError('db'))[0]
        self.assertEqual(out['cuenta_inteligente'], 'desconocido')
        self.assertTrue(out['nota_cuenta_inteligente'].startswith('Si tiene una Cuenta inteligente'))

    def test_no_account_adds_nothing(self):
        self.assertEqual(self.run_with([])[0], {})

    def test_only_from_the_main_personal_wallet(self):
        for v in (viewer(account_type='smart', address='0xsmart'), viewer(account_type='business'),
                  viewer(employee=True, account_type='business')):
            out, read, lookup = self.run_with([self.own()], v=v)
            self.assertEqual(out, {})
            lookup.assert_not_called()
        second = viewer()
        second.account.account_index = 1
        self.assertEqual(self.run_with([self.own()], v=second)[0], {})

    def test_portfolio_carries_it(self):
        from assistant import engine
        with mock.patch.object(engine, '_ondo_decision', return_value=(True, None)), \
                mock.patch('blockchain.bsc_balance_service.BscBalanceService.balances_raw', return_value={}), \
                mock.patch.object(engine, '_holdings', return_value=[]), \
                mock.patch.object(engine, '_legacy_cusd', return_value={}), \
                mock.patch.object(engine, '_confio_holdings', return_value={}), \
                mock.patch.object(engine, '_smart_account_holdings',
                                  return_value={'cuenta_inteligente': {'total_usd': '4.03'}}), \
                mock.patch.object(engine, 'month_summary_data', return_value={'disponible': False}), \
                mock.patch.object(engine, '_plus_net_apy', return_value='3,26%'):
            v = viewer()
            v.account.created_at = None
            out = engine.portfolio_data(v)
        self.assertEqual(out['cuenta_inteligente'], {'total_usd': '4.03'})


MARKET = [{'primaryMarket': {'symbol': 'SPCXon', 'price': '148.34', 'priceChangePct24h': '-1.2'},
           'underlyingMarket': {'ticker': 'SPCX', 'name': 'Space Exploration Technologies'}},
          {'primaryMarket': {'symbol': 'SPYon', 'price': '600', 'priceChangePct24h': '0'},
           'underlyingMarket': {'ticker': 'SPY', 'name': 'SPDR S&P 500 ETF Trust'}}]


def listing(item):
    pm, under = item['primaryMarket'], item['underlyingMarket']
    return pm['symbol'], under['ticker'], under['name']


class SpaceXAliasTests(SimpleTestCase):
    def test_spacex_finds_spcx(self):
        with mock.patch('cusd_plus.gm_api.all_market', return_value=MARKET), \
                mock.patch('cusd_plus.schema._gm_listing', side_effect=listing):
            for said in ('SpaceX', 'spacex', 'Space X'):
                self.assertEqual(market.listed_asset(said), ('SPCX', 'Space Exploration Technologies'), said)

    def test_the_person_naming_spacex_counts_for_a_trade(self):
        from assistant import trades
        self.assertTrue(trades._named(['quiero comprar spacex'], 'SPCX', 'Space Exploration Technologies'))
