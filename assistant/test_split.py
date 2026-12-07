"""A plain answer goes out as a few short messages; a value to copy alone (assistant/split.py)."""
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from inbox.models import SupportMessage
from users.models import Account, User

from . import service
from .engine import history_items
from .split import MAX_PIECES, pieces
from .tests import call_response, text_response


class PiecesTests(SimpleTestCase):
    def test_one_paragraph_stays_one_message(self):
        self.assertEqual(pieces('Sí, ya llegó. Lo tienes en tu saldo.'), ['Sí, ya llegó. Lo tienes en tu saldo.'])

    def test_blank_lines_make_the_messages(self):
        self.assertEqual(pieces('Ya llegó.\n\nLo convertí a dólares al cambio de hoy.'),
                         ['Ya llegó.', 'Lo convertí a dólares al cambio de hoy.'])

    def test_a_value_on_its_own_line_leaves_its_paragraph(self):
        self.assertEqual(pieces('Tu CLABE para recibir es esta:\n012180000118359719\nCompártela tal cual.'),
                         ['Tu CLABE para recibir es esta:', '012180000118359719', 'Compártela tal cual.'])

    def test_a_link_and_a_grouped_number_count_as_values(self):
        self.assertEqual(pieces('Ábrelo aquí:\nhttps://confio.lat/x?a=1'), ['Ábrelo aquí:', 'https://confio.lat/x?a=1'])
        self.assertEqual(pieces('Copia este:\n0121 8000 0118 3597'), ['Copia este:', '0121 8000 0118 3597'])

    def test_a_value_inside_a_sentence_is_never_cut(self):
        text = 'Tu CLABE 012180000118359719 ya está lista para recibir pesos.'
        self.assertEqual(pieces(text), [text])

    def test_a_list_stays_with_what_introduces_it(self):
        text = 'Tienes dos opciones:\n\n- Recargar con SPEI\n\n- Recibir de otra persona\n\nAmbas llegan en minutos.'
        self.assertEqual(pieces(text), ['Tienes dos opciones:\n- Recargar con SPEI\n- Recibir de otra persona',
                                        'Ambas llegan en minutos.'])

    def test_a_list_line_with_numbers_is_not_a_value(self):
        text = 'Pasos:\n1. Abre Recibir\n2. Toca CLABE'
        self.assertEqual(pieces(text), [text])

    def test_never_more_than_the_limit_and_values_stay_alone(self):
        text = '\n\n'.join(['Uno.', 'Dos.', '012180000118359719', 'Tres.', 'Cuatro.', 'Cinco.'])
        out = pieces(text)
        self.assertLessEqual(len(out), MAX_PIECES)
        self.assertIn('012180000118359719', out)
        self.assertEqual(out[0], 'Uno.')
        self.assertEqual('\n\n'.join(out).replace('\n\n', ' '), 'Uno. Dos. 012180000118359719 Tres. Cuatro. Cinco.')

    def test_words_ending_in_a_colon_go_with_what_they_introduce(self):
        self.assertEqual(pieces('Este es el plan:\n\nDía 1: centro.\n\nDía 2: valle.'),
                         ['Este es el plan:\nDía 1: centro.', 'Día 2: valle.'])

    def test_a_heading_with_a_colon_is_not_a_value(self):
        self.assertEqual(pieces('Paso1:\nabre la app'), ['Paso1:\nabre la app'])

    def test_a_wrapped_sentence_is_never_cut(self):
        for text in ('Tu saldo es\nUS$1.250,00\nen Confío Dollar+.', 'Llega el\n15/12/2026.',
                     'Tu número de pedido\n000-1234567-7654321\nya está guardado.'):
            self.assertEqual(pieces(text), [text])

    def test_amounts_dates_and_percentages_are_not_values(self):
        for text in ('Total:\nUS$12500,00\nhoy', 'Llega el:\n12/12/2026\npor la tarde', 'Subió:\n(+0,5%)\nhoy'):
            self.assertEqual(pieces(text), [text])

    def test_a_bold_intro_or_a_heading_goes_with_what_it_introduces(self):
        self.assertEqual(pieces('**Pasos:**\n\n1. Abre Recibir'), ['**Pasos:**\n1. Abre Recibir'])
        self.assertEqual(pieces('### Opciones\n\n- A'), ['### Opciones\n- A'])

    def test_a_link_inside_a_sentence_stays_and_loses_its_full_stop_when_alone(self):
        self.assertEqual(pieces('Entra a\nhttps://x.co\ny busca.'), ['Entra a\nhttps://x.co\ny busca.'])
        self.assertEqual(pieces('Aquí:\nhttps://confio.lat/ayuda.'), ['Aquí:', 'https://confio.lat/ayuda'])

    def test_a_value_loses_its_wrapping(self):
        self.assertEqual(pieces('Tu CLABE:\n`012180000118359719`'), ['Tu CLABE:', '012180000118359719'])

    def test_a_link_keeps_its_own_parenthesis(self):
        self.assertEqual(pieces('Mira:\nhttps://es.wikipedia.org/wiki/Bol%C3%ADvar_(moneda)'),
                         ['Mira:', 'https://es.wikipedia.org/wiki/Bol%C3%ADvar_(moneda)'])
        self.assertEqual(pieces('Mira:\nhttps://x.co/a).'), ['Mira:', 'https://x.co/a'])
        self.assertEqual(pieces('Mira:\n**https://x.co/a**.'), ['Mira:', 'https://x.co/a'])
        self.assertEqual(pieces('Tu CLABE es:\n"012345678901234567" .'), ['Tu CLABE es:', '012345678901234567'])
        self.assertEqual(pieces('Tu referencia:\n**ABC12345.**'), ['Tu referencia:', 'ABC12345'])

    def test_a_value_said_twice_in_one_answer_is_read_back_twice(self):
        from .engine import _once
        said = ['Paso 1:', 'https://x.co/a', 'Luego abre:', 'https://x.co/a']
        self.assertEqual(_once(said), said)
        self.assertEqual(_once(['Borré.', 'Borré.', 'Borré.']), ['Borré.'])

    def test_a_code_block_is_never_cut(self):
        text = 'Así:\n\n```\nuno\n\ndos\n```'
        self.assertEqual(pieces(text), [text])

    def test_empty(self):
        self.assertEqual(pieces(''), [])


