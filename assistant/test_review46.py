"""2026-12-17: Bolivian bank withdrawals are failing (all five since 12-10), so
Confío IA says so and offers a cash agent or USDT, until the switch is lifted."""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from assistant import engine, ramp_quotes
from assistant.prompts import BO_WITHDRAW_NOTES, build_system_prompt


def viewer(account_type='personal'):
    return SimpleNamespace(account_type=account_type, is_employee=False, request_meta={})


class BoliviaWithdrawDownTests(SimpleTestCase):
    def state(self, underlying, down=None, account_type='personal'):
        settings = {} if down is None else {'ASSISTANT_BO_BANK_WITHDRAW_DOWN': down}
        with override_settings(**settings), mock.patch.object(engine, '_bo_withdraw_state', return_value=underlying):
            return engine._bo_withdraw(viewer(account_type), 'BO')

    def test_on_by_default(self):
        import os
        env = {k: v for k, v in os.environ.items() if k != 'ASSISTANT_BO_BANK_WITHDRAW_DOWN'}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(engine.bo_bank_withdraw_down())
            self.assertEqual(self.state('live'), 'down')
        with mock.patch.dict(os.environ, {**env, 'ASSISTANT_BO_BANK_WITHDRAW_DOWN': 'False'}, clear=True):
            self.assertFalse(engine.bo_bank_withdraw_down())

    def test_every_personal_route_to_the_bank_is_down(self):
        for underlying in ('live', 'update', 'unknown'):
            self.assertEqual(self.state(underlying, down=True), 'down', underlying)

    def test_lifted_switch_restores_the_build_state(self):
        for underlying in ('live', 'update', 'unknown', 'business', None):
            self.assertEqual(self.state(underlying, down=False), underlying)

    def test_business_is_not_sent_to_the_personal_bank_withdrawal(self):
        self.assertEqual(self.state('business', down=True), 'down')

    def test_other_countries_unchanged(self):
        self.assertIsNone(self.state(None, down=True))

    def test_no_walk_into_a_failing_withdrawal(self):
        from assistant import guide
        v = SimpleNamespace(user=mock.Mock(), account_type='personal', is_employee=False, request_meta={})
        with mock.patch.object(guide, '_can_withdraw', return_value=True), \
                mock.patch.object(guide, 'country_of', return_value='BO'), \
                mock.patch.object(guide, '_state', return_value=None), \
                mock.patch('assistant.engine._bo_withdraw', return_value='down'):
            self.assertIsNone(guide.walk_trail(v, 'withdraw', {}))
            with mock.patch('assistant.engine._bo_withdraw', return_value='live'):
                self.assertIsNotNone(guide.walk_trail(v, 'withdraw', {}))

    def test_unreadable_switch_says_down(self):
        with mock.patch.object(engine, 'bo_bank_withdraw_down', side_effect=RuntimeError('env')), \
                mock.patch.object(engine, '_bo_withdraw_state', return_value='live'):
            self.assertEqual(engine._bo_withdraw(viewer(), 'BO'), 'down')

    def test_prompt_says_it_and_offers_what_works(self):
        note = BO_WITHDRAW_NOTES['down']
        for words in ('no está funcionando', 'Efectivo con un agente', 'USDT', 'no le prepares'):
            self.assertIn(words, note)
        prompt = build_system_prompt(first_name='Ana', account_label='Personal', country='BO', screen='Home',
                                     local_now='hoy', destinations=['withdraw'], bo_withdraw='down')
        self.assertIn(note.strip(), prompt)

    def test_quote_refuses_a_bank_withdrawal(self):
        with mock.patch('assistant.engine._bo_withdraw', return_value='down'), \
                mock.patch('ramps.bolivia_qr.koywe_replaced', return_value={}), \
                mock.patch('ramps.schema.koywe_ramp_quote') as quote:
            out = ramp_quotes._koywe(SimpleNamespace(user=mock.Mock(), account_type='personal', request_meta={}),
                                     'retirar', 100, 'BOB', None)
        quote.assert_not_called()
        self.assertFalse(out['disponible'])
        self.assertIn('Efectivo con un agente', out['motivo'])
