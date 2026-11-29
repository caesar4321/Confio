"""Review of 2026-11-28: the first-chat guide was Spanish only; a Brazilian tapped «¿Qué es Confío?» and
was answered in Spanish."""
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from . import guide, suggestions
from .engine import Viewer


def viewer():
    return Viewer(user=SimpleNamespace(pk=1), account=None, account_type='personal', business_id=None,
                  is_business_owner=False, tz=ZoneInfo('UTC'))


class GuidePortugueseTests(SimpleTestCase):
    def test_every_guide_text_and_chip_has_portuguese(self):
        texts = set()
        for step in guide.STEPS.values():
            texts.add(step.text)
            texts |= {c.label for c in step.chips}
        texts |= {c.label for c in guide.INVEST_OPTIONS.values()}
        texts |= set(guide.CHAT_ASKS.values())
        texts |= {label for _key, label in suggestions.GUIDE_ANSWERS}
        texts |= set(suggestions.GUIDE_ANSWERS_SHORT.values()) | {guide.LATER}
        from . import rails
        entries = [v for v in vars(rails).values() if isinstance(v, rails.TopupEntry)]
        for value in vars(rails).values():
            if isinstance(value, dict):
                entries += [v for v in value.values() if isinstance(v, rails.TopupEntry)]
        self.assertTrue(entries)
        texts |= {e.chip for e in entries}
        self.assertEqual(sorted(texts - set(guide.PORTUGUESE)), [])

    def test_a_step_in_portuguese_keeps_kinds_answers_and_walks(self):
        step = guide.STEPS['opening_words']
        out = guide._in_portuguese(step)
        self.assertEqual(out.text, 'Me conta com suas palavras: para que você gostaria de usar o Confío?')
        self.assertEqual([c.label for c in out.chips][:2], ['O que é o Confío?', 'O que posso fazer aqui?'])
        self.assertEqual([(c.kind, c.answer) for c in out.chips], [(c.kind, c.answer) for c in step.chips])
        walk = guide.STEPS['send']
        self.assertEqual(guide._in_portuguese(walk).chips[0].trail, walk.chips[0].trail)

    def test_a_tapped_guide_chip_is_not_the_persons_language(self):
        own = [suggestions._norm('¿Qué es Confío?'), suggestions._norm('Futebol com probabilidade de 40 por cento')]
        with patch('assistant.suggestions._own_messages', return_value=own):
            self.assertEqual(suggestions.person_language(viewer(), 'BR'), 'pt')
        with patch('assistant.suggestions._own_messages', return_value=[suggestions._norm('¿Qué es Confío?')]):
            self.assertEqual(suggestions.person_language(viewer(), 'BR'), 'pt')  # only a tap: where they live
            self.assertEqual(suggestions.person_language(viewer(), 'AR'), 'es')

    def test_portuguese_promises_never_pass_as_the_guides_line(self):
        for said in ('Comece com dez reais e ganhe rendimento.', 'É grátis e sem taxa.', 'Lucro garantido.'):
            self.assertIsNone(guide._usable_text(said, 'Você já pode recarregar.'), said)
        self.assertEqual(guide._usable_text('Você já pode recarregar aqui.', 'Você já pode recarregar.'),
                         'Você já pode recarregar aqui.')


class TappedPortugueseTests(SimpleTestCase):
    def test_a_portuguese_guide_answer_is_a_tap(self):
        from .engine import is_tapped_text
        self.assertTrue(is_tapped_text('Enviar ou receber dinheiro da minha família'))
        self.assertTrue(is_tapped_text('Enviar o recibir dinero de mi familia'))
        self.assertFalse(is_tapped_text('Quero recarregar'))  # a request, never ignored as a tap


class AccountDeletionFaqTests(SimpleTestCase):
    """2026-11-29: a "Confirmado" in the chat was taken as a deletion request. Deletion goes by email with an
    identity check (Eliminación de Datos 1.2.3), never from a chat message."""

    def test_deletion_is_by_email_and_never_confirmed_in_the_chat(self):
        from pathlib import Path
        faq = (Path(__file__).resolve().parent / 'faq.md').read_text()
        line = next(l for l in faq.splitlines() if l.startswith('- Eliminar la cuenta'))
        self.assertIn('privacy@confio.lat', line)
        self.assertIn('Solicitud de Eliminación de Datos', line)
        self.assertIn('No le pidas que lo confirme aquí', line)
        self.assertNotIn('quedó escrito en este chat, sin', line)