@override_settings(OPENAI_API_KEY='test-key', CONFIO_ASSISTANT_MODEL='gpt-6-luna', CONFIO_ASSISTANT_SPLIT_MIN_APP_VERSION='')
class SavedPiecesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='sp', email='sp@example.com', password='x',
                                             firebase_uid='fb-sp', first_name='Ana')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.jwt = {'account_type': 'personal', 'account_index': 0, 'business_id': None}
        push = patch('assistant.service.send_support_staff_push')
        push.start()
        self.addCleanup(push.stop)

    def ask(self, body, **kwargs):
        return service.ask(self.user, self.account, None, self.jwt, body, **kwargs)

    def agent_rows(self):
        return list(SupportMessage.objects.filter(conversation__user=self.user, sender_type='AGENT').order_by('id'))

    @patch('assistant.engine._openai_post')
    def test_a_plain_answer_is_saved_as_its_pieces(self, post):
        post.return_value = text_response('Sí, ya llegó.\n\nTu CLABE es:\n012180000118359719')
        outcome = self.ask('¿llegó mi plata?')
        rows = self.agent_rows()
        self.assertEqual([r.body for r in rows], ['Sí, ya llegó.', 'Tu CLABE es:', '012180000118359719'])
        self.assertEqual(outcome.reply_message, rows[-1])
        self.assertEqual(outcome.lead_parts, rows[:-1])
        self.assertTrue(all(r.metadata.get('lead_part') for r in rows[:-1]))
        self.assertFalse(rows[-1].metadata.get('lead_part'))
        self.assertTrue(all(r.metadata.get('ai') for r in rows))

    @patch('assistant.engine._openai_post')
    def test_the_model_reads_its_pieces_back_as_one_answer(self, post):
        post.return_value = text_response('Sí, ya llegó.\n\nLo convertí a dólares.')
        self.ask('¿llegó mi plata?')
        items = history_items(SupportMessage.objects.filter(conversation__user=self.user).order_by('id'))
        self.assertEqual(items[-1], {'role': 'assistant', 'content': 'Sí, ya llegó.\n\nLo convertí a dólares.'})
        self.assertNotIn({'role': 'assistant', 'content': 'Sí, ya llegó.'}, items)

    @patch('assistant.engine._openai_post')
    def test_an_answer_with_a_chip_stays_one_message(self, post):
        post.side_effect = [call_response('navigate', '{"destination": "pay_qr"}'),
                            text_response('Te abrí Pagar.\n\nApunta la cámara al QR.')]
        outcome = self.ask('abre QR para pagar', screen='Home')
        rows = self.agent_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].body, 'Te abrí Pagar.\n\nApunta la cámara al QR.')
        self.assertEqual(outcome.lead_parts, [])

    @patch('assistant.engine._openai_post')
    @override_settings(CONFIO_ASSISTANT_SPLIT_REPLIES=False)
    def test_off_switch(self, post):
        post.return_value = text_response('Uno.\n\nDos.')
        self.ask('hola')
        self.assertEqual([r.body for r in self.agent_rows()], ['Uno.\n\nDos.'])

    @patch('assistant.engine._openai_post')
    @override_settings(CONFIO_ASSISTANT_SPLIT_MIN_APP_VERSION='5.6.0')
    def test_older_builds_get_one_message_when_a_floor_is_set(self, post):
        post.return_value = text_response('Uno.\n\nDos.')
        self.ask('hola', request_meta={'HTTP_X_CONFIO_VERSION': '5.5.9'})
        self.assertEqual([r.body for r in self.agent_rows()], ['Uno.\n\nDos.'])
        self.ask('hola', request_meta={'HTTP_X_CONFIO_VERSION': '5.6.0'})
        self.assertEqual([r.body for r in self.agent_rows()][1:], ['Uno.', 'Dos.'])

    @patch('assistant.engine._openai_post')
    def test_the_pieces_do_not_shorten_what_the_model_remembers(self, post):
        post.return_value = text_response('A.\n\nB.\n\nC.')
        for _ in range(3):
            self.ask('hola')
        history = service._recent(self.agent_rows()[0].conversation, 4)
        own = [m for m in history if not (m.metadata or {}).get('lead_part')]
        self.assertEqual(len(own), 4)
        self.assertEqual(len(history), 4 + 4)   # two answers' leading pieces come along

    @patch('assistant.engine._openai_post')
    def test_an_unlink_erases_every_piece_down_to_one_line(self, post):
        from whatsapp_link import chat as whatsapp_chat
        post.return_value = text_response('Uno.\n\nDos.')
        self.ask('hola')
        SupportMessage.objects.filter(conversation__user=self.user, sender_type='AGENT').update(
            metadata={'ai': True, 'actions': [], 'whatsapp_read': True})
        first = self.agent_rows()[0]
        SupportMessage.objects.filter(pk=first.pk).update(
            metadata={'ai': True, 'actions': [], 'whatsapp_read': True, 'lead_part': True})
        whatsapp_chat.erase(self.user)
        rows = self.agent_rows()
        self.assertEqual([r.body for r in rows], [whatsapp_chat.READ_ERASED] * 2)
        self.assertTrue(rows[0].metadata.get('lead_part'))   # still a piece: replayed as one answer
        self.assertEqual(history_items(rows)[-1]['content'].count(whatsapp_chat.READ_ERASED), 1)

    @patch('assistant.engine._openai_post')
    def test_a_gmail_disconnect_erases_every_piece_down_to_one_line(self, post):
        from assistant.gmail import chat as gmail_chat
        post.return_value = text_response('Uno.\n\nDos.')
        self.ask('hola')
        rows = self.agent_rows()
        SupportMessage.objects.filter(pk=rows[0].pk).update(
            metadata={'ai': True, 'actions': [], 'gmail_read': True, 'lead_part': True})
        SupportMessage.objects.filter(pk=rows[1].pk).update(metadata={'ai': True, 'actions': [], 'gmail_read': True})
        gmail_chat.erase(self.user.id)
        rows = self.agent_rows()
        self.assertEqual([r.body for r in rows], [gmail_chat.READ_ERASED] * 2)
        self.assertTrue(rows[0].metadata.get('lead_part'))


