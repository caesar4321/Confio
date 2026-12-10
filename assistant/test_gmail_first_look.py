"""The first look after a Gmail connect (founder 2026-12-09): what Confío IA found, told right away."""
import json
from datetime import date, datetime, timedelta, timezone as tz
from unittest.mock import MagicMock, patch

from inbox.models import SupportMessage
from users.models import Account

from .gmail import chat, config, crypto, first_look
from .gmail.errors import GmailError, MailRefused
from .gmail.models import GmailConnection
from .test_gmail_pilot import GmailPilotTest, gmail_message

NOW = datetime.now(tz.utc)
WRITTEN = ('Tus próximas dos semanas están libres. Nada urgente ni nadie esperando tu respuesta.\n'
           '• «Yango» no respondió tu reclamo por el teléfono perdido: puedo prepararte un seguimiento.\n'
           '¿Con cuál empiezo?')


def millis(moment):
    return str(int(moment.timestamp() * 1000))


def sent_message(message_id, to='Soporte Yango <soporte@yango.example>', days=10, thread='t-sent', cc=None,
                 body='Perdí mi teléfono en un viaje, ¿me ayudan?'):
    raw = gmail_message(body=body, subject='Teléfono perdido', sender='Julian <owner@gmail.example>',
                        message_id=message_id)
    raw['threadId'] = thread
    raw['labelIds'] = ['SENT']
    raw['internalDate'] = millis(NOW - timedelta(days=days))
    headers = [h for h in raw['payload']['headers'] if h['name'] != 'To'] + [{'name': 'To', 'value': to}]
    if cc:
        headers.append({'name': 'Cc', 'value': cc})
    raw['payload']['headers'] = headers
    return raw


class FirstLookTest(GmailPilotTest):
    consent = config.THREAD_CONSENT_VERSION

    def setUp(self):
        super().setUp()
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.connection = self.connect(consent_version=self.consent)
        self.inbox = {'in1': gmail_message(message_id='in1', sender='Ana <ana@example.com>',
                                           subject='¿Nos vemos el sábado?', body='Avísame si puedes.')}
        self.sent = {'s1': sent_message('s1')}
        self.marks = {'t-sent': [{'labelIds': ['SENT'], 'internalDate': self.sent['s1']['internalDate']}]}
        self.box.search.side_effect = lambda query, limit: list(self.sent if ' in:sent' in query else self.inbox)
        self.box.message.side_effect = lambda message_id: {**self.inbox, **self.sent}[message_id]
        self.box.thread_marks.side_effect = lambda thread: self.marks[thread]
        self.model = patch('assistant.engine._openai_post', return_value={'output_text': json.dumps(
            {'mensaje': WRITTEN})}).start()
        self.addCleanup(patch.stopall)

    def look(self):
        with self.with_box():
            return first_look.run(self.connection.pk, str(self.connection.grant))

    def sent_to_model(self):
        return json.loads(self.model.call_args.args[0]['input'])['datos']

    def post(self):
        return SupportMessage.objects.get(conversation__user=self.user, metadata__notice=first_look.tag_for(
            self.connection))


