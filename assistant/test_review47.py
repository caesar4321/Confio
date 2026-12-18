"""Review 2026-12-17.

- The team told Joseph his 110 BRL Pix payment was bounced back to the sender. «Tu día» that afternoon told him the
  sender should check whether it would be returned: the team's message reached the brief as one more Confío IA
  reply, and the model mixed it with older ones.
"""
from datetime import timedelta

from django.test import SimpleTestCase

from inbox.models import SupportMessage

from . import daily_brief
from .test_daily_brief import MORNING
from .test_review39 import ThreadBase

NOTICE = 'Tu pago de 110 BRL fue devuelto a quien lo envió.'


class TeamNoticeIsMarkedTests(ThreadBase):
    def notice(self, body, at, metadata):
        message = SupportMessage.objects.create(conversation=self.conversation, sender_type='AGENT',
                                                message_type='TEXT', body=body, metadata=metadata)
        SupportMessage.objects.filter(pk=message.pk).update(created_at=at)

    def test_the_teams_notice_is_marked_and_confio_ias_replies_are_not(self):
        start = MORNING - timedelta(hours=20)
        self.write('USER', '¿Llegó mi pago de 110 BRL?', start)
        self.write('AGENT', 'Pídele a quien lo envió que consulte con su banco si se devuelve.', start + timedelta(minutes=1))
        self.notice(NOTICE, start + timedelta(hours=2), {'notice': 'joseph-pix-closed-2026-12-17'})
        self.write('USER', '¿Por qué cerraron mi cuenta?', start + timedelta(hours=3))
        self.write('AGENT', 'Lo decidió el banco del socio.', start + timedelta(hours=3, minutes=1))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        replies = self.bundle()['tus_respuestas']
        marked = [w['texto'] for w in replies if w.get('del_equipo')]
        self.assertEqual(marked, [NOTICE])
        self.assertEqual(len(replies), 3)

    def test_a_staff_reply_is_the_teams_too(self):
        start = MORNING - timedelta(hours=20)
        self.write('USER', '¿Llegó mi pago?', start)
        message = SupportMessage.objects.create(conversation=self.conversation, sender_type='AGENT',
                                                message_type='TEXT', body='Lo revisé: fue devuelto.', metadata={},
                                                sender_user=self.user)
        SupportMessage.objects.filter(pk=message.pk).update(created_at=start + timedelta(minutes=5))
        daily_brief.send(self.user, MORNING)
        marked = [w['texto'] for w in self.bundle()['tus_respuestas'] if w.get('del_equipo')]
        self.assertEqual(marked, ['Lo revisé: fue devuelto.'])

    def test_marked_among_many_replies_since_her_oldest_word(self):
        start = MORNING - timedelta(hours=20)
        for i in range(6):
            at = start + timedelta(minutes=i * 10)
            self.write('USER', f'pregunta {i}', at)
            self.write('AGENT', f'Respuesta {i}', at + timedelta(minutes=1))
            if i == 2:
                self.notice(NOTICE, at + timedelta(minutes=2), {'notice': 'team-tag'})
        daily_brief.send(self.user, MORNING)
        replies = self.bundle()['tus_respuestas']
        self.assertEqual(len(replies), 7)
        self.assertEqual([w['texto'] for w in replies if w.get('del_equipo')], [NOTICE])

    def test_confio_ias_own_notices_are_not_the_teams(self):
        start = MORNING - timedelta(hours=20)
        self.write('USER', 'hola', start)
        self.notice('Respuesta con aviso', start + timedelta(minutes=1), {'notice': 'x', 'ai': True})
        self.notice('Respuesta vacía', start + timedelta(minutes=2), {'notice': '', 'ai': True})
        daily_brief.send(self.user, MORNING)
        self.assertFalse(any(w.get('del_equipo') for w in self.bundle()['tus_respuestas']))


class TeamNoticeWholeTests(ThreadBase):
    notice = TeamNoticeIsMarkedTests.notice

    def test_the_teams_message_is_not_cut_at_a_replys_length(self):
        start = MORNING - timedelta(hours=20)
        self.write('USER', '¿Llegó mi pago?', start)
        long_notice = 'Hola. ' + 'Tu cuenta Pix fue cerrada por el banco del socio. ' * 6 + 'El pago fue devuelto.'
        self.notice(long_notice, start + timedelta(minutes=1), {'notice': 'team-tag'})
        self.write('AGENT', 'Respuesta ' * 40, start + timedelta(minutes=2))
        daily_brief.send(self.user, MORNING)
        replies = self.bundle()['tus_respuestas']
        team = [w['texto'] for w in replies if w.get('del_equipo')]
        self.assertTrue(team[0].endswith('El pago fue devuelto.'))
        self.assertLessEqual(max(len(w['texto']) for w in replies if not w.get('del_equipo')), 300)


class PromptTests(SimpleTestCase):
    def test_the_team_prevails(self):
        self.assertIn('"del_equipo" la escribió el equipo de Confío', daily_brief.INSTRUCTIONS)
        self.assertIn('nunca la contradigas', daily_brief.INSTRUCTIONS)
        self.assertIn('Solo un movimiento de "lo_que_hizo" posterior a ella vale más', daily_brief.INSTRUCTIONS)
