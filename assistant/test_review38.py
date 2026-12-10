"""Review 2026-12-10.

- Pedro's «Tu día» (12-09) said the team had his corrected number and would resend his Pago Móvil and write to
  him: it had been resent on its own and paid the day before. The send read as «retiro a tu banco», dated when he
  made it, with nothing saying it was paid; an older reply said the team would resend it.
"""
from datetime import datetime
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from assistant import daily_brief
from assistant.engine import _provider_order_states
from users.cashflow import ViewerContext, _pagomovil_to_someone_else


def ramp(country='VE', cedula='V12345678', send=True):
    meta = {'ve_send': {'beneficiary': {'cedula': cedula}, 'phase': 'paid'}} if send else {}
    return SimpleNamespace(country_code=country, metadata=meta)


def ctx(*ids):
    return ViewerContext(user=None, account=None, account_type='personal', business_id=None,
                         own_id_digits=frozenset(ids))


class PagoMovilSendKindTests(SimpleTestCase):
    def test_a_send_to_someone_else_is_a_send(self):
        self.assertTrue(_pagomovil_to_someone_else(ramp(), ctx('99999999')))
        self.assertTrue(_pagomovil_to_someone_else(ramp(), ctx()))

    def test_one_to_his_own_cedula_stays_a_withdrawal(self):
        self.assertFalse(_pagomovil_to_someone_else(ramp(cedula='V-12.345.678'), ctx('12345678')))

    def test_other_orders_are_untouched(self):
        self.assertFalse(_pagomovil_to_someone_else(ramp(send=False), ctx()))
        self.assertFalse(_pagomovil_to_someone_else(ramp(country='BO'), ctx()))
        self.assertFalse(_pagomovil_to_someone_else(None, ctx()))


class OrderStateTests(SimpleTestCase):
    def test_a_paid_order_says_it_was_paid(self):
        with patch('users.models_unified.UnifiedTransactionTable.objects') as objects:
            objects.filter.return_value.values_list.return_value = [1]
            found = _provider_order_states([1, 2])
            self.assertEqual(objects.filter.call_args.kwargs['ramp_transaction__status'], 'COMPLETED')
        self.assertEqual(set(found), {1})
        self.assertTrue(found[1]['estado'].startswith('completado'))

    def test_nothing_on_failure(self):
        with patch('users.models_unified.UnifiedTransactionTable.objects') as objects:
            objects.filter.side_effect = RuntimeError('db')
            self.assertEqual(_provider_order_states([1]), {})
        self.assertEqual(_provider_order_states([]), {})


class BriefOrderStateTests(SimpleTestCase):
    def test_the_brief_carries_the_state_and_the_rule(self):
        local = datetime(2026, 12, 9, 8, 12, tzinfo=ZoneInfo('America/Santiago'))
        row = {'id': 1, 'fecha': '2026-12-08 10:06', 'tipo': 'envío a una persona', 'sentido': 'salió',
               'monto_usd': '34.68', 'estado': 'completado: el proveedor ya lo pagó o lo acreditó'}
        with patch('users.models.Account.objects') as accounts, \
                patch('assistant.engine.movements_data', return_value={'movimientos': [row]}):
            accounts.filter.return_value.first.return_value = SimpleNamespace(pk=1)
            items = daily_brief._done_items(SimpleNamespace(pk=1), local.astimezone(dt_timezone.utc), local)
        self.assertEqual(items[0]['estado'], row['estado'])
        self.assertIn('ese "estado" vale más que cualquier respuesta', daily_brief.INSTRUCTIONS)
        self.assertIn('Nunca digas que el equipo de Confío hará algo', daily_brief.INSTRUCTIONS)
