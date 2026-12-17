"""Customer-service cases by mail (assistant/gmail/cases.py): each mail from a card she taps, the thread followed
between them."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core import signing
from django.utils import timezone

from assistant.gmail import cases, chat, compose, crypto, oauth
from assistant.gmail.models import MailCase, MailDraft
from assistant.test_gmail_chat import GmailChatTest
from assistant.test_gmail_pilot import gmail_message

SUPPORT = 'soporte@rapido.example'   # invented
SAID = [f'Rapido no me devolvió los 12 dólares del pedido 48213; su correo es {SUPPORT}']


def theirs(message_id, body='Recibimos tu caso.'):
    return gmail_message(body=body, subject='Re: Reembolso', sender=f'Rapido Soporte <{SUPPORT}>',
                         message_id=message_id)


def mine(message_id, body='Hola, no me devolvieron los 12 dólares.'):
    raw = gmail_message(body=body, subject='Reembolso', sender='Owner <owner@gmail.example>', message_id=message_id,
                        extra=(('To', SUPPORT),))
    raw['labelIds'] = ['SENT']
    return raw


class MailCaseTest(GmailChatTest):
    def setUp(self):
        super().setUp()
        self.connection = self.connect()
        self.made = []
        patcher = patch.object(compose, 'create', side_effect=self.fake_create)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch('whatsapp_link.errands._decide_case')
        self.decide = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(chat, '_notify_case')
        self.pushed = patcher.start()
        self.addCleanup(patcher.stop)
        self.box.thread.return_value = [mine('m1')]

    def fake_create(self, connection, instructions, to=None, source=None, case=None):
        draft = MailDraft.objects.create(connection=connection, sealed=crypto.seal({'case': case}),
                                         expires_at=timezone.now() + timedelta(hours=24))
        self.made.append({'instructions': instructions, 'to': to, 'source': source, 'case': case})
        return {'id': str(draft.pk), 'to': to or SUPPORT, 'is_reply': bool(source)}

    def viewer(self):
        return SimpleNamespace(user=self.user)

    def start(self, **overrides):
        args = {'company': 'Rapido Soporte', 'to': SUPPORT,
                'problem': 'No me devolvieron 12 dólares de un pedido cancelado', 'details': 'pedido 48213',
                'instructions': 'Pide el reembolso de 12 dólares del pedido 48213', 'own_words': SAID, **overrides}
        return cases.start(self.viewer(), **args)

    def running(self):
        answer = self.start()
        self.assertTrue(answer['ok'], answer)
        case = MailCase.objects.get()
        cases.sent(self.connection, case.pk, {'id': 'm1', 'threadId': 'thread1'})
        case.refresh_from_db()
        return case

    def check(self, case, when=None):
        MailCase.objects.filter(pk=case.pk).update(next_check_at=timezone.now())
        with self.with_box():
            cases.check(self.connection, when or timezone.now())
        case.refresh_from_db()
        return cases._fields(case)

    # ── opening ───────────────────────────────────────────────────────────

    def test_the_first_mail_goes_on_a_card_and_the_case_waits_for_it_to_leave(self):
        answer = self.start()
        self.assertTrue(answer['ok'])
        case = MailCase.objects.get()
        self.assertEqual(case.status, MailCase.Status.PENDING)
        self.assertEqual((self.made[0]['to'], self.made[0]['case']), (SUPPORT, case.pk))
        self.assertIn('primer correo de tu caso con Rapido Soporte', self.posts()[-1].body)
        self.assertIn('toca Enviar', self.posts()[-1].body)

    def test_an_address_she_did_not_write_or_a_secret_is_refused(self):
        self.assertTrue(self.start(to='otro@rapido.example')['_denied'])
        self.assertTrue(self.start(details='mi clave es gato123')['_denied'])
        card = 'mi tarjeta 4111 1111 1111 1111'
        self.assertTrue(self.start(instructions=card, own_words=SAID + [card])['_denied'])
        # A number she never wrote is dropped before anything is checked: it never reaches the card.
        self.assertTrue(self.start(instructions=card)['ok'])
        self.assertNotIn('4111', self.made[-1]['instructions'])
        MailCase.objects.all().delete()
        self.assertFalse(MailCase.objects.exists())

    def test_once_sent_it_follows_the_thread_for_weeks(self):
        case = self.running()
        self.assertEqual(case.status, MailCase.Status.RUNNING)
        self.assertEqual(cases._fields(case)['thread_id'], 'thread1')
        self.assertGreater(case.expires_at - timezone.now(), timedelta(days=20))

    def test_the_real_send_tells_the_case(self):
        answer = self.start()
        self.assertTrue(answer['ok'])
        case = MailCase.objects.get()
        fields = {'sender': 'owner@gmail.example', 'to': SUPPORT, 'subject': 'Reembolso', 'body': 'Hola',
                  'thread_id': '', 'reply_to_differs': False, 'in_reply_to': '', 'references': '', 'case': case.pk}
        draft = MailDraft.objects.create(connection=self.connection, sealed=crypto.seal(fields),
                                         expires_at=timezone.now() + timedelta(hours=1))
        self.box.send.return_value = {'id': 'm1', 'threadId': 'thread9'}
        with self.with_box():
            compose.send(self.connection, draft.pk, compose.display_hash(fields))
        case.refresh_from_db()
        self.assertEqual((case.status, cases._fields(case)['thread_id']), (MailCase.Status.RUNNING, 'thread9'))

    # ── following ─────────────────────────────────────────────────────────

    def test_nothing_new_reads_the_thread_and_calls_no_model(self):
        case = self.running()
        self.check(case)
        self.decide.assert_not_called()

    def test_their_answer_comes_with_a_reply_card_in_the_thread(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el número de pedido?')]
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'El pedido es el 48213.',
                                    'resumen': 'Piden el número de pedido', 'pregunta': ''}
        self.check(case)
        made = self.made[-1]
        self.assertEqual((made['case'], made['to']), (case.pk, None))
        self.assertEqual(signing.loads(made['source'], salt=compose._HANDLE_SALT)['m'], 't1')
        self.assertIn('Rapido Soporte (soporte@rapido.example) respondió: «Piden el número de pedido»',
                      self.posts()[-1].body)
        self.pushed.assert_called_once()
        self.check(case)                           # read once: the same answer is never answered twice
        self.assertEqual(self.decide.call_count, 1)

    def test_a_result_closes_the_case_and_is_told(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Aprobamos el reembolso.')]
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '', 'pregunta': '',
                                    'resumen': 'Aprobaron el reembolso de 12 dólares; llega en 5 días'}
        self.check(case)
        self.assertEqual(case.status, MailCase.Status.DONE)
        self.assertIn('Respuesta de tu caso con Rapido Soporte', self.posts()[-1].body)
        self.assertIn('«Aprobaron el reembolso de 12 dólares; llega en 5 días»', self.posts()[-1].body)

    def test_what_only_she_can_give_is_asked_and_her_answer_stays_in_the_case(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el correo de tu cuenta?')]
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden el correo',
                                    'pregunta': '¿Cuál es el correo de tu cuenta?'}
        self.check(case)
        self.assertIn('te pide: «¿Cuál es el correo de tu cuenta?»', self.posts()[-1].body)
        chat.prepare(self.user, 'mi correo es ana@correo.example', about='Rapido Soporte')
        self.assertEqual(self.made[-1]['case'], case.pk)
        self.assertEqual(signing.loads(self.made[-1]['source'], salt=compose._HANDLE_SALT)['m'], 't1')

    def test_quiet_for_days_prepares_a_follow_up_then_tells_her_nobody_answered(self):
        case = self.running()
        self.decide.return_value = {'accion': 'enviar', 'mensaje': '¿Alguna novedad de mi reembolso?',
                                    'resumen': '', 'pregunta': ''}
        for nudge in range(cases.NUDGES):
            MailCase.objects.filter(pk=case.pk).update(last_activity_at=timezone.now() - timedelta(days=4))
            self.check(case)
            self.assertIn('no respondió en 4 días', self.posts()[-1].body)
            self.assertGreater(self.decide.call_args.args[5], 0)
            self.assertEqual(cases._fields(case).get('nudges') or 0, nudge)   # not counted until it leaves
            cases.sent(self.connection, case.pk, {'id': f'n{nudge}', 'threadId': 'thread1'})
            case.refresh_from_db()
            self.assertEqual(cases._fields(case)['nudges'], nudge + 1)
        MailCase.objects.filter(pk=case.pk).update(last_activity_at=timezone.now() - timedelta(days=4))
        self.check(case)
        self.assertEqual((case.status, case.reason), (MailCase.Status.DONE, 'quiet'))
        self.assertIn('sigue sin respuesta', self.posts()[-1].body)

    def test_a_reply_card_never_carries_a_secret(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Envíanos el código')]
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'El código es 551234, código de verificación.',
                                    'resumen': 'Piden un código', 'pregunta': ''}
        before = len(self.made)
        self.check(case)
        self.assertEqual(len(self.made), before)
        self.assertIn('respondió: «Piden un código»', self.posts()[-1].body)   # told all the same
        self.assertIn('t1', cases._fields(case)['seen'])

    def test_her_draft_in_the_thread_is_never_their_answer(self):
        case = self.running()
        draft = theirs('d1', 'Borrador mío')
        draft['labelIds'] = ['DRAFT']
        self.box.thread.return_value = [mine('m1'), draft]
        before = len(self.posts())
        self.check(case)
        self.decide.assert_not_called()
        self.assertEqual(len(self.posts()), before)

    def test_a_failed_turn_leaves_their_mail_unread_and_tries_again(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Aprobamos el reembolso.')]
        self.decide.return_value = {}
        self.check(case)
        self.assertNotIn('t1', cases._fields(case).get('seen') or [])
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '', 'resumen': 'Aprobaron el reembolso',
                                    'pregunta': ''}
        self.check(case)
        self.assertEqual(case.status, MailCase.Status.DONE)

    def test_a_turn_that_keeps_failing_still_tells_her_they_answered(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Aprobamos el reembolso.')]
        self.decide.return_value = {}
        for _ in range(cases.TRIES):
            self.check(case)
        self.assertIn('respondió a tu caso', self.posts()[-1].body)

    def test_a_follow_up_without_a_card_is_not_counted(self):
        case = self.running()
        self.decide.return_value = {'accion': 'esperar', 'mensaje': '', 'resumen': '', 'pregunta': ''}
        MailCase.objects.filter(pk=case.pk).update(last_activity_at=timezone.now() - timedelta(days=4))
        self.check(case)
        self.assertFalse(cases._fields(case).get('nudges'))

    def test_their_reply_is_never_also_a_notice(self):
        from assistant.gmail import sync
        self.running()
        self.assertEqual(cases.threads(self.connection), {'thread1'})
        raw = theirs('t1', 'Aprobamos el reembolso.')
        raw['threadId'] = 'thread1'
        self.box.message.return_value = raw
        with patch.object(sync.reader, 'detect') as detect:
            self.assertEqual(sync._one(self.connection, self.box, 't1', None, 0), sync.SKIPPED)
        detect.assert_not_called()

    def test_an_unsent_reply_card_is_never_followed_up(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el número de pedido?')]
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'Es el pedido 48213.', 'resumen': 'Piden el pedido',
                                    'pregunta': ''}
        self.check(case)
        self.assertEqual(cases._fields(case)['state'], cases.REPLY)
        self.decide.reset_mock()
        MailCase.objects.filter(pk=case.pk).update(last_activity_at=timezone.now() - timedelta(days=4))
        self.check(case)
        self.decide.assert_not_called()          # the ball is hers: no "no respondió"
        self.assertEqual(case.status, MailCase.Status.RUNNING)

    def test_a_card_that_cannot_be_made_still_tells_her_what_they_said(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el número de pedido?')]
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'Es el pedido 48213.', 'resumen': 'Piden el pedido',
                                    'pregunta': ''}
        with patch.object(compose, 'create', side_effect=RuntimeError('writer down')):
            self.check(case)
        self.assertIn('respondió: «Piden el pedido»', self.posts()[-1].body)

    def test_a_new_version_of_a_case_card_stays_in_the_case(self):
        case = self.running()
        cases._update(case.pk, lambda f: f.update(last_id='t1') or {})
        chat.prepare(self.user, 'Más corto: el reembolso del pedido 48213', case=case.pk)
        self.assertEqual(self.made[-1]['case'], case.pk)
        self.assertEqual(signing.loads(self.made[-1]['source'], salt=compose._HANDLE_SALT)['m'], 't1')

    def test_a_code_they_ask_for_is_never_prepared(self):
        from assistant.gmail.errors import MailRefused
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Envíanos el código que te llegó por SMS')]
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden un código',
                                    'pregunta': 'Te piden el código que te llegó por SMS'}
        self.check(case)
        self.assertIn('Nunca compartas', self.posts()[-1].body)
        with self.assertRaises(MailRefused):
            chat.prepare(self.user, '482913', about='Rapido Soporte')

    def test_a_case_past_its_days_closes_even_without_sync(self):
        case = self.running()
        cases.sweep(timezone.now() + timedelta(days=cases.DAYS + 1))
        case.refresh_from_db()
        self.assertEqual((case.status, case.reason), (MailCase.Status.DONE, 'time'))

    def test_a_case_without_a_thread_still_ends_on_time(self):
        case = self.running()
        case.sealed = crypto.seal({**cases._fields(case), 'thread_id': ''})
        case.save()
        self.check(case, timezone.now() + timedelta(days=cases.DAYS + 1))
        self.assertEqual((case.status, case.reason), (MailCase.Status.DONE, 'time'))

    def test_a_card_still_waiting_to_be_sent_counts_as_open(self):
        self.assertTrue(self.start()['ok'])
        self.assertTrue(self.start()['_denied'])

    # ── ending ────────────────────────────────────────────────────────────

    def test_an_unsent_first_mail_leaves_no_case(self):
        self.start()
        cases.sweep(timezone.now() + timedelta(hours=25))
        self.assertFalse(MailCase.objects.exists())

    def test_disconnecting_erases_the_cases(self):
        self.running()
        with patch('assistant.gmail.client.revoke', return_value=True):
            oauth.disconnect(self.connection)
        self.assertFalse(MailCase.objects.exists())

    def test_a_second_case_with_the_same_address_is_refused(self):
        self.running()
        self.assertTrue(self.start()['_denied'])

    def test_tu_dia_knows_the_open_case(self):
        from assistant import daily_brief
        self.start()
        self.assertEqual(daily_brief._open_cases(None, self.connection), [])   # not sent yet: no case
        MailCase.objects.all().delete()
        self.running()
        self.assertEqual(daily_brief._open_cases(None, self.connection),
                         [{'empresa': 'Rapido Soporte', 'por': 'correo', 'estado': 'esperando su respuesta'}])

    def test_she_may_answer_a_code_question_with_a_refusal(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Envíanos el código que te llegó por SMS')]
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden un código',
                                    'pregunta': 'Te piden el código que te llegó por SMS'}
        self.check(case)
        chat.prepare(self.user, 'No comparto códigos por correo; por favor llámenme.', about='Rapido Soporte')
        self.assertEqual(self.made[-1]['case'], case.pk)

    def test_her_own_reply_from_gmail_hands_the_ball_back(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el número de pedido?')]
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'Es el pedido 48213.', 'resumen': 'Piden el pedido',
                                    'pregunta': ''}
        self.check(case)
        self.box.thread.return_value = [mine('m1'), theirs('t1', '¿Cuál es el número de pedido?'), mine('m2')]
        self.check(case)
        self.assertEqual(cases._fields(case)['state'], cases.WAITING)

    def test_a_result_without_words_still_tells_her(self):
        case = self.running()
        self.box.thread.return_value = [mine('m1'), theirs('t1', 'Listo.')]
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '', 'resumen': '', 'pregunta': ''}
        before = len(self.posts())
        self.check(case)
        self.assertEqual(len(self.posts()), before + 1)

    def test_a_new_version_of_the_first_mail_keeps_its_case_alive(self):
        self.start()
        case = MailCase.objects.get()
        MailCase.objects.filter(pk=case.pk).update(expires_at=timezone.now() + timedelta(hours=1))
        chat.prepare(self.user, 'Más corto', case=case.pk)
        case.refresh_from_db()
        self.assertGreater(case.expires_at, timezone.now() + timedelta(hours=23))
