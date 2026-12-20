"""«Tu día» (assistant/daily_brief.py): one brief a morning, from linked WhatsApp and Gmail, as Confío IA."""
import json
from datetime import date, datetime, timedelta, timezone as tz
from unittest import mock

from django.core.cache import cache

from inbox.models import SupportMessage
from whatsapp_link import service
from whatsapp_link.models import WhatsAppNotice
from whatsapp_link.tests.test_service import LinkTestBase

from . import daily_brief
from .gmail import crypto, sync
from .gmail.models import GmailConnection, MailNeed
from .test_gmail_pilot import GmailPilotTest

MORNING = datetime(2026, 12, 3, 13, 0, tzinfo=tz.utc)   # 09:00 in La Paz (UTC-4)
NIGHT = datetime(2026, 12, 3, 3, 0, tzinfo=tz.utc)       # 23:00 the day before


def answer(push='Carlos espera tu respuesta sobre el viaje', message=None):
    text = json.dumps({'push': push, 'mensaje': message or (
        'Ayer Carlos te preguntó si lo asesoras con el viaje y todavía no le respondiste. Hoy no tienes nada más en '
        'la agenda. ¿Quieres que le responda a Carlos?'), 'contar': True})
    return {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}],
            'usage': {'input_tokens': 400, 'output_tokens': 90}}


class BriefBase(LinkTestBase):
    def setUp(self):
        super().setUp()
        from users.models import Account
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.patch('assistant.daily_brief._local_now', side_effect=lambda user, now: now.astimezone(tz(timedelta(hours=-4))))
        self.patch('whatsapp_link.service.enabled', return_value=True)
        self.patch('assistant.daily_brief._gmail', return_value=None)
        self.model = self.patch('assistant.engine._openai_post', return_value=answer())
        self.push = self.patch('assistant.daily_brief._push')
        self.link = self.linked()

    def notice(self, preview='¿Me asesoras con el viaje a Mendoza?', name='Carlos', at=MORNING - timedelta(hours=5),
               resolved=None):
        notice = WhatsAppNotice.objects.create(
            link=self.link, source_key=f'k{WhatsAppNotice.objects.count()}', kind='reply', resolved_at=resolved,
            sealed=service._seal({'chat': name, 'jid': 'x', 'preview': preview}))
        WhatsAppNotice.objects.filter(pk=notice.pk).update(created_at=at)
        return notice

    def posts(self):
        return list(SupportMessage.objects.filter(conversation__user=self.user, metadata__daily_brief=True))

    def bundle(self):
        return json.loads(self.model.call_args[0][0]['input'])['datos']


