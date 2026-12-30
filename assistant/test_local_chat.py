from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, override_settings

from payment_accounts import chat_recipient, payment_intents as intents
from payment_accounts.tests import test_exact_local_sends as fixtures
from . import local_chat, test_confirm

KEY = 'sample' + '@' + 'example.org'
BASE = '032' + '1' * 14
CLABE = BASE + str(-sum(int(d) * w for d, w in zip(BASE, (3, 7, 1) * 6)) % 10)
FLAGS = dict(FIO_LOCAL_KEYS=True, PAYMENT_INTENTS_PAYEE_LEVELS='unverified',
             INFINIA_ACCOUNT_VALIDATION_ENABLED=False, PAYMENT_INTENTS_ALLOWED_USER_IDS='*',
             PAYMENT_INTENTS_MIN_APP_VERSION='5.4.0', LOCAL_MONEY_FIXED_QR_MIN_APP_VERSION='5.4.0',
             PAYMENT_INTENTS_WORD_RAILS='')


class Parser(SimpleTestCase):
    def test_exact(self):
        self.assertEqual(local_chat.parse('Envía 500 pesos a la CLABE ' + CLABE, 'mx_clabe'),
                         dict(method_id='mx_clabe', value=CLABE, amount_local='500.00'))
        self.assertEqual(local_chat.parse('Envie R$ 10,25 para a chave Pix ' + KEY, 'br_pix')['amount_local'], '10.25')
        self.assertEqual(local_chat.parse('Paga por Pix ' + KEY + ' 20 BRL', 'br_pix')['value'], KEY)

    def test_reject(self):
        for money in ('$50', '50', '50 BRL', '0 MXN', '-1 MXN', '1,000 MXN', '3 o 4 MXN', '50 USD'):
            self.assertIsNone(local_chat.parse(f'Envía {money} a la CLABE ' + CLABE, 'mx_clabe'))
        for key in ('0' * 18, CLABE[:-1] + str((int(CLABE[-1]) + 1) % 10), CLABE + ' no', CLABE + ' ' + CLABE):
            self.assertIsNone(local_chat.parse('Manda 50 MXN a CLABE ' + key, 'mx_clabe'))
        for bad in ('1' * 11, '2' * 14, '+55' + '0' * 11, KEY + '..', KEY + ' ou ' + KEY, CLABE):
            self.assertIsNone(local_chat.parse('Mande 20 reais para Pix ' + bad, 'br_pix'))


@override_settings(**FLAGS)
class Flow(test_confirm.FlowBase):
    def test_other_pix_paths(self):
        with mock.patch.object(intents, 'find_pix_codes', return_value=['code']):
            self.assertIsNone(local_chat.reply(None, 'Paga este Pix:\ncode'))
        viewer = SimpleNamespace(user=self.user, account=self.account, is_employee=False,
                                 account_type='personal', request_meta=test_confirm.META)
        self.assertIsNone(local_chat.reply(viewer, 'Paga este Pix', recent_photo=True))

    def test_quote_only(self):
        with (mock.patch('agent_mail.crypto.conf.text', return_value=Fernet.generate_key().decode()),
              mock.patch.object(chat_recipient, 'prepare', side_effect=intents._refuse('rail'))):
            msg, model = self.say('Envía 500 MXN a la CLABE ' + CLABE)
            model.assert_not_called()
            self.assertIn('sin verificar', msg.body)
            self.assertNotIn(CLABE, msg.body)
            chat_recipient.prepare.assert_not_called()
            self.say('sí')
            chat_recipient.prepare.assert_called_once()
            self.assertEqual(chat_recipient.prepare.call_args.args[1]['value'], CLABE)


