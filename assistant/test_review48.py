"""Review 2026-12-18.

- «Tengo 200000 bolívares, ¿cuánto recibiré?» (Víctor): get_ramp_quote had no bolívar route, so Confío IA could
  only say the app shows it. The Pago Móvil top-up screen's own quote (ramps.vexpay_topup.quote) is now a route.
"""
import json
import math
from decimal import ROUND_DOWN, Decimal
from unittest import mock

from django.test import SimpleTestCase

from assistant import ramp_quotes
from assistant.test_ramp_quotes import NO_LOCAL, viewer

RATE = Decimal('500')   # bolívares per dollar, VEXPay's of the moment


def terms(usd):
    usd = Decimal(usd)
    gross = (usd * Decimal('0.97')).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    net = (gross * Decimal('0.991')).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    return {'usd_amount': format(usd, 'f'), 'ves_amount': str(math.ceil(usd * RATE * Decimal('1.005'))),
            'rate': str(RATE), 'estimated_usdt': format(net, 'f'), 'processor_fee_usd': format(usd - gross, 'f'),
            'confio_fee_usd': format(gross - net, 'f'), 'min_usd': '10.36'}


class VesTopUpQuoteTests(SimpleTestCase):
    def run_quote(self, amount=200000, verified=True, enabled=True, quote=None, view=None, llegar_usd=None,
                  build=True, minor=None, payout=True, maximum=None, texts=None, seed=RATE):
        client = mock.Mock()
        client.quote_usd.return_value = {'vesAmount': str(RATE * 100), 'rate': str(RATE)}
        self.client_mock = client
        limits = {'VE_PAGOMOVIL_TOPUP_MAX_USD': maximum}
        with NO_LOCAL, mock.patch('ramps.ve_pagomovil.enabled', return_value=enabled), \
                mock.patch('ramps.ve_pagomovil.client_supports', return_value=build), \
                mock.patch('ramps.ve_pagomovil.optional_limit', side_effect=lambda name: limits.get(name)), \
                mock.patch('security.minors.minor_refusal', return_value=minor), \
                mock.patch('ramps.vexpay.fee_terms', return_value={'payout_available': payout}), \
                mock.patch('ramps.vexpay_topup._client', return_value=client), \
                mock.patch('ramps.vexpay_topup.quote', side_effect=quote or terms) as quoted, \
                mock.patch('security.identity_status.is_identity_verified', return_value=verified), \
                mock.patch('assistant.ramp_quotes._seed_rate', return_value=seed), \
                mock.patch('ramps.schema.koywe_ramp_quote') as koywe:
            out = ramp_quotes.data(view or viewer(), 'recargar', amount, 'VES', None, texts=texts,
                                   llegar_usd=llegar_usd)
        koywe.assert_not_called()
        self.quoted = quoted
        return out

    def test_bolivares_are_quoted_like_the_pago_movil_screen(self):
        out = self.run_quote()
        self.assertTrue(out['disponible'])
        q = out['cotizaciones'][0]
        # 200.000 Bs at 500 × 1,005 (the screen's cushion) is US$ 398,00 asked of the screen's quote.
        self.quoted.assert_called_once_with(Decimal('398.00'))
        self.assertEqual(q['via'], ramp_quotes.VES_TOPUP)
        self.assertEqual(q['monto_en_la_app'], 'US$ 398,00')   # what the screen asks for
        self.assertIn('monto_en_la_app', q['nota_pantalla'])
        self.assertEqual(q['pagas'], '199.995,00 bolívares venezolanos')
        self.assertEqual(q['recibes_en_tu_saldo'], 'US$ 382,58')
        self.assertEqual(q['tipo_de_cambio_del_proveedor'], '1 dólar = 500,00 bolívares venezolanos')
        self.assertIn('comision_de_confio', q)
        self.assertNotIn('_recibe', q)
        self.assertIn('0,5% más', q['margen_en_bolivares'])
        self.assertNotIn('antes_de_recargar', q)
        # The provider is never named: the app calls it Pago Móvil.
        self.assertNotIn('vexpay', json.dumps(out).lower())

    def test_below_the_minimum_says_it_in_dollars_and_bolivares(self):
        from ramps.ve_pagomovil import BelowMinimumError
        out = self.run_quote(amount=2000, quote=mock.Mock(side_effect=BelowMinimumError(
            'El monto mínimo para esta recarga es $10.36.')))
        q = out['cotizaciones'][0]
        self.assertFalse(q['disponible'])
        self.assertIn('$10.36', q['motivo'])
        self.assertIn('Son unos 5.210,00 bolívares venezolanos.', q['motivo'])

    def test_business_and_disabled_and_provider_down(self):
        q = self.run_quote(view=viewer('business'))['cotizaciones'][0]
        self.assertIn('cuentas personales', q['motivo'])
        self.client_mock.quote_usd.assert_not_called()
        q = self.run_quote(amount=200001, enabled=False)['cotizaciones'][0]
        self.assertIn('no están disponibles', q['motivo'])
        q = self.run_quote(amount=200002, quote=mock.Mock(side_effect=RuntimeError('boom')))['cotizaciones'][0]
        self.assertEqual(q['motivo'], ramp_quotes.UNAVAILABLE)

    def test_the_screens_gates(self):
        for kw, expected in (({'build': False}, 'actualice Confío'), ({'minor': 'Solo mayores de 18.'}, 'Solo mayores'),
                             ({'payout': False}, 'no están disponibles'),
                             ({'maximum': Decimal('300')}, 'El monto supera el máximo')):
            q = self.run_quote(**kw)['cotizaciones'][0]
            self.assertFalse(q['disponible'], kw)
            self.assertIn(expected, q['motivo'], kw)
        self.quoted.assert_not_called()

    def test_never_more_bolivares_than_she_has(self):
        moved = {'n': 0}

        def drifting(usd):
            moved['n'] += 1
            t = terms(usd)
            if moved['n'] == 1:   # the rate rose 2% between the probe and the quote
                t['ves_amount'] = str(math.ceil(Decimal(t['ves_amount']) * Decimal('1.02')))
            return t
        q = self.run_quote(amount=Decimal('100000.50'), quote=drifting)['cotizaciones'][0]
        self.assertEqual(self.quoted.call_count, 2)
        paid = Decimal(q['pagas'].split()[0].replace('.', '').replace(',', '.'))
        self.assertLessEqual(paid, Decimal('100000.50'))

    def test_dollars_written_are_what_the_screen_takes(self):
        out = self.run_quote(amount=50, texts=['Quiero recargar 50 dólares por pago móvil'])
        q = out['cotizaciones'][0]
        self.quoted.assert_called_once_with(Decimal('50'))
        self.client_mock.quote_usd.assert_not_called()   # no bolívar conversion
        self.assertEqual(q['monto_en_la_app'], 'US$ 50,00')

    def test_one_rate_probe_per_turn_and_few_quotes_for_a_target(self):
        out = self.run_quote(amount=None, llegar_usd=100, seed=RATE * 2)   # the parallel rate far above VEXPay's
        self.assertTrue(out['cotizaciones'][0]['disponible'])
        self.assertEqual(self.client_mock.quote_usd.call_count, 1)
        self.assertLessEqual(self.quoted.call_count, ramp_quotes.MAX_SOLVE_QUOTES + 1)

    def test_unverified_is_told_to_verify_first(self):
        q = self.run_quote(verified=False)['cotizaciones'][0]
        self.assertTrue(q['disponible'])
        self.assertIn('verificar su identidad', q['antes_de_recargar'])

    def test_how_many_bolivares_for_a_dollar_target(self):
        out = self.run_quote(amount=None, llegar_usd=100)
        q = out['cotizaciones'][0]
        self.assertTrue(q['disponible'])
        self.assertEqual(q['para_que_lleguen'], 'US$ 100,00')
        received = Decimal(q['recibes_en_tu_saldo'].removeprefix('US$ ').replace('.', '').replace(',', '.'))
        self.assertGreaterEqual(received, Decimal('100'))

    def test_withdrawals_in_bolivares_get_no_pago_movil_quote(self):
        with NO_LOCAL, mock.patch('assistant.ramp_quotes._vexpay') as vexpay:
            out = ramp_quotes.data(viewer(), 'retirar', 100, 'VES', None)
        vexpay.assert_not_called()
        self.assertFalse(out['disponible'])
