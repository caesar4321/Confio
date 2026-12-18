"""Each local payment rail's guidance follows its live switch (assistant/pay_rails.py)."""
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import TestCase, override_settings

from users.models import User
from users.models_rail_waitlist import LocalRailWaitlistEntry

from . import pay_rails
from .engine import Toolbelt, TurnResult, Viewer

META = {'HTTP_X_CONFIO_HOME': 'conversation', 'HTTP_X_CONFIO_VERSION': '5.4.2'}
ALL_WORD_RAILS = 'br_pix,ar_cvu,co_breb,mx_clabe'


class PayRailStateTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='rails', email='rails@example.com', password='x',
                                             firebase_uid='fb-rails')
        from users.models import Account
        self.account = Account.objects.create(user=self.user, account_type='personal')

    def _belt(self, ready=True, meta=META):
        viewer = Viewer(user=self.user, account=self.account, account_type='personal', business_id=None,
                        is_business_owner=False, tz=ZoneInfo('UTC'), request_meta=meta)
        belt = Toolbelt(viewer, TurnResult(reply=''), analyses_left=0)
        belt.payments_ready = lambda: ready
        return belt

    def _state(self, key, belt=None):
        belt = belt or self._belt()
        return pay_rails.state(pay_rails.BY_KEY[key], belt.viewer, belt)

    def test_infinia_rails_follow_the_provider_switch_and_rules(self):
        live = ('live', '', None)
        with override_settings(PAYMENT_INTENTS_WORD_RAILS=ALL_WORD_RAILS), \
                patch('assistant.pay_rails._account_step', return_value=''), \
                patch('payment_accounts.payment_intents._identity', return_value=None):
            for key in ('pix_code', 'pix_key', 'spei', 'breb_key', 'breb_qr', 'ar_cvu', 'ar_qr'):
                with patch('payment_accounts.local_money.rail_status', return_value=live):
                    self.assertEqual(self._state(key), 'on', key)
                with patch('payment_accounts.local_money.rail_status',
                           return_value=('unavailable', 'infinia_co_partner_paused', None)):
                    self.assertEqual(self._state(key), 'paused', key)
                with patch('payment_accounts.local_money.rail_status',
                           return_value=('needs_verification', 'identity_required', None)):
                    self.assertEqual(self._state(key), 'verify', key)
            # The real switch: the provider's flags off is "off" for every rail.
            with override_settings(INFINIA_PAYMENT_ACCOUNTS_ENABLED=False):
                self.assertEqual(self._state('spei'), 'off')
        # A typed key is only taken where its word rail is on; a pasted code always.
        with override_settings(PAYMENT_INTENTS_WORD_RAILS=''), \
                patch('assistant.pay_rails._account_step', return_value=''), \
                patch('payment_accounts.payment_intents._identity', return_value=None), \
                patch('payment_accounts.local_money.rail_status', return_value=live):
            self.assertEqual(self._state('spei'), 'screen')
            self.assertEqual(self._state('pix_code'), 'on')
            self.assertEqual(self._state('pix_code', self._belt(ready=False)), 'screen')

    def _live(self, step='', other=False):
        """The provider's rails live for this person, their own local account at `step` ('' is active)."""
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(override_settings(PAYMENT_INTENTS_WORD_RAILS=ALL_WORD_RAILS, BOLIVIA_QR_SEND_ENABLED=False,
                                              BOLIVIA_QR_TEST_USER_IDS='', VE_PAGOMOVIL_SEND_ENABLED=False))
        stack.enter_context(patch('payment_accounts.payment_intents._identity', return_value=None))
        stack.enter_context(patch('payment_accounts.local_money.rail_status', return_value=('live', '', None)))
        if step is not None:
            stack.enter_context(patch('assistant.pay_rails._account_step', return_value=step))
            stack.enter_context(patch('assistant.pay_rails._other_opening', return_value=other))
        return stack

    def test_a_live_rail_waits_for_the_persons_own_local_account(self):
        for step in ('open', 'finish_open', 'opening', 'account_off'):
            with self._live(step):
                self.assertEqual(self._state('pix_code'), step)
                self.assertEqual(self._state('spei'), step)
        with self._live(''):
            self.assertEqual(self._state('pix_code'), 'on')
        # The account comes before "not from this chat": a screen without an account refuses the same way.
        with self._live('open'):
            self.assertEqual(self._state('pix_code', self._belt(ready=False)), 'open')
        # A rail that is not live says so, whatever the account.
        with self._live('open'), patch('payment_accounts.local_money.rail_status',
                                       return_value=('unavailable', 'infinia_co_partner_paused', None)):
            self.assertEqual(self._state('pix_code'), 'paused')

    def _row(self, status, country='BRA', asset='BRL', payment=None, amount='1.00'):
        from decimal import Decimal
        from payment_accounts.models import AccountActivation
        AccountActivation.objects.filter(confio_account=self.account, country=country, asset=asset).delete()
        if payment:
            from send.models import SendTransaction
            payment = SendTransaction.objects.create(
                sender_user=self.user, sender_address='0x' + '1' * 40, recipient_address='0x' + '2' * 40,
                recipient_type='external', amount=Decimal(amount), token_type='CUSD', status=payment)
        return AccountActivation.objects.create(confio_account=self.account, country=country, asset=asset,
                                                method_id='br_pix', status=status, amount=Decimal(amount),
                                                payment=payment or None)

    def test_the_step_is_read_from_the_opening_itself(self):
        from decimal import Decimal
        from payment_accounts import local_money
        method = local_money.METHODS['br_qr']
        step = lambda: pay_rails._account_step(self.account, method)  # noqa: E731
        short = patch('payment_accounts.shortfall.opening_shortfall', return_value=Decimal('1'))
        enough = patch('payment_accounts.shortfall.opening_shortfall', return_value=None)
        with patch('payment_accounts.activation.fee_for', return_value=Decimal('1')):
            self.assertEqual(step(), 'open')                       # never asked for
            self._row('awaiting_payment')
            self.assertEqual(step(), 'finish_open')
            # Prepared and never signed is still theirs to finish; signed and on its way is not.
            self._row('payment_pending', payment='PENDING')
            self.assertEqual(step(), 'finish_open')
            self._row('payment_pending', payment='FAILED')
            self.assertEqual(step(), 'finish_open')
            self._row('payment_pending', payment='SUBMITTED')
            self.assertEqual(step(), 'opening')
            # An opening waits while its price does not fit in the balance: that is the person's step.
            self._row('provisioning')
            with enough:
                self.assertEqual(step(), 'opening')
            with short:
                self.assertEqual(step(), 'finish_open')
            self._row('failed')
            self.assertEqual(step(), 'account_off')
            # Paid: the provider's pair of accounts decides.
            self._row('active')
            for pair, expected in (('active', ''), ('provisioning', 'opening'), ('none', 'opening'),
                                   ('rejected', 'account_off'), ('suspended', 'account_off'),
                                   ('closed', 'account_off')):
                with patch('payment_accounts.local_money.pair_status', return_value=pair):
                    self.assertEqual(step(), expected, pair)
            self._row('legacy')
            with patch('payment_accounts.local_money.pair_status', return_value='active'):
                self.assertEqual(step(), '')
        # Where Bre-B is asked for through its own application, this opening is never named.
        breb = local_money.METHODS['co_breb']
        self.assertEqual(pay_rails._account_step(self.account, breb), 'open')
        with override_settings(COBRE_PAYMENT_ACCOUNTS_ENABLED=True):
            self.assertEqual(pay_rails._account_step(self.account, breb), '')

    def test_an_opening_asked_for_costs_what_it_will_be_charged(self):
        from decimal import Decimal
        belt = self._belt()
        rail = pay_rails.BY_KEY['pix_code']
        with patch('payment_accounts.activation.fee_for', return_value=Decimal('3')), \
                patch('payment_accounts.shortfall.opening_shortfall', side_effect=lambda account, total: total):
            self.assertEqual(pay_rails._opening_cost(rail, belt.viewer), (Decimal('3'), Decimal('3')))
            self._row('awaiting_payment', amount='1.00')      # accepted at US$1 before the price rose
            self.assertEqual(pay_rails._opening_cost(rail, belt.viewer), (Decimal('1.00'), Decimal('1.00')))

    def test_one_opening_at_a_time_is_said(self):
        belt = self._belt()
        rail = pay_rails.BY_KEY['spei']
        self.assertFalse(pay_rails._other_opening(rail, belt.viewer))
        self._row('awaiting_payment')                         # Brazil's, unfinished
        self.assertTrue(pay_rails._other_opening(rail, belt.viewer))
        self.assertFalse(pay_rails._other_opening(pay_rails.BY_KEY['pix_code'], belt.viewer))
        line = self._pix('open', '1', None, other=True)
        self.assertIn('se abre una a la vez', line)
        self.assertIn('«Completar apertura»', line)
        self.assertNotIn('US$', line)
        # Its own unfinished opening is simply finished.
        self.assertNotIn('se abre una a la vez', self._pix('finish_open', '1', None, other=True))

    def _pix(self, step, fee, missing, topup_form=True, ready=True, other=False):
        from decimal import Decimal
        belt = self._belt(ready=ready)
        with self._live(step, other), \
                patch('assistant.pay_rails._opening_cost',
                      return_value=(None if fee is None else Decimal(fee),
                                    None if missing is None else Decimal(missing))), \
                patch('assistant.here.forms_for', return_value=['topup'] if topup_form else []):
            text = pay_rails.section(belt.viewer, belt)
        return next(line for line in text.splitlines() if line.startswith('- Pix con QR'))

    def test_no_dollars_and_no_account_is_two_steps_in_order(self):
        line = self._pix('open', '1', '0.75')
        self.assertIn('le faltan dos pasos, en este orden', line)
        self.assertIn('le faltan US$0.75', line)
        self.assertIn('cuesta US$1.00 una sola vez', line)
        self.assertLess(line.index('1) Recargar'), line.index('2) Después, abrir su cuenta local'))
        self.assertIn('`ask_details` (`topup`)', line)
        self.assertIn('«Solicitar…»', line)
        self.assertIn('No le pidas el código', line)
        self.assertNotIn('disponible;', line)
        self.assertNotIn('prepare_payment', line)
        # No top-up form for this person: the Recargar card instead.
        self.assertIn('`navigate` (`top_up`)', self._pix('open', '1', '0.75', topup_form=False))

    def test_a_countrys_account_is_said_once_for_all_its_rails(self):
        belt = self._belt()
        with self._live('open'), patch('assistant.pay_rails._opening_cost', return_value=(None, None)):
            text = pay_rails.section(belt.viewer, belt)
        lines = [line for line in text.splitlines() if line.startswith('- ')]
        brazil = [line for line in lines if '(BR)' in line]
        self.assertEqual(len(brazil), 1)
        self.assertIn('Pix con QR o código «Pix copia e cola» / Pix a una chave Pix (BR)', brazil[0])
        self.assertEqual(sum('todavía no puede pagar con este medio' in line for line in lines), 4)  # BR MX CO AR
        self.assertIn('abrir su cuenta local', text.split('\n- ')[0])     # the header names the rule

    def test_dollars_enough_is_the_opening_alone(self):
        line = self._pix('open', '1', None)
        self.assertIn('el pago se hace en este chat', line)
        self.assertNotIn('Recargar', line)
        self.assertIn('primero tiene que abrir su cuenta local', line)
        self.assertIn('cuesta US$1.00 una sola vez', line)
        self.assertIn('`navigate` (`receive`)', line)
        # Where the opening is free there is nothing to top up for it.
        free = self._pix('open', '0', None)
        self.assertIn('no le cuesta nada', free)
        self.assertNotIn('US$', free)

    def test_the_payment_is_promised_where_it_will_be_made(self):
        # A build whose chat cannot prepare payments pays from Enviar once the account is active.
        for missing in ('1', None):
            line = self._pix('open', '1', missing, ready=False)
            self.assertIn('el pago se hace desde Enviar en la app', line)
            self.assertNotIn('en este chat', line)

    def test_an_opening_asked_for_is_finished_not_asked_again(self):
        line = self._pix('finish_open', '1', '1')
        self.assertIn('2) Después, completar la apertura de la cuenta local que ya pidió', line)
        self.assertIn('«Completar apertura»', line)
        self.assertNotIn('«Solicitar…»', line)
        paid = self._pix('finish_open', '1', None)
        self.assertIn('ya pidió su cuenta local y le falta completar la apertura', paid)

    def test_an_account_being_opened_or_refused_is_said_without_a_step(self):
        opening = self._pix('opening', '1', '1')
        self.assertIn('está en apertura', opening)
        self.assertNotIn('Recargar', opening)
        refused = self._pix('account_off', '1', '1')
        self.assertIn('no fue aprobada o fue cerrada', refused)
        self.assertNotIn('Solicitar', refused)
        for line in (opening, refused):
            self.assertIn('No le pidas el código', line)

    def test_an_unknown_cost_still_says_the_step(self):
        belt = self._belt()
        with self._live('open'), patch('payment_accounts.activation.fee_for', side_effect=RuntimeError('down')), \
                self.assertLogs('assistant.pay_rails', level='WARNING'):
            text = pay_rails.section(belt.viewer, belt)
        line = next(row for row in text.splitlines() if row.startswith('- Pix con QR'))
        self.assertIn('primero tiene que abrir su cuenta local', line)
        self.assertIn('la app muestra antes de confirmar', line)
        self.assertNotIn('US$', line)

    def test_someone_between_steps_is_read_fresh(self):
        belt = self._belt()
        with self._live('open'):
            before = pay_rails.section(belt.viewer, belt)
        with self._live(''):
            after = pay_rails.section(belt.viewer, belt)      # no cache.clear(): the account was just opened
            with self._live('open'):
                cached = pay_rails.section(belt.viewer, belt)  # an active person's section is cached as before
        self.assertIn('todavía no puede pagar con este medio', before)
        self.assertNotIn('todavía no puede pagar con este medio', after)
        self.assertIn('disponible; se hace aquí', after)
        self.assertEqual(cached, after)

    def test_a_rail_waiting_for_the_account_has_no_waitlist(self):
        with self._live('open'):
            self.assertEqual(pay_rails.join(self._belt().viewer, 'pix_code'), 'other')
            self.assertIn('le falta un paso de la persona', pay_rails.notify(self._belt(), 'pix_code')['motivo'])
        self.assertFalse(LocalRailWaitlistEntry.objects.exists())

    def test_the_scanner_names_the_missing_step(self):
        belt = self._belt()
        with patch('security.geo.country_of', return_value='BR'), self._live('opening'):
            note = pay_rails.scanner_note(belt.viewer, belt)
        self.assertIn('todavía no puede: su cuenta local está en apertura', note)
        self.assertEqual(note.count('todavía no puede'), 1)
        with patch('security.geo.country_of', return_value='BR'), self._live('open'), \
                patch('assistant.pay_rails._opening_cost', return_value=(1, 1)), \
                patch('assistant.here.forms_for', return_value=[]):
            self.assertIn('le faltan dos pasos, en este orden', pay_rails.scanner_note(belt.viewer, belt))
        with patch('security.geo.country_of', return_value='BR'), self._live(''):
            self.assertEqual(pay_rails.scanner_note(belt.viewer, belt), '')

    def test_pago_movil_follows_its_send_switch_and_floor(self):
        with override_settings(VE_PAGOMOVIL_SEND_ENABLED=True, VE_PAGOMOVIL_SEND_MIN_APP_VERSION='5.3.0'):
            self.assertEqual(self._state('pagomovil'), 'on')
        with override_settings(VE_PAGOMOVIL_SEND_ENABLED=True, VE_PAGOMOVIL_SEND_MIN_APP_VERSION='9.0.0'):
            self.assertEqual(self._state('pagomovil'), 'update')
        with override_settings(VE_PAGOMOVIL_SEND_ENABLED=False):
            self.assertEqual(self._state('pagomovil'), 'off')

    def test_bolivia_qr_follows_its_send_switch(self):
        with override_settings(BOLIVIA_QR_SEND_ENABLED=True, BOLIVIA_QR_SEND_MIN_APP_VERSION='5.2.9'):
            self.assertEqual(self._state('bo_qr'), 'on')
        with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS=''):
            self.assertEqual(self._state('bo_qr'), 'off')
        with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS=str(self.user.pk),
                               BOLIVIA_QR_SEND_MIN_APP_VERSION='5.2.9'):
            self.assertEqual(self._state('bo_qr'), 'on')          # a listed tester before the switch

    def test_peru_is_its_waitlist_only(self):
        self.assertEqual(self._state('pe_qr'), 'off')

    def test_the_section_flips_with_the_switch_no_prompt_edit(self):
        belt = self._belt()
        with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS='',
                               VE_PAGOMOVIL_SEND_ENABLED=False, INFINIA_PAYMENT_ACCOUNTS_ENABLED=False):
            off = pay_rails.section(belt.viewer, belt)
        cache.clear()
        with override_settings(BOLIVIA_QR_SEND_ENABLED=True, BOLIVIA_QR_SEND_MIN_APP_VERSION='5.2.9',
                               VE_PAGOMOVIL_SEND_ENABLED=True, VE_PAGOMOVIL_SEND_MIN_APP_VERSION='5.3.0',
                               INFINIA_PAYMENT_ACCOUNTS_ENABLED=False):
            on = pay_rails.section(belt.viewer, belt)
        bo_off = next(line for line in off.splitlines() if '(BO)' in line)
        bo_on = next(line for line in on.splitlines() if '(BO)' in line)
        self.assertIn('no está disponible por ahora', bo_off)
        self.assertIn('llegará muy pronto', bo_off)
        self.assertIn('`notify_rail` (`bo_qr`)', bo_off)
        self.assertIn('disponible; se hace con el botón de QR', bo_on)
        self.assertIn('`pagomovil_payment`', next(line for line in on.splitlines() if '(VE)' in line))
        self.assertIn('no está disponible', next(line for line in on.splitlines() if '(PE)' in line))

    def test_rail_lines_reach_the_prompt_for_the_own_account_only(self):
        from .engine import _run_turn_once  # noqa: F401  (the section is added there)
        belt = self._belt()
        self.assertTrue(belt._pay_rails_offered())
        self.assertIn('notify_rail', {spec['name'] for spec in belt.specs()})
        belt.viewer.account_type = 'business'
        self.assertFalse(belt._pay_rails_offered())

    def test_notify_offers_and_the_yes_joins_the_waitlist_only_while_off(self):
        # The model asked «¿Te aviso?» itself and a bare "Si" got its last answer repeated, with nobody
        # added (2026-11-26): the offer is now code's question, and the yes joins in code.
        belt = self._belt()
        with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS=''):
            out = belt.call('notify_rail', {'rail': 'bo_qr'})
            self.assertTrue(out['pendiente_de_confirmacion'])
            self.assertEqual(belt.result.pending_watch['notice_rail'], 'bo_qr')
            self.assertFalse(LocalRailWaitlistEntry.objects.filter(user=self.user).exists())
            self.assertEqual(pay_rails.join(belt.viewer, 'bo_qr'), 'joined')
        row = LocalRailWaitlistEntry.objects.get(user=self.user, rail_id='send_bo_qr')
        self.assertEqual((row.direction, row.country), ('send', 'BO'))
        with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS=''):
            again = self._belt().call('notify_rail', {'rail': 'bo_qr'})
        self.assertTrue(again['ya_anotada'])
        with override_settings(BOLIVIA_QR_SEND_ENABLED=True, BOLIVIA_QR_SEND_MIN_APP_VERSION='5.2.9'):
            self.assertFalse(self._belt().call('notify_rail', {'rail': 'bo_qr'})['ok'])
            self.assertIn(pay_rails.join(belt.viewer, 'bo_qr'), ('open', 'update'))
        self.assertFalse(self._belt().call('notify_rail', {'rail': 'nope'})['ok'])


