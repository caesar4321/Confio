"""An account with no address on the new network, asked about its balance: updating the app is not the way out."""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import engine

CACHED = 'blockchain.balance_service.BalanceService._get_cached_balance'


def viewer(account_type='personal', algorand='ALGO', user=None):
    return SimpleNamespace(
        is_employee=False, account_type=account_type, tz=ZoneInfo('UTC'),
        account=SimpleNamespace(bsc_address='', algorand_address=algorand, created_at=None),
        user=user or SimpleNamespace(pk=None, backup_verified_at=None, backup_provider=None))


def backed_up(provider):
    return SimpleNamespace(pk=None, backup_verified_at=timezone.now(), backup_provider=provider)


class WayOutTests(SimpleTestCase):
    def reason(self, v):
        with mock.patch.object(engine, '_legacy_cusd', return_value=None):
            return engine._no_address_reason(v)

    def test_signing_in_again_is_the_way_out_and_never_updating(self):
        with mock.patch.object(engine, '_can_sign_in_again', return_value=True):
            said = self.reason(viewer(user=backed_up('google_drive')))
        self.assertIn('Perfil → Cerrar Sesión', said)
        self.assertIn('Google Drive', said)
        self.assertIn('no le digas que actualizar la app lo resuelve', said)
        self.assertNotIn('desde la tienda', said)

    def test_when_it_could_cost_something_nobody_is_told_to_sign_out(self):
        said = self.reason(viewer())
        self.assertIn('no le propongas cerrar sesión', said)
        self.assertNotIn('Perfil →', said)

    def test_a_new_account_or_a_business_is_not_sent_to_sign_in_again(self):
        self.assertIn('vuelva a abrir', self.reason(viewer(algorand='', user=backed_up('google_drive'))))
        self.assertNotIn('Cerrar Sesión', self.reason(viewer('business', user=backed_up('google_drive'))))


class SignInAgainTests(TestCase):
    def ask(self, provider='google_drive', methods=('google.com',), algo='0.8', wallet=engine.OLD_WALLET_EMPTY,
            sibling=False, firebase_error=None):
        from users.models import Account
        user = get_user_model().objects.create(username=f's{timezone.now().timestamp()}',
                                               firebase_uid=f's{timezone.now().timestamp()}',
                                               backup_provider=provider, backup_verified_at=timezone.now())
        account = Account.objects.create(user=user, account_type='personal', account_index=0)
        if sibling:
            Account.objects.create(user=user, account_type='personal', account_index=1)
        person = SimpleNamespace(provider_data=[SimpleNamespace(provider_id=m) for m in methods])
        with mock.patch.object(engine, '_old_wallet', return_value={'billetera_anterior': wallet}), \
                mock.patch(CACHED, return_value=SimpleNamespace(amount=Decimal(algo))), \
                mock.patch('firebase_admin.auth.get_user', return_value=person, side_effect=firebase_error):
            return engine._can_sign_in_again(user, account)

    def test_only_when_nothing_can_be_lost(self):
        self.assertTrue(self.ask())
        self.assertFalse(self.ask(provider='icloud'))  # no proof on an iPhone
        self.assertFalse(self.ask(methods=('apple.com',)))  # Apple sign-in never reads Drive
        self.assertFalse(self.ask(methods=('apple.com', 'google.com')))
        self.assertFalse(self.ask(wallet='25.04 USDC'))
        self.assertFalse(self.ask(wallet='desconocido'))
        self.assertFalse(self.ask(algo='40'))
        self.assertFalse(self.ask(sibling=True))
        self.assertFalse(self.ask(firebase_error=RuntimeError('down')))


class OldWalletTests(SimpleTestCase):
    def read(self, amounts, ago=timedelta(minutes=5), stale=False):
        def row(_account, token):
            amount = amounts.get(token)
            return None if amount is None else SimpleNamespace(
                amount=Decimal(amount), last_synced=timezone.now() - ago, is_stale=stale)
        with mock.patch(CACHED, side_effect=row):
            return engine._old_wallet(SimpleNamespace(algorand_address='A')).get('billetera_anterior')

    ZERO = {'CUSD': '0', 'USDC': '0', 'CONFIO': '0', 'CONFIO_PRESALE': '0'}

    def test_empty_is_said_only_when_every_token_was_just_read(self):
        self.assertIn('no tiene dólares', self.read(self.ZERO))
        self.assertEqual(self.read({**self.ZERO, 'USDC': None}), 'desconocido')
        self.assertEqual(self.read(self.ZERO, ago=timedelta(days=3)), 'desconocido')
        self.assertEqual(self.read(self.ZERO, stale=True), 'desconocido')
        with mock.patch(CACHED, side_effect=RuntimeError):
            self.assertEqual(engine._old_wallet(SimpleNamespace(algorand_address='A')),
                             {'billetera_anterior': 'desconocido'})

    def test_what_is_there_is_listed_rounded_down(self):
        said = self.read({**self.ZERO, 'USDC': '25.049', 'CUSD': '0.001'})
        self.assertIn('25.04 USDC', said)
        self.assertIn('menos de 0.01 antiguo Confío Dollar', said)
        self.assertEqual(engine._old_wallet(SimpleNamespace(algorand_address='')), {})


class TopUpHistoryTests(TestCase):
    def test_an_old_order_that_was_never_paid_is_told(self):
        from ramps.models import RampTransaction
        from usdc_transactions.models import GuardarianTransaction
        user = get_user_model().objects.create(username='r52', firebase_uid='r52')
        v = viewer(user=user)
        self.assertEqual(engine._topup_history(v), {})  # nothing found is not "never"
        order = GuardarianTransaction.objects.create(guardarian_id='g52', user=user, from_currency='USD',
                                                     from_amount=Decimal('35'), status='expired')
        GuardarianTransaction.objects.create(guardarian_id='g52s', user=user, from_currency='USDC',
                                             from_amount=Decimal('9'), status='finished')  # a sale, not a top-up
        GuardarianTransaction.objects.filter(pk=order.pk).update(
            created_at=datetime(2026, 1, 15, 15, tzinfo=dt_timezone.utc))
        # Saving one mirrors it into RampTransaction today; older ones never were.
        self.assertIn('pedidas: 1; completadas: 0', engine._topup_history(v)['recargas_de_siempre'])
        RampTransaction.objects.filter(actor_user=user).delete()
        said = engine._topup_history(v)['recargas_de_siempre']
        self.assertIn('pedidas: 1; completadas: 0', said)
        self.assertIn('2026-01-15 por 35 USD y está vencida sin completarse', said)
        self.assertEqual(engine._topup_history(viewer('business', user=user)), {})
