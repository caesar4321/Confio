from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from assistant import ramp_quotes
from assistant.engine import Viewer


def viewer(account_type='personal', owner=True):
    return Viewer(user=mock.Mock(pk=1), account=mock.Mock(id=1), account_type=account_type, business_id=None,
                  is_business_owner=owner, tz=ZoneInfo('America/La_Paz'))


def koywe(direction='ON_RAMP', **kw):
    values = dict(amount_in='500', amount_out='69.12', exchange_rate='6.96', fee_amount='7.5',
                  fee_currency='BOB', network_fee_amount='0.30', network_fee_currency='US$', confio_fee_amount='0.63',
                  confio_fee_bps=90)
    if direction == 'OFF_RAMP':
        values.update(amount_in='100', amount_out='680.40', fee_currency='US$')
    values.update(kw)
    return SimpleNamespace(**values)


NO_LOCAL = mock.patch('assistant.ramp_quotes._active_local', return_value=None)
CONVERTS = mock.patch('assistant.ramp_quotes._converts', return_value=True)
NOT_REPLACED = mock.patch('ramps.bolivia_qr.koywe_replaced', return_value={'top_up': False, 'withdraw': False})


class RampQuoteTests(SimpleTestCase):
    def setUp(self):
        # The withdrawal band's live lookup: static config only in tests.
        patcher = mock.patch('ramps.koywe_client.KoyweClient.get_dynamic_ramp_limits', return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_business_accounts_get_no_koywe_quote(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote') as quote:
            q = ramp_quotes.data(viewer('business'), 'recargar', 500, 'BOB', None)['cotizaciones'][0]
        quote.assert_not_called()
        self.assertFalse(q['disponible'])
        self.assertIn('cuentas de negocio', q['motivo'])

    def test_bolivia_withdrawal_follows_the_prompts_state(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote',
                                                return_value=koywe('OFF_RAMP')) as quote:
            for n, (state, expected) in enumerate(((None, 'no está disponible en este momento'),
                                                   ('update', 'actualizando Confío'))):
                with mock.patch('assistant.engine._bo_withdraw', return_value=state):
                    q = ramp_quotes.data(viewer(), 'retirar', 100 + n, 'BOB', None)['cotizaciones'][0]
                self.assertIn(expected, q['motivo'])
            quote.assert_not_called()
            with mock.patch('assistant.engine._bo_withdraw', return_value='business'):
                q = ramp_quotes.data(viewer('smart'), 'retirar', 105, 'BOB', None)['cotizaciones'][0]
            self.assertIn('solo desde una cuenta personal', q['motivo'])
            quote.assert_not_called()
            with mock.patch('assistant.engine._bo_withdraw', return_value='unknown'):
                q = ramp_quotes.data(viewer(), 'retirar', 110, 'BOB', None)['cotizaciones'][0]
        self.assertTrue(q['disponible'])  # unknown: never denied, never promised

    def test_local_account_too_small_and_maximum_are_said(self):
        from payment_accounts.relay import RelayAmountTooSmall
        from payment_accounts.services import PaymentAccountError
        for error, expected in ((RelayAmountTooSmall('fixed costs'), ramp_quotes.TOO_SMALL),
                                (PaymentAccountError('Este depósito supera el máximo por conversión (US$1000).'),
                                 'Este depósito supera el máximo por conversión (US$1000).')):
            with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                    mock.patch('payment_accounts.local_money.deposit_estimate', side_effect=error), \
                    mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()):
                own = ramp_quotes.data(viewer(), 'recargar', 20, 'BRL', None)['cotizaciones'][0]
            self.assertEqual(own['motivo'], expected)

    def test_default_currency_is_the_screens_country(self):
        with mock.patch('ramps.rail_country.rail_countries', return_value=['VE', 'CO']), \
                mock.patch('ramps.rail_country.primary_rail_country', return_value='VE'):
            self.assertEqual(ramp_quotes._currency(viewer(), None), 'COP')

    def test_withdrawal_band_is_checked_like_the_screen(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('assistant.engine._bo_withdraw', return_value='live'), \
                mock.patch('ramps.schema.koywe_ramp_quote') as quote:
            q = ramp_quotes.data(viewer(), 'retirar', 10, 'BOB', None)['cotizaciones'][0]
        quote.assert_not_called()
        self.assertEqual(q['motivo'], 'El monto es menor al mínimo permitido para retirar. Ingresa al menos US$ 30,75.')

    def test_top_up_gives_rate_every_cost_and_what_arrives(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()) as quote:
            out = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)
        args, kwargs = quote.call_args
        self.assertEqual(args[1:5], ('ON_RAMP', '500.00', 'BO', 'BOB'))
        self.assertEqual(args[6], 'cusd_plus')
        self.assertFalse(kwargs['record'])  # stays out of the top-up screen's funnel
        q = out['cotizaciones'][0]
        self.assertTrue(out['disponible'])
        self.assertEqual(q['pagas'], '500,00 bolivianos')
        self.assertEqual(q['recibes_en_tu_saldo'], 'US$ 69,12')
        self.assertEqual(q['tipo_de_cambio_del_proveedor'], '1 dólar = 6,96 bolivianos')
        self.assertEqual(q['comision_del_proveedor'], '7,50 bolivianos')
        self.assertEqual(q['costo_de_red'], 'US$ 0,30')
        self.assertEqual(q['comision_de_confio'], 'US$ 0,63 (0,9%)')
        self.assertEqual(q['cambio_final_con_todo_incluido'], '1 dólar = 7,23 bolivianos')

    def test_withdrawal_amount_is_dollars_and_arrival_is_local(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('assistant.engine._bo_withdraw', return_value='live'), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe('OFF_RAMP')) as quote:
            out = ramp_quotes.data(viewer(), 'retirar', 100, 'BOB', None)
        self.assertEqual(quote.call_args[0][1], 'OFF_RAMP')
        self.assertIsNone(quote.call_args[0][5])  # no method for a withdrawal quote
        q = out['cotizaciones'][0]
        self.assertEqual((q['entregas'], q['recibes_en_tu_banco']), ('US$ 100,00', '680,40 bolivianos'))
        self.assertEqual(q['cambio_final_con_todo_incluido'], '1 dólar = 6,80 bolivianos')

    def test_named_method_is_quoted_and_others_listed(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='100000', amount_out='105')) as quote:
            out = ramp_quotes.data(viewer(), 'recargar', 100000, 'CLP', 'khipu')
        self.assertEqual(quote.call_args[0][5], 'KHIPU')
        q = out['cotizaciones'][0]
        self.assertEqual(q['medio'], 'Khipu')
        self.assertIn('Transferencia bancaria', q['otros_medios'])
        self.assertNotIn('medio_pedido', q)

    def test_a_method_that_cannot_top_up_is_said_not_silently_swapped(self):
        # Nequi only withdraws in Colombia: the quote is PSE's, and it says so.
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='100000', amount_out='24')) as quote:
            out = ramp_quotes.data(viewer(), 'recargar', 100000, 'COP', 'Nequi')
        self.assertEqual(quote.call_args[0][5], 'PSE')
        self.assertIn('no aparece entre los medios', out['cotizaciones'][0]['medio_pedido'])

    def test_provider_refusal_is_said_with_its_message(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote',
                                                side_effect=ValidationError('El monto es menor al mínimo permitido para recargar. Ingresa al menos 350 BOB para continuar.')):
            out = ramp_quotes.data(viewer(), 'recargar', 10, 'BOB', None)
        self.assertFalse(out['disponible'])
        self.assertEqual(out['cotizaciones'][0]['motivo'], 'El monto es menor al mínimo permitido para recargar. Ingresa al menos 350 BOB para continuar.')

    def test_provider_down_never_leaks_an_error(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=RuntimeError('boom')):
            out = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)
        self.assertNotIn('boom', str(out))
        self.assertFalse(out['disponible'])

    def test_paused_top_up_and_bolivia_qr_are_not_quoted(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.koywe.on_ramp_paused', return_value=True), \
                mock.patch('ramps.schema.koywe_ramp_quote') as quote:
            out = ramp_quotes.data(viewer(), 'recargar', 100000, 'COP', None)
        quote.assert_not_called()
        self.assertIn('pausada', out['cotizaciones'][0]['motivo'])
        with NO_LOCAL, mock.patch('ramps.bolivia_qr.koywe_replaced', return_value={'top_up': True, 'withdraw': False}), \
                mock.patch('ramps.schema.koywe_ramp_quote') as quote:
            out = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)
        quote.assert_not_called()
        self.assertEqual(out['cotizaciones'][0]['via'], 'QR Bolivia')

    def test_local_account_top_up_comes_first_with_its_fees(self):
        local = mock.Mock()
        estimate = {'source_amount': Decimal('100.00'), 'rate': Decimal('5.45'), 'minimum_wallet_output': Decimal('17.9'),
                    'minimum_net_wallet_receipt': Decimal('16.39'), 'confio_fee': Decimal('0.16'),
                    'processor_fee': {'total_usd': '1.35', 'maintenance_usd': '0', 'debt_usd': '0'}}
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=local), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate', return_value=estimate) as est, \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='100', amount_out='17.5')):
            out = ramp_quotes.data(viewer(), 'recargar', 100, 'BRL', None)
        self.assertIs(est.call_args[0][1], local)
        own, other = out['cotizaciones']
        self.assertEqual(own['via'], 'tu cuenta local (Pix)')
        self.assertEqual(own['recibes_en_tu_saldo_al_menos'], 'US$ 16,39')
        self.assertEqual(own['comision_del_procesador'], 'US$ 1,35')
        self.assertEqual(own['comision_de_confio'], 'US$ 0,16')
        self.assertNotIn('comision_del_procesador_incluye', own)
        self.assertEqual(other['via'], 'Recargar ahora')

    def test_a_paused_local_account_is_not_quoted(self):
        with mock.patch('assistant.ramp_quotes._converts', return_value=False), \
                mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate') as est, \
                mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='100000', amount_out='24')):
            out = ramp_quotes.data(viewer(), 'recargar', 100000, 'COP', None)
        est.assert_not_called()
        self.assertFalse(out['cotizaciones'][0]['disponible'])
        self.assertIn('no convierte', out['cotizaciones'][0]['motivo'])

    def test_local_account_internal_errors_are_never_shown(self):
        from payment_accounts.services import PaymentAccountError
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate',
                           side_effect=PaymentAccountError('Invalid journey amount')), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()):
            own = ramp_quotes.data(viewer(), 'recargar', 5000000000, 'BRL', None)['cotizaciones'][0]
        self.assertNotIn('Invalid', own['motivo'])

    def test_local_account_net_zero_is_not_a_quote(self):
        estimate = {'source_amount': Decimal('5.00'), 'rate': Decimal('5.45'), 'minimum_wallet_output': Decimal('0.9'),
                    'minimum_net_wallet_receipt': Decimal('0'), 'confio_fee': Decimal('0.01'),
                    'processor_fee': {'total_usd': '1.35'}}
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate', return_value=estimate), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()):
            own = ramp_quotes.data(viewer(), 'recargar', 5, 'BRL', None)['cotizaciones'][0]
        self.assertFalse(own['disponible'])
        self.assertIn('no alcanza', own['motivo'])

    def test_local_account_without_processor_fee_still_takes_confios(self):
        from cusd_plus.cusd_vault import ConversionPreview
        estimate = {'source_amount': Decimal('100.00'), 'rate': Decimal('5.45'), 'minimum_wallet_output': Decimal('18'),
                    'minimum_net_wallet_receipt': None, 'confio_fee': None, 'processor_fee': None}
        preview = ConversionPreview(gross_wei=18 * 10**18, fee_wei=162 * 10**15, net_wei=17838 * 10**15, fee_bps=90)
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate', return_value=estimate), \
                mock.patch('cusd_plus.cusd_vault.preview_mint_wei', return_value=preview) as mint, \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()):
            own = ramp_quotes.data(viewer(), 'recargar', 100, 'BRL', None)['cotizaciones'][0]
        self.assertEqual(mint.call_args[0][0], 18 * 10**18)
        self.assertEqual(own['recibes_en_tu_saldo_al_menos'], 'US$ 17,83')  # 17,838: a minimum is never rounded up
        self.assertEqual(own['comision_de_confio'], 'US$ 0,16')
        self.assertNotIn('comision_del_procesador', own)

    def test_bolivia_qr_replacement_never_touches_another_currency(self):
        with NO_LOCAL, mock.patch('ramps.bolivia_qr.koywe_replaced',
                                               return_value={'top_up': True, 'withdraw': True}) as replaced, \
                mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='1000', amount_out='260')):
            out = ramp_quotes.data(viewer(), 'recargar', 1000, 'MXN', None)
        replaced.assert_not_called()
        self.assertEqual(out['cotizaciones'][0]['via'], 'Recargar ahora')

    def test_internal_refusals_are_never_shown_in_english(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch(
                'ramps.schema.koywe_ramp_quote', side_effect=ValidationError('Koywe credentials are not configured on the server')):
            q = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)['cotizaciones'][0]
        self.assertEqual(q['motivo'], ramp_quotes.UNAVAILABLE)
        self.assertEqual(ramp_quotes.data(viewer(), 'recargar', 0.004, 'BOB', None)['motivo'], 'Dime el monto.')
        # Unrecognized provider text passes ramps.schema unchanged: never to the model.
        for raw in ('Koywe request failed: POST /rest/quotes: HTTPSConnectionPool(host=api.koywe.com)',
                    '<html><body>502 Bad Gateway</body></html>', 'Quote not available for this pair'):
            with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=ValidationError(raw)):
                q = ramp_quotes.data(viewer(), 'recargar', 501, 'BOB', None)['cotizaciones'][0]
            self.assertEqual(q['motivo'], ramp_quotes.UNAVAILABLE, raw)

    def test_a_named_withdrawal_method_is_quoted_with_its_own_limits(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote',
                                                return_value=koywe('OFF_RAMP', amount_out='400000')) as quote:
            q = ramp_quotes.data(viewer(), 'retirar', 100, 'COP', 'Bre-B')['cotizaciones'][0]
        self.assertEqual(quote.call_args[0][5], 'BREB')  # Koywe checks Bre-B's own maximum on it
        self.assertEqual(q['medio'], 'Bre-B')
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe('OFF_RAMP')) as quote:
            q = ramp_quotes.data(viewer(), 'retirar', 100, 'COP', 'PSE')['cotizaciones'][0]
        self.assertIsNone(quote.call_args[0][5])
        self.assertIn('no aparece entre los medios', q['medio_pedido'])

    def test_what_arrives_is_never_rounded_up(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote',
                                                return_value=koywe(amount_out='69.129999')):
            q = ramp_quotes.data(viewer(), 'recargar', 500, 'BOB', None)['cotizaciones'][0]
        self.assertEqual(q['recibes_en_tu_saldo'], 'US$ 69,12')

    def test_a_bank_transfer_by_name_is_the_wire_method(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='1000', amount_out='52')) as quote:
            q = ramp_quotes.data(viewer(), 'recargar', 1000, 'MXN', 'transferencia')['cotizaciones'][0]
        self.assertEqual(quote.call_args[0][5], 'WIREMX')
        self.assertNotIn('medio_pedido', q)

    def test_lasting_refusals_are_not_told_as_retry(self):
        for raw, expected in (('Account is blocked', ramp_quotes.BLOCKED),
                              ('Tu cuenta debe tener un email para usar recargas y retiros',
                               'Tu cuenta debe tener un email para usar recargas y retiros')):
            with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', side_effect=ValidationError(raw)):
                q = ramp_quotes.data(viewer(), 'recargar', 777, 'BOB', None)['cotizaciones'][0]
            self.assertEqual(q['motivo'], expected)

    def test_a_local_eligibility_failure_keeps_the_other_route(self):
        with mock.patch('assistant.ramp_quotes._converts', side_effect=RuntimeError('geo down')), \
                mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()):
            out = ramp_quotes.data(viewer(), 'recargar', 100, 'BRL', None)
        self.assertEqual(out['cotizaciones'][0]['motivo'], ramp_quotes.UNAVAILABLE)
        self.assertTrue(out['cotizaciones'][1]['disponible'])

    def test_account_numbers_are_the_bank_transfer(self):
        for currency, said, code in (('MXN', 'CLABE', 'WIREMX'), ('ARS', 'mi CVU', 'WIREAR'), ('ARS', 'CBU', 'WIREAR')):
            with NO_LOCAL, NOT_REPLACED, mock.patch('assistant.engine._bo_withdraw', return_value='live'), \
                    mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe('OFF_RAMP', amount_out='1700')) as quote:
                q = ramp_quotes.data(viewer(), 'retirar', 100, currency, said)['cotizaciones'][0]
            self.assertEqual(quote.call_args[0][5], code, said)
            self.assertNotIn('medio_pedido', q)

    def test_naming_the_local_rail_never_contradicts_the_local_quote(self):
        estimate = {'source_amount': Decimal('100000'), 'rate': Decimal('4100'), 'minimum_wallet_output': Decimal('24'),
                    'minimum_net_wallet_receipt': Decimal('23.5'), 'confio_fee': Decimal('0.2'), 'processor_fee': None}
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate', return_value=estimate), \
                mock.patch('ramps.koywe.on_ramp_paused', return_value=False), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe(amount_in='100000', amount_out='24')):
            out = ramp_quotes.data(viewer(), 'recargar', 100000, 'COP', 'Bre-B')
        self.assertTrue(out['cotizaciones'][0]['disponible'])
        self.assertNotIn('medio_pedido', out['cotizaciones'][1])

    def test_a_withdrawal_is_never_told_top_ups_are_off(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('assistant.engine._bo_withdraw', return_value='live'), \
                mock.patch('ramps.schema.koywe_ramp_quote', side_effect=ValidationError(
                    'Las recargas no están disponibles temporalmente. Inténtalo más tarde.')):
            q = ramp_quotes.data(viewer(), 'retirar', 100, 'BOB', None)['cotizaciones'][0]
        self.assertEqual(q['motivo'], ramp_quotes.UNAVAILABLE)

    def test_an_unpaid_local_account_is_not_the_persons_account_yet(self):
        local = mock.Mock(country='BRA')
        owned = mock.Mock()
        owned.filter.return_value.exclude.return_value.values_list.return_value.distinct.return_value = ['BRA']
        with mock.patch('payment_accounts.local_money._owned', return_value=owned), \
                mock.patch('payment_accounts.local_money.accounts_for', return_value=(local, mock.Mock())), \
                mock.patch('payment_accounts.local_money.pair_status', return_value='active'):
            with mock.patch('payment_accounts.activation.usable', return_value=False):
                self.assertIsNone(ramp_quotes._active_local(viewer(), 'BRL'))
            with mock.patch('payment_accounts.activation.usable', return_value=True):
                self.assertIs(ramp_quotes._active_local(viewer(), 'BRL'), local)

    def test_an_amount_in_the_other_unit_is_asked_not_quoted(self):
        with NO_LOCAL, NOT_REPLACED, mock.patch('assistant.engine._bo_withdraw', return_value='live'), \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()) as quote:
            top = ramp_quotes.data(viewer(), 'recargar', 100, 'BOB', None, texts=['si recargo 100 dólares cuánto me llega?'])
            out = ramp_quotes.data(viewer(), 'retirar', 1000, 'BOB', None, texts=['si retiro 1000 bolivianos?'])
            quote.assert_not_called()
            self.assertIn('cuántos bolivianos', top['motivo'])
            self.assertIn('cuántos dólares', out['motivo'])
            # The right unit, a bare number, or no text at all (voice) is quoted.
            for direction, text in (('recargar', 'si recargo 500 bolivianos'), ('recargar', 'recargo 501'),
                                    ('retirar', 'retiro 100 dólares'), ('retirar', 'retiro 101')):
                amount = int(text.split()[-1]) if text.split()[-1].isdigit() else int(text.split()[-2])
                self.assertIn('cotizaciones', ramp_quotes.data(viewer(), direction, amount, 'BOB', None, texts=[text]), text)
            self.assertIn('cotizaciones', ramp_quotes.data(viewer(), 'recargar', 502, 'BOB', None))

    def test_the_same_question_is_quoted_once_per_turn(self):
        v = viewer()
        with NO_LOCAL, NOT_REPLACED, mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe()) as quote:
            ramp_quotes.data(v, 'recargar', 500, 'BOB', None)
            ramp_quotes.data(v, 'recargar', 500, 'bob', None)
        self.assertEqual(quote.call_count, 1)

    def test_local_account_withdrawal_points_to_the_app(self):
        with CONVERTS, mock.patch('assistant.ramp_quotes._active_local', return_value=mock.Mock()), NOT_REPLACED, \
                mock.patch('payment_accounts.local_money.deposit_estimate') as est, \
                mock.patch('ramps.schema.koywe_ramp_quote', return_value=koywe('OFF_RAMP')):
            out = ramp_quotes.data(viewer(), 'retirar', 100, 'BRL', None)
        est.assert_not_called()
        self.assertIn('A mi propia cuenta', out['cotizaciones'][0]['motivo'])
        self.assertTrue(out['cotizaciones'][1]['disponible'])

    def test_employees_and_bad_input_get_no_quote(self):
        self.assertFalse(ramp_quotes.data(viewer('business', owner=False), 'recargar', 500, 'BOB', None)['disponible'])
        self.assertEqual(ramp_quotes.data(viewer(), 'recargar', 0, 'BOB', None)['motivo'], 'Dime el monto.')
        self.assertEqual(ramp_quotes.data(viewer(), 'recargar', 5, 'USD', None)['motivo'], 'Dime en qué moneda local.')