@override_settings(OPENAI_API_KEY='test-key', CONFIO_ASSISTANT_MODEL='gpt-6-luna', CONFIO_ASSISTANT_SPLIT_MIN_APP_VERSION='')
class ReviewFixTests(SavedPiecesTests.__base__):
    setUp = SavedPiecesTests.setUp
    ask = SavedPiecesTests.ask
    agent_rows = SavedPiecesTests.agent_rows

    @patch('assistant.engine._openai_post')
    def test_the_first_steps_card_gets_its_answer_whole(self, post):
        post.return_value = text_response('Uno.\n\nDos.')
        with patch('assistant.service.guide.reply_for_step', create=True):
            outcome = self.ask('hola', guide_step='topup')
        self.assertEqual(outcome.lead_parts, [])
        self.assertEqual(outcome.reply_message.body, 'Uno.\n\nDos.')

    def test_pieces_left_alone_keep_their_marks(self):
        from .engine import GMAIL_READ_PREFIX, _pieces_alone
        from . import context as context_rules
        self.assertEqual(_pieces_alone([('A', {'recalled': True})])['content'], context_rules.RECALLED_REPLY)
        self.assertTrue(_pieces_alone([('A', {'gmail_read': True})])['content'].startswith(GMAIL_READ_PREFIX))
        self.assertEqual(_pieces_alone([('A', {}), ('B', {})])['content'], 'A\n\nB')

    def test_an_unlink_mid_answer_returns_what_is_kept(self):
        from whatsapp_link import chat as whatsapp_chat
        from .engine import TurnResult
        result = TurnResult(reply='Juan te escribió a las 9.\n\nDijo que llega tarde.')
        result.whatsapp_read = 'grant-1'
        # Linked when the answer is marked, unlinked right after it is saved.
        with patch('assistant.service.run_turn', return_value=result), \
                patch('assistant.service._whatsapp_still_linked', side_effect=[True, False, False]):
            outcome = self.ask('¿qué dijo Juan?')
        said = [m.body for m in [*outcome.lead_parts, outcome.reply_message]]
        self.assertEqual(said, [whatsapp_chat.READ_ERASED] * 2)
        self.assertNotIn('Juan', ' '.join(r.body for r in self.agent_rows()))


class DefaultFloorTests(SimpleTestCase):
    def test_builds_before_the_re_read_keep_one_message(self):
        self.assertFalse(service._split_build({'HTTP_X_CONFIO_VERSION': '5.4.7'}))
        self.assertFalse(service._split_build({}))
        self.assertTrue(service._split_build({'HTTP_X_CONFIO_VERSION': '5.4.8'}))