class DailyBriefTests(BriefBase):
    def test_one_brief_in_their_morning_as_confio_ia_and_pushed(self):
        self.notice()
        self.assertEqual(daily_brief.send(self.user, NIGHT), 'later')
        self.model.assert_not_called()
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        [post] = self.posts()
        self.assertEqual(post.sender_type, 'AGENT')
        self.assertTrue(post.metadata['ai'])
        self.assertTrue(post.metadata['whatsapp'])   # unlinking erases it with the rest
        self.assertNotIn('gmail', post.metadata)
        self.assertIn('Carlos', post.body)
        self.push.assert_called_once_with(self.user, 'Carlos espera tu respuesta sobre el viaje', {'whatsapp': True})
        self.assertTrue(post.metadata['whatsapp_read'])   # an answer that retells it goes with the link too
        self.assertEqual(self.bundle()['whatsapp'][0]['chat'], 'Carlos')
        # The same morning again, and an hour later: nothing more.
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(hours=1)), 'later')
        self.assertEqual(self.model.call_count, 1)
        # The next morning: a new one.
        cache.clear()
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(days=1)), 'sent')
        self.assertEqual(len(self.posts()), 2)

    def test_nothing_recent_has_nothing_to_tell_and_no_model_call(self):
        self.notice(at=MORNING - timedelta(days=3), resolved=MORNING - timedelta(days=2))  # old and settled
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.model.assert_not_called()
        self.assertEqual(self.posts(), [])

    def test_a_code_in_a_chat_never_reaches_the_model(self):
        self.notice(preview='Tu código de verificación es 482913', name='Banco')
        self.notice()
        daily_brief.send(self.user, MORNING)
        sent = json.dumps(self.bundle(), ensure_ascii=False)
        self.assertNotIn('482913', sent)

    def say(self, body, at=None):
        from inbox.schema import get_or_create_support_conversation
        from users.models import Account
        conversation = get_or_create_support_conversation(
            self.user, Account.objects.get(user=self.user, account_type='personal'), None)
        message = SupportMessage.objects.create(conversation=conversation, sender_type='USER', message_type='TEXT',
                                                body=body)
        if at:
            SupportMessage.objects.filter(pk=message.pk).update(created_at=at)

    def test_what_they_talked_about_is_enough_without_any_link(self):
        """Founder 2026-12-03: «Tu día» is for everyone, linked or not."""
        self.link.delete()
        self.say('El viernes tengo que pagar el alquiler', at=MORNING - timedelta(days=2))
        self.assertIn(self.user.pk, daily_brief.people(MORNING))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertEqual(self.bundle()['sus_palabras'],
                         [{'cuando': 'hace 2 días', 'hora': self.bundle()['sus_palabras'][0]['hora'],
                           'texto': 'El viernes tengo que pagar el alquiler'}])
        self.assertNotIn('whatsapp', self.bundle())
        post = self.posts()[0]
        self.assertNotIn('whatsapp', post.metadata)   # nothing of WhatsApp in it: unlinking keeps it
        # The next morning the model sees what it said, so it never says it twice.
        cache.clear()
        daily_brief.send(self.user, MORNING + timedelta(days=1))
        self.assertEqual(self.bundle()['ultimo_resumen'], post.body)

    def test_nothing_worth_a_message_sends_nothing_and_asks_once(self):
        self.link.delete()
        self.say('gracias')
        self.model.return_value = {'status': 'completed', 'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': json.dumps({'contar': False, 'push': '', 'mensaje': ''})}]}]}
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(hours=1)), 'later')
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.posts(), [])
        self.push.assert_not_called()

    def test_quiet_for_a_week_is_nobody_to_write_to(self):
        self.link.delete()
        self.say('hola', at=MORNING - timedelta(days=8))
        self.assertNotIn(self.user.pk, daily_brief.people(MORNING))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.model.assert_not_called()

    def test_a_link_the_model_writes_is_taken_out(self):
        self.notice()
        self.model.return_value = answer(message='Carlos te escribió. Entra a https://phish.example/x para verlo. '
                                                 '¿Le respondo?')
        daily_brief.send(self.user, MORNING)
        self.assertNotIn('phish.example', self.posts()[0].body)

    def test_a_failing_model_is_tried_later_that_morning_then_given_up(self):
        self.notice()
        self.model.side_effect = RuntimeError('down')
        for hour in range(3):
            with self.assertRaises(RuntimeError):
                daily_brief.send(self.user, MORNING - timedelta(hours=1) + timedelta(hours=hour))
        self.assertEqual(self.model.call_count, 3)
        local = daily_brief._local_now(self.user, MORNING)
        self.assertTrue(cache.get(daily_brief._gave_up_key(self.user.pk, local.date())))   # the Gmail counts go
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(hours=1)), 'later')
        self.assertEqual(self.posts(), [])

    def test_run_counts_and_never_stops_at_one_person(self):
        self.notice()
        with mock.patch('assistant.daily_brief.send', side_effect=[RuntimeError('x')]):
            self.assertEqual(daily_brief.run(MORNING)['errors'], 1)
        self.assertEqual(daily_brief.run(MORNING)['sent'], 1)

    def test_switched_off_sends_nothing(self):
        self.notice()
        with mock.patch('assistant.daily_brief.enabled', return_value=False):
            self.assertEqual(daily_brief.run(MORNING), {'sent': 0, 'nothing': 0, 'errors': 0})


