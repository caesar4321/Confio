"""Review 2026-12-07: investment movements name their product and asset.

Jose Gregorio asked about his "ventas" and "compra": they were Oro/Bitcoin
sales and a Futuros opening, but the movements tool only said "venta de
inversión", and Mis operaciones (stocks only) didn't list them.
"""
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from users.cashflow import ViewerContext, classify
from users.test_cashflow import row

from .engine import Viewer, _investment_assets, movements_data


def _ctx():
    return ViewerContext(user=SimpleNamespace(id=1, is_authenticated=True), account=None,
                         account_type='personal', business_id=None, owner_id=1)


def _trade(kind, direction):
    return row('send', direction=direction, sponsored_batch=SimpleNamespace(kind=kind), sponsored_batch_id=77)


class ProductIsKeptTests(SimpleTestCase):
    def test_each_trade_kind_keeps_its_product_and_batch(self):
        cases = [('crypto_sell', 'received', 'investment_out', 'gold_bitcoin'),
                 ('crypto_buy', 'sent', 'investment_in', 'gold_bitcoin'),
                 ('perps_open', 'sent', 'investment_in', 'futures'),
                 ('perps_return', 'received', 'investment_out', 'futures'),
                 ('stock_buy', 'sent', 'investment_in', 'stocks'),
                 ('stock_sell', 'received', 'investment_out', 'stocks')]
        for batch_kind, direction, kind, product in cases:
            m = classify(_trade(batch_kind, direction), _ctx())
            self.assertEqual((m.kind, m.product, m.batch_id), (kind, product, 77), batch_kind)

    def test_presale_is_named_without_a_batch(self):
        purchase = SimpleNamespace(status='completed', cusd_amount_exact=Decimal('21'), cusd_amount=Decimal('21'))
        m = classify(row('presale', direction='received', token='CONFIO', amount='104.7', sponsored_batch_id=5,
                         presale_purchase=purchase), _ctx())
        self.assertEqual((m.kind, m.product, m.batch_id), ('investment_in', 'presale', None))

    def test_other_movements_carry_no_product(self):
        m = classify(row('send', direction='sent'), _ctx())
        self.assertEqual((m.product, m.batch_id), (None, None))


class MovementsToolNamesTheProductTests(SimpleTestCase):
    def setUp(self):
        self.viewer = Viewer(user=SimpleNamespace(id=1), account=SimpleNamespace(id=1), account_type='personal',
                             business_id=None, is_business_owner=False, tz=ZoneInfo('America/Caracas'))

    def _run(self, movements, assets):
        when = datetime(2026, 12, 5, 16, 40, tzinfo=dt_timezone.utc)
        rows = [SimpleNamespace(row_id=i, when=when, amount=Decimal('15.82'), counterparty_name='', category=None,
                                **m) for i, m in enumerate(movements, 1)]
        with patch('users.cashflow.month_movements', side_effect=lambda *a: rows if a[-1] == 'own_money' else []), \
                patch('assistant.engine._investment_assets', return_value=assets) as names:
            data = movements_data(self.viewer, 0, 'all', '', 10)
        return data['movimientos'], names

    def test_jose_gregorios_trades_say_what_they_were(self):
        shown, names = self._run([
            dict(kind='investment_in', direction='sent', product='futures', batch_id=10),
            dict(kind='investment_out', direction='received', product='gold_bitcoin', batch_id=11),
            dict(kind='investment_out', direction='received', product='stocks', batch_id=12),
        ], {10: 'BTC · Corto 3x · margen agregado', 11: 'Oro (XAUT)'})
        by_id = {m['id']: m for m in shown}
        # Opening or adding margin: the label never claims which; `activo` does.
        self.assertIn('abrir una posición o sumarle margen', by_id[1]['tipo'])
        self.assertEqual(by_id[1]['activo'], 'BTC · Corto 3x · margen agregado')
        self.assertEqual(by_id[2]['tipo'], 'venta en Oro y Bitcoin')
        self.assertEqual(by_id[2]['activo'], 'Oro (XAUT)')
        # No name found: the product label stands alone, no invented asset.
        self.assertEqual(by_id[3]['tipo'], 'venta de acciones')
        self.assertNotIn('activo', by_id[3])
        self.assertEqual({m.batch_id for m in names.call_args.args[0]}, {10, 11, 12})

    def test_a_movement_without_product_keeps_the_old_label(self):
        shown, names = self._run([dict(kind='investment_in', direction='sent')], {})
        self.assertEqual(shown[0]['tipo'], 'compra de inversión')
        self.assertEqual(names.call_args.args[0], [])


