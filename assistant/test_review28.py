"""Review of 2026-12-01: a top-up form promised as «aquí abajo puedes escribir el monto» with nothing under it
(Joel, Bolivia), and no Enviar card for a USDT send the chat cannot prepare (Leonardo, Argentina)."""
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .engine import _FORM_PROMISE, Toolbelt, TurnResult, Viewer, _keep_form_promise

HOME = {'HTTP_X_CONFIO_HOME': 'conversation'}


class BelowFormPromiseTests(SimpleTestCase):
    def test_the_promise_is_caught(self):
        for said in ('Aquí abajo puedes escribir el monto en bolivianos (desde 350 Bs) para crear tu recarga.',
                     'Abajo pon el monto y elige cómo pagar.'):
            self.assertTrue(_FORM_PROMISE.search(said), said)
        for said in ('Más abajo te explico los pasos.', 'Escribe el monto en tu banco.', 'Abajo está el botón Enviar.'):
            self.assertFalse(_FORM_PROMISE.search(said), said)

    def test_joel_gets_the_top_up_form(self):
        said = ('Aquí abajo puedes escribir el monto en bolivianos (desde 350 Bs) para crear tu recarga y generar el '
                'QR que pagarás desde tu banco o billetera.')
        result = TurnResult(reply=said)
        belt = SimpleNamespace(viewer=SimpleNamespace(), force_tool='', waiting_for_team=False)
        with patch('assistant.here.specs', return_value=[{'name': 'x'}]), \
                patch('assistant.here.forms_for', return_value=['topup', 'investor_bio']):
            _keep_form_promise(belt, result)
        self.assertEqual(result.actions[0]['target'], 'topup')


class OutsideWalletSendCardTests(SimpleTestCase):
    def belt(self, message):
        belt = Toolbelt(Viewer(user=None, account=None, account_type='personal', business_id=None,
                               is_business_owner=False, tz=ZoneInfo('UTC'), request_meta=HOME),
                        TurnResult(reply=''), analyses_left=0)
        belt.destinations = ['send', 'receive']
        belt.last_user_message = message
        return belt

    def test_a_usdt_send_keeps_its_card(self):
        with patch.object(Toolbelt, 'payments_ready', return_value=True):
            out = self.belt('Quiero cambiar confío por usdt').navigate('send', open_now=False)
            self.assertTrue(out.get('ok'), out)
            refused = self.belt('Quiero enviarle dinero a mi mamá').navigate('send', open_now=False)
        self.assertFalse(refused.get('ok'))
        self.assertIn('prepare_payment', refused['error'])
