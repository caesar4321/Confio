"""Review of 2026-11-29: the verification card promised and Recibir attached (Roberto, Argentina); the paywall
says what Cuenta inteligente automates."""
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .engine import Toolbelt, TurnResult, Viewer, _keep_card_promise

HOME = {'HTTP_X_CONFIO_HOME': 'conversation'}


class VerificationCardTests(SimpleTestCase):
    def guard(self, reply, destinations=('verification', 'receive', 'top_up')):
        result = TurnResult(reply=reply)
        belt = Toolbelt(Viewer(user=None, account=None, account_type='personal', business_id=None,
                               is_business_owner=False, tz=ZoneInfo('America/Argentina/Buenos_Aires'),
                               request_meta=HOME), result, analyses_left=0)
        belt.card_spec = {'name': 'navigate'}
        belt.destinations = list(destinations)
        with patch('assistant.engine._openai_responses') as card_model, patch('assistant.engine._add_cards'):
            _keep_card_promise(belt, result)
        card_model.assert_not_called()
        return result

    def test_verify_first_gets_the_verification_card_not_recibir(self):
        said = ('Para recargar con pesos argentinos desde tu banco o billetera, primero necesitas verificar tu '
                'identidad. Puedes empezar tocando la tarjeta de abajo y, una vez verificada, ya podrás crear tu '
                'recarga.\n\nSi ya tienes USDT en Binance, también puedes enviarlos desde Recibir → Avanzado sin '
                'necesidad de verificarte.')
        self.assertEqual(self.guard(said).actions, [{'type': 'card', 'destination': 'verification'}])

    def test_a_named_screen_still_wins(self):
        said = 'Primero verifica tu identidad. Toca la tarjeta de abajo para ir a Recibir.'
        self.assertEqual(self.guard(said).actions, [{'type': 'card', 'destination': 'receive'}])

    def test_no_verification_word_keeps_the_old_fallback(self):
        said = 'Toca la tarjeta de abajo para empezar.\n\nTambién puedes enviar USDT desde Recibir → Avanzado.'
        self.assertEqual(self.guard(said).actions, [{'type': 'card', 'destination': 'receive'}])


class PaywallCopyTests(SimpleTestCase):
    def test_the_offer_says_what_it_automates_in_every_language(self):
        from .comprar import REPLIES
        from .trades import HANDS_OFF_REPLIES
        es = HANDS_OFF_REPLIES['paywall']['es']
        for line in (es, REPLIES['paywall']):
            self.assertIn('{invite}', line)   # the invitation sentence (trades.paywall_reply)
            self.assertIn('sin firmar cada vez', line)
            self.assertIn('invierte por ti', line)
            self.assertIn('pagos y envíos', line)
            self.assertNotRegex(line, r'\d')  # no price or amount promised here
        self.assertIn('investe', HANDS_OFF_REPLIES['paywall']['pt'])
        self.assertIn('invests', HANDS_OFF_REPLIES['paywall']['en'])


class PaywallInvitationTests(SimpleTestCase):
    def test_the_invitation_sentence_sits_before_do_it_yourself(self):
        from unittest import mock

        from .trades import paywall_reply
        with mock.patch('smart_account.invitations.paywall_line', return_value='Es gratis para ti.'):
            said = paywall_reply(object())
        self.assertIn('pagos y envíos. Es gratis para ti. O hazlo tú', said)
        with mock.patch('smart_account.invitations.paywall_line', return_value=''):
            said = paywall_reply(object(), 'pt')
        self.assertIn('envios. Ou faça', said)
        self.assertNotIn('{', said)
