"""Review 2026-12-22: "Ya abrí la pantalla de recarga" with nothing opened; "the app is only in Spanish" said to a
person reading it in Portuguese; Gmail still offered after its linking closed; and "the team will write to you" said
to a person who had only answered the team's question."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from . import prompts, test_review32
from .engine import _CARD_PROMISE, PORTUGUESE_SCREENS, _screens_named, language_note, mailbox_note
from .test_review32 import HOME_CHAT, _belt


class JustOpenedTests(TestCase):
    opened = test_review32.ClaimedOpenTests.opened

    def test_ya_abri_la_pantalla_opens_it(self):
        self.assertEqual(self.opened('Ya abrí la pantalla de recarga. Como estás en Venezuela y ya tienes tu '
                                     'identidad verificada, solo elige Pago Móvil y sigue los pasos.'), ['top_up'])
        self.assertEqual(self.opened('Ya abrí la pantalla para retirar.'), ['withdraw'])
        self.assertEqual(self.opened('Listo, ya abrí la pantalla de Recibir.'), ['receive'])
        self.assertEqual(self.opened('¡Listo! Ya te abrí la sección de retiros.'), ['withdraw'])

    def test_an_earlier_or_doubtful_one_opens_nothing(self):
        for reply in ('Ya abrí la pantalla de recarga hace un momento.', 'Ya abrí la pantalla de recarga antes.',
                      'Ya abrí la pantalla de recarga ayer.', 'Ya abrí la pantalla de recarga de tu banco.',
                      'Te abro la pantalla de recarga y la de retiro.', 'Ya te abrí Invertir.', 'Todavía no abrí la pantalla de recarga.',
                      '¿Ya abrí la pantalla de recarga?', 'Tu saldo está bien. Ya abrí la pantalla de recarga.'):
            self.assertEqual(self.opened(reply), [], reply)


class ScreenLanguageTests(TestCase):
    def note(self, said, language):
        belt = _belt({**HOME_CHAT, **({'HTTP_X_CONFIO_LANGUAGE': language} if language else {})})
        belt.last_user_message = said
        return language_note(belt)

    def test_a_portuguese_app_is_named_in_portuguese_even_to_someone_writing_english(self):
        note = self.note('How can I enable biometrics on the app', 'pt')
        self.assertIn('contesta todo en inglés', note)
        self.assertIn('Seguridad = Segurança', note)

    def test_a_screen_said_by_its_portuguese_name_is_still_found(self):
        self.assertEqual(JustOpenedTests.opened(self, 'Te abro Investir.'), ['invest'])
        self.assertEqual(_screens_named('Toque em Receber no cartão abaixo'), {'receive'})
        self.assertTrue(_CARD_PROMISE.search('Te dejo aquí el acceso directo a Receber:'))

    def test_other_apps_get_no_screen_names(self):
        for language in ('es', ''):
            self.assertNotIn('Segurança', self.note('Hola, ¿cómo recargo?', language))

    def test_the_names_are_the_ones_the_app_draws(self):
        catalog = json.loads((Path(settings.BASE_DIR) / 'apps/src/i18n/pt-BR.json').read_text(encoding='utf-8'))
        for es, pt in PORTUGUESE_SCREENS.items():
            self.assertEqual(catalog['exact'].get(es), pt, es)


class PromptLinesTests(SimpleTestCase):
    def test_the_mailbox_is_told_only_to_who_has_it(self):
        self.assertIn('reenviar', mailbox_note(SimpleNamespace(confio_mail_ready=lambda: True)))
        self.assertEqual(mailbox_note(SimpleNamespace(confio_mail_ready=lambda: False)), '')

    def test_the_mailbox_space_is_the_servers_own_setting(self):
        belt = SimpleNamespace(confio_mail_ready=lambda: True, viewer=SimpleNamespace(user=object()))
        box = SimpleNamespace(used_bytes=1536 * 1024)
        with patch('agent_mail.addresses.usable', return_value=box):
            with self.settings(AGENT_MAIL_QUOTA_BYTES=100 * 1024 ** 3):
                self.assertIn('Su límite de espacio es 100 GB por persona', mailbox_note(belt))
                self.assertIn('Ahora usa 1,5 MB.', mailbox_note(belt))
            with self.settings(AGENT_MAIL_QUOTA_BYTES=int(2.5 * 1024 ** 3)):
                self.assertIn('Su límite de espacio es 2,5 GB por persona', mailbox_note(belt))
        # No address chosen yet: the limit, and nothing about use.
        with patch('agent_mail.addresses.usable', return_value=None):
            self.assertIn('100 GB', mailbox_note(belt))
            self.assertNotIn('Ahora usa', mailbox_note(belt))

    def test_the_chat_and_the_guide_name_gmails_buttons_alike(self):
        note = mailbox_note(SimpleNamespace(confio_mail_ready=lambda: True))
        guide = (Path(settings.BASE_DIR) / 'apps/src/assistant/mailbox/rules.ts').read_text(encoding='utf-8')
        for words in ('«Inhabilitar el reenvío»', '«Agregar una dirección de reenvío»', '«Dirección de reenvío no válida»',
                      '«Reenviar una copia de los mensajes entrantes a»', '«Guardar cambios»', '«Reenvío y correo POP/IMAP»',
                      'myaccount.google.com/security', '«Estás reenviando el correo electrónico a',
                      '«Buzones»', '«Reenviar correo»', '«Reenviar mi correo a»', 'ícono azul junto a la X', 'vence en 30 minutos'):
            self.assertIn(words, note)
            self.assertIn(words, guide)

    def test_gmail_is_not_offered_and_a_question_from_the_team_is_no_promise(self):
        text = Path(prompts.__file__).read_text(encoding='utf-8')
        self.assertIn('Gmail ya no se conecta a Confío IA', text)
        self.assertIn('no es una promesa de que le escribirá', text)