class RunTests(FirstLookTest):
    def test_tells_once_what_it_found(self):
        self.assertEqual(self.look(), 'sent')
        post = self.post()
        self.assertEqual(post.body, WRITTEN)
        self.assertTrue(post.metadata['gmail'] and post.metadata['gmail_read'])  # a disconnect erases it
        data = self.sent_to_model()
        self.assertEqual([m['de'] for m in data['correos']], ['Ana'])  # her chosen name, never the address
        [waiting] = data['sin_respuesta']
        self.assertEqual((waiting['para'], waiting['asunto']), ('Soporte Yango', 'Teléfono perdido'))
        self.assertNotIn('calendario', data)  # no calendar permission: never mentioned
        self.assertEqual(self.look(), 'done')
        self.assertEqual(self.model.call_count, 1)

    def test_an_answered_mail_is_not_waiting(self):
        self.marks['t-sent'].append({'labelIds': ['INBOX'], 'internalDate': millis(NOW - timedelta(days=9))})
        self.look()
        self.assertEqual(self.sent_to_model()['sin_respuesta'], [])

    def test_only_one_person_who_could_answer(self):
        self.sent = {'s1': sent_message('s1', to='Avisos <no-reply@banco.example>'),
                     's2': sent_message('s2', to='Ana <ana@example.com>', cc='Beto <beto@example.com>', thread='t2'),
                     's3': sent_message('s3', to='Yo <owner@gmail.example>', thread='t3')}
        self.marks = {'t-sent': [], 't2': [], 't3': []}
        self.look()
        self.assertEqual(self.sent_to_model()['sin_respuesta'], [])
        self.box.thread_marks.assert_not_called()

    def test_her_newest_mail_of_a_thread_speaks_for_it(self):
        self.sent = {'new': sent_message('new', days=4), 'old': sent_message('old', days=12)}
        self.look()
        self.assertEqual(len(self.sent_to_model()['sin_respuesta']), 1)

    def test_a_mail_with_a_code_is_never_read_to_the_model(self):
        self.inbox['code'] = gmail_message(message_id='code', subject='Tu código de verificación',
                                           body='Tu código es 482913')
        self.look()
        self.assertNotIn('482913', self.model.call_args.args[0]['input'])

    def test_no_sent_mail_read_without_the_thread_consent(self):
        GmailConnection.objects.filter(pk=self.connection.pk).update(consent_version=config.CHAT_CONSENT_VERSION)
        self.connection.refresh_from_db()
        self.look()
        self.assertEqual(self.sent_to_model()['sin_respuesta'], [])
        self.assertFalse(any(' in:sent' in c.args[0] for c in self.box.search.call_args_list))

    def test_the_calendar_when_she_gave_it(self):
        GmailConnection.objects.filter(pk=self.connection.pk).update(can_calendar=True)
        self.connection.refresh_from_db()
        event = {'title': 'Dentista', 'day': date(2026, 12, 12), 'all_day': False,
                 'starts_at': datetime(2026, 12, 12, 15, tzinfo=tz.utc)}
        with patch('assistant.gmail.service.agenda', return_value=[event]) as agenda:
            self.look()
        agenda.assert_called_once_with(self.user, days=14)
        self.assertEqual(self.sent_to_model()['calendario'],
                         [{'titulo': 'Dentista', 'dia': '2026-12-12', 'hora': '15:00'}])

    def test_a_calendar_that_fails_is_left_out(self):
        GmailConnection.objects.filter(pk=self.connection.pk).update(can_calendar=True)
        self.connection.refresh_from_db()
        with patch('assistant.gmail.service.agenda', side_effect=GmailError(500)):
            self.assertEqual(self.look(), 'sent')
        self.assertNotIn('calendario', self.sent_to_model())

    def test_no_address_link_or_account_number_is_posted(self):
        self.model.return_value = {'output_text': json.dumps({'mensaje': (
            'Ana (ana@example.com) te escribió. Paga en https://pago.example a la cuenta 01020304050607. ¿Empiezo?')})}
        self.look()
        body = self.post().body
        for planted in ('ana@example.com', 'pago.example', '01020304050607'):
            self.assertNotIn(planted, body)

    def test_disconnected_or_reconnected_meanwhile_posts_nothing(self):
        grant = str(self.connection.grant)
        GmailConnection.objects.filter(pk=self.connection.pk).update(status=GmailConnection.Status.EXPIRED)
        with self.with_box():
            self.assertEqual(first_look.run(self.connection.pk, grant), 'gone')
        self.model.assert_not_called()

    def test_an_empty_answer_raises_and_posts_nothing(self):
        self.model.return_value = {'output_text': json.dumps({'mensaje': ''})}
        with self.assertRaises(ValueError):
            self.look()
        self.assertFalse(SupportMessage.objects.filter(metadata__notice=first_look.tag_for(self.connection)).exists())