class PaymentGuidanceInPromptTests(TestCase):
    def test_no_rail_state_is_hard_coded_in_the_prompt(self):
        from .prompts import BO_WITHDRAW_NOTES, CHAT_FIRST_NOTE, faq_text
        for note in BO_WITHDRAW_NOTES.values():
            self.assertNotIn('Pagar QR locales todavía no se puede', note)
        self.assertIn('Pagar en moneda local', CHAT_FIRST_NOTE)
        self.assertNotIn('pagar QR locales de Bolivia llegará muy pronto', faq_text())


class ScannerNoteTests(TestCase):
    def test_the_scanner_says_when_the_countrys_qr_is_off(self):
        cache.clear()
        user = User.objects.create_user(username='scan', email='scan@example.com', password='x',
                                        firebase_uid='fb-scan')
        from users.models import Account
        viewer = Viewer(user=user, account=Account.objects.create(user=user, account_type='personal'),
                        account_type='personal', business_id=None, is_business_owner=False, tz=ZoneInfo('UTC'),
                        request_meta=META)
        belt = Toolbelt(viewer, TurnResult(reply=''), analyses_left=0)
        belt.payments_ready = lambda: True
        belt.destinations = ['pay_qr']
        with patch('security.geo.country_of', return_value='BO'):
            with override_settings(BOLIVIA_QR_SEND_ENABLED=False, BOLIVIA_QR_TEST_USER_IDS=''):
                self.assertIn('hoy no se puede', belt.navigate('pay_qr')['qr_de_su_pais'])
            with override_settings(BOLIVIA_QR_SEND_ENABLED=True, BOLIVIA_QR_SEND_MIN_APP_VERSION='5.2.9'):
                self.assertNotIn('qr_de_su_pais', belt.navigate('pay_qr'))


