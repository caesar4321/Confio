"""Review 2026-12-19.

- José (VE) asked Confío IA every day at 5 p.m. for "cuánto he ganado o perdido en total por mis acciones y futuros"
  and was told there are no daily reports, while «Tu día» already wrote to him each morning without his
  investments. Now «Tu día» carries them, and the chat knows it exists.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from . import daily_brief
from .test_daily_brief import MORNING
from .test_review39 import ThreadBase

ADDRESS = '0x' + 'ab' * 20


def row(ticker, value, invested=None):
    out = {'ticker': ticker, 'nombre': ticker, 'valor_usd': value}
    if invested is not None:
        gain = Decimal(value) - Decimal(invested)
        out.update(invertido_usd=invested, ganancia_usd=f'{gain:.2f}', ganancia_pct='0')
    return out


class StockLinesTests(SimpleTestCase):
    def lines(self, rows, moves):
        with patch('assistant.engine._holdings', side_effect=lambda address, limit=None, unpriced=None: rows), \
                patch('assistant.daily_brief._day_moves', return_value=moves):
            return daily_brief._stock_lines(ADDRESS)

    def test_24h_change_and_gain_since_buying(self):
        out = self.lines([row('ASML', '105.00', '100.00'), row('TSM', '98.00', '100.00')],
                         {'ASML': Decimal('5'), 'TSM': Decimal('-2')})
        # 105 * 5/105 = 5.00 ; 98 * -2/98 = -2.00
        self.assertEqual(out['valor_usd'], '203.00')
        self.assertEqual(out['cambio_24h_usd'], '3.00')
        self.assertEqual(out['cambio_24h_pct'], '1.5')
        self.assertEqual(out['ganancia_desde_compra_usd'], '3.00')
        self.assertEqual(out['invertido_usd'], '200.00')
        self.assertEqual([m['ticker'] for m in out['las_que_mas_se_movieron']], ['ASML', 'TSM'])
        self.assertNotIn('cambio_24h_sin_algunas', out)
        self.assertNotIn('ganancia_sin_algunas', out)

    def test_a_fall_is_negative(self):
        out = self.lines([row('NVDA', '90.00', '100.00')], {'NVDA': Decimal('-10')})
        self.assertEqual(out['cambio_24h_usd'], '-10.00')
        self.assertEqual(out['cambio_24h_pct'], '-10.0')
        self.assertEqual(out['ganancia_desde_compra_usd'], '-10.00')

    def test_gaps_are_said(self):
        out = self.lines([row('ASML', '105.00'), row('TSM', '50.00', '40.00')], {'TSM': Decimal('0')})
        self.assertTrue(out['cambio_24h_sin_algunas'])
        self.assertTrue(out['ganancia_sin_algunas'])
        self.assertEqual(out['ganancia_desde_compra_usd'], '10.00')

    def test_no_change_known_no_change_figure(self):
        out = self.lines([row('ASML', '105.00')], {})
        self.assertEqual(out, {'valor_usd': '105.00'})

    def test_nothing_dust_or_unknown_is_nothing(self):
        self.assertIsNone(self.lines([], {}))
        self.assertIsNone(self.lines('desconocido', {}))
        self.assertIsNone(self.lines([row('ASML', '0.40')], {'ASML': Decimal('1')}))



class InvestmentsTests(SimpleTestCase):
    def account(self, address=ADDRESS):
        return type('A', (), {'bsc_address': address})()

    def test_one_part_failing_leaves_the_other(self):
        with patch('assistant.daily_brief._account', return_value=self.account()), \
                patch('assistant.daily_brief._stock_lines', side_effect=RuntimeError('boom')), \
                patch('assistant.daily_brief._futures_lines', return_value={'ganancia_no_realizada_total_usd': '-0.50'}):
            out = daily_brief._investments(object(), MORNING)
        self.assertEqual(out, {'futuros': {'ganancia_no_realizada_total_usd': '-0.50'}})

    def test_no_wallet_no_read(self):
        with patch('assistant.daily_brief._account', return_value=self.account('')), \
                patch('assistant.daily_brief._stock_lines') as stocks:
            self.assertIsNone(daily_brief._investments(object(), MORNING))
        stocks.assert_not_called()

    def test_stocks_that_did_not_move_are_no_news(self):
        still = {'valor_usd': '100.00', 'cambio_24h_usd': '0.00', 'ganancia_desde_compra_usd': '5.00'}
        unknown = {'valor_usd': '100.00', 'ganancia_desde_compra_usd': '5.00'}
        for stocks in (still, unknown):
            with patch('assistant.daily_brief._account', return_value=self.account()), \
                    patch('assistant.daily_brief._stock_lines', return_value=stocks), \
                    patch('assistant.daily_brief._futures_lines', return_value=None):
                self.assertIsNone(daily_brief._investments(object(), MORNING))

    def test_the_time_limit_is_never_swallowed(self):
        from celery.exceptions import SoftTimeLimitExceeded
        with patch('assistant.daily_brief._account', return_value=self.account()), \
                patch('assistant.daily_brief._stock_lines', side_effect=SoftTimeLimitExceeded()):
            with self.assertRaises(SoftTimeLimitExceeded):
                daily_brief._investments(object(), MORNING)

    def test_futures_read_out_of_time_is_not_no_positions(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from .futures import futures_data
        viewer = type('V', (), {'account_type': 'personal', 'user': object(),
                                'account': type('A', (), {'bsc_address': ADDRESS})()})()
        with patch('cusd_plus.perps_schema.position_rows', side_effect=SoftTimeLimitExceeded()):
            with self.assertRaises(SoftTimeLimitExceeded):
                futures_data(viewer)

    def test_nothing_held_is_none(self):
        with patch('assistant.daily_brief._account', return_value=self.account()), \
                patch('assistant.daily_brief._stock_lines', return_value=None), \
                patch('assistant.daily_brief._futures_lines', return_value=None):
            self.assertIsNone(daily_brief._investments(object(), MORNING))


class FuturesLinesTests(SimpleTestCase):
    def test_only_open_positions_with_a_figure(self):
        data = {'disponible': True, 'posiciones': [
            {'activo': 'ANT (ANT)', 'lado': 'largo (gana si el precio sube)', 'apalancamiento': '5x',
             'estado': 'abierta', 'ganancia_no_realizada_usd': -0.5},
            {'activo': 'BTC (BTC)', 'lado': 'corto (gana si el precio baja)', 'apalancamiento': '3x',
             'estado': 'abierta', 'ganancia_no_realizada_usd': 2.25},
            {'activo': 'ETH (ETH)', 'lado': 'largo (gana si el precio sube)', 'apalancamiento': '2x',
             'estado': 'abriéndose', 'ganancia_no_realizada_usd': 1.0},
            {'activo': 'SOL (SOL)', 'lado': 'largo (gana si el precio sube)', 'apalancamiento': '2x',
             'estado': 'abierta', 'ganancia_no_realizada_usd': None},
        ]}
        qs = patch('blockchain.models.PerpPosition.objects')
        with qs as objects, patch('assistant.futures.futures_data', return_value=data):
            objects.filter.return_value.exclude.return_value.exists.return_value = True
            out = daily_brief._futures_lines(object(), self.account(), MORNING)
        self.assertEqual([p['activo'] for p in out['posiciones']], ['ANT (ANT)', 'BTC (BTC)'])
        self.assertEqual(out['posiciones'][0]['lado'], 'largo')
        self.assertEqual(out['posiciones'][0]['ganancia_no_realizada_usd'], '-0.50')
        self.assertEqual(out['ganancia_no_realizada_total_usd'], '1.75')

    def test_no_live_position_no_hyperliquid_read(self):
        with patch('blockchain.models.PerpPosition.objects') as objects, \
                patch('assistant.futures.futures_data') as read:
            objects.filter.return_value.exclude.return_value.exists.return_value = False
            self.assertIsNone(daily_brief._futures_lines(object(), self.account(), MORNING))
        read.assert_not_called()

    def account(self):
        return type('A', (), {'bsc_address': ADDRESS})()


class InvestmentsInTheBriefTests(ThreadBase):
    MONEY = {'acciones': {'valor_usd': '251.76', 'cambio_24h_usd': '6.18', 'cambio_24h_pct': '2.5'}}

    def test_investments_alone_reach_the_brief(self):
        with patch('assistant.daily_brief._investments', return_value=self.MONEY):
            self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertEqual(self.bundle(), {'inversiones': self.MONEY})

    def test_beside_her_words(self):
        self.write('USER', '¿Cuánto gané hoy con mis acciones?', MORNING - timedelta(hours=15))
        with patch('assistant.daily_brief._investments', return_value=self.MONEY):
            daily_brief.send(self.user, MORNING)
        self.assertEqual(self.bundle()['inversiones'], self.MONEY)
        self.assertIn('sus_palabras', self.bundle())

    def test_no_investments_no_key(self):
        self.write('USER', 'hola', MORNING - timedelta(hours=15))
        with patch('assistant.daily_brief._investments', return_value=None):
            daily_brief.send(self.user, MORNING)
        self.assertNotIn('inversiones', self.bundle())


class PromptTests(SimpleTestCase):
    def test_the_writer_is_told_how_to_tell_them(self):
        text = daily_brief.INSTRUCTIONS
        self.assertIn('"inversiones"', text)
        self.assertIn('nunca aconsejes comprar, vender o mantener', text)
        self.assertIn('si pidió un reporte diario, nunca le digas que no existe', text)
        self.assertIn('calendario ni inversiones', text)

    def test_the_chat_knows_tu_dia(self):
        from pathlib import Path
        faq = (Path(daily_brief.__file__).parent / 'faq.md').read_text()
        self.assertIn('«Tu día»', faq)
        self.assertIn('acciones o Futuros abiertos', faq)
