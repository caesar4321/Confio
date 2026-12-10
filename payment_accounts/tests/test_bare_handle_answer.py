"""Pedro answered «¿A quién le quieres enviar?» with «pdorellana» and was told to write it «en un solo mensaje»
(2026-12-09). The bare word is still not taken as the recipient; the refusal now says what is missing: the @."""
from unittest import mock

from django.test import override_settings

from payment_accounts import payment_intents
from payment_accounts.models import PaymentIntent
from payment_accounts.payment_intents import IntentRefused

from .test_payment_intents import PaymentIntentBase


@override_settings(CUSD_PLUS_7702_ENABLED=True, BSC_SEND_ENABLED=True, PAYMENT_INTENTS_WORD_RAILS='confio_send')
class BareHandleAnswerTests(PaymentIntentBase):
    def setUp(self):
        super().setUp()
        from users.models import Account, User
        self.pedro = User.objects.create_user(username='pdorellana', firebase_uid='pdorellana')
        Account.objects.create(user=self.pedro, account_type='personal', account_index=0,
                               bsc_address='0x' + '3' * 40)

    def refused(self, words, recipient='pdorellana'):
        with self.assertRaises(IntentRefused) as caught:
            payment_intents.request_from_words(self.owner, self.user, [words], rail='confio_send',
                                               recipient=recipient)
        self.assertEqual(caught.exception.code, 'not_said')
        return str(caught.exception)

    def test_the_bare_username_is_asked_with_its_at(self):
        for words in ('pdorellana', 'Pdorellana.', ' pdorellana '):
            with self.subTest(words=words):
                message = self.refused(words)
                self.assertIn('escríbelo con la @ delante: @', message)
                self.assertIn('Si es un contacto', message)
                self.assertNotIn('en un solo mensaje', message)
        self.assertFalse(PaymentIntent.objects.exists())

    def test_anything_else_keeps_the_general_refusal(self):
        for words in ('mándale a mi hermano', 'pdorellana y algo más'):
            with self.subTest(words=words):
                self.assertNotIn('con la @ delante', self.refused(words))
        # The model pointing at another handle than the word typed: never offered as that handle.
        self.assertNotIn('@otra', self.refused('pdorellana', recipient='otra'))
        # A word that is nobody's username («mamá» meant as a contact): never an invitation to type @mamá.
        self.assertNotIn('@ delante', self.refused('mama', recipient='mama'))

    def test_with_its_at_it_goes_through(self):
        request, _source = payment_intents.request_from_words(self.owner, self.user, ['@pdorellana'],
                                                              rail='confio_send', recipient='pdorellana')
        self.assertEqual(request['recipient'].lstrip('@'), 'pdorellana')