class KoyweQuoteFunnelTests(SimpleTestCase):
    def test_chat_quotes_stay_out_of_the_screen_funnel(self):
        from ramps import schema
        quote = {'direction': 'ON_RAMP', 'amount_in': Decimal('500'), 'amount_out': Decimal('70'),
                 'exchange_rate': Decimal('6.96'), 'fee_amount': Decimal('1'), 'fee_currency': 'BOB',
                 'network_fee_amount': Decimal('0'), 'network_fee_currency': 'BOB', 'rate_display': '',
                 'total_change_display': '', 'token_symbol': 'USDT', 'network_symbol': 'USDT',
                 'network_display': 'BNB', 'asset_note': ''}
        client = mock.Mock(is_configured=True)
        client.get_ramp_quote.return_value = quote
        for record in (False, True):
            with mock.patch.object(schema, 'KoyweClient', return_value=client), \
                    mock.patch.object(schema, '_validate_koywe_on_ramp_quote_limits'), \
                    mock.patch('ramps.koywe_polygon.enabled', return_value=False), \
                    mock.patch.object(schema, '_note_ramp_quote') as note, \
                    mock.patch.object(schema, '_record_koywe_top_up_view') as view:
                result = schema.koywe_ramp_quote(None, 'ON_RAMP', '500', 'BO', 'BOB', 'WIREBO', 'cusd', record=record)
            self.assertEqual(result.amount_out, '70')
            self.assertEqual((note.called, view.called), (record, record))


