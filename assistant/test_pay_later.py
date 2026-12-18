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

    def keep(self, rail='pix_code', lang='es', message=None, meta=None, **more):
        return SupportMessage.objects.create(
            conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='…',
            metadata={'ai': True, 'pay_later': {'rail': rail, 'lang': lang,
                                                'meta': {'HTTP_X_CONFIO_HOME': 'conversation'} if meta is None else meta,
                                                **({'message': message.pk} if message else {}), **more}})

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

    def turn(self, said, reply):
        from .models import AssistantTurn
        return AssistantTurn.objects.create(user=self.user, conversation=self.thread, user_message=said,
                                            reply_message=reply)

    def test_what_they_wrote_while_it_was_answered_is_not_what_it_answers(self):
        asked = self.said('págale 300 pesos a mi casera, su CLABE es 032180000118359719')
        SupportMessage.objects.filter(pk=asked.pk).update(created_at=asked.created_at - timedelta(seconds=40))
        asked.refresh_from_db()
        self.said('ok')                     # written while the answer was on its way
        reply = self.reply()
        self.turn(asked, reply)
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='spei') as read:
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'spei')
        self.assertEqual(read.call_args.args[0], [asked.body])
        reply.refresh_from_db()
        self.assertEqual(reply.metadata['pay_later']['at'], asked.created_at.isoformat())

    def test_a_no_answered_slowly_does_not_hide_what_they_asked_after_it(self):
        no = self.said('no lo pagues')
        SupportMessage.objects.filter(pk=no.pk).update(created_at=no.created_at - timedelta(seconds=40))
        no.refresh_from_db()
        asked = self.said('mejor págale por SPEI a mi casera')
        SupportMessage.objects.filter(pk=asked.pk).update(created_at=asked.created_at - timedelta(seconds=20))
        asked.refresh_from_db()
        self.turn(no, self.reply(declined=True))        # saved after they asked again
        reply = self.reply()
        self.turn(asked, reply)
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='spei') as read:
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'spei')
        self.assertEqual(read.call_args.args[0], [asked.body])

    def test_a_code_that_already_got_a_card_is_not_the_one_a_new_request_means(self):
        self.said(pix())
        self.reply(payment_intent={'id': 'x', 'code': 'tag'})
        self.said('quiero pagar otro Pix, pero no tengo saldo')
        reply = self.reply()
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='pix_code'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'pix_code')
        reply.refresh_from_db()
        self.assertNotIn('message', reply.metadata['pay_later'])

    def test_a_topup_from_before_they_asked_never_says_a_ready_rail_can_pay_now(self):
        from django.utils import timezone
        pay_later._mark_ended(self.user.pk, 'topup', (timezone.now() - timedelta(minutes=2)).isoformat())
        self.said('págale 900 pesos a mi casera por CLABE')     # answered: the balance does not cover it
        reply = self.reply()
        self.step = 'on'
        with patch('assistant.pay_later._asked_rail', return_value='spei') as read, \
                patch('assistant.tasks.resume_payment.apply_async') as followed:
            self.assertEqual(pay_later.read_request(reply.pk, {}), '')
        read.assert_not_called()
        followed.assert_not_called()

    def test_a_no_said_after_it_was_asked_keeps_nothing_behind_it(self):
        asked = self.said('págale 300 pesos a mi casera por CLABE')
        SupportMessage.objects.filter(pk=asked.pk).update(created_at=asked.created_at - timedelta(seconds=30))
        asked.refresh_from_db()
        reply = self.reply()
        self.turn(asked, reply)
        self.turn(self.said('no, déjalo'), self.reply(declined=True))
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='spei'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), '')
        reply.refresh_from_db()
        self.assertNotIn('pay_later', reply.metadata)

    def test_the_reading_waits_for_what_they_wrote_since_then_reads_anyway(self):
        from .models import AssistantTurn
        self.said('págale 300 pesos a mi casera por CLABE')
        reply = self.reply()
        AssistantTurn.objects.create(user=self.user, conversation=self.thread, error='pending',
                                     user_message=self.said('no'))
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='spei'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'wait')
            reply.refresh_from_db()
            self.assertNotIn('pay_later', reply.metadata)
            self.assertEqual(pay_later.read_request(reply.pk, {}, patient=False), 'spei')

    def test_a_new_request_never_inherits_a_code_another_one_followed(self):
        first = self.said(pix())
        self.keep(message=first)
        self.said('x' * 200 + ' ' + pix('9.00'))         # another code, one that cannot be kept
        reply = self.reply()
        self.step = 'open'
        with patch('assistant.pay_later._asked_rail', return_value='pix_code'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'pix_code')
        reply.refresh_from_db()
        self.assertNotIn('message', reply.metadata['pay_later'])
        self.assertNotIn('origin', reply.metadata['pay_later'])

    def test_an_answer_sent_in_pieces_is_read_whole(self):
        from .engine import TurnResult as Result
        reply = self.reply()
        result = Result(reply='Primero necesitas abrir tu cuenta local de México.\n\nAvísame cuando esté.')
        with patch('assistant.pay_later._read_soon') as soon, \
                patch('django.db.transaction.on_commit', side_effect=lambda run: run()):
            pay_later.read_after(reply, result, {})
        soon.assert_called_once()

    def test_a_step_that_ended_before_the_reading_is_followed(self):
        self.said('págale 300 pesos a mi casera por CLABE')
        self.step = 'on'
        from django.utils import timezone
        reply = self.reply()
        with patch('assistant.pay_later._asked_rail', return_value='spei') as read, \
                patch('assistant.pay_later.step_done') as followed:
            # Nothing of theirs ended: a rail that already pays is not read as one that was waiting.
            self.assertEqual(pay_later.read_request(reply.pk, {}), '')
            read.assert_not_called()
            pay_later._mark_ended(self.user.pk, 'account', timezone.now().isoformat())
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'spei')
        followed.assert_called_once()
        self.assertEqual(followed.call_args.args[:2], (self.user.pk, 'account'))

    def test_an_account_opened_before_the_reading_is_followed_with_another_still_waiting(self):
        self.said('manda 50 reais pro pix maria@example.com')
        states = lambda rail, viewer, belt=None: 'screen' if rail.country == 'BR' else 'open'   # noqa: E731
        with patch('assistant.pay_rails.state', side_effect=states), \
                patch('assistant.pay_later._asked_rail', side_effect=lambda texts, rails: (
                    'pix_key' if any(rail.key == 'pix_key' for rail in rails) else None)) as asked, \
                patch('assistant.pay_later.step_done') as followed:
            reply = self.reply()
            # No step of theirs ended: the rails that already pay are not read.
            pay_later.read_request(self.reply().pk, {})
            self.assertNotIn('pix_key', [rail.key for rail in asked.call_args.args[1]])
            followed.assert_not_called()
            # The opening ended before anything was kept: its event left its mark, and is followed once kept.
            from django.utils import timezone
            self.assertEqual(pay_later.resume(self.user.pk, 'account', at=timezone.now().isoformat()), '')
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'pix_key')
        self.assertIn('pix_key', [rail.key for rail in asked.call_args.args[1]])
        followed.assert_called_once()
        self.assertEqual(followed.call_args.args[:2], (self.user.pk, 'account'))
        self.assertTrue(followed.call_args.args[2])             # with when it really ended
        reply.refresh_from_db()
        self.assertTrue(reply.metadata['pay_later']['at'])

    def test_a_line_of_an_older_request_does_not_bury_the_one_asked_for_last(self):
        older = self.keep(rail='pix_code')
        self.said('págale 300 pesos a mi casera, su CLABE es 032180000118359719')
        reply = self.reply()
        self.step = 'open'
        note = SupportMessage.objects.create(
            conversation=self.thread, sender_type='SYSTEM', message_type='TEXT', body='abre tu cuenta',
            metadata={'notice': f'pay_later:{older.pk}:open',
                      'pay_later': {'rail': 'pix_code', 'lang': 'es', 'origin': older.pk, 'meta': {}}})
        with patch('assistant.pay_later._asked_rail', return_value='spei'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), 'spei')
        latest = pay_later._latest(self.user)
        self.assertEqual((latest.pk, latest.metadata['pay_later']['rail']), (reply.pk, 'spei'))
        note.refresh_from_db()
        self.assertEqual(note.metadata['pay_later']['rail'], 'pix_code')        # never written over
        # A no said after the reply is not undone.
        self.said('págale por CLABE a mi casera')
        reply = self.reply()
        self.reply(pay_later={'cancelled': True})
        with patch('assistant.pay_later._asked_rail', return_value='spei'):
            self.assertEqual(pay_later.read_request(reply.pk, {}), '')
        self.assertIsNone(pay_later._latest(self.user))
        # Nor is a request made after that no, by a reading of the older reply that ran late.
        self.said('mejor por pix a maria@example.com')
        last = self.keep(rail='pix_key')
        with patch('assistant.pay_later._asked_rail', return_value='spei'):
            pay_later.read_request(reply.pk, {})
        self.assertEqual(pay_later._latest(self.user).pk, last.pk)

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

    def test_a_build_with_no_cards_is_told_where_to_go(self):
        self.keep(rail='spei', meta={})
        self.step = 'screen'
        with patch.object(Toolbelt, 'payments_ready', return_value=True), \
                patch.object(Toolbelt, '_pays_on_screen', return_value=True):
            self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        note = self.notes()[-1]
        self.assertEqual(note.metadata['actions'], [])
        self.assertNotIn('tarjeta', note.body)
        self.assertIn('Enviar', note.body)

    def test_a_no_said_while_the_line_was_being_written_wins(self):
        origin = self.keep(rail='spei')
        self.step = 'screen'
        found = pay_later._phase

        def phase(*args):
            SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT',
                                          body='ok', metadata={'ai': True, 'pay_later': {'cancelled': True}})
            return found(*args)
        with patch('assistant.pay_later._phase', side_effect=phase):
            self.assertEqual(pay_later.resume(self.user.pk, 'account'), '')
        self.assertEqual(self.notes(), [])
        self.pushes.assert_not_called()
        self.assertIsNone(pay_later._latest(self.user))
        self.assertTrue(origin.pk)

    def test_seven_days_run_from_the_first_asking(self):
        from datetime import timedelta

        from django.utils import timezone
        code = self.said(pix())
        origin = self.keep(message=code, at=(timezone.now() - timedelta(days=6)).isoformat())
        self.step = 'open'
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), 'posted')
        note = self.notes()[-1]
        self.assertEqual(note.metadata['pay_later']['at'], origin.metadata['pay_later']['at'])
        self.assertIsNotNone(pay_later.code_message(self.belt().viewer))
        kept = {**note.metadata['pay_later'], 'at': (timezone.now() - timedelta(days=8)).isoformat()}
        note.metadata = {**note.metadata, 'pay_later': kept}
        note.save(update_fields=['metadata'])
        origin.metadata = {**origin.metadata, 'pay_later': {**origin.metadata['pay_later'], 'at': kept['at']}}
        origin.save(update_fields=['metadata'])
        self.assertIsNone(pay_later._latest(self.user))
        self.assertIsNone(pay_later.code_message(self.belt().viewer))

    def test_a_code_is_not_offered_again_after_a_card_of_its_rail(self):
        code = self.said(pix())
        self.keep(message=code)
        viewer = self.belt().viewer
        self.assertIsNotNone(pay_later.code_message(viewer))
        # Scanned and paid from the app: no code in the thread, only the card's row.
        with patch('assistant.pay_later._cards_since', return_value=[object()]) as cards:
            self.assertIsNone(pay_later.code_message(viewer))
        self.assertEqual(cards.call_args.args[0].key, 'pix_code')

    def test_a_code_nobody_typed_is_never_the_kept_one(self):
        for metadata in ({'modality': 'REALTIME'}, {'handoff_note': True}, {'client_reported': True}):
            with self.subTest(metadata=metadata):
                SupportMessage.objects.filter(conversation=self.thread).delete()
                code = SupportMessage.objects.create(conversation=self.thread, sender_type='USER',
                                                     message_type='TEXT', body=pix(), metadata=metadata)
                self.keep(message=code)
                self.assertIsNone(pay_later.code_message(self.belt().viewer))
                self.step = 'open'
                with patch('assistant.pay_later._asked_rail', return_value='pix_code') as asked:
                    reply = SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT',
                                                          message_type='TEXT', body='…', metadata={'ai': True})
                    self.assertEqual(pay_later.read_request(reply.pk, {}), '')
                asked.assert_not_called()

    def test_a_transfer_from_the_apps_screens_ends_either_rail_of_its_country(self):
        from datetime import timedelta

        from django.utils import timezone
        since = timezone.now() - timedelta(hours=1)
        for key in ('pix_code', 'pix_key'):
            with patch('payment_accounts.models.InfiniaJourney.objects') as journeys:
                journeys.filter.return_value.exclude.return_value.exists.return_value = True
                self.assertTrue(pay_later._paid_since(pay_rails.BY_KEY[key], self.account, since))
        # And then the code kept before it is never offered again (a scan leaves no code in the thread).
        code = self.said(pix())
        self.keep(message=code)
        with patch('payment_accounts.models.InfiniaJourney.objects') as journeys:
            journeys.filter.return_value.exclude.return_value.exists.return_value = True
            self.assertIsNone(pay_later.code_message(self.belt().viewer))

    def test_a_later_line_of_the_same_request_is_not_a_no(self):
        origin = self.keep(rail='spei')
        self.step = 'screen'
        found = pay_later._phase

        def phase(*args):
            if not self.notes():
                SupportMessage.objects.create(
                    conversation=self.thread, sender_type='SYSTEM', message_type='TEXT', body='abre tu cuenta',
                    metadata={'notice': f'pay_later:{origin.pk}:open', 'pay_later': {
                        'rail': 'spei', 'lang': 'es', 'origin': origin.pk,
                        'meta': {'HTTP_X_CONFIO_HOME': 'conversation'}}})
                return 'topup', 'recarga', []         # read before that line went out: stale by now
            return found(*args)
        with patch('assistant.pay_later._phase', side_effect=phase), \
                patch.object(Toolbelt, 'payments_ready', return_value=True), \
                patch.object(Toolbelt, '_pays_on_screen', return_value=True):
            self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        self.assertIn('Ya puedes', self.notes()[-1].body)
        self.assertEqual(len(self.notes()), 2)              # the stale top-up line was never written
        # Once the payment was said to be ready, an older step is not said after it.
        self.step = 'open'
        self.assertEqual(pay_later.resume(self.user.pk, 'verified'), '')

    def test_a_request_kept_before_the_date_was_takes_it_from_its_first_reply(self):
        from datetime import timedelta

        from django.utils import timezone
        origin = self.keep(rail='spei')
        SupportMessage.objects.filter(pk=origin.pk).update(created_at=timezone.now() - timedelta(days=8))
        SupportMessage.objects.create(
            conversation=self.thread, sender_type='SYSTEM', message_type='TEXT', body='abre tu cuenta',
            metadata={'notice': 'x', 'pay_later': {'rail': 'spei', 'lang': 'es', 'origin': origin.pk, 'meta': {}}})
        self.assertIsNone(pay_later._latest(self.user))

    def test_a_code_pasted_before_a_payment_from_the_app_is_not_read_again(self):
        code = self.said(pix())
        ask = self.said('págalo')
        belt = self.belt(code, ask)
        text = pay_later._payable and code.body.strip()
        self.assertFalse(pay_later.paid_after(belt, text))
        with patch('assistant.pay_later._paid_since', return_value=True) as paid:
            self.assertTrue(pay_later.paid_after(belt, text))
        self.assertEqual(paid.call_args.args[2], code.created_at)
        # Between the question about it and the yes: counted from the question.
        question = SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT',
                                                 body='¿Quieres pagar…?', metadata={'ai': True, 'asked': True})
        yes = self.said('sí')
        with patch('assistant.pay_later._paid_since', return_value=False) as paid:
            self.assertFalse(pay_later.paid_after(self.belt(), text))     # no history on the belt
        self.assertEqual(paid.call_args.args[2], code.created_at)      # however many times it was asked since
        # Sent again in a photo's caption it hides nothing; pasted again it is a new request.
        SupportMessage.objects.create(conversation=self.thread, sender_type='USER', message_type='TEXT', body=text,
                                      metadata={'modality': 'IMAGE'})
        with patch('assistant.pay_later._paid_since', return_value=False) as paid:
            pay_later.paid_after(self.belt(), text)
            self.assertEqual(paid.call_args.args[2], code.created_at)
            again = self.said(text)
            pay_later.paid_after(self.belt(), text)
            self.assertEqual(paid.call_args.args[2], again.created_at)
        self.assertTrue(question.pk)
        self.assertEqual({call.args[0].key for call in paid.call_args_list}, {'pix_code'})
        self.assertTrue(yes.pk)

    def test_a_yes_after_paying_from_the_app_prepares_no_card(self):
        from . import sends
        code = self.said(pix())
        belt = self.belt(code)
        data = {'request': {'code': code.body.strip(), 'amount_usd': None}, 'source': 'pasted'}
        with patch.object(Toolbelt, 'payments_ready', return_value=True), \
                patch('assistant.pay_later._paid_since', return_value=True), \
                patch('payment_accounts.payment_intents.prepare') as prepare:
            done, said, _ = sends.confirmed(belt, data, 'es')
        self.assertFalse(done)
        self.assertIn('pégalo de nuevo', said)
        prepare.assert_not_called()

    def test_a_step_that_ended_while_the_answer_kept_it_is_followed(self):
        from .engine import TurnResult as Result
        reply = self.keep(rail='spei')
        result = Result(reply='', pay_later={'rail': 'spei'})
        with patch('assistant.pay_later.step_done') as followed, \
                patch('django.db.transaction.on_commit', side_effect=lambda run: run()):
            pay_later.read_after(reply, result, {})
            followed.assert_not_called()
            # A step that ended before they asked is what the answer already told: never said again after it.
            from django.utils import timezone
            pay_later.resume(self.user.pk, 'verified', at=timezone.now().isoformat())
            asked = self.said('págale a mi casera por CLABE')
            reply = self.keep(rail='spei')
            pay_later.read_after(reply, result, {})
            followed.assert_not_called()
            # One that ended after they asked, even when an older request was there to take it.
            pay_later.resume(self.user.pk, 'account', at=timezone.now().isoformat())
            pay_later.read_after(reply, result, {})
        followed.assert_called_once()
        self.assertEqual(followed.call_args.args[:2], (self.user.pk, 'account'))
        self.assertTrue(followed.call_args.args[2])             # with when it really ended
        self.assertTrue(asked.pk)

    def test_paid_while_the_line_was_being_written_writes_none(self):
        self.keep(rail='spei')
        self.step = 'screen'
        with patch('assistant.pay_later._paid_since', side_effect=[False, True]), \
                patch.object(Toolbelt, 'payments_ready', return_value=True), \
                patch.object(Toolbelt, '_pays_on_screen', return_value=True):
            self.assertEqual(pay_later.resume(self.user.pk, 'account'), '')
        self.assertEqual(self.notes(), [])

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

    def test_a_slow_no_does_not_outrank_what_was_asked_after_it(self):
        from datetime import timedelta
        from django.utils import timezone
        said_no = timezone.now() - timedelta(minutes=3)
        asked = self.keep('spei', at=(said_no + timedelta(minutes=1)).isoformat())
        # The answer to the earlier "no" was saved last.
        SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='ok',
                                      metadata={'ai': True, 'pay_later': {'cancelled': True, 'at': said_no.isoformat()}})
        self.assertEqual(pay_later._latest(self.user).pk, asked.pk)
        # Said after it was asked, it ends it, whenever each was saved.
        SupportMessage.objects.create(conversation=self.thread, sender_type='AGENT', message_type='TEXT', body='ok',
                                      metadata={'ai': True, 'pay_later': {'cancelled': True,
                                                                         'at': timezone.now().isoformat()}})
        self.assertIsNone(pay_later._latest(self.user))

    def test_a_step_that_ended_before_it_was_asked_says_nothing(self):
        from datetime import timedelta
        from django.utils import timezone
        self.keep('spei')
        self.step = 'on'
        before = (timezone.now() - timedelta(minutes=2)).isoformat()
        self.assertEqual(pay_later.resume(self.user.pk, 'account_ready', at=before), '')
        self.assertEqual(self.notes(), [])
        self.assertEqual(pay_later.resume(self.user.pk, 'account_ready', at=timezone.now().isoformat()), 'posted')

    def test_a_late_task_never_hides_a_step_that_ended_after_its_own(self):
        from datetime import timedelta
        from django.utils import timezone
        now = timezone.now()
        pay_later._mark_ended(self.user.pk, 'account', now.isoformat())
        pay_later._mark_ended(self.user.pk, 'topup', (now - timedelta(minutes=5)).isoformat())
        self.assertEqual(pay_later._ended(self.user.pk, now - timedelta(minutes=9))[0], 'account')
        self.assertGreater(pay_later.MARK_SECONDS, pay_later.READ_EXPIRES)

    def test_a_topup_that_landed_just_before_they_asked_still_leads_on(self):
        from datetime import timedelta
        from django.utils import timezone
        landed = timezone.now() - timedelta(minutes=2)
        pay_later._mark_ended(self.user.pk, 'topup', landed.isoformat())
        self.assertEqual(pay_later._ended(self.user.pk, timezone.now())[0], 'topup')
        self.keep('spei')
        self.step = 'screen'
        self.assertEqual(pay_later.resume(self.user.pk, 'topup', at=landed.isoformat()), 'posted')
        # Any other step that ended before they asked is what the answer already said.
        cache.clear()
        pay_later._mark_ended(self.user.pk, 'verified', (timezone.now() - timedelta(seconds=30)).isoformat())
        self.assertEqual(pay_later._ended(self.user.pk, timezone.now())[0], '')

    def test_nothing_is_written_while_what_they_just_wrote_is_being_answered(self):
        from .models import AssistantTurn
        self.keep('spei')
        self.step = 'screen'
        turn = AssistantTurn.objects.create(user=self.user, conversation=self.thread, error='pending',
                                            user_message=self.said('ya no quiero ese pago'))
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'wait')
        self.assertEqual(self.notes(), [])
        turn.error = ''
        turn.save(update_fields=['error'])
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')

    def test_asked_again_follows_only_what_ended_since_this_message(self):
        from django.utils import timezone

        from .engine import TurnResult as Result
        now = timezone.now()
        pay_later._mark_ended(self.user.pk, 'verified', (now - timedelta(minutes=30)).isoformat())
        reply = self.keep('spei')
        result = Result(reply='', pay_later={'rail': 'spei', 'at': (now - timedelta(minutes=40)).isoformat()})
        with patch('assistant.pay_later.step_done') as followed, \
                patch('django.db.transaction.on_commit', side_effect=lambda run: run()):
            pay_later.read_after(reply, result, {}, now)
        followed.assert_not_called()

    def test_an_opening_that_ended_is_followed_before_a_later_step(self):
        from django.utils import timezone
        now = timezone.now()
        pay_later._mark_ended(self.user.pk, 'account', (now - timedelta(seconds=20)).isoformat())
        pay_later._mark_ended(self.user.pk, 'topup', (now - timedelta(seconds=10)).isoformat())
        pay_later._mark_ended(self.user.pk, 'verified', (now - timedelta(seconds=5)).isoformat())
        self.assertEqual(pay_later._ended(self.user.pk, now - timedelta(seconds=30))[0], 'account')
        self.assertEqual(pay_later._ended(self.user.pk, now - timedelta(seconds=15), slack=False)[0], 'topup')

    def test_another_step_followed_just_after_a_topup_waits_for_its_balance(self):
        from django.utils import timezone
        self.keep('spei')
        self.step, self.held = 'on', Decimal('0')
        now = timezone.now()
        pay_later._mark_ended(self.user.pk, 'topup', now.isoformat())
        self.assertEqual(pay_later.resume(self.user.pk, 'account', at=now.isoformat()), 'later')
        self.assertEqual(self.notes(), [])
        self.held = Decimal('40')
        self.assertEqual(pay_later.resume(self.user.pk, 'account', at=now.isoformat()), 'posted')

    def test_a_later_step_of_another_kind_does_not_hide_a_topup(self):
        from django.utils import timezone
        now = timezone.now()
        pay_later._mark_ended(self.user.pk, 'topup', (now - timedelta(minutes=2)).isoformat())
        pay_later._mark_ended(self.user.pk, 'verified', (now - timedelta(minutes=1)).isoformat())
        self.assertEqual(pay_later._ended(self.user.pk, now)[0], 'topup')
        self.assertEqual(pay_later._ended(self.user.pk, now - timedelta(minutes=3))[0], 'topup')    # before the last
        self.assertEqual(pay_later._ended(self.user.pk, now - timedelta(seconds=90), slack=False)[0], 'verified')

    def test_a_line_waits_for_their_answer_then_is_said_anyway(self):
        from .models import AssistantTurn
        from .tasks import resume_payment
        self.keep('spei')
        self.step = 'screen'
        AssistantTurn.objects.create(user=self.user, conversation=self.thread, error='pending',
                                     user_message=self.said('hola'))
        with patch('assistant.tasks.resume_payment.apply_async') as again:
            self.assertEqual(resume_payment.run(self.user.pk, 'account'), 'wait')
            self.assertEqual(again.call_args.kwargs['args'], [self.user.pk, 'account', None, 1])
            self.assertEqual(resume_payment.run(self.user.pk, 'account', None, pay_later.WAITS), 'posted')
        self.assertGreater(pay_later.WAITS * pay_later.WAIT_SECONDS, 180)

    def test_a_line_waits_for_an_answer_still_to_be_read(self):
        self.keep('spei')
        self.step = 'screen'
        first, second = self.said('uno'), self.said('dos')
        pay_later._reading(self.user.pk, first.pk, True)
        pay_later._reading(self.user.pk, second.pk, True)
        pay_later.reading_done(first.pk)            # one reading that ended does not end the wait for the other
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'wait')
        pay_later.reading_done(second.pk)
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')

    def test_asked_again_after_paying_the_first_by_themselves_is_a_new_request(self):
        from django.utils import timezone
        before = (timezone.now() - timedelta(days=2)).isoformat()
        first = self.keep('spei', at=before)
        with patch('assistant.pay_later._paid_since', return_value=True):
            again = pay_later._same_request(self.user, 'spei', None)
        self.assertNotIn('origin', again)
        self.assertNotEqual(again['at'], before)
        with patch('assistant.pay_later._paid_since', return_value=False):
            self.assertEqual(pay_later._same_request(self.user, 'spei', None)['origin'], first.pk)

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

    def test_a_code_scanned_since_ends_the_kept_one_even_closed_unsigned(self):
        message = self.said(pix())
        self.keep(message=message)
        with patch('assistant.pay_later._paid_since', return_value=False), \
                patch('payment_accounts.models.PaymentIntent.objects') as intents:
            found = intents.filter.return_value.exclude.return_value
            found.exists.return_value = False
            self.assertEqual(pay_later.code_message(self.viewer()), message)
            found.exists.return_value = True
            self.assertIsNone(pay_later.code_message(self.viewer()))
        # One dropped before it was shown is no card.
        self.assertEqual(intents.filter.return_value.exclude.call_args.kwargs, {'state_reason': 'dropped_in_chat'})
        self.assertEqual(intents.filter.call_args.kwargs['created_at__gte'], message.created_at)

    def test_a_code_inside_a_long_text_is_not_kept_for_pay_it(self):
        self.assertTrue(pay_later._payable('paga esto ' + pix()))
        self.assertFalse(pay_later._payable('x' * 300 + ' ' + pix()))
        self.assertFalse(pay_later._payable(pix() + ' ' + pix('9.00')))

    def test_a_cut_code_is_never_answered_with_the_kept_one(self):
        from payment_accounts.payment_intents import IntentRefused

        from . import sends
        self.keep(message=self.said(pix()))
        for text in ('paga este ' + pix('99.00')[:60], 'no lo pagues'):
            belt = self.belt(self.said(text))
            with patch('assistant.confirm.served_codes', return_value=set()), self.assertRaises(IntentRefused):
                sends.propose(belt, None, None)
            self.assertIsNone(belt.result.pending_action)

    def test_a_code_pasted_without_its_head_is_never_answered_with_the_kept_one(self):
        from payment_accounts.payment_intents import IntentRefused

        from . import sends
        self.keep(message=self.said(pix()))
        belt = self.belt(self.said(pix('99.00')[8:]))
        with patch('assistant.confirm.served_codes', return_value=set()), self.assertRaises(IntentRefused):
            sends.propose(belt, None, None)
        self.assertIsNone(belt.result.pending_action)

    def test_a_headless_piece_pasted_before_pay_it_ends_the_kept_code(self):
        from payment_accounts.payment_intents import IntentRefused

        from . import sends
        kept = self.said(pix())
        self.keep(message=kept)
        piece = self.said(pix('99.00')[8:])
        self.assertIsNone(pay_later.code_message(self.viewer()))
        belt = self.belt(piece, self.said('págalo'))
        with patch('assistant.confirm.served_codes', return_value=set()), self.assertRaises(IntentRefused):
            sends.propose(belt, None, None)
        self.assertIsNone(belt.result.pending_action)

    def test_a_long_message_before_pay_it_does_not_hide_the_kept_code(self):
        from . import sends
        self.keep(message=self.said(pix()))
        long = self.said('hola ' * 80)
        belt = self.belt(long, self.said('págalo'))
        with patch('assistant.confirm.served_codes', return_value=set()), \
                patch('assistant.confirm.recent_texts', return_value=['págalo', long.body]):
            sends.propose(belt, None, None)
        self.assertEqual(belt.result.pending_action['kind'], 'payment')

    def test_a_link_written_since_never_ends_the_payment_they_asked_for(self):
        from . import sends
        kept = self.said(pix())
        origin = self.keep(message=kept)
        self.said('mira https://www.example.com/produto-muito-longo-xyz-123456')
        self.assertIsNone(pay_later.code_message(self.viewer()))        # no longer known to be the one they mean
        self.assertFalse(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))
        self.step = 'on'
        self.assertEqual(pay_later.resume(self.user.pk, 'account'), 'posted')
        self.assertIn('Pega aquí el código', self.notes()[-1].body)
        self.assertTrue(sends._code_piece('Alimentos LTDA6008SAO PAULO62070503***6304A1B2'))
        self.assertFalse(sends._code_piece('págalo'))
        self.assertFalse(sends._code_piece('sí, paga ese de 6304 reales'))

    def test_a_photo_or_the_same_code_again_makes_it_unknown_and_never_ends_the_request(self):
        kept = self.said(pix())
        origin = self.keep(message=kept)
        photo = SupportMessage.objects.create(conversation=self.thread, sender_type='USER', message_type='TEXT',
                                              body='paga este', metadata={'modality': 'PHOTO'})
        self.assertIsNone(pay_later.code_message(self.viewer()))
        self.assertFalse(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))
        photo.delete()
        self.said(pix() + ' ¿ya puedo pagarlo?')
        self.assertIsNone(pay_later.code_message(self.viewer()))
        self.assertFalse(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))
        cut = self.said(pix()[:60])                 # the same one, cut at its end
        self.assertFalse(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))
        cut.delete()
        self.assertFalse(pay_later._again('000201AAAA Loja Central PED01 6304ABCD', 'mira 000201AAAA Loja Central PED02 6304DCBA'))
        self.assertTrue(pay_later._again('000201AAAA Loja Central PED01 6304ABCD', 'mira 000201AAAA Loja Central PE'))
        no = self.said('no lo pagues ' + pix())     # the same one with a no beside it
        self.assertTrue(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))
        no.delete()
        self.said(pix('9.00'))                      # another code: that one is theirs now
        self.assertTrue(pay_later._over(origin, pay_rails.BY_KEY['pix_code'], self.account))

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
