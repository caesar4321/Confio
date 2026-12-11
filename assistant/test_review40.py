"""Review 2026-12-11.

- Emil, a Bolivian whose account still read Brazil, got «Tu día» in Portuguese though he writes in Spanish.
- Pedro's «abrir tu billetera de Confío Dollar+ con esta tarjeta» lost its card: the loose pass's guard did not know
  Confío Dollar+ names that screen.
- Julian was asked to type Cusco 180 Travel's number, which his own approved errand had written to an hour before.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from whatsapp_link import errands
from whatsapp_link.models import WhatsAppErrand
from whatsapp_link.tests import test_errands
from whatsapp_link.tests.test_errands import AGENCY_A, AGENCY_B

from . import daily_brief
from .engine import _screens_named
from . import test_daily_brief

PEDRO = ('En la app no hay una vista de saldo día por día, pero puedes revisarlo viendo tus movimientos en Confío '
         'Dollar+. Puedes abrir tu billetera de Confío Dollar+ con esta tarjeta para ver el historial completo:')


class BriefLanguageTests(test_daily_brief.BriefBase):
    def say(self, body):
        from inbox.models import SupportMessage
        from inbox.schema import get_or_create_support_conversation
        from users.models import Account
        conversation = get_or_create_support_conversation(
            self.user, Account.objects.get(user=self.user, account_type='personal'), None)
        SupportMessage.objects.create(conversation=conversation, sender_type='USER', message_type='TEXT', body=body)

    def test_the_language_they_write_in_wins_over_the_country(self):
        with patch('security.geo.country_of', return_value='BR'):
            self.assertEqual(daily_brief._lang(self.user), 'pt')   # nothing written yet: the country
            self.say('estoy en Bolivia, no puedo verificar mi cuenta')
            self.say('¿Dónde cambio dólares por efectivo?')
            self.assertEqual(daily_brief._lang(self.user), 'es')
        with patch('security.geo.country_of', return_value='BR'):
            from inbox.models import SupportMessage
            SupportMessage.objects.filter(conversation__user=self.user).delete()
            self.say('oi')
            self.say('pix')
            self.assertEqual(daily_brief._lang(self.user), 'pt')   # no word says a language: the country
        with patch('security.geo.country_of', return_value='BO'):
            self.say('Não consigo ver o meu saldo, você pode me ajudar?')
            self.assertEqual(daily_brief._lang(self.user), 'pt')


class WalletCardNameTests(SimpleTestCase):
    def test_confio_dollar_names_its_wallet(self):
        self.assertIn('wallet_dollar', _screens_named(PEDRO))
        self.assertIn('wallet_dollar', _screens_named('Te dejo la tarjeta de Confio Dollar+'))
        self.assertIn('wallet_dollar', _screens_named('Abre tu billetera de Confío Dollar con esta tarjeta'))
        self.assertNotIn('wallet_dollar', _screens_named('Ahorra en dólares con esta tarjeta'))


class ErrandNumbersTests(test_errands.ErrandBase):
    belt, propose = test_errands.ErrandTests.belt, test_errands.ErrandTests.propose
    started = test_errands.ErrandTests.started

    def setUp(self):
        super().setUp()
        self.decide = self.patch('whatsapp_link.errands._decide')
        self.allowed = self.patch('whatsapp_link.errands._allowed', return_value=True)

    def test_an_approved_errands_businesses_may_get_a_reply(self):
        self.started()
        self.assertEqual(sorted(errands.recent_numbers(self.user)), sorted([AGENCY_A, AGENCY_B]))
        from whatsapp_link import assistant_tool
        with patch.object(assistant_tool, 'own_only', return_value='Sería para 1 día, ¿es posible mañana?'):
            denied = assistant_tool.call(SimpleView(self.user), phone=f'+{AGENCY_A}', text='x', own_words=['Sí'],
                                         shown_numbers=())
        self.assertEqual(denied.get('motivo'), 'Escríbeme tú el número, con su código de país.')
        from .engine import _errand_numbers
        self.assertIn(AGENCY_A, _errand_numbers(self.user))
        with patch.object(assistant_tool, 'own_only', return_value='Sería para 1 día, ¿es posible mañana?'):
            drafted = assistant_tool.call(SimpleView(self.user), phone=f'+{AGENCY_A}', text='x', own_words=['Sí'],
                                          shown_numbers=_errand_numbers(self.user))
        self.assertNotEqual(drafted.get('motivo'), 'Escríbeme tú el número, con su código de país.')
        self.assertTrue(drafted.get('ok'), drafted)

    def test_old_errands_and_other_people_do_not_count(self):
        errand = self.started()
        WhatsAppErrand.objects.filter(pk=errand.pk).update(created_at=timezone.now() - timedelta(days=4))
        self.assertEqual(errands.recent_numbers(self.user), [])
        from users.models import User
        self.assertEqual(errands.recent_numbers(User.objects.create_user(username='otra', firebase_uid='otra')), [])


class SimpleView:
    def __init__(self, user):
        self.user = user
