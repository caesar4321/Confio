"""Chat review 2026-12-16: Comprar described from its real stock, and a top-up
quoted for the dollars the person wants to arrive."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from assistant import engine, ramp_quotes
from assistant.engine import Viewer


def viewer():
    return Viewer(user=mock.Mock(pk=1), account=mock.Mock(id=1), account_type='personal', business_id=None,
                  is_business_owner=True, tz=ZoneInfo('America/La_Paz'))


def linear_quote(rate=Decimal('6.96'), keep=Decimal('0.97'), fixed=Decimal('1.50'), minimum=None, maximum=None,
                 fail_on=()):
    """A provider whose dollars arrive as paid/rate·keep − fixed."""
    from django.core.exceptions import ValidationError
    calls = []

    def quote(user, direction, amount, country, code, method, token, record=False):
        paid = Decimal(amount)
        calls.append(paid)
        if minimum and paid < minimum:
            raise ValidationError(f'El monto es menor al mínimo permitido. Ingresa al menos {minimum}.')
        if maximum and paid > maximum:
            raise ValidationError(f'El monto supera el máximo permitido. Ingresa como máximo {maximum}.')
        if len(calls) in fail_on:
            raise RuntimeError('provider down')
        out = (paid / rate * keep - fixed).quantize(Decimal('0.01'))
        return SimpleNamespace(amount_in=str(paid), amount_out=str(out), exchange_rate=str(rate), fee_amount='5',
                               fee_currency='BOB', network_fee_amount='0.30', network_fee_currency='US$',
                               confio_fee_amount='0.60', confio_fee_bps=90)
    return quote, calls


NO_LOCAL = mock.patch('assistant.ramp_quotes._active_local', return_value=None)
NOT_REPLACED = mock.patch('ramps.bolivia_qr.koywe_replaced', return_value={'top_up': False, 'withdraw': False})
NOT_PAUSED = mock.patch('ramps.koywe.on_ramp_paused', return_value=False)


class TargetDollarsTests(SimpleTestCase):
    def ask(self, target, seed=Decimal('6.96'), **kw):
        quote, calls = linear_quote(**kw)
        with NO_LOCAL, NOT_REPLACED, NOT_PAUSED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=quote), \
                mock.patch('assistant.ramp_quotes._seed_rate', return_value=seed):
            result = ramp_quotes.data(viewer(), 'recargar', None, 'BOB', None, llegar_usd=target)
        return result, calls

    def test_finds_the_smallest_round_amount_that_reaches_the_target(self):
        result, calls = self.ask(200)
        q = result['cotizaciones'][0]
        self.assertTrue(q['disponible'])
        self.assertEqual(q['para_que_lleguen'], 'US$ 200,00')
        # paid/6.96·0.97 − 1.5 ≥ 200 → 1.445,8… → 1.450 bolivianos.
        self.assertEqual(q['pagas'], '1.450,00 bolivianos')
        self.assertIn('al menos US$ 200,00', q['nota_objetivo'])
        self.assertLessEqual(len(calls), ramp_quotes.MAX_SOLVE_QUOTES)

    def test_a_seed_far_off_still_lands_on_the_provider_figure(self):
        # Home's rate is only the first guess: a stale one still ends on the quote.
        result, _ = self.ask(200, seed=Decimal('9.5'))
        self.assertEqual(result['cotizaciones'][0]['pagas'], '1.450,00 bolivianos')

    def test_a_refused_step_keeps_the_amount_that_already_reached(self):
        # Seed 7.5 → 355 Bs reaches US$46; the step down lands under the 350 minimum.
        result, _ = self.ask(46, seed=Decimal('7.5'), minimum=Decimal('350'))
        q = result['cotizaciones'][0]
        self.assertTrue(q['disponible'])
        self.assertIn('para_que_lleguen', q)
        self.assertGreaterEqual(Decimal(q['pagas'].split()[0].replace('.', '').replace(',', '.')), 350)

    def test_a_stale_seed_over_the_maximum_steps_down(self):
        result, _ = self.ask(200, seed=Decimal('9.5'), maximum=Decimal('1500'))
        self.assertEqual(result['cotizaciones'][0]['pagas'], '1.450,00 bolivianos')

    def test_a_provider_hiccup_keeps_an_earlier_good_quote(self):
        # Seed 7.2 → 1.490 Bs reaches US$200; the next quote fails.
        result, _ = self.ask(200, seed=Decimal('7.2'), fail_on=(2,))
        q = result['cotizaciones'][0]
        self.assertTrue(q['disponible'])
        self.assertIn('para_que_lleguen', q)

    def test_never_labelled_as_reaching_when_it_does_not(self):
        # 1.440 Bs falls short of US$200 and the step up fails: the closest, said as short.
        result, _ = self.ask(200, fail_on=(2,))
        q = result['cotizaciones'][0]
        self.assertNotIn('para_que_lleguen', q)
        self.assertIn('no llegan US$ 200,00', q['nota_objetivo'])

    def test_over_the_maximum_says_the_maximum(self):
        result, _ = self.ask(300, maximum=Decimal('1500'))
        q = result['cotizaciones'][0]
        self.assertFalse(q['disponible'])
        self.assertIn('máximo', q['motivo'])

    def test_a_local_amount_put_in_dollars_is_refused(self):
        quote, calls = linear_quote()
        with NO_LOCAL, NOT_REPLACED, NOT_PAUSED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=quote), \
                mock.patch('assistant.ramp_quotes._seed_rate', return_value=Decimal('6.96')):
            result = ramp_quotes.data(viewer(), 'recargar', None, 'BOB', None,
                                      texts=['cuanto me llega si recargo 500 bolivianos'], llegar_usd=500)
        self.assertFalse(result['disponible'])
        self.assertIn('amount', result['motivo'])
        self.assertEqual(calls, [])

    def test_raw_figures_never_reach_the_model(self):
        result, _ = self.ask(200)
        self.assertFalse([k for k in result['cotizaciones'][0] if k.startswith('_')])

    def test_dollars_named_are_not_refused_as_the_wrong_unit(self):
        quote, _ = linear_quote()
        with NO_LOCAL, NOT_REPLACED, NOT_PAUSED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=quote), \
                mock.patch('assistant.ramp_quotes._seed_rate', return_value=Decimal('6.96')):
            result = ramp_quotes.data(viewer(), 'recargar', None, 'BOB', None,
                                      texts=['cuantos bolivianos para tener 200 dolares'], llegar_usd=200)
        self.assertTrue(result['disponible'])

    def test_a_refusal_comes_back_as_it_came(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.koywe.on_ramp_paused', return_value=True), \
                mock.patch('assistant.ramp_quotes._seed_rate', return_value=Decimal('6.96')):
            result = ramp_quotes.data(viewer(), 'recargar', None, 'BOB', None, llegar_usd=200)
        self.assertIn('pausada', result['cotizaciones'][0]['motivo'])

    def test_no_reference_rate_asks_for_a_local_amount(self):
        with NO_LOCAL, mock.patch('assistant.ramp_quotes._seed_rate', return_value=None):
            result = ramp_quotes.data(viewer(), 'recargar', None, 'BOB', None, llegar_usd=200)
        self.assertFalse(result['disponible'])

    def test_ordinary_quotes_unchanged_and_stripped(self):
        quote, _ = linear_quote()
        with NO_LOCAL, NOT_REPLACED, NOT_PAUSED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=quote):
            result = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)
        q = result['cotizaciones'][0]
        self.assertEqual(q['pagas'], '500,00 bolivianos')
        self.assertNotIn('_recibe', q)
        self.assertNotIn('para_que_lleguen', q)

    def test_round_up_never_rounds_down(self):
        self.assertEqual(ramp_quotes._round_up(Decimal('1394.2')), Decimal('1400'))
        self.assertEqual(ramp_quotes._round_up(Decimal('287432')), Decimal('288000'))
        self.assertEqual(ramp_quotes._round_up(Decimal('350')), Decimal('350'))
        self.assertEqual(ramp_quotes._round_up(Decimal('35.2')), Decimal('36'))

    def test_spec_offers_the_target(self):
        self.assertIn('llegar_usd', ramp_quotes.SPEC['parameters']['required'])


class ComprarStockTests(SimpleTestCase):
    def belt(self, destinations):
        b = engine.Toolbelt(viewer(), engine.TurnResult(reply=''), analyses_left=0)
        b.destinations = destinations
        return b

    def open(self, count, destinations=('comprar', 'my_store')):
        with mock.patch('assistant.comprar.for_sale_count', return_value=count), \
                mock.patch('assistant.engine.conversation_home', return_value=True):
            return self.belt(list(destinations)).navigate('comprar', open_now=False)

    def test_nothing_for_sale_is_said(self):
        reply = self.open(0)
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['productos_a_la_venta_en_su_pais'], 0)
        self.assertIn('Mi tienda', reply['nota_comprar'])

    def test_mi_tienda_only_when_they_can_open_it(self):
        reply = self.open(0, destinations=('comprar',))
        self.assertIn('recién empieza', reply['nota_comprar'])
        self.assertNotIn('Mi tienda', reply['nota_comprar'])

    def test_stock_is_given(self):
        reply = self.open(12)
        self.assertEqual(reply['productos_a_la_venta_en_su_pais'], 12)
        self.assertNotIn('nota_comprar', reply)

    def test_unknown_stock_is_not_said_as_empty(self):
        reply = self.open(None)
        self.assertNotIn('productos_a_la_venta_en_su_pais', reply)
        self.assertNotIn('nota_comprar', reply)

    def test_description_no_longer_promises_local_sellers(self):
        from assistant.destinations import DESTINATIONS
        self.assertNotIn('tu ciudad', DESTINATIONS['comprar'])
        self.assertNotIn('Yango', DESTINATIONS['comprar'])

    def test_count_unreadable_is_none(self):
        from assistant import comprar
        with mock.patch('security.geo.country_of', side_effect=RuntimeError):
            self.assertIsNone(comprar.for_sale_count(mock.Mock()))