class RampQuoteWiringTests(SimpleTestCase):
    def test_offered_where_reads_are_and_refused_to_employees_and_while_the_team_has_it(self):
        from assistant import context, voice
        from assistant.engine import Toolbelt, TurnResult
        self.assertIn('get_ramp_quote', context.SAFE_WITH_CONTEXT)
        self.assertIn('get_ramp_quote', voice.SERVER_TOOLS)
        args = {'direction': 'recargar', 'amount': 500, 'currency': 'BOB', 'method': None}
        for who, waiting in ((viewer('business', owner=False), False), (viewer(), True)):
            with mock.patch('assistant.engine.allowed_destinations', return_value=[]):
                belt = Toolbelt(who, TurnResult(reply=''), analyses_left=0)
            belt.waiting_for_team = waiting
            with mock.patch('assistant.ramp_quotes.data') as data:
                out = belt.call('get_ramp_quote', args)
            data.assert_not_called()
            self.assertIn('error', out)
        with mock.patch('assistant.engine.allowed_destinations', return_value=[]):
            belt = Toolbelt(viewer(), TurnResult(reply=''), analyses_left=0)
        with mock.patch('assistant.ramp_quotes.data', return_value={'disponible': True}) as data:
            self.assertEqual(belt.call('get_ramp_quote', args), {'disponible': True})
        data.assert_called_once()