class AssetNamesTests(TestCase):
    def setUp(self):
        from blockchain.models import SponsoredBatch

        self.user = get_user_model().objects.create(username='review33', firebase_uid='review33')
        self.batch = lambda kind: SponsoredBatch.objects.create(
            user=self.user, user_bsc_address='0x' + 'a' * 40, kind=kind, num_calls=1, calls_json='[]', gas_limit=100000,
            status='confirmed')

    def test_crypto_and_stock_trades_are_named(self):
        from blockchain.models import CryptoTrade

        crypto, stock, unknown = self.batch('crypto_sell'), self.batch('stock_buy'), self.batch('stock_sell')
        CryptoTrade.objects.create(batch=crypto, wallet='0x' + 'a' * 40, symbol='BTCB', kind='crypto_sell',
                                   units=Decimal('0.0001'), usd=Decimal('9'),
                                   traded_at=datetime(2026, 12, 1, tzinfo=dt_timezone.utc))
        decoded = {stock.id: SimpleNamespace(symbol='AAPLon'), unknown.id: SimpleNamespace(symbol=f'?{unknown.id}')}
        with patch('cusd_plus.stock_month._decode_trades', side_effect=lambda bs: [decoded[b.id] for b in bs]):
            names = _investment_assets([SimpleNamespace(batch_id=b.id) for b in (crypto, stock, unknown)])
        self.assertEqual(names, {crypto.id: 'Bitcoin (BTC)', stock.id: 'AAPL'})

    def test_futures_say_opening_closing_or_margin(self):
        from blockchain.models import PerpMarginChange, PerpMarket, PerpPosition

        opened, closed, topped = self.batch('perps_open'), self.batch('perps_return'), self.batch('perps_open')
        market = PerpMarket.objects.create(coin='REVIEW33', asset_id=999, sz_decimals=3, max_leverage=10,
                                           collateral='USDC', synced_at=datetime(2026, 12, 1, tzinfo=dt_timezone.utc))
        pos = PerpPosition.objects.create(user=self.user, wallet='0x' + 'a' * 40, market=market, side='short',
                                          leverage=3, margin_usd=Decimal('15'), open_batch=opened,
                                          return_batch=closed)
        PerpMarginChange.objects.create(position=pos, direction='add', amount_usd=Decimal('5'), batch=topped)
        refunded = self.batch('perps_open')
        PerpPosition.objects.create(user=self.user, wallet='0x' + 'a' * 40, market=market, side='long', leverage=2,
                                    margin_usd=Decimal('10'), open_batch=refunded, state='cancelled')
        with patch('cusd_plus.perps_catalog.view', return_value=SimpleNamespace(ticker='BTC')):
            names = _investment_assets([SimpleNamespace(batch_id=b.id) for b in (opened, closed, topped, refunded)])
        self.assertEqual(names, {opened.id: 'BTC · Corto 3x · apertura', closed.id: 'BTC · Corto 3x · cierre',
                                 topped.id: 'BTC · Corto 3x · margen agregado',
                                 refunded.id: 'BTC · Largo 2x · apertura devuelta'})

    def test_no_stock_lookup_without_stock_trades(self):
        from blockchain.models import CryptoTrade

        crypto = self.batch('crypto_buy')
        CryptoTrade.objects.create(batch=crypto, wallet='0x' + 'a' * 40, symbol='BTCB', kind='crypto_buy',
                                   units=Decimal('0.0001'), usd=Decimal('9'),
                                   traded_at=datetime(2026, 12, 1, tzinfo=dt_timezone.utc))
        with patch('cusd_plus.stock_month._decode_trades') as decode:
            _investment_assets([SimpleNamespace(batch_id=crypto.id)])
        decode.assert_not_called()

    def test_a_failure_leaves_only_the_product_label(self):
        with patch('cusd_plus.stock_month._decode_trades', side_effect=RuntimeError('rpc')):
            self.assertEqual(_investment_assets([SimpleNamespace(batch_id=self.batch('stock_buy').id)]), {})
        self.assertEqual(_investment_assets([]), {})
