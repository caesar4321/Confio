"""Review 2026-12-20.

- A person asked «cuántos USDT son 1000Reales, y cuántos USDT son 1000 Bolivianos»: both quotes were refused as
  "written in dollars", from the «USDT» two words before the number, though its currency came right after it.
- The same person asked for the real's last five years; the search query listed «2021 2022 2023 2024 2025 2026», read as a phone
  number and refused, and Confío IA answered from memory.
- The team asked them to confirm a bank account at 12:06; «Tu día» at 12:12 retold it as «según el equipo de Confío».
"""
from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from inbox.models import SupportMessage

from . import daily_brief, market, ramp_quotes, topup_limits
from .test_daily_brief import MORNING
from .test_review39 import ThreadBase


class CurrencyAtTheNumberTests(SimpleTestCase):
    def how(self, said, amount=1000, fiat='BOB'):
        return topup_limits._written([said], Decimal(str(amount)), fiat)

    def test_a_local_currency_at_the_number_wins_over_a_dollar_word_near_it(self):
        self.assertEqual(self.how('Ok cuantos USDT son 1000Reales, y cuántos USDT son 1000 Bolivianos'), 'local')
        self.assertEqual(self.how('cuantos USDT son 1000Reales', fiat='BRL'), 'local')
        self.assertEqual(self.how('pesos 1000 dólares', fiat='MXN'), 'dollars')
        self.assertEqual(self.how('el precio real 1000 usd', fiat='BRL'), 'dollars')
        self.assertEqual(self.how('cuántos dólares son 1000 bolivianos'), 'local')
        self.assertEqual(self.how('cuantos usd me dan por bs 1000'), 'local')
        self.assertEqual(self.how('recargo 500bs', 500), 'local')

    def test_dollars_stay_dollars(self):
        for said in ('recarga 1000 USDT', 'recarga 1000 dólares', 'recarga US$ 1000', 'cuantos bolivianos son 1000 usdt',
                     'recarga 1000usd',
                     # A dollar mark at the number beats a local word on its other side.
                     'recarga us$1000 bs', 'recarga 1000usd bs', 'recarga us$ 1000 bs', '$us 1000 bs 6960',
                     'recarga en bolivianos 1000 dólares', 'cuanto es en bs 1000 usd', 'ves, 1000 dolares',
                     'el sol 1000 dolares'):
            self.assertEqual(self.how(said), 'dollars', said)

    def test_the_quote_is_no_longer_refused(self):
        said = ['Ok  cuantos USDT son 1000Reales, y cuántos USDT son 1000 Bolivianos']
        self.assertEqual(ramp_quotes._wrong_unit(said, 'recargar', Decimal('1000'), 'BRL'), '')
        self.assertEqual(ramp_quotes._wrong_unit(said, 'recargar', Decimal('1000'), 'BOB'), '')
        self.assertNotEqual(ramp_quotes._wrong_unit(['recarga 1000 USDT'], 'recargar', Decimal('1000'), 'BOB'), '')


class YearsAreNotAPhoneTests(SimpleTestCase):
    def test_a_run_of_years_is_searched(self):
        for query in ('tipo de cambio dolar real historico 2021 2022 2023 2024 2025 2026',
                      'inflación Bolivia 2021-2026', '1999 2000 2001 eventos', 'noticias 2025-12-19'):
            self.assertIsNotNone(market.clean_web_query(query), query)

    def test_phones_and_accounts_still_stay_out(self):
        for query in ('llama al 7012 3456', '+591 7012 3456', 'tel 2020 1234', '7012 2021 2022', 'cuenta 4100123456',
                      '+2021 2022 2023', '20212022'):
            self.assertIsNone(market.clean_web_query(query), query)


class FreshTeamMessageTests(ThreadBase):
    NOTE = '¿Nos confirmas tu número de cuenta?'

    def notice(self, at):
        message = SupportMessage.objects.create(conversation=self.conversation, sender_type='AGENT',
                                                message_type='TEXT', body=self.NOTE,
                                                metadata={'notice': 'bo-account-check'})
        SupportMessage.objects.filter(pk=message.pk).update(created_at=at)

    def team_words(self, mark='del_equipo'):
        return [w['texto'] for w in self.bundle().get('tus_respuestas', []) if w.get(mark)]

    def test_an_unanswered_team_message_of_the_last_day_is_marked_already_in_the_thread(self):
        self.write('USER', '¿Ya fue transferido el dinero a mi cuenta?', MORNING - timedelta(hours=12))
        self.write('AGENT', 'Todavía no: tu retiro sigue en proceso.', MORNING - timedelta(hours=12) + timedelta(minutes=1))
        self.notice(MORNING - timedelta(minutes=6))
        daily_brief.send(self.user, MORNING)
        # Kept, so the older «en proceso» never outweighs it, and marked so it is not retold.
        self.assertEqual(self.team_words(), [self.NOTE])
        self.assertEqual(self.team_words('ya_en_el_hilo'), [self.NOTE])

    def test_once_she_answered_it_is_not_marked(self):
        self.write('USER', '¿Ya fue transferido?', MORNING - timedelta(hours=12))
        self.notice(MORNING - timedelta(hours=3))
        self.write('USER', 'Es 4100123456', MORNING - timedelta(hours=2))
        self.write('AGENT', 'Gracias, lo revisamos.', MORNING - timedelta(hours=2) + timedelta(minutes=1))
        daily_brief.send(self.user, MORNING)
        self.assertEqual(self.team_words(), [self.NOTE])
        self.assertEqual(self.team_words('ya_en_el_hilo'), [])

    def test_a_team_message_older_than_a_day_is_not_marked(self):
        self.write('USER', '¿Ya fue transferido?', MORNING - timedelta(hours=40))
        self.notice(MORNING - timedelta(hours=30))
        daily_brief.send(self.user, MORNING)
        self.assertEqual(self.team_words('ya_en_el_hilo'), [])


class PromptTests(SimpleTestCase):
    def test_a_message_already_in_the_thread_is_not_retold(self):
        self.assertIn('"ya_en_el_hilo"', daily_brief.INSTRUCTIONS)
        self.assertIn('no lo repitas', daily_brief.INSTRUCTIONS)