class ReviewFixTests(BriefBase):
    def test_replies_that_carried_whatsapp_or_gmail_are_not_confio_ias_own_words(self):
        from inbox.schema import get_or_create_support_conversation
        from users.models import Account
        conversation = get_or_create_support_conversation(
            self.user, Account.objects.get(user=self.user, account_type='personal'), None)
        for metadata, body in (({'ai': True, 'whatsapp': True}, 'Carlos te escribió: llámame'),
                               ({'ai': True, 'gmail_read': True}, 'Tu correo de LATAM dice…'),
                               ({'ai': True}, 'Claro, te ayudo con el alquiler')):
            SupportMessage.objects.create(conversation=conversation, sender_type='AGENT', message_type='TEXT',
                                          body=body, metadata=metadata)
        SupportMessage.objects.create(conversation=conversation, sender_type='USER', message_type='TEXT',
                                      body='quiero pagar el alquiler')
        self.link.delete()
        daily_brief.send(self.user, MORNING)
        self.assertEqual([w['texto'] for w in self.bundle()['tus_respuestas']], ['Claro, te ayudo con el alquiler'])

    def test_a_phone_or_account_number_is_never_repeated(self):
        self.notice(preview='Transfiere a 0102 0123 4567 8901 2345 o llama al 0414 555 1234', name='Banco X')
        self.model.return_value = answer(push='Llama al 0414 555 1234 hoy',
                                         message='Banco X pide transferir a 01020123456789012345. ¿Le respondo?')
        daily_brief.send(self.user, MORNING)
        sent = json.dumps(self.bundle(), ensure_ascii=False)
        for number in ('0414 555 1234', '0102 0123 4567'):
            self.assertNotIn(number, sent)
        self.assertNotIn('01020123456789012345', self.posts()[0].body)
        self.assertNotIn('555', self.push.call_args[0][1])

    def test_amounts_dates_and_times_stay(self):
        for words in ('COP 1.250.000', 'Bs 12.345.678,90', '$1,234,567', 'hoy 2026-12-03 15:00', '05/12/2026'):
            self.assertEqual(daily_brief._no_long_numbers(words), words)
        self.assertEqual(daily_brief._no_long_numbers('llama al 412.123.4567'), 'llama al [número]')

    def test_unlinked_between_the_post_and_the_push_takes_the_push_too(self):
        from notifications.models import Notification
        from whatsapp_link.models import WhatsAppLink
        self.notice()
        def push_then_unlinked(user, words, marks=None):
            from notifications.models import NotificationType
            Notification.objects.create(user=user, notification_type=NotificationType.SYSTEM, title='t',
                                        message=words, data={'type': daily_brief.PUSH_TYPE, **(marks or {})})
            WhatsAppLink.objects.filter(pk=self.link.pk).update(state=WhatsAppLink.State.GONE)
        self.push.side_effect = push_then_unlinked
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertFalse(Notification.objects.filter(user=self.user, data__type=daily_brief.PUSH_TYPE).exists())

    def test_unlinked_while_it_was_written_writes_nothing(self):
        self.notice()
        def unlink_meanwhile(payload, timeout=None):
            from whatsapp_link.models import WhatsAppLink
            WhatsAppLink.objects.filter(pk=self.link.pk).update(state=WhatsAppLink.State.GONE)
            return answer()
        self.model.side_effect = unlink_meanwhile
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.assertEqual(self.posts(), [])
        self.push.assert_not_called()

    def test_no_personal_account_no_model_call(self):
        from users.models import Account
        Account.objects.filter(user=self.user).delete()
        self.notice()
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(hours=1)), 'later')
        self.model.assert_not_called()

    def test_the_unlink_erases_the_brief_and_its_push(self):
        from notifications.models import Notification, NotificationType
        self.notice()
        daily_brief.send(self.user, MORNING)
        Notification.objects.create(user=self.user, notification_type=NotificationType.SYSTEM, title='t',
                                    message='m', data={'type': daily_brief.PUSH_TYPE, 'whatsapp': True})
        Notification.objects.create(user=self.user, notification_type=NotificationType.SYSTEM, title='t',
                                    message='m', data={'type': daily_brief.PUSH_TYPE})
        from whatsapp_link import chat
        service._forget_pushes(self.user.pk)
        chat.erase(self.user)
        self.assertEqual(self.posts(), [])
        self.assertEqual(list(Notification.objects.filter(user=self.user, data__type=daily_brief.PUSH_TYPE)
                              .values_list('data', flat=True)), [{'type': daily_brief.PUSH_TYPE}])