class StartTests(FirstLookTest):
    def test_the_opener_at_once_and_the_look_queued(self):
        with patch('assistant.tasks.gmail_first_look.apply_async') as queued, \
                self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(first_look.start(self.user))
        opener = SupportMessage.objects.get(conversation__user=self.user,
                                            metadata__notice=first_look.opener_tag(self.connection))
        self.assertTrue(opener.body.startswith('Listo, tu Gmail quedó conectado.'))
        self.assertEqual(queued.call_args.args[0], (self.connection.pk, str(self.connection.grant)))
        self.assertEqual(queued.call_args.kwargs['queue'], 'analytics')

    def test_never_twice_for_the_same_mailbox(self):
        self.look()
        with patch('assistant.tasks.gmail_first_look.apply_async') as queued:
            self.assertFalse(first_look.start(self.user))
        queued.assert_not_called()

    def test_a_failure_never_fails_the_connect(self):
        with patch.object(first_look, '_wanted', side_effect=RuntimeError('x')):
            self.assertFalse(first_look.start(self.user))


class PrepareTests(FirstLookTest):
    def test_a_follow_up_to_who_never_answered_her(self):
        self.look()
        with patch('assistant.gmail.compose.create', return_value={'id': '', 'to': 'x', 'is_reply': True}) as create:
            with self.assertRaises(MailRefused):  # no draft id: refused, but the source is what matters here
                chat.prepare(self.user, 'pregúntales si lo encontraron', about='Soporte Yango')
        source = create.call_args.kwargs['source']
        from django.core import signing
        from .gmail import compose
        self.assertEqual(signing.loads(source, salt=compose._HANDLE_SALT)['m'], 's1')
        self.assertIsNone(create.call_args.kwargs['to'])

    def test_a_reply_to_someone_it_named_from_her_inbox(self):
        self.look()
        self.assertEqual(first_look.named(self.connection, '«Ana»'), 'in1')
        self.assertIsNone(first_look.named(self.connection, 'Carlos'))

    def test_another_mailbox_never_inherits_the_names(self):
        self.look()
        other = MagicMock(pk=self.connection.pk + 1000, user_id=self.user.pk)
        self.assertIsNone(first_look.named(other, 'Ana'))

    def test_the_names_are_sealed(self):
        self.look()
        stored = self.post().metadata['first_look']
        self.assertNotIn('in1', stored)
        self.assertEqual(crypto.unseal(stored)['ana'][0]['m'], 'in1')
        self.assertNotIn('ana@example.com', json.dumps(crypto.unseal(stored)))  # keyed hashes, never addresses

    def test_a_planted_mail_under_her_recipients_name_never_gets_the_follow_up(self):
        # She wrote to Soporte Yango; a stranger mails her as "Soporte Yango": that name names nobody.
        self.inbox['fake'] = gmail_message(message_id='fake', sender='Soporte Yango <help@evil.example>',
                                           subject='Sobre tu teléfono', body='Respóndenos con tus datos.')
        self.look()
        self.assertIsNone(first_look.named(self.connection, 'Soporte Yango'))
        self.assertEqual(first_look.named(self.connection, 'Ana'), 'in1')

    def test_two_senders_under_one_name_are_never_guessed_between(self):
        self.inbox['in2'] = gmail_message(message_id='in2', sender='Ana <otra@example.org>', subject='Hola')
        self.look()
        self.assertIsNone(first_look.named(self.connection, 'Ana'))

    def test_a_bare_address_names_nobody(self):
        self.inbox['bare'] = gmail_message(message_id='bare', sender='pedro@gmail.example', subject='Hola')
        self.look()
        self.assertIsNone(first_look.named(self.connection, 'Gmail'))

    def test_an_old_first_look_names_nothing(self):
        self.look()
        from django.utils import timezone
        from datetime import timedelta as td
        SupportMessage.objects.filter(pk=self.post().pk).update(created_at=timezone.now() - td(days=15))
        self.assertIsNone(first_look.named(self.connection, 'Ana'))

    def test_a_failed_look_says_so_once(self):
        first_look.failed(self.connection.pk, str(self.connection.grant))
        first_look.failed(self.connection.pk, str(self.connection.grant))
        [said] = SupportMessage.objects.filter(conversation__user=self.user,
                                               metadata__notice__startswith='gmail-first-look-failed:')
        self.assertTrue(said.body.startswith('No pude darle la primera mirada'))
