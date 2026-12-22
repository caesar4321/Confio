"""Review 2026-12-12.

- «Tu día» told Rolando his USDT-from-Takenos question had no answer: it was answered twice. The brief read his
  last 10 messages but only Confío IA's last 4 bubbles, and one answer is two or three bubbles.
- Jefferson's first message was his name; Confío IA offered to take it as its own name.
- "¿Argentina tiene CVU?" got "las transferencias a un CVU están en pausa": that line is paying another person;
  topping up (CVU, alias, QR) and withdrawing to one's own CVU work.
"""
from datetime import timedelta

from django.test import SimpleTestCase

from . import daily_brief
from .test_daily_brief import MORNING
from .test_review39 import ThreadBase


class BriefSeesEveryAnswerTests(ThreadBase):
    def test_an_answer_older_than_the_last_four_bubbles_is_seen(self):
        start = MORNING - timedelta(hours=20)
        self.write('USER', '¿Puedo enviar USDT desde Takenos?', start)
        self.write('AGENT', 'Sí, si Takenos deja enviar USDT por BNB Smart Chain (BEP20).', start + timedelta(minutes=1))
        for i in range(6):
            at = start + timedelta(minutes=10 + i * 5)
            self.write('USER', f'otra pregunta {i}', at)
            self.write('AGENT', f'Respuesta {i}a', at + timedelta(minutes=1))
            self.write('AGENT', f'Respuesta {i}b', at + timedelta(minutes=1, seconds=5))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')
        said = [w['texto'] for w in self.bundle()['tus_respuestas']]
        self.assertIn('Sí, si Takenos deja enviar USDT por BNB Smart Chain (BEP20).', said)
        self.assertEqual(said[-1], 'Respuesta 5b')

    def test_ten_questions_answered_in_three_bubbles_each_all_fit(self):
        start = MORNING - timedelta(hours=20)
        for i in range(10):
            at = start + timedelta(minutes=i * 5)
            self.write('USER', f'pregunta {i}', at)
            for part in 'abc':
                self.write('AGENT', f'Respuesta {i}{part}', at + timedelta(minutes=1, seconds='abc'.index(part)))
        daily_brief.send(self.user, MORNING)
        said = [w['texto'] for w in self.bundle()['tus_respuestas']]
        self.assertEqual(said[0], 'Respuesta 0a')
        self.assertEqual(len(said), 30)

    def test_replies_before_her_words_are_not_all_of_the_brief(self):
        start = MORNING - timedelta(hours=20)
        for i in range(8):
            self.write('USER', f'pregunta {i}', start + timedelta(minutes=i * 5))
            self.write('AGENT', f'Respuesta {i}', start + timedelta(minutes=i * 5 + 1))
        # Twelve user words: the oldest two (and their replies) fall outside her window.
        for i in range(4):
            self.write('USER', f'más {i}', start + timedelta(hours=1, minutes=i))
        daily_brief.send(self.user, MORNING)
        said = [w['texto'] for w in self.bundle()['tus_respuestas']]
        self.assertEqual(said, [f'Respuesta {i}' for i in range(2, 8)])


class PromptLinesTests(SimpleTestCase):
    def test_a_bare_name_is_an_introduction(self):
        from . import prompts
        text = open(prompts.__file__, encoding='utf-8').read()
        self.assertIn('Si la persona se presenta, salúdala por su nombre', text)

    def test_argentina_top_up_and_withdrawal_lines(self):
        import os
        faq = open(os.path.join(os.path.dirname(__file__), 'faq.md'), encoding='utf-8').read()
        self.assertIn('para recargar, transferencia a un CVU o a un alias, o QR interoperable; para retirar, '
                      'transferencia a tu propio CVU o CBU', faq)
        self.assertNotIn('Argentina: transferencia (recargar y retirar); Khipu', faq)

    def test_pay_rails_keep_own_account_apart(self):
        from . import pay_rails
        self.assertIn('de otra persona', pay_rails.BY_KEY['ar_cvu'].name)
        src = open(pay_rails.__file__, encoding='utf-8').read()
        self.assertIn('nunca digas que está en pausa porque una de estas líneas lo esté', src)
