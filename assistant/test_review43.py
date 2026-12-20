"""Review 2026-12-15.

- Joseph writes in English and got «Tu día» in Spanish.
- Francisco asked why his Bs 312,81 kept going down: two thirds of it was locked presale $CONFIO the assistant could
  not see, so it listed his US$6,21 Cuenta inteligente next to the Bs total and never reconciled them.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from . import daily_brief
from .engine import Viewer, _confio_holdings


def viewer(account_type='personal', address='0xabc'):
    return Viewer(user=SimpleNamespace(id=12037), account=SimpleNamespace(bsc_address=address),
                  account_type=account_type, business_id=None, is_business_owner=True, tz=ZoneInfo('America/La_Paz'))


def holdings(v, wallet=0, purchased='99.721209', claimed='0', referral=Decimal(0), price=Decimal('0.200560')):
    raw = {'CONFIO_BSC': int(Decimal(wallet) * 10 ** 18)}
    with mock.patch('blockchain.bsc_balance_service.BscBalanceService.balances_raw', return_value=raw), \
            mock.patch('presale.schema.presale_onchain_info',
                       return_value=SimpleNamespace(purchased=purchased, claimed=claimed)), \
            mock.patch('users.schema._referral_reward_totals', return_value=(Decimal(0), referral)), \
            mock.patch('achievements.models.ConfioRewardBalance.objects') as rewards, \
            mock.patch('presale.price_utils.get_confio_current_price', return_value=price):
        rewards.filter.return_value.first.return_value = None
        return _confio_holdings(v)


class ConfioHoldingsTests(SimpleTestCase):
    def test_locked_presale_is_counted_with_its_dollar_value(self):
        out = holdings(viewer())
        self.assertEqual(out['confio_tokens_total'], '99.72')
        self.assertEqual(out['confio_tokens_preventa_bloqueados'], '99.72')
        self.assertEqual(out['confio_valor_usd'], '20.00')
        self.assertNotIn('confio_tokens_disponibles', out)
        self.assertIn('total de Inicio suma todo', out['confio_nota'])
        self.assertIn('tipo de cambio de referencia que cambia cada día', out['confio_nota'])

    def test_wallet_and_bonuses_add_up(self):
        out = holdings(viewer(), wallet='10', purchased='0', referral=Decimal('5'))
        self.assertEqual(out['confio_tokens_total'], '15.00')
        self.assertEqual(out['confio_tokens_disponibles'], '10.00')
        self.assertEqual(out['confio_tokens_bonos'], '5.00')

    def test_nothing_held_says_nothing(self):
        self.assertEqual(holdings(viewer(), purchased='0'), {})

    def test_a_business_never_shows_the_owners_presale(self):
        self.assertEqual(holdings(viewer('business'), wallet='0'), {})

    def test_a_business_wallet_still_counts(self):
        out = holdings(viewer('business'), wallet='12.5')
        self.assertEqual(out['confio_tokens_total'], '12.50')
        self.assertNotIn('confio_tokens_preventa_bloqueados', out)

    def test_an_unread_wallet_is_unknown_not_zero(self):
        # balances_raw leaves an unread token out instead of raising.
        with mock.patch('blockchain.bsc_balance_service.BscBalanceService.balances_raw', return_value={}):
            self.assertEqual(_confio_holdings(viewer()), {'confio_tokens': 'desconocido'})
        with mock.patch('blockchain.bsc_balance_service.BscBalanceService.balances_raw', side_effect=RuntimeError):
            self.assertEqual(_confio_holdings(viewer()), {'confio_tokens': 'desconocido'})

    def test_large_amounts_have_no_thousands_separator(self):
        self.assertEqual(holdings(viewer(), purchased='12345.678')['confio_tokens_total'], '12345.67')

    def test_portfolio_carries_the_holdings(self):
        from . import engine
        with mock.patch.object(engine, '_confio_holdings', return_value={'confio_valor_usd': '20.00'}), \
                mock.patch.object(engine, '_ondo_decision', return_value=(False, '')), \
                mock.patch.object(engine, '_legacy_cusd', return_value={}), \
                mock.patch.object(engine, 'month_summary_data', return_value={}):
            out = engine.portfolio_data(viewer(address=''))
        self.assertEqual(out['confio_valor_usd'], '20.00')


class BriefLanguageTests(SimpleTestCase):
    def lang(self, said):
        rows = mock.MagicMock()
        rows.filter.return_value.exclude.return_value.order_by.return_value.values_list.return_value = said
        with mock.patch('inbox.models.SupportMessage.objects', rows):
            return daily_brief._lang(SimpleNamespace(id=1))

    def test_english_writer_gets_english(self):
        self.assertEqual(self.lang(['Which is the e Copia code?',
                                    'Whenever I have another payment coming through I always tell them to use the '
                                    'pix key or the QR code']), 'en')

    def test_spanish_and_portuguese_unchanged(self):
        self.assertEqual(self.lang(['¿Por qué se reduce la cuenta? Empecé con 350 y cada día va bajando']), 'es')
        self.assertEqual(self.lang(['Não consigo receber o meu pagamento, você pode me ajudar?']), 'pt')

    def test_the_writer_is_told_english(self):
        import json
        with mock.patch('assistant.engine._openai_post', return_value={}) as post, \
                mock.patch('assistant.engine._output_text', return_value='{}'):
            daily_brief.write({}, 'en', SimpleNamespace(strftime=lambda fmt: 'Monday'))
        self.assertEqual(json.loads(post.call_args[0][0]['input'])['idioma'], 'English')

    def test_fio_intro_stays_out_of_the_lock_screen(self):
        import json
        from . import guide
        for step in ('meet', 'opening'):
            self.assertIn('Soy Fío', guide.STEPS[step].text)
            self.assertIn('Sou o Fío', guide._in_portuguese(guide.STEPS[step]).text)
        body = 'Carlos necesita una respuesta hoy.'
        raw = json.dumps({'contar': True, 'mensaje': body, 'push': ''})
        with mock.patch('assistant.engine._openai_post', return_value={}), mock.patch(
                'assistant.engine._output_text', return_value=raw):
            for lang, hello in daily_brief.HELLO.items():
                brief = daily_brief.write({}, lang, SimpleNamespace(strftime=lambda fmt: 'Monday'))
                self.assertEqual(brief['mensaje'], hello + body)
                self.assertEqual(brief['push'], body)

    def test_the_push_title_follows_the_language(self):
        with mock.patch('notifications.utils.create_notification') as create:
            daily_brief._push(SimpleNamespace(id=1), 'You received 10 USD', lang='en')
            daily_brief._push(SimpleNamespace(id=1), 'Recibiste 10 USD')
        self.assertEqual([c.kwargs['title'] for c in create.call_args_list],
                         ['Your day with Fío', 'Tu día con Fío'])

    def test_gmail_first_look_is_told_english_too(self):
        import json
        from .gmail import first_look
        with mock.patch('assistant.engine._openai_post', return_value={}) as post, \
                mock.patch('assistant.engine._output_text', return_value=''):
            try:
                first_look.write({}, 'en', SimpleNamespace(strftime=lambda fmt: 'Monday'))
            except Exception:  # noqa: BLE001 - only the request matters here
                pass
        self.assertEqual(json.loads(post.call_args[0][0]['input'])['idioma'], 'English')
