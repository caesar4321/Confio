"""Review of 2026-12-02: «Toca la opción que necesites aquí abajo.» with nothing under it (eullyin, Bolivia)."""
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .engine import _CARD_PROMISE, Toolbelt, TurnResult, Viewer, _keep_card_promise

HOME = {'HTTP_X_CONFIO_HOME': 'conversation'}
EULLYIN = ('Si tu familia usa Confío, enviar y recibir dinero entre ustedes es gratis y al instante:\n\n'
           'Para enviar: puedes mandarles dólares a su cuenta Confío (si me dices su @usuario o teléfono, lo '
           'preparamos aquí mismo), retirar a tu cuenta bancaria en bolivianos (una vez que completes tu '
           'verificación) o usar Efectivo con un agente.\n\n'
           'Para recibir: solo comparte tu número o @usuario de Confío para que te envíen desde la app, o recibe '
           'dólares digitales (USDT) por BNB Smart Chain.\n\n'
           'Toca la opción que necesites aquí abajo.')


class OptionBelowPromiseTests(SimpleTestCase):
    def test_the_promise_is_caught_and_only_it(self):
        for said in ('Toca la opción que necesites aquí abajo.', 'Toca las opciones de aquí abajo para empezar.',
                     'Toque la opción de Recibir aquí abajo.'):
            self.assertTrue(_CARD_PROMISE.search(said), said)
        for said in ('En tu banco, toca la opción de abajo que dice Transferir.', 'Toca la opción Recargar ahora.',
                     'Aquí abajo te explico las opciones.',
                     'Si ya tocaste la opción de aquí abajo y no abrió, cierra la app y vuelve a intentar.'):
            self.assertFalse(_CARD_PROMISE.search(said), said)

    def guard(self, reply, add_cards=None):
        result = TurnResult(reply=reply)
        belt = Toolbelt(Viewer(user=None, account=None, account_type='personal', business_id=None,
                               is_business_owner=False, tz=ZoneInfo('America/La_Paz'), request_meta=HOME),
                        result, analyses_left=0)
        belt.card_spec = {'name': 'navigate'}
        belt.destinations = ['send', 'receive', 'withdraw', 'cash_directory', 'verification']
        with patch('assistant.engine._add_cards', side_effect=add_cards):
            _keep_card_promise(belt, result)
        return result

    def test_never_the_one_screen_capitalised_elsewhere(self):
        result = self.guard(EULLYIN)
        self.assertEqual(result.actions, [])  # not Efectivo: "usar Efectivo con un agente" is not the choice
        self.assertNotIn('aquí abajo', result.reply)
        self.assertTrue(result.reply.startswith('Si tu familia usa Confío'))
        self.assertTrue(result.reply.endswith('por BNB Smart Chain.'))

    def test_the_card_model_picks_the_options(self):
        def pick(belt, result):
            result.actions += [{'type': 'card', 'destination': 'send'}, {'type': 'card', 'destination': 'receive'}]
        result = self.guard(EULLYIN, add_cards=pick)
        self.assertEqual([a['destination'] for a in result.actions], ['send', 'receive'])
        self.assertIn('aquí abajo', result.reply)

    def test_a_screen_named_in_the_promise_still_wins(self):
        result = self.guard('Toca la opción de Recibir aquí abajo.')
        self.assertEqual(result.actions, [{'type': 'card', 'destination': 'receive'}])

    def test_one_card_promised_with_options_inside_is_still_that_card(self):
        for said, key in (('Para retirar a tu banco abre Retirar. Toca la tarjeta de abajo y elige la opción que '
                           'prefieras.', 'withdraw'),
                          ('Para recibir dólares usa Recibir. Te dejo la tarjeta aquí abajo con las opciones de red.',
                           'receive')):
            result = self.guard(said)
            self.assertEqual(result.actions, [{'type': 'card', 'destination': key}], said)