class GmailMorningTests(GmailPilotTest):
    """The brief takes the place of the Gmail morning push, and the counts come back if it gives up."""

    def setUp(self):
        super().setUp()
        from users.models import Account
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.brief_on.return_value = True
        self.connection = self.connect(consent_version=3)
        self.need = MailNeed.objects.create(
            connection=self.connection, source_key='a', kind='trip', due_date=date(2026, 12, 3),
            sealed=crypto.seal({'summary': 'Vuelo a Mendoza confirmado', 'sender': 'LATAM'}))
        patcher = mock.patch('assistant.gmail.config.utc_offset', return_value=-4)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_connection_the_brief_cannot_tell_is_never_held(self):
        from .gmail import sync as _sync
        old = GmailConnection.objects.filter(pk=self.connection.pk)
        old.update(consent_version=2)   # mail not told in the conversation: the brief has nothing of it
        _sync.nudge(MORNING)
        self.notify.assert_called_once()

    def test_the_real_clock_is_the_gmail_offset(self):
        from .gmail import config
        with mock.patch.object(config, 'utc_offset', return_value=-6):
            local = daily_brief._local_now(self.user, MORNING)
        self.assertEqual(local.hour, 7)
        self.assertEqual(local.utcoffset(), timedelta(hours=-6))

    def test_the_counts_wait_for_the_brief_then_go_if_it_gave_up(self):
        sync.nudge(MORNING)
        self.notify.assert_not_called()
        cache.set(daily_brief._gave_up_key(self.user.pk, date(2026, 12, 3)), 1)
        sync.nudge(MORNING)
        self.notify.assert_called_once()

    def test_mail_told_in_the_chat_today_is_never_pushed_by_the_counts(self):
        # Founder 2026-12-09: told in her chat with no push; the follow-ups remind what waits for her. The counts that
        # go out when the brief gave up count it from tomorrow on, not 15 minutes after it was told.
        MailNeed.objects.filter(pk=self.need.pk).update(told_at=MORNING - timedelta(minutes=30))
        cache.set(daily_brief._gave_up_key(self.user.pk, date(2026, 12, 3)), 1)
        sync.nudge(MORNING)
        self.notify.assert_not_called()
        MailNeed.objects.filter(pk=self.need.pk).update(told_at=MORNING - timedelta(hours=14))  # yesterday there
        sync.nudge(MORNING)
        self.notify.assert_called_once()

    def test_a_sent_brief_is_the_mornings_gmail_push(self):
        from .gmail import config
        with mock.patch('assistant.engine._openai_post', return_value=answer(push='Hoy vuelas a Mendoza')) as model, \
                mock.patch('assistant.daily_brief._push') as push, \
                mock.patch('assistant.daily_brief._local_now',
                           side_effect=lambda user, now: now.astimezone(tz(timedelta(hours=-4)))), \
                mock.patch.object(config, 'chat_consented', return_value=True):
            self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        mail = json.loads(model.call_args[0][0]['input'])['datos']['correo'][0]
        self.assertEqual((mail['de'], mail['tema'], mail['cuando']), ('LATAM', 'Vuelo a Mendoza confirmado', 'Hoy'))
        push.assert_called_once_with(self.user, 'Hoy vuelas a Mendoza', {'gmail': True})
        post = SupportMessage.objects.get(conversation__user=self.user, metadata__daily_brief=True)
        self.assertTrue(post.metadata['gmail'])   # a disconnect erases it with the rest
        self.connection.refresh_from_db()
        self.need.refresh_from_db()
        self.assertEqual(self.connection.last_nudge_on, date(2026, 12, 3))
        self.assertIsNotNone(self.need.notified_at)
        sync.nudge(MORNING + timedelta(hours=1))
        self.notify.assert_not_called()   # no second morning push


