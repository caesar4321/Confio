"""Where a withdrawal went and how it stands now, what was sold lately, and a quote whose parts add up."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from ramps.models import KoyweBankInfo, RampTransaction
from users.models import Account
from whatsapp_link.service import _no_codes

from . import daily_brief, engine

LA_PAZ = ZoneInfo('America/La_Paz')


class WithdrawalTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username='w53', firebase_uid='w53')
        self.account, _ = Account.objects.get_or_create(user=self.user, account_type='personal', account_index=0)
        self.viewer = engine.Viewer(user=self.user, account=self.account, account_type='personal', business_id=None,
                                    is_business_owner=False, tz=LA_PAZ)

    def ramp(self, status='COMPLETED', bank='BANCO_EJEMPLO', refund=None, days=0, direction='off_ramp'):
        details = {'symbolIn': 'USDT BSC', 'bankAccount': {'bankCode': bank}}
        meta = {'payment_details': details}
        if refund:
            meta['koywe_status'] = refund
            details['refund'] = {'dates': {'deliveredDate': '2026-01-05T12:00:00Z'}}
        row = RampTransaction.objects.create(
            provider='koywe', direction=direction, status=status, actor_user=self.user, fiat_amount=Decimal('100.5'),
            fiat_currency='BOB', metadata=meta)
        RampTransaction.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(days=days))

    def banks(self):
        return [m.get('banco') for m in engine.topup_status_data(self.viewer)['movimientos']]

    def test_the_bank_is_named(self):
        self.ramp()
        self.assertEqual(self.banks(), ['Banco Ejemplo'])
        KoyweBankInfo.objects.create(bank_code='BANCO_EJEMPLO', name='Banco de Ejemplo S.A.', country_code='BOL')
        self.assertEqual(self.banks(), ['Banco de Ejemplo S.A.'])
        KoyweBankInfo.objects.create(bank_code='BANCO_EJEMPLO', name='Otro', country_code='PER')
        self.assertEqual(self.banks(), ['Banco Ejemplo'])

    def test_no_bank_is_guessed(self):
        self.ramp(bank='')
        self.ramp(bank='0102')
        self.ramp(direction='on_ramp')
        self.assertEqual(self.banks(), [None, None, None])

    def brief(self):
        now = timezone.now()
        return daily_brief._withdrawals(self.user, now, now.astimezone(LA_PAZ))

    def test_the_brief_gets_how_each_withdrawal_stands_now(self):
        self.ramp('FAILED', refund='REFUND_DELIVERED')
        (item,) = self.brief()
        self.assertEqual((item['monto'], item['banco'], item['estado']), ('100.5 BOB', 'Banco Ejemplo', 'fallida'))
        self.assertIn('volvió a su saldo', item['devolucion'])
        self.assertNotIn('que_hacer', item)

    def test_only_recent_withdrawals_and_no_top_ups(self):
        self.ramp(days=daily_brief.CONTEXT_DAYS + 1)
        self.ramp(direction='on_ramp')
        self.assertEqual(self.brief(), [])

    def test_the_brief_goes_on_without_them(self):
        with mock.patch.object(engine, 'topup_status_data', side_effect=RuntimeError):
            self.assertEqual(self.brief(), [])

    def test_they_reach_the_bundle(self):
        self.ramp('FAILED', refund='REFUND_DELIVERED')
        words = [{'cuando': 'hoy', 'hora': '08:00', 'texto': 'hola'}]

        def said(*args, stamps=None, **kwargs):
            if stamps is not None:
                stamps.append(timezone.now())
            return words
        now = timezone.now()
        with mock.patch.object(daily_brief, '_thread_words', side_effect=said):
            bundle = daily_brief.gather(self.user, now, now.astimezone(LA_PAZ))[0]
        self.assertEqual(bundle['retiros_a_banco'][0]['estado'], 'fallida')


class AmountTests(SimpleTestCase):
    def test_an_amount_with_its_currency_code_is_not_a_code(self):
        for kept in ('Tu retiro de 120.55 BOB sigue', 'Llegaron 1500 COP', 'Son 2.350,50 VES'):
            self.assertEqual(_no_codes(kept), kept)
        self.assertEqual(_no_codes('el 4821 ves'), 'el •••• ves')
        self.assertEqual(_no_codes('4821 Bob'), '•••• Bob')


class RecentSalesTests(SimpleTestCase):
    viewer = SimpleNamespace(tz=LA_PAZ)

    def rows(self, *rows):
        with mock.patch.object(engine, 'movements_data', return_value={'movimientos': list(rows)}):
            return engine._recent_sales(self.viewer)

    def row(self, kind, days=0, **more):
        at = timezone.now().astimezone(LA_PAZ) - timedelta(days=days)
        return {'fecha': at.strftime('%Y-%m-%d %H:%M'), 'tipo': kind, 'monto_usd': '3.10', **more}

    def test_a_sale_is_told_and_nothing_else(self):
        # One month only, so each row is counted once.
        with mock.patch.object(engine.timezone, 'now', return_value=timezone.now().replace(day=20)):
            found = self.rows(self.row('venta en Oro y Bitcoin', activo='Bitcoin (BTC)'), self.row('retiro a tu banco'),
                              self.row('compra de acciones'), self.row('venta de acciones', days=15))
        self.assertEqual([s['activo'] for s in found['ventas_recientes']], ['Bitcoin (BTC)'])
        self.assertEqual(found['ventas_recientes'][0]['recibio_usd'], '3.10')

    def test_no_sale_or_no_answer_adds_nothing(self):
        self.assertEqual(self.rows(self.row('compra de acciones')), {})
        with mock.patch.object(engine, 'movements_data', side_effect=RuntimeError):
            self.assertEqual(engine._recent_sales(self.viewer), {})