class OpeningFundsTests(TestCase):
    """What an opening can be paid from: the Confío Dollars or the savings, whole, and never wallet USDT."""
    def missing(self, cusd, usdt, savings, fee='1'):
        from decimal import Decimal

        from payment_accounts import shortfall
        with patch('payment_accounts.shortfall._parts', return_value=(Decimal(cusd), Decimal(usdt), Decimal(savings))):
            return shortfall.opening_shortfall(object(), Decimal(fee)), shortfall.dollars_held(object())

    def test_usdt_alone_does_not_open_an_account(self):
        from decimal import Decimal
        self.assertEqual(self.missing('0', '40', '0'), (Decimal('1.00'), Decimal('40')))
        self.assertEqual(self.missing('0.60', '40', '0.70')[0], Decimal('0.30'))     # never the two together
        self.assertIsNone(self.missing('1', '0', '0')[0])
        self.assertIsNone(self.missing('0', '0', '5')[0])

    def test_the_two_rails_of_one_account_are_both_named_to_keep(self):
        said = pay_rails._remember([pay_rails.BY_KEY['pix_code'], pay_rails.BY_KEY['pix_key']])
        self.assertIn('`pix_code` si es', said)
        self.assertIn('`pix_key` si es', said)
        self.assertIn('(`spei`)', pay_rails._remember([pay_rails.BY_KEY['spei']]))
