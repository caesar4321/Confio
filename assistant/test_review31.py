"""Review of 2026-12-03: «Aquí tienes el formulario para crear tu recarga.» with nothing under it (Noel, Perú).

The exact promise checks didn't know these words; a loose check now hands such a reply to the card model,
which may add a card or the form, or decide nothing was promised."""
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .engine import (_LOOSE_PROMISE, LOOSE_PASS_NOTE, Toolbelt, TurnResult, Viewer, _add_cards,
                     _keep_loose_promise)

HOME = {'HTTP_X_CONFIO_HOME': 'conversation'}
NOEL = ('Aquí tienes el formulario para crear tu recarga. Escribe el monto en tu moneda local y elige cómo '
        'pagar; antes de confirmar verás cuánto recibes en dólares.')
NAV = {'type': 'function', 'name': 'navigate'}
FORM = {'type': 'function', 'name': 'ask_details'}


def model_says(name=None, **args):
    output = [{'type': 'function_call', 'name': name, 'arguments': json.dumps(args)}] if name else []
    return {'output': output, 'usage': {}, '_provider_model': 'gpt-6-luna'}


class LoosePromiseTests(SimpleTestCase):
    def belt(self, reply, meta=HOME):
        result = TurnResult(reply=reply)
        belt = Toolbelt(Viewer(user=None, account=None, account_type='personal', business_id=None,
                               is_business_owner=False, tz=ZoneInfo('America/Lima'), request_meta=meta),
                        result, analyses_left=0)
        belt.card_spec, belt.form_spec, belt.card_system = NAV, FORM, 'sistema'
        return belt, result

    def run_pass(self, reply, said=None, meta=HOME, setup=None):
        belt, result = self.belt(reply, meta)
        if setup:
            setup(belt, result)
        with patch('assistant.engine._openai_post', return_value=said or model_says()) as post, \
                patch('assistant.engine._run_tool') as run_tool:
            _keep_loose_promise(belt, result)
        return post, run_tool

    def test_the_words_that_may_promise_and_the_ones_that_dont(self):
        for said in (NOEL, 'Escribe el monto y toca Continuar.', 'Te dejo la tarjeta.', 'Más abajo lo tienes.',
                     'Abra pelo cartão abaixo.', 'Open it from the card below.'):
            self.assertTrue(_LOOSE_PROMISE.search(said), said)
        for said in ('Hola, ¿en qué te ayudo?', 'Tu recarga de ayer ya llegó a tu saldo.',
                     'No puedes recargar con tarjeta de crédito ni con tarjeta de débito.',
                     'Lleva el pasaporte y la tarjeta de embarque.', 'Ya está la tarjeta arriba.', 'Puedes pagar con tarjeta en la tienda.',
                     'Puedes invertir desde US$1,01 en acciones de EE.UU.'):
            self.assertFalse(_LOOSE_PROMISE.search(said), said)

    def test_noel_gets_the_form_the_model_picks(self):
        post, run_tool = self.run_pass(NOEL, model_says('ask_details', form='topup'))
        run_tool.assert_called_once()
        self.assertEqual(run_tool.call_args.args[2:], ('ask_details', {'form': 'topup'}))
        payload = post.call_args.args[0]
        self.assertEqual([t['name'] for t in payload['tools']], ['navigate', 'ask_details'])
        self.assertIn(LOOSE_PASS_NOTE.format(reply=NOEL), payload['instructions'])

    def test_a_card_from_the_pass_never_opens_over_the_reply(self):
        _post, run_tool = self.run_pass(NOEL, model_says('navigate', destination='top_up', open_now=True))
        self.assertEqual(run_tool.call_args.args[2:], ('navigate', {'destination': 'top_up', 'open_now': False}))

    def test_the_model_may_find_nothing_promised(self):
        post, run_tool = self.run_pass('Puedes ver tus tarjetas guardadas en tu banco.')
        post.assert_called_once()
        run_tool.assert_not_called()

    def test_a_tool_it_was_not_given_is_ignored(self):
        _post, run_tool = self.run_pass(NOEL, model_says('prepare_payment', amount_usd=5))
        run_tool.assert_not_called()

    def test_no_pass_where_it_cannot_help(self):
        cases = {
            'no hint': dict(reply='Hola, ¿en qué te ayudo?'),
            'something already under it': dict(setup=lambda b, r: r.actions.append({'type': 'card'})),
            'not the conversation home': dict(meta={}),
            'words from the web': dict(setup=lambda b, r: setattr(b, 'saw_web', True)),
            'the team has the case': dict(setup=lambda b, r: setattr(b, 'waiting_for_team', True)),
            'not a Gemini turn': dict(setup=lambda b, r: setattr(b, 'card_spec', None)),
            'the exact check already asked': dict(setup=lambda b, r: setattr(b, 'card_pass_ran', True)),
        }
        for name, case in cases.items():
            post, run_tool = self.run_pass(case.get('reply', NOEL), meta=case.get('meta', HOME),
                                           setup=case.get('setup'))
            post.assert_not_called()
            run_tool.assert_not_called()

    def test_the_form_really_lands_under_the_reply(self):
        belt, result = self.belt(NOEL)
        with patch('assistant.engine._openai_post', return_value=model_says('ask_details', form='topup')), \
                patch('assistant.here.forms_for', return_value=['topup']), \
                patch('assistant.here.specs', return_value=[FORM]):
            _keep_loose_promise(belt, result)
        self.assertEqual([(a['type'], a['target']) for a in result.actions], [('form', 'topup')])

    def test_no_form_from_a_reply_stored_context_shaped(self):
        post, run_tool = self.run_pass(NOEL, model_says('ask_details', form='topup'),
                                       setup=lambda b, r: setattr(b, 'context_live', True))
        self.assertEqual([t['name'] for t in post.call_args.args[0]['tools']], ['navigate'])
        run_tool.assert_not_called()

    def test_no_pass_after_the_smaller_words_only_retry(self):
        post, _run_tool = self.run_pass(NOEL, setup=lambda b, r: setattr(b, 'shrunk', True))
        post.assert_not_called()

    def test_the_exact_pass_offers_no_form_and_runs_once(self):
        belt, result = self.belt('Toca la opción que necesites aquí abajo.')
        with patch('assistant.engine._openai_post', return_value=model_says()) as post, \
                patch('assistant.engine._run_tool'):
            _add_cards(belt, result)
            _add_cards(belt, result, loose=True)
        post.assert_called_once()
        self.assertEqual([t['name'] for t in post.call_args.args[0]['tools']], ['navigate'])
        self.assertNotIn('Solo lo que la respuesta promete', post.call_args.args[0]['instructions'])
