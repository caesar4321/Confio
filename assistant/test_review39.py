"""Review 2026-12-10.

- «Tu día» told Pedro his 20.000 Bs question «quedó sin aclarar» and Famaya that this morning's reply had not said
  how to put money in: both had been answered. Confío IA's own replies went through the WhatsApp code filter (a
  security word and any digit), which nearly every reply trips («confirma», «clave», «BEP20», «C2P», «US$1»).
- Francisco got «Tu día» two minutes after his chat, telling him to top up his first dollars: he just had.
"""
from datetime import timedelta

from inbox.models import SupportMessage

from . import daily_brief
from .test_daily_brief import MORNING, BriefBase

ANSWER = ('Para recibir esos 20.000 Bs por Pago Móvil, entra a Recibir. Ahí eliges si pagas desde tu banco y '
          'confirmas con la referencia, o usas clave de pago (C2P).')


class ThreadBase(BriefBase):
    def setUp(self):
        super().setUp()
        self.link.delete()
        from inbox.schema import get_or_create_support_conversation
        from users.models import Account
        self.conversation = get_or_create_support_conversation(
            self.user, Account.objects.get(user=self.user, account_type='personal'), None)

    def write(self, sender, body, at):
        message = SupportMessage.objects.create(conversation=self.conversation, sender_type=sender,
                                                message_type='TEXT', body=body,
                                                metadata={'ai': True} if sender == 'AGENT' else {})
        SupportMessage.objects.filter(pk=message.pk).update(created_at=at)


class BriefSeesItsOwnAnswersTests(ThreadBase):
    def test_an_answer_with_a_security_word_and_a_number_is_seen(self):
        self.write('USER', 'Quiero recibir de venezuela un pago movil 20000 Bs', MORNING - timedelta(hours=10))
        self.write('AGENT', ANSWER, MORNING - timedelta(hours=10))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        self.assertEqual([w['texto'] for w in self.bundle()['tus_respuestas']], [ANSWER])

    def test_four_answers_even_when_older_ones_would_be_dropped(self):
        for i in range(6):
            self.write('AGENT', f'Respuesta {i}: confirma con tu huella los US$1{i}', MORNING - timedelta(hours=20 - i))
        self.write('USER', 'gracias', MORNING - timedelta(hours=10))
        daily_brief.send(self.user, MORNING)
        self.assertEqual([w['texto'][:11] for w in self.bundle()['tus_respuestas']],
                         ['Respuesta 2', 'Respuesta 3', 'Respuesta 4', 'Respuesta 5'])

    def test_a_persons_code_still_stays_out(self):
        self.write('USER', 'mi clave es Perro.12', MORNING - timedelta(hours=10))
        self.write('USER', 'quiero pagar el alquiler', MORNING - timedelta(hours=9))
        daily_brief.send(self.user, MORNING)
        self.assertEqual([w['texto'] for w in self.bundle()['sus_palabras']], ['quiero pagar el alquiler'])


class NoBriefMidConversationTests(ThreadBase):
    def test_not_within_the_hour_after_they_wrote(self):
        self.write('USER', 'Quiero recargar mis primeros dólares', MORNING - timedelta(minutes=2))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'later')
        self.model.assert_not_called()
        # A later hour of their morning still has it.
        self.assertEqual(daily_brief.send(self.user, MORNING + timedelta(hours=1)), 'sent')

    def test_in_their_last_morning_hour_it_gives_the_day_to_gmail(self):
        last = MORNING + timedelta(hours=1)  # 10:00 in La Paz
        self.write('USER', 'hola', last - timedelta(minutes=5))
        self.assertEqual(daily_brief.send(self.user, last), 'later')
        self.assertTrue(daily_brief.cache.get(daily_brief._gave_up_key(self.user.pk, last.date())))

    def test_an_answer_alone_does_not_hold_it(self):
        self.write('USER', 'Quiero recargar', MORNING - timedelta(hours=3))
        self.write('AGENT', 'Te dejo el formulario', MORNING - timedelta(minutes=2))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