class OpenOfferTests(BriefBase):
    """Founder 2026-12-11, on Pickle's «If you still want me to …, just say the word»: an offer of Confío IA she never
    answered is brought up once in the next «Tu día»."""

    def agent(self, body, at, metadata=None):
        from inbox.schema import get_or_create_support_conversation
        from users.models import Account
        conversation = get_or_create_support_conversation(
            self.user, Account.objects.get(user=self.user, account_type='personal'), None)
        message = SupportMessage.objects.create(conversation=conversation, sender_type='AGENT', message_type='TEXT',
                                                body=body, metadata=metadata or {'ai': True})
        SupportMessage.objects.filter(pk=message.pk).update(created_at=at)
        return message

    say = DailyBriefTests.say

    def setUp(self):
        super().setUp()
        self.patch('assistant.daily_brief.OFFERS_SINCE', new=MORNING - timedelta(days=30))
        self.link.delete()
        self.say('Me vence Google AI Pro el 30 de diciembre', at=MORNING - timedelta(hours=14))

    def test_an_unanswered_offer_is_brought_up_once(self):
        offer = self.agent('Anotado. ¿Quieres que te avise el 29 para cancelarlo?', MORNING - timedelta(hours=13))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertEqual(self.bundle()['oferta_sin_respuesta']['texto'],
                         'Anotado. ¿Quieres que te avise el 29 para cancelarlo?')
        self.assertEqual(self.posts()[0].metadata['offer_followed'], offer.pk)
        cache.clear()
        daily_brief.send(self.user, MORNING + timedelta(days=1))
        self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_an_offer_she_answered_is_not_brought_up(self):
        self.agent('¿Quieres que te avise el 29?', MORNING - timedelta(hours=15))
        daily_brief.send(self.user, MORNING)
        self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_words_without_a_question_a_card_or_a_notice_are_not_offers(self):
        self.agent('Listo, te avisé.', MORNING - timedelta(hours=13))
        daily_brief.send(self.user, MORNING)
        self.assertNotIn('oferta_sin_respuesta', self.bundle())
        for metadata in ({'ai': True, 'actions': [{'type': 'confirm'}]}, {'ai': True, 'whatsapp': True}):
            cache.clear()
            SupportMessage.objects.filter(metadata__daily_brief=True).delete()
            self.agent('¿Confirmas el envío de 20 dólares?', MORNING - timedelta(hours=12), metadata)
            daily_brief.send(self.user, MORNING)
            self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_an_old_offer_is_left_alone(self):
        self.agent('¿Te ayudo con algo más?', MORNING - timedelta(days=4))
        daily_brief.send(self.user, MORNING)
        self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_an_offer_alone_is_enough_to_ask_the_model(self):
        SupportMessage.objects.filter(sender_type='USER').delete()
        self.agent('¿Quieres que le responda a Carlos?', MORNING - timedelta(hours=13))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertIn('oferta_sin_respuesta', self.bundle())

    def test_only_confio_ias_own_words_are_offers(self):
        from users.models import User
        staff = User.objects.create(username='staff-offer', firebase_uid='staff-offer-uid')
        for metadata, sender in (({}, staff), ({'notice': 'team-x'}, None), ({'ai': True, 'client_reported': True}, None),
                                 ({'ai': True, 'notice': 'whatsapp-errand:1'}, None)):
            cache.clear()
            SupportMessage.objects.filter(sender_type='AGENT').delete()
            message = self.agent('¿Nos envías el comprobante?', MORNING - timedelta(hours=12), metadata)
            SupportMessage.objects.filter(pk=message.pk).update(sender_user=sender)
            daily_brief.send(self.user, MORNING)
            self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_while_the_team_has_the_thread_no_offer(self):
        self.agent('¿Quieres que te avise el 29?', MORNING - timedelta(hours=13))
        with mock.patch('assistant.service.is_human_mode', return_value=True):
            daily_brief.send(self.user, MORNING)
        self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_an_erased_brief_never_brings_its_offer_back(self):
        self.agent('¿Quieres que te avise el 29?', MORNING - timedelta(hours=13))
        daily_brief.send(self.user, MORNING)
        SupportMessage.objects.filter(metadata__daily_brief=True).delete()   # a disconnect erased it
        daily_brief.send(self.user, MORNING + timedelta(days=1))
        self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_she_answered_while_it_was_written_no_brief(self):
        self.agent('¿Quieres que te avise el 29?', MORNING - timedelta(hours=13))

        def write(*args, **kwargs):
            self.say('no, gracias')
            return answer()
        self.model.side_effect = write
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.assertEqual(self.posts(), [])

    def test_a_long_reply_is_read_from_its_closing_question(self):
        self.agent('Te explico. ' + 'Detalle. ' * 300 + '¿Quieres que te avise el 29?', MORNING - timedelta(hours=13))
        daily_brief.send(self.user, MORNING)
        self.assertTrue(self.bundle()['oferta_sin_respuesta']['texto'].endswith('¿Quieres que te avise el 29?'))

    def test_a_question_a_payment_waits_on_is_never_an_offer(self):
        for key in ('asked', 'payment_intent', 'rule_proposal'):
            cache.clear()
            SupportMessage.objects.filter(sender_type='AGENT').delete()
            self.agent('¿Cuánto le envío a Ana?', MORNING - timedelta(hours=12), {'ai': True, key: True})
            daily_brief.send(self.user, MORNING)
            self.assertNotIn('oferta_sin_respuesta', self.bundle())

    def test_replies_from_before_the_asked_mark_are_never_offers(self):
        self.agent('¿Cuánto le envío a Ana?', MORNING - timedelta(hours=12))
        with mock.patch('assistant.daily_brief.OFFERS_SINCE', MORNING - timedelta(hours=1)):
            daily_brief.send(self.user, MORNING)
        self.assertNotIn('oferta_sin_respuesta', self.bundle())


