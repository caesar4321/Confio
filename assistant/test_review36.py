"""Review 2026-12-09.

- Joseph asked «¿Vas a leer mi chat de WhatsApp?» before linking and was told it is read only when he asks. Linked,
  every chat is read on its own to warn him of what matters, and 30 days of it are kept.
"""
from django.test import SimpleTestCase

from assistant.prompts import build_system_prompt


class WhatsAppReadingTests(SimpleTestCase):
    def test_the_prompt_says_linked_chats_are_read_without_asking(self):
        prompt = build_system_prompt(first_name='Joseph', account_label='personal', country=None, screen='Home',
                                     local_now='2026-12-09 07:30', destinations=[])
        self.assertIn('lees sin que te lo pida los mensajes de texto nuevos de sus chats individuales', prompt)
        self.assertIn('no estados ni canales', prompt)
        self.assertIn('sus grupos solo si ella te lo pidió', prompt)
        self.assertIn('lo único que envías por tu cuenta es una nota en su propio chat', prompt)
        self.assertIn('guardas sus chats de los últimos 30 días', prompt)
        self.assertIn('lo demás sale solo si ella toca Enviar, salvo un encargo que ella confirmó una vez', prompt)
        self.assertIn('al desconectarlo se borran sus chats guardados', prompt)
        self.assertIn('Nunca digas que solo los lees cuando te lo pide.', prompt)
