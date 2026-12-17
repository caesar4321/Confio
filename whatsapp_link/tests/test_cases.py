"""Customer-service cases (whatsapp_link/errands.py, kind case): one company, followed for days until it answers."""
from unittest import mock
from datetime import timedelta

from django.utils import timezone

from whatsapp_link import errands
from whatsapp_link.models import WhatsAppDraft, WhatsAppErrand

from . import test_errands

# Invented numbers.
SUPPORT = '573000000001'
OTHER = '573000000002'


class CaseTests(test_errands.ErrandBase):
    belt = test_errands.ErrandTests.belt
    deliver = test_errands.ErrandTests.deliver
    reply = test_errands.ErrandTests.reply
    targets = test_errands.ErrandTests.targets

    def setUp(self):
        super().setUp()
        self.decide = self.patch('whatsapp_link.errands._decide_case')
        self.allowed = self.patch('whatsapp_link.errands._allowed_case', return_value=True)
        self.quote_decide = self.patch('whatsapp_link.errands._decide')

    def propose(self, phone=SUPPORT, details='pedido 48213, el 10 de diciembre, 12 dólares',
                text='Hola, cancelé el pedido 48213 y no me devolvieron los 12 dólares.', said=None):
        belt = self.belt()
        answer = errands.propose_case(
            belt, company={'name': 'Rapido Soporte', 'phone': f'+{phone}'},
            problem='No me devolvieron 12 dólares de un pedido cancelado; quiero el reembolso',
            details=details, text=text,
            own_words=said if said is not None else ['cancelé el pedido 48213 el 10 de diciembre y no me devolvieron '
                                                     'los 12 dólares'],
            shown_numbers=(phone,))
        return belt, answer

    def started(self, phone=SUPPORT):
        belt, answer = self.propose(phone=phone)
        self.assertTrue(answer['ok'], answer)
        done, text, extra = errands.confirmed(belt, belt.result.pending_action['data'], 'es')
        done, text, _extra = extra['deferred']()
        self.assertTrue(done, text)
        return WhatsAppErrand.objects.filter(kind='case').latest('pk')

    def target(self, errand):
        return self.targets(errand)[SUPPORT]

    # ── asking ────────────────────────────────────────────────────────────

    def test_code_asks_showing_the_company_the_problem_what_it_may_give_and_the_limits(self):
        belt, answer = self.propose()
        self.assertTrue(answer['ok'])
        question = belt.result.pending_action['question']
        for shown in ('Abro tu caso por WhatsApp con:', f'+{SUPPORT}', 'El problema:', 'Les puedo dar: pedido 48213',
                      'Hasta 15 mensajes en 14 días', 'te pregunto primero', 'No pago ni acepto nada por ti'):
            self.assertIn(shown, question)
        self.assertEqual(belt.result.pending_action['data']['kind'], 'case')
        self.assertFalse(WhatsAppErrand.objects.exists())

    def test_a_case_is_with_one_company(self):
        belt = self.belt()
        answer = errands.propose(belt, businesses=[{'name': 'A', 'phone': f'+{SUPPORT}'},
                                                   {'name': 'B', 'phone': f'+{OTHER}'}],
                                 goal='reembolso', share='', text='Hola', own_words=['hola'],
                                 shown_numbers=(SUPPORT, OTHER), kind='case')
        self.assertTrue(answer['_denied'])

    def test_a_password_code_or_card_never_goes_in_a_case(self):
        for details in ('mi contraseña es gato123', 'código de verificación 551234', 'tarjeta 4111 1111 1111 1111'):
            _belt, answer = self.propose(details=details, said=[details])
            self.assertTrue(answer.get('_denied'), details)

    def test_an_order_number_is_not_taken_for_a_card(self):
        self.assertFalse(errands._secret('pedido 113-1234567-1234568'))
        self.assertTrue(errands._secret('4111 1111 1111 1111'))

    # ── running ───────────────────────────────────────────────────────────

    def test_her_yes_writes_once_and_it_runs_for_days(self):
        errand = self.started()
        self.assertEqual((errand.kind, errand.allowance, errand.sent), ('case', 15, 1))
        self.assertGreater(errand.expires_at - timezone.now(), timedelta(days=13))
        self.assertEqual(WhatsAppDraft.objects.filter(errand=errand).count(), 1)

    def test_a_case_runs_beside_a_price_errand_and_neither_ends_the_other(self):
        case = self.started()
        quote_belt = self.belt()
        errands.propose(quote_belt, businesses=[{'name': 'Tour', 'phone': f'+{OTHER}'}], goal='Tour mañana',
                        share='', text='Hola, ¿precio del tour?', own_words=['tour mañana'], shown_numbers=(OTHER,))
        _d, _t, extra = errands.confirmed(quote_belt, quote_belt.result.pending_action['data'], 'es')
        extra['deferred']()
        case.refresh_from_db()
        self.assertEqual(case.status, WhatsAppErrand.Status.RUNNING)
        self.assertEqual(WhatsAppErrand.objects.filter(status='running').count(), 2)

    def test_a_second_case_with_the_same_company_is_refused(self):
        self.started()
        belt, _answer = self.propose()
        _d, _t, extra = errands.confirmed(belt, belt.result.pending_action['data'], 'es')
        done, text, _e = extra['deferred']()
        self.assertFalse(done)
        self.assertIn('Ya sigo un caso con', text)
        self.assertEqual(WhatsAppErrand.objects.count(), 1)

    def test_the_menu_is_answered_and_the_answer_comes_to_her_with_a_push(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Hola! Escribe 1 para pedidos, 2 para pagos', 'S1')
        self.decide.return_value = {'accion': 'enviar', 'mensaje': '1', 'resumen': 'Menú automático', 'pregunta': ''}
        errands.step(errand.pk, SUPPORT)
        self.deliver(errand)
        self.assertEqual(errand.sent, 2)
        self.reply(SUPPORT, 'Listo, reembolso aprobado, llega en 5 días hábiles', 'S2')
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '',
                                    'resumen': 'Aprobaron el reembolso de 12 dólares; llega en 5 días hábiles',
                                    'pregunta': ''}
        errands.step(errand.pk, SUPPORT)
        errand.refresh_from_db()
        self.assertEqual(errand.status, WhatsAppErrand.Status.DONE)
        body = self.thread()[-1].body
        self.assertIn(f'Respuesta de tu caso con Rapido Soporte (+{SUPPORT})', body)
        self.assertIn('«Aprobaron el reembolso de 12 dólares; llega en 5 días hábiles»', body)
        self.assertNotIn('¿Con cuál confirmo?', body)
        self.assertIn('Respondieron tu caso con Rapido Soporte.', [c.args[1] for c in self.pushes.call_args_list])

    def test_a_message_the_check_refuses_comes_to_her_instead(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, '¿Acepta un cupón de 15 en vez del reembolso?', 'S1')
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'Sí, acepto el cupón', 'resumen': 'Ofrecen cupón',
                                    'pregunta': ''}
        self.allowed.return_value = False
        errands.step(errand.pk, SUPPORT)
        self.assertEqual(self.target(errand)['state'], errands.OWNER)
        self.assertEqual(errand.sent, 1)

    def test_her_answer_may_carry_her_account_email_but_never_a_code(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, '¿Cuál es el correo de su cuenta?', 'S1')
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden el correo',
                                    'pregunta': '¿Cuál es el correo de tu cuenta?'}
        errands.step(errand.pk, SUPPORT)
        self.assertIn('Rapido Soporte (+573000000001) te pide', self.thread()[-1].body)
        refused = errands.answer(self.belt(), own_words=['mi clave es gato123'], history=self.thread())
        self.assertFalse(refused['ok'])
        found = errands.answer(self.belt(), own_words=['ana.rojas@correo.example'], history=self.thread())
        self.assertTrue(found['ok'], found)
        self.assertIn('ana.rojas@correo.example', self.target(errand)['answers'][0])
        self.assertIn('sigo con tu caso', found['hecho'])

    # ── nobody answers ────────────────────────────────────────────────────

    def quiet(self, errand, hours):
        from whatsapp_link.models import WhatsAppInbox
        then = timezone.now() - timedelta(hours=hours)
        WhatsAppErrand.objects.filter(pk=errand.pk).update(updated_at=then, created_at=then - timedelta(minutes=5))
        # The chat ages with it: a follow-up two days on must still read what was said (past the 48-hour look).
        WhatsAppInbox.objects.filter(link=self.link).update(created_at=then)

    def test_a_quiet_case_writes_again_then_tells_her_nobody_answered(self):
        from django.core.cache import cache
        errand = self.started()
        self.deliver(errand)
        self.quiet(errand, 3)
        errands.sweep()
        self.tasks.errand_step.apply_async.assert_not_called()      # a few hours is not quiet for support
        for nudge in range(2):
            self.quiet(errand, 49)
            cache.delete(f'whatsapp-errand:nudge:{errand.pk}')
            self.tasks.errand_step.apply_async.reset_mock()
            errands.sweep()
            self.tasks.errand_step.apply_async.assert_called_once()
            self.assertEqual(self.tasks.errand_step.apply_async.call_args.args[1], {'nudge': True})
            self.decide.return_value = {'accion': 'enviar', 'mensaje': '¿Alguna novedad de mi caso?',
                                        'resumen': 'Sin respuesta', 'pregunta': ''}
            errands.step(errand.pk, SUPPORT, nudge=True)
            self.assertEqual(self.decide.call_args.args[5] > 0, True)   # told how long they have been quiet
            self.deliver(errand)
        self.assertEqual((errand.sent, self.target(errand)['nudges']), (3, 2))
        self.quiet(errand, 49)
        errands.sweep()
        errand.refresh_from_db()
        self.assertEqual((errand.status, errand.reason), (WhatsAppErrand.Status.DONE, 'quiet'))
        self.assertIn('No respondieron, aunque les volví a escribir.', self.thread()[-1].body)

    def test_a_nudge_never_answers_for_a_message_of_theirs_waiting_its_own_turn(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Lo revisamos', 'S1')
        self.decide.return_value = {'accion': 'enviar', 'mensaje': 'Hola?', 'resumen': '', 'pregunta': ''}
        errands.step(errand.pk, SUPPORT, nudge=True)
        errand.refresh_from_db()
        self.assertEqual(errand.sent, 1)
        self.decide.assert_not_called()
        self.assertEqual(WhatsAppDraft.objects.filter(errand=errand).count(), 1)

    def test_a_nudge_that_wants_to_close_only_waits(self):
        errand = self.started()
        self.deliver(errand)
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '', 'resumen': 'invento', 'pregunta': ''}
        errands.step(errand.pk, SUPPORT, nudge=True)
        errand.refresh_from_db()
        self.assertEqual(errand.status, WhatsAppErrand.Status.RUNNING)

    def test_her_own_message_takes_the_case_back(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Yo sigo, gracias', 'H1', from_me=True)
        errand.refresh_from_db()
        self.assertEqual(errand.status, WhatsAppErrand.Status.DONE)
        self.assertIn('Lo seguiste tú en WhatsApp.', self.thread()[-1].body)

    def test_the_company_s_number_takes_a_reply_card_while_the_case_runs(self):
        errand = self.started()
        WhatsAppErrand.objects.filter(pk=errand.pk).update(created_at=timezone.now() - timedelta(days=10))
        self.assertIn(SUPPORT, errands.recent_numbers(self.user))

    def test_tu_dia_knows_the_open_case_and_where_it_stands(self):
        from assistant import daily_brief
        errand = self.started()
        self.deliver(errand)
        self.assertEqual(daily_brief._open_cases(self.link, None),
                         [{'empresa': 'Rapido Soporte', 'por': 'WhatsApp', 'estado': 'esperando su respuesta'}])
        errands.finish(errand.pk, 'time')
        self.assertEqual(daily_brief._open_cases(self.link, None), [])

    def test_a_code_they_ask_for_is_never_passed_on_even_bare(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Compártenos el código que te enviamos por SMS', 'S1')
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden un código',
                                    'pregunta': 'Te piden el código que te llegó por SMS'}
        errands.step(errand.pk, SUPPORT)
        refused = errands.answer(self.belt(), own_words=['482913'], history=self.thread())
        self.assertFalse(refused['ok'])
        self.assertFalse(self.target(errand).get('answers'))

    def test_a_failed_turn_marks_nothing_read_and_tries_again(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Aprobamos el reembolso', 'S1')
        self.decide.return_value = {}
        errands.step(errand.pk, SUPPORT)
        self.assertFalse(self.target(errand).get('seen'))
        self.decide.return_value = {'accion': 'resultado', 'mensaje': '', 'resumen': 'Aprobaron el reembolso',
                                    'pregunta': ''}
        errands.step(errand.pk, SUPPORT)
        errand.refresh_from_db()
        self.assertEqual(errand.status, WhatsAppErrand.Status.DONE)

    def test_a_follow_up_that_waits_is_not_counted(self):
        errand = self.started()
        self.deliver(errand)
        self.decide.return_value = {'accion': 'esperar', 'mensaje': '', 'resumen': '', 'pregunta': ''}
        errands.step(errand.pk, SUPPORT, nudge=True)
        self.assertFalse(self.target(errand).get('nudges'))

    def test_a_case_waiting_for_her_never_takes_an_errands_sweep_place(self):
        errand = self.started()
        self.deliver(errand)
        WhatsAppErrand.objects.filter(pk=errand.pk).update(updated_at=timezone.now() - timedelta(hours=3))
        with mock.patch.object(errands, '_nudge_or_close') as nudge, \
                mock.patch.object(errands, '_tell') as tell:
            errands.sweep()
        nudge.assert_not_called()      # 3 quiet hours: a quote errand would be told, a case keeps waiting
        tell.assert_not_called()
        errand.refresh_from_db()
        self.assertEqual(errand.status, WhatsAppErrand.Status.RUNNING)

    def test_a_follow_up_with_their_message_unread_hands_it_a_normal_turn(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Aprobamos el reembolso', 'S1')
        with mock.patch.object(errands, '_queue_step') as queued:
            errands.step(errand.pk, SUPPORT, nudge=True)
        queued.assert_called_once()
        self.decide.assert_not_called()

    def test_ending_without_a_follow_up_never_says_it_wrote_again(self):
        errand = self.started()
        self.deliver(errand)
        errands.finish(errand.pk, 'time')
        self.assertIn('Todavía no respondieron.', self.thread()[-1].body)

    def test_after_a_code_question_she_may_still_refuse_or_ask_for_a_call(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, 'Compártenos el código que te enviamos por SMS', 'S1')
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden un código',
                                    'pregunta': 'Te piden el código que te llegó por SMS'}
        errands.step(errand.pk, SUPPORT)
        found = errands.answer(self.belt(), own_words=['diles que no comparto códigos, que me llamen'],
                               history=self.thread())
        self.assertTrue(found['ok'], found)

    def test_an_order_code_question_takes_her_order_code(self):
        errand = self.started()
        self.deliver(errand)
        self.reply(SUPPORT, '¿Cuál es el código de tu pedido?', 'S1')
        self.decide.return_value = {'accion': 'preguntar_a_ella', 'mensaje': '', 'resumen': 'Piden el pedido',
                                    'pregunta': 'Te piden el código de tu pedido'}
        errands.step(errand.pk, SUPPORT)
        found = errands.answer(self.belt(), own_words=['es el 48213'], history=self.thread())
        self.assertTrue(found['ok'], found)

    def test_a_code_spaced_out_or_spelled_is_still_a_code(self):
        question = 'Te piden el código que te llegó por SMS'
        for answer in ('482 913', '4 8 2 9 1 3', '482.913', 'cuatro ocho dos nueve uno tres'):
            self.assertTrue(errands._answers_secret(question, answer), answer)
        for answer in ('que me llamen al 0414-1234567', 'no comparto códigos'):
            self.assertFalse(errands._answers_secret(question, answer), answer)
        self.assertFalse(errands._answers_secret('Te piden el código de operación', 'OP12345'))