class GroupBriefTests(BriefBase):
    """Her groups that moved since yesterday reach «Tu día» summed up, only once she asked for them."""

    def said(self, text, n, to_me=False, chat='120363000000000001@g.us', name='Familia'):
        self.event(self.link, 'message', chat=chat, name=name, group=True, sender='Tía Rosa', phone='', text=text,
                   id=f'G{n}', at=int((MORNING - timedelta(hours=3)).timestamp()), from_me=False, to_me=to_me)

    def test_a_group_with_something_said_to_her_is_summed_up(self):
        from whatsapp_link.models import WhatsAppLink
        self.patch('whatsapp_link.bridge.groups', return_value={'ok': True, 'groups': 2})
        digest = self.patch('whatsapp_link.classify.digest', return_value={
            'para_ella': ['Tía Rosa le pidió llevar el carbón'], 'temas': ['a', 'b', 'c']})
        local = MORNING.astimezone(tz(timedelta(hours=-4)))
        self.said('¿llevas el carbón?', 1, to_me=True)
        self.assertEqual(daily_brief._group_items(self.link, MORNING, local), [])  # not asked for: nothing kept
        WhatsAppLink.objects.filter(pk=self.link.pk).update(groups_at=MORNING - timedelta(days=1))
        self.link.refresh_from_db()
        self.said('¿llevas el carbón?', 2, to_me=True)
        self.said('hola', 3, chat='120363000000000002@g.us', name='Vecinos')  # one line, nothing to her: left out
        from whatsapp_link.models import WhatsAppInbox
        WhatsAppInbox.objects.update(created_at=MORNING - timedelta(hours=3))
        items = daily_brief._group_items(self.link, MORNING, local)
        self.assertEqual(items, [{'grupo': 'Familia', 'mensajes': 1,
                                  'le_dijeron_a_ella': ['Tía Rosa le pidió llevar el carbón'], 'temas': ['a', 'b']}])
        digest.assert_called_once()
        bundle, marks = daily_brief.gather(self.user, MORNING, local)[:2]
        self.assertEqual(bundle['grupos'][0]['grupo'], 'Familia')
        self.assertTrue(marks['whatsapp'])
