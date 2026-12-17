"""A payment asked for before it could be made, and the way back to it (assistant/pay_later.py)."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import TestCase

from inbox.models import SupportMessage
from users.models import Account, User

from . import pay_later, pay_rails, smart_account_note
from .engine import Toolbelt, TurnResult, Viewer
from .service import get_or_create_support_conversation

META = {'HTTP_X_CONFIO_HOME': 'conversation', 'HTTP_X_CONFIO_VERSION': '5.4.6', 'HTTP_X_CONFIO_PLATFORM': 'android',
        'HTTP_AUTHORIZATION': 'JWT secret'}


def pix(amount='25.00'):
    """A valid dynamic-amount Pix code."""
    from payment_accounts.payment_intents import find_pix_codes

    def field(tag, value):
        return f'{tag}{len(value):02d}{value}'
    body = (field('00', '01') + field('26', field('00', 'br.gov.bcb.pix') + field('01', 'ana@example.com'))
            + field('52', '0000') + field('53', '986') + field('54', amount) + field('58', 'BR')
            + field('59', 'ANA SILVA') + field('60', 'SAO PAULO') + field('62', field('05', 'abc123')) + '6304')
    crc = 0xFFFF
    for byte in body.encode():
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    code = f'{body}{crc:04X}'
    assert find_pix_codes(code) == [code]
    return code


class Entered(TestCase):
    def enter(self, context):       # unittest's enterContext is Python 3.11
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value


class PayLaterCase(Entered):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='later', email='later@example.com', password='x',
                                             firebase_uid='fb-later')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.thread = get_or_create_support_conversation(self.user, self.account, None)
        self.pushes = self.enter(patch('notifications.utils.create_notification'))
        self.step = ''
        self.enter(patch('assistant.pay_rails.state', side_effect=lambda rail, viewer, belt=None: self.step))
        self.enter(patch('assistant.pay_rails._other_opening', return_value=False))
        self.cost = (Decimal('1'), None)
        self.enter(patch('assistant.pay_rails._opening_cost', side_effect=lambda rail, viewer: self.cost))
        self.enter(patch('assistant.pay_rails.topup_figures', return_value=''))
        self.verified = self.enter(patch('assistant.pay_later._verified', return_value=True))
        self.held = Decimal('40')
        self.enter(patch('payment_accounts.shortfall.dollars_held', side_effect=lambda account: self.held))

    def said(self, body):
        return SupportMessage.objects.create(conversation=self.thread, sender_type='USER', message_type='TEXT', body=body)

    def belt(self, *messages):
        viewer = Viewer(user=self.user, account=self.account, account_type='personal', business_id=None,
                        is_business_owner=False, tz=ZoneInfo('UTC'), request_meta=META)
        belt = Toolbelt(viewer, TurnResult(reply=''), analyses_left=0)
        belt.payment_texts = [message.body for message in reversed(messages)]
        belt.turn_history = list(messages)
        return belt

    def keep(self, rail='pix_code', lang='es', message=None):
        return SupportMessage.objects.create(
            conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='…',
            metadata={'ai': True, 'pay_later': {'rail': rail, 'lang': lang, 'meta': {},
                                                **({'message': message.pk} if message else {})}})

    def notes(self):
        return list(SupportMessage.objects.filter(conversation=self.thread, sender_type='SYSTEM',
                                                  metadata__notice__startswith='pay_later:').order_by('pk'))


class RememberTests(PayLaterCase):
    def test_a_request_with_a_step_missing_is_kept_without_the_headers_secrets(self):
        self.step = 'open'
        belt = self.belt(self.said('quiero pagar una CLABE'))
        self.assertTrue(pay_later.remember(belt, 'spei')['ok'])
        self.assertEqual(belt.result.pay_later['rail'], 'spei')
        self.assertNotIn('HTTP_AUTHORIZATION', belt.result.pay_later['meta'])

    def test_a_rail_with_nothing_missing_is_not_kept(self):
        for self.step in ('on', 'screen', 'off', 'paused', 'account_off'):
            belt = self.belt(self.said('quiero pagar un pix'))
            self.assertFalse(pay_later.remember(belt, 'pix_code')['ok'], self.step)
            self.assertIsNone(belt.result.pay_later)

    def test_a_pasted_code_is_kept_whatever_the_model_did(self):
        self.step = 'verify'
        message = self.said(pix())
        belt = self.belt(message)
        with patch.object(belt, '_pay_rails_offered', return_value=True):
            pay_later.keep_pasted_code(belt, belt.result)
            self.assertEqual(belt.result.pay_later['message'], message.pk)
            # Nothing pasted, or a payment that can be made now: nothing is kept.
            for self.step, text in (('verify', 'hola'), ('on', pix())):
                other = self.belt(self.said(text))
                pay_later.keep_pasted_code(other, other.result)
                self.assertIsNone(other.result.pay_later)


    def test_a_code_they_warn_or_ask_about_is_not_kept(self):
        self.step = 'verify'
        for text in ('me mandaron esto, es estafa, no lo pagues: ' + pix(), '¿qué es este código? ' + pix()):
            belt = self.belt(self.said(text))
            with patch.object(belt, '_pay_rails_offered', return_value=True):
                pay_later.keep_pasted_code(belt, belt.result)
            self.assertIsNone(belt.result.pay_later, text[:20])

    def test_asked_about_again_it_is_the_same_request(self):
        self.step = 'open'
        code = self.said(pix())
        first = self.keep(message=code)
        belt = self.belt(code, self.said('y cuánto cuesta abrirla'))
        belt.payment_texts = ['y cuánto cuesta abrirla']
        pay_later.remember(belt, 'pix_code')
        self.assertEqual((belt.result.pay_later['message'], belt.result.pay_later['origin']), (code.pk, first.pk))
        # A new code is a new request; and the code in the message wins over the rail the model named.
        other = self.said(pix('30.00'))
        belt = self.belt(other)
        pay_later.remember(belt, 'pix_key')
        self.assertEqual((belt.result.pay_later['rail'], belt.result.pay_later['message']), ('pix_code', other.pk))
        self.assertNotIn('origin', belt.result.pay_later)


class ReadAfterTests(PayLaterCase):
    """An answer that gave the steps and kept nothing is read once more, after it was sent."""
    def reply(self, **metadata):
        return SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT',
                                             body='…', metadata={'ai': True, **metadata})

    def test_a_request_the_model_did_not_keep_is_kept(self):
        self.said('págale 300 pesos a mi casera, su CLABE es 032180000118359719')
        reply = self.reply()
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='spei') as asked:
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'spei')
            self.assertEqual(pay_later.read_request(reply.pk, {}), '')       # once
        asked.assert_called_once()
        reply.refresh_from_db()
        self.assertEqual(reply.metadata['pay_later']['rail'], 'spei')

    def test_a_question_after_the_code_keeps_the_code_and_a_no_ends_it(self):
        code = self.said(pix())
        first = self.keep(message=code)
        self.said('y cuánto cuesta abrirla')
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='pix_code') as asked:
            reply = self.reply()
            pay_later.read_request(reply.pk, {})
            reply.refresh_from_db()
            kept = reply.metadata['pay_later']
            self.assertEqual((kept['message'], kept['origin']), (code.pk, first.pk))
            self.reply(pay_later={'cancelled': True})
            self.said('y cuánto cuesta abrirla')
            pay_later.read_request(self.reply().pk, {})
        self.assertEqual(asked.call_args.args[0], ['y cuánto cuesta abrirla'])

    def test_a_step_that_ended_before_the_reading_is_followed(self):
        self.said('págale 300 pesos a mi casera por CLABE')
        self.step = 'on'
        with patch('assistant.pay_later._asked_rail', return_value='spei'), \
                patch('assistant.pay_later.step_done') as followed:
            pay_later.read_request(self.reply().pk, {})
        followed.assert_called_once()

    def test_no_model_is_asked_when_no_rail_misses_a_step(self):
        self.said('hola')
        with patch('assistant.pay_later._asked_rail') as asked:
            self.step = 'off'
            self.assertEqual(pay_later.read_request(self.reply().pk, {}), '')
            asked.assert_not_called()

    def test_only_a_step_card_with_nothing_kept_is_read(self):
        from types import SimpleNamespace
        for kept, target, times in ((None, 'topup', 1), (None, 'send', 0), ({'rail': 'spei'}, 'topup', 0)):
            result = SimpleNamespace(actions=[{'type': 'form', 'target': target}], pay_later=kept, declined=False,
                                     payment_intent=None)
            with patch('assistant.tasks.read_payment_request.apply_async') as queued, \
                    self.captureOnCommitCallbacks(execute=True):
                pay_later.read_after(self.reply(), result, META)
            self.assertEqual(queued.call_count, times)
            if times:
                self.assertNotIn('HTTP_AUTHORIZATION', queued.call_args.kwargs['args'][1])
        # The steps in words alone, no card under them.
        reply = self.reply()
        reply.body = 'Depois, abrir sua Conta local do Brasil: toque em «Solicitar…».'
        result = SimpleNamespace(actions=[], pay_later=None, declined=False, payment_intent=None)
        with patch('assistant.tasks.read_payment_request.apply_async') as queued, \
                self.captureOnCommitCallbacks(execute=True):
            pay_later.read_after(reply, result, META)
        queued.assert_called_once()


class ResumeTests(PayLaterCase):
    def test_a_refused_code_is_never_brought_up(self):
        code = self.said(pix())
        self.keep(message=code)
        SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='ok',
                                      metadata={'ai': True, 'refused_code': 'x'})
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), '')
        self.pushes.assert_not_called()

    def test_a_payment_made_meanwhile_ends_it(self):
        self.keep(rail='spei')
        self.step = 'screen'
        with patch('assistant.pay_later._paid_since', return_value=True):
            self.assertEqual(pay_later.resume(self.user.pk, 'topup'), '')

    def test_paid_from_its_own_screen_or_still_open_ends_it_and_a_dead_card_does_not(self):
        from datetime import datetime, timezone as tz

        from ramps.models import RampTransaction
        since, rail = datetime(2026, 1, 1, tzinfo=tz.utc), pay_rails.BY_KEY['pagomovil']
        self.assertFalse(pay_later._paid_since(rail, self.account, since))
        self.assertFalse(pay_later._paid_since(pay_rails.BY_KEY['pix_code'], self.account, since))
        order = RampTransaction.objects.create(provider='pagoasap', direction='off_ramp', status='FAILED',
                                               country_code='VE', actor_user=self.user, actor_type='user',
                                               metadata={'ve_send': {}})
        self.assertFalse(pay_later._paid_since(rail, self.account, since))
        RampTransaction.objects.filter(pk=order.pk).update(status='PENDING')
        self.assertTrue(pay_later._paid_since(rail, self.account, since))

    def test_a_code_whose_card_closed_unsigned_is_asked_for_again(self):
        self.keep(message=self.said(pix()))
        SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='…',
                                      metadata={'ai': True, 'payment_intent': {'id': 'x', 'code': 'y'}})
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), 'posted')
        self.assertIn('Pega aquí', self.notes()[-1].body)

    def test_a_top_up_that_was_not_enough_is_said(self):
        self.keep(rail='spei')
        self.step, self.cost = 'open', (Decimal('1'), Decimal('0.40'))
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), 'posted')
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), 'later')
        self.assertEqual(pay_later.resume(self.user.pk, 'short'), 'posted')
        self.assertIn('US$0.40', self.notes()[-1].body)

    def test_each_kind_of_rail_says_how_it_is_paid(self):
        for rail, said in (('bo_qr', 'botón de QR'), ('ar_qr', 'Pega aquí'), ('spei', 'Dime otra vez')):
            SupportMessage.objects.filter(conversation=self.thread).delete()
            self.keep(rail=rail)
            self.step = 'on'
            self.assertEqual(pay_later.resume(self.user.pk, 'topup'), 'posted')
            self.assertIn(said, self.notes()[-1].body)

    def test_each_step_leaves_one_line_then_the_payment(self):
        code = self.said(pix())
        self.keep(message=code)
        self.step, self.cost = 'open', (Decimal('1'), Decimal('1'))
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), 'posted')
        self.assertIn('recargar', self.notes()[-1].body)
        self.assertTrue(self.notes()[-1].metadata['actions'])
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), '')          # a repeated webhook
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), 'later')        # not in the balance read yet
        self.cost = (Decimal('1'), None)
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), 'posted')
        note = self.notes()[-1]
        self.assertIn('US$1.00', note.body)
        self.assertIn('Brasil', note.body)
        self.assertIn('receive', [action.get('target') or action.get('destination') for action in note.metadata['actions']])
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        self.assertIn('«págalo»', self.notes()[-1].body)
        # Said once: no later event brings it up again.
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), '')
        self.assertEqual(len(self.notes()), 3)
        self.assertEqual(self.pushes.call_count, 3)
        self.assertEqual(self.pushes.call_args.kwargs['action_url'], 'confio://messages/soporte')

    def test_a_rail_paid_on_the_screen_gets_its_card(self):
        self.keep(rail='spei')
        self.step = 'screen'
        with patch.object(Toolbelt, 'payments_ready', return_value=True), \
                patch.object(Toolbelt, '_pays_on_screen', return_value=True):
            self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        note = self.notes()[-1]
        self.assertIn('desde Enviar', note.body)
        self.assertIn('send', [action.get('target') or action.get('destination') for action in note.metadata['actions']])

    def test_a_refused_account_is_said_and_ends_it(self):
        self.keep()
        self.step = 'account_off'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        self.assertIn('no quedó activa', self.notes()[-1].body)
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), '')

    def test_nothing_is_written_while_waiting_dropped_or_never_asked(self):
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'topup'), '')             # never asked for one
        self.keep()
        self.step = 'opening'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), '')
        SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='ok',
                                      metadata={'ai': True, 'pay_later': {'cancelled': True}})
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), '')
        self.pushes.assert_not_called()

    def test_every_phase_is_said_in_every_language(self):
        for words in pay_later.WORDS.values():
            for lang in ('es', 'pt', 'en'):
                words[lang].format(rail='Pix', country='X', figures='', cost='', missing='US$1')

    def test_the_event_never_breaks_its_caller(self):
        with patch('assistant.tasks.resume_payment.apply_async', side_effect=RuntimeError('broker')), \
                self.captureOnCommitCallbacks(execute=True):
            pay_later.step_done(self.user.pk, 'topup')
            pay_later.step_done(None, 'topup')


class KeptCodeTests(PayLaterCase):
    def viewer(self):
        return self.belt().viewer

    def test_the_code_is_found_until_it_was_served_or_refused(self):
        from .sends import code_tag
        message = self.said(pix())
        self.keep(message=message)
        self.assertEqual(pay_later.code_message(self.viewer()), message)
        for metadata in ({'refused_code': code_tag(message.body)}, {'payment_intent': {'id': 'x', 'code': code_tag(message.body)}}):
            later = SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT',
                                                  body='…', metadata=metadata)
            self.assertIsNone(pay_later.code_message(self.viewer()))
            later.delete()

    def test_a_cut_code_is_never_answered_with_the_kept_one(self):
        from payment_accounts.payment_intents import IntentRefused

        from . import sends
        self.keep(message=self.said(pix()))
        for text in ('paga este ' + pix('99.00')[:60], 'no lo pagues'):
            belt = self.belt(self.said(text))
            with patch('assistant.confirm.served_codes', return_value=set()), self.assertRaises(IntentRefused):
                sends.propose(belt, None, None)
            self.assertIsNone(belt.result.pending_action)

    def test_pay_it_days_later_asks_about_that_code_first(self):
        from . import sends
        code = self.said(pix())
        self.keep(message=code)
        SupportMessage.objects.filter(pk=code.pk).update(created_at=code.created_at - timedelta(days=2))
        belt = self.belt(self.said('págalo'))
        with patch('assistant.confirm.served_codes', return_value=set()):
            sends.propose(belt, None, None)
        self.assertEqual(belt.result.pending_action['kind'], 'payment')
        self.assertIsNone(belt.result.payment_intent)


class LeastTopupTests(Entered):
    """The least a top-up can be, and what it leaves after the opening."""
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='least', email='least@example.com', password='x', firebase_uid='fb-least')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.viewer = Viewer(user=self.user, account=self.account, account_type='personal', business_id=None,
                             is_business_owner=False, tz=ZoneInfo('UTC'), request_meta=META)
        self.enter(patch('assistant.topup_limits.offered', return_value=True))
        self.enter(patch('assistant.topup_limits._limits', return_value=('', 'MXN', Decimal('500'), None, None, 'MX')))
        self.enter(patch('payment_accounts.shortfall.dollars_held', return_value=Decimal('0')))

    def test_the_minimum_and_what_is_left(self):
        from types import SimpleNamespace

        from .tasks import least_topup
        with patch('assistant.tasks.least_topup.apply_async',
                   side_effect=lambda args, **options: least_topup(*args)), \
                patch('ramps.schema.koywe_ramp_quote', return_value=SimpleNamespace(amount_out='24.71')) as quote:
            # Never inside the turn: the first one says the least alone and asks for the rest.
            self.assertNotIn('US$', pay_rails.topup_figures(self.viewer, object(), Decimal('1')))
            said = pay_rails.topup_figures(self.viewer, object(), Decimal('1'))
            self.assertIn('500 MXN', pay_rails.topup_figures(self.viewer, object(), Decimal('1'), 'en'))
        self.assertIsNone(quote.call_args.args[0])          # nobody's account goes with it
        self.assertIn('500', said)
        self.assertIn('US$24', said)
        self.assertIn('US$23', said)
        quote.assert_called_once()

    def test_no_quote_still_says_the_minimum(self):
        with patch('assistant.tasks.least_topup.apply_async', side_effect=RuntimeError('down')) as quote:
            said = pay_rails.topup_figures(self.viewer, object(), Decimal('1'))
            pay_rails.topup_figures(self.viewer, object(), Decimal('1'))
        self.assertIn('500', said)
        self.assertNotIn('US$', said)
        quote.assert_called_once()


class SmartAccountNoteTests(LeastTopupTests):
    def note(self, case, identity, build=True, own=None, blocked='chain_unavailable'):
        with patch('smart_account.chain.enabled', return_value=True), \
                patch('smart_account.offer.canary_allows', return_value=True), \
                patch('smart_account.offer.build_supported', return_value=build), \
                patch('smart_account.offer.subscribe_block', return_value=blocked), \
                patch('smart_account.context.own_account', return_value=own), \
                patch('smart_account.invitations.paywall_case', return_value=case), \
                patch('smart_account.invitations.paywall_line', return_value='LA FRASE'):
            return smart_account_note.note(self.viewer, identity)

    def test_their_own_reason_and_the_identity_are_both_said(self):
        both = self.note('needed', 'unverified')
        self.assertIn('falta una invitación', both)
        self.assertIn('LA FRASE', both)
        self.assertIn('Además tiene que verificar', both)
        self.assertIn('ya usó todas', self.note('full', 'verified'))
        self.assertIn('actualice', self.note(None, 'verified', build=False))
        self.assertEqual(self.note(None, 'verified'), '')
        self.assertIn('Puede abrirla ahora', self.note(None, 'verified', blocked=None))
        self.assertIn('en revisión', self.note(None, 'in_review'))
