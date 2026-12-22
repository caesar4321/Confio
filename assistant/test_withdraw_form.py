"""A bank withdrawal and the person's address, both finished in the chat (2026-12-22)."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from inbox.models import SupportConversation, SupportMessage
from ramps.models import RampTransaction
from users.models import Account

from . import here, withdraw_form
from .test_review32 import HOME_CHAT, _belt

User = get_user_model()
NEW_BUILD = {**HOME_CHAT, 'HTTP_X_CONFIO_WITHDRAW_FORM': '1', 'HTTP_X_CONFIO_VERSION': '5.6.0'}


class OfferedTests(TestCase):
    def forms(self, country='AR', meta=None, bo='live', replaced=None, **viewer):
        belt = _belt(dict(NEW_BUILD if meta is None else meta))
        for key, value in viewer.items():
            setattr(belt.viewer, key, value)
        with patch('ramps.rail_country.primary_rail_country', return_value=country), \
                patch('assistant.engine._bo_withdraw', return_value=bo), \
                patch('ramps.koywe.off_ramp_offered', return_value=True), \
                patch('ramps.bolivia_qr.koywe_replaced', return_value=replaced or {}):
            return here.forms_for(belt.viewer, belt)

    def test_both_forms_where_the_bank_rail_is_open(self):
        forms = self.forms()
        self.assertIn('withdraw', forms)
        self.assertIn('ramp_address', forms)

    def test_an_older_build_gets_only_the_address(self):
        forms = self.forms(meta=dict(HOME_CHAT))
        self.assertNotIn('withdraw', forms)
        self.assertIn('ramp_address', forms)

    def test_not_without_the_conversation_home(self):
        self.assertNotIn('withdraw', self.forms(meta={'HTTP_X_CONFIO_WITHDRAW_FORM': '1'}))

    def test_only_a_personal_account_and_a_country_with_a_bank_rail(self):
        for forms in (self.forms(account_type='business'), self.forms(account_type='smart'), self.forms(country='VE'),
                      self.forms(country='')):
            self.assertNotIn('withdraw', forms)
            self.assertNotIn('ramp_address', forms)

    def test_bolivia_only_while_its_bank_withdrawal_works(self):
        self.assertIn('withdraw', self.forms(country='BO'))
        for state in ('down', 'update', 'unknown', None):
            self.assertNotIn('withdraw', self.forms(country='BO', bo=state), state)
        self.assertNotIn('withdraw', self.forms(country='BO', replaced={'withdraw': True}))

    def test_a_failed_check_offers_no_withdrawal(self):
        belt = _belt(dict(NEW_BUILD))
        with patch('ramps.rail_country.primary_rail_country', side_effect=RuntimeError('x')):
            self.assertFalse(withdraw_form.offered(belt.viewer))

    def test_the_form_is_left_with_no_amount_and_no_account(self):
        belt = _belt(dict(NEW_BUILD))
        with patch.object(here, 'forms_for', return_value=['withdraw', 'ramp_address']):
            self.assertTrue(here.ask_details(belt, 'withdraw')['ok'])
            self.assertFalse(here.ask_details(belt, 'ramp_address')['ok'])
        self.assertEqual(belt.result.actions, [{'type': 'form', 'target': 'withdraw', 'label': 'Retirar a mi banco'}])


class PromisedFormTests(TestCase):
    def kept(self, reply, offered=('topup', 'withdraw', 'ramp_address', 'investor_bio')):
        from .engine import _keep_form_promise

        belt = _belt(dict(NEW_BUILD))
        belt.result.reply = reply
        with patch.object(here, 'forms_for', return_value=list(offered)):
            _keep_form_promise(belt, belt.result)
        return [a['target'] for a in belt.result.actions if a.get('type') == 'form']

    def test_a_promised_form_is_the_one_named(self):
        self.assertEqual(self.kept('Te dejo aquí el formulario para retirar a tu banco.'), ['withdraw'])
        for reply in ('Te dejo el formulario para retirar.', 'Para retirar, completa los datos en el formulario de abajo.',
                      'Te dejo el formulario para retirar a tu cuenta bancaria o billetera.'):
            self.assertEqual(self.kept(reply), ['withdraw'], reply)
        self.assertEqual(self.kept('Te dejo el formulario para escribir tu dirección.'), ['ramp_address'])

    def test_the_address_beside_another_form_is_not_the_promise(self):
        self.assertEqual(self.kept('Te dejo el formulario para recargar; el banco también pide tu dirección.'), ['topup'])
        self.assertEqual(self.kept('Te dejo el formulario para retirar a tu banco, que también pide tu dirección.'), ['withdraw'])

    def test_another_way_out_is_not_the_bank(self):
        for reply in ('Para retirar USDC a otra billetera, pega la dirección aquí mismo:',
                      'Puedes retirar efectivo con un agente aquí mismo:',
                      'Para recibir USDT, copia tu dirección aquí mismo:', 'Escribe tu dirección de correo aquí mismo:',
                      'Esta es tu dirección de depósito aquí mismo:'):
            self.assertEqual(self.kept(reply), [], reply)

    def test_a_wallet_address_is_not_a_home_address(self):
        self.assertEqual(self.kept('Te dejo el formulario con tu dirección BSC.'), [])


class CardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='retira', email='r@example.com', password='x', firebase_uid='fb-r')
        account, _ = Account.objects.get_or_create(user=self.user, account_type='personal', account_index=0)
        self.conversation = SupportConversation.objects.create(user=self.user, account=account, status='OPEN')
        self.message = self.form()

    def form(self, target='withdraw', sender='AI', conversation=None):
        return SupportMessage.objects.create(
            conversation=conversation or self.conversation, sender_type=sender, body='x',
            metadata={'actions': [{'type': 'form', 'target': target, 'label': 'x'}]})

    def order(self, user=None, order_id='o-1', **kwargs):
        return RampTransaction.objects.create(**{
            'provider': 'koywe', 'direction': 'off_ramp', 'provider_order_id': order_id, 'actor_user': user or self.user,
            'country_code': 'AR', 'fiat_currency': 'ARS', 'fiat_amount': '15000',
            'metadata': {'payment_method_code': 'WIREAR', 'payment_method_display': 'Transferencia'}, **kwargs})

    def state(self, message=None, user=None):
        return withdraw_form.card(user or self.user, (message or self.message).pk)

    def test_live_until_a_withdrawal_exists_then_that_one(self):
        self.assertEqual(self.state(), ('none', None))
        self.order()
        status, order = self.state()
        self.assertEqual(status, 'order')
        self.assertEqual(order, {'order_id': 'o-1', 'country_code': 'AR', 'fiat_currency': 'ARS', 'fiat_amount': '15000',
                                 'payment_method_code': 'WIREAR', 'payment_method_display': 'Transferencia'})
        # A form left later is a new one.
        self.assertEqual(self.state(self.form())[0], 'none')

    def test_other_orders_do_not_count(self):
        other = User.objects.create_user(username='otra', email='o@example.com', password='x', firebase_uid='fb-o')
        self.order(user=other)
        self.order(order_id='t-1', direction='on_ramp')
        self.assertEqual(self.state()[0], 'none')

    def test_one_still_being_created_is_not_free(self):
        self.order(order_id='')
        self.assertEqual(self.state(), ('creating', None))

    def test_only_the_owners_own_form(self):
        other = User.objects.create_user(username='otra', email='o@example.com', password='x', firebase_uid='fb-o')
        self.assertEqual(self.state(user=other)[0], 'gone')
        self.assertEqual(self.state(self.form('topup'))[0], 'gone')
        self.assertEqual(self.state(self.form(sender='USER'))[0], 'gone')
        self.assertEqual(withdraw_form.card(self.user, 'x')[0], 'gone')

    def test_it_lasts_a_day_but_its_withdrawal_stays(self):
        SupportMessage.objects.filter(pk=self.message.pk).update(created_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(self.state()[0], 'expired')
        self.order()
        self.assertEqual(self.state()[0], 'order')