class ConvertsTests(SimpleTestCase):
    """_converts runs the pay-in journey's own checks, without recording."""

    def _run(self, allowed, *, journeys_on=True, verified=True):
        from payment_accounts.services import PaymentAccountError
        identity = mock.Mock(status='verified' if verified else 'pending')
        crypto = mock.Mock(provider_profile=mock.Mock(identity_verification=identity))
        local = mock.Mock(country='COL', asset='COP')
        with mock.patch('payment_accounts.infinia_journeys.enabled',
                        side_effect=None if journeys_on else PaymentAccountError('off')), \
                mock.patch('payment_accounts.local_money.accounts_for', return_value=(local, crypto)), \
                mock.patch('payment_accounts.eligibility.context_from_identity', return_value='ctx') as ctx, \
                mock.patch('payment_accounts.eligibility.evaluate_active_policy',
                           side_effect=lambda **kw: mock.Mock(allowed=allowed[kw['scope']])) as policy, \
                mock.patch('payment_accounts.eligibility.evaluate_and_record') as record:
            out = ramp_quotes._converts(mock.Mock(), local)
        record.assert_not_called()
        return out, ctx, policy

    def test_both_scopes_must_allow(self):
        out, ctx, policy = self._run({'conversion': True, 'payout': True})
        self.assertTrue(out)
        self.assertEqual(ctx.call_args.kwargs, {'account_country': 'COL', 'destination_country': 'XXX'})
        self.assertEqual({c.kwargs['scope'] for c in policy.call_args_list}, {'conversion', 'payout'})
        self.assertFalse(self._run({'conversion': False, 'payout': True})[0])  # e.g. the Colombia partner pause
        self.assertFalse(self._run({'conversion': True, 'payout': False})[0])

    def test_journeys_off_or_identity_unverified_never_convert(self):
        self.assertFalse(self._run({'conversion': True, 'payout': True}, journeys_on=False)[0])
        self.assertFalse(self._run({'conversion': True, 'payout': True}, verified=False)[0])