@override_settings(**FLAGS)
class Cards(fixtures.intent_fixture.PaymentIntentBase):

    def test_guards(self):
        viewer = SimpleNamespace(account=self.owner, user=self.user, request_meta=test_confirm.META)
        req = dict(method_id='br_pix', value=KEY, amount_local='500.00')
        with mock.patch('payment_accounts.intent_rails._order_price', return_value={
                'currency': 'BRL', 'fee_usd': 1, 'total_usd': 100, 'estimated_return_usd': 0, 'charge_expires_at': None}):
            card = chat_recipient.prepare(viewer, req)
            self.assertEqual((card.state, card.payee_level, card.payee_account), ('quoted', 'unverified', KEY))
            with self.assertRaises(intents.IntentRefused):
                chat_recipient.prepare(viewer, req)
            with self.assertRaises(intents.IntentRefused):
                intents.prepare(self.owner, self.user, created_by='scan', source='form', request={
                    **req, 'amount_local': '400.00', 'meta': test_confirm.META})
            with self.settings(INFINIA_ACCOUNT_VALIDATION_ENABLED=True), self.assertRaises(intents.IntentRefused):
                chat_recipient.prepare(viewer, req)
            fresh = intents.requote(self.owner, self.user, card.internal_id, meta=test_confirm.META)
            self.assertEqual(fresh.amount_local, card.amount_local)
            fresh.state = 'submitted'
            fresh.created_at -= timedelta(hours=1)
            fresh.save()
            with self.assertRaises(intents.IntentRefused) as blocked:
                chat_recipient.prepare(viewer, req)
            self.assertEqual(blocked.exception.code, 'in_progress')

    def test_existing_form_policy(self):
        with self.settings(FIO_RESTRICT_UNVERIFIED=False):
            card = SimpleNamespace(rail_method_id='br_pix', payee_level='unverified', created_by='scan')
            chat_recipient.guard(card)
        with self.settings(FIO_RESTRICT_UNVERIFIED=True), self.assertRaises(intents.IntentRefused):
            card.supersedes = None
            chat_recipient.guard(card)

    def test_cached_holder_also_checks_duplicates_and_changes(self):
        viewer = SimpleNamespace(account=self.owner, user=self.user, request_meta=test_confirm.META)
        req = dict(method_id='br_pix', value=KEY, amount_local='500.00')
        payee = dict(payee_name='Sample', payee_level='holder_verified', payee_account=KEY,
                     payee_document='', institution='')
        with (mock.patch('payment_accounts.intent_rails.transfer_payee', side_effect=lambda dest: payee.copy()),
              mock.patch('payment_accounts.intent_rails._order_price', return_value={
                  'currency': 'BRL', 'fee_usd': 1, 'total_usd': 100,
                  'estimated_return_usd': 0, 'charge_expires_at': None})):
            chat_recipient.prepare(viewer, req)
            with self.assertRaises(intents.IntentRefused) as blocked:
                chat_recipient.prepare(viewer, req)
            self.assertEqual(blocked.exception.code, 'in_progress')
            payee['payee_account'] = 'other' + KEY
            with self.assertRaises(intents.IntentRefused) as changed:
                chat_recipient.prepare(viewer, req)
            self.assertEqual(changed.exception.code, 'payee_level')

    def test_clabe(self):
        viewer = SimpleNamespace(account=self.owner, user=self.user, request_meta=test_confirm.META)
        req = local_chat.parse('Envía 500 MXN a la CLABE ' + CLABE, 'mx_clabe')
        with (mock.patch('payment_accounts.intent_rails._order_price', return_value={
                'currency': 'MXN', 'fee_usd': 1, 'total_usd': 30, 'estimated_return_usd': 0, 'charge_expires_at': None}),
              mock.patch('payment_accounts.local_money.InfiniaClient') as provider):
            card = chat_recipient.prepare(viewer, req)
            self.assertEqual((card.currency, card.amount_local, card.payee_account), ('MXN', 500, CLABE))
            provider.return_value.create_bank_account_validation.assert_not_called()

    def test_no_cross_rail(self):
        viewer = SimpleNamespace(account=self.owner, user=self.user, request_meta=test_confirm.META)
        for rail in ('co_breb', 'ar_cvu', 've_pagomovil'):
            with self.assertRaises(intents.IntentRefused):
                chat_recipient.prepare(viewer, dict(method_id=rail, value=KEY, amount_local='10.00'))
