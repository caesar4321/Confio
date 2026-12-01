"""Review of 2026-12-01: forms and cards promised «aquí abajo» in another word order (Carlos, Peru), and TikTok's
"someone sent you a message" mails turned into "¿Le respondo?"."""
import json
from datetime import date, datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from .engine import _CARD_PROMISE, _FORM_PROMISE


class PromiseWordOrderTests(SimpleTestCase):
    def test_amount_below_in_either_order(self):
        for said in ('Puedes probar el monto en soles aquí abajo para verlo al instante.',
                     'Prueba ingresando un monto en soles aquí abajo y la app te mostrará cuánto recibes.',
                     'Si quieres probar con 100 soles, puedes escribir el monto aquí abajo.'):
            self.assertTrue(_FORM_PROMISE.search(said), said)
        for said in ('El monto mínimo es de 100 soles.', 'Revisa el monto en tu banco antes de pagar.'):
            self.assertFalse(_FORM_PROMISE.search(said), said)

    def test_both_options_below_is_a_card_promise(self):
        self.assertTrue(_CARD_PROMISE.search('Te dejo ambas opciones aquí abajo para que toques la que prefieras.'))
        self.assertFalse(_CARD_PROMISE.search('Te dejo ambas opciones explicadas: recargar o recibir USDT.'))
        self.assertFalse(_CARD_PROMISE.search('No te dejo opciones aquí: primero verifica tu identidad.'))


class SocialNoticeTests(SimpleTestCase):
    def mail(self, sender):
        from .gmail.text import Mail
        return Mail(id='m1', thread_id='t1', headers={'from': sender, 'subject': 'marichu te envió un mensaje'},
                    body='marichu te envió un mensaje. Ábrelo en TikTok.', sent_at=datetime(2026, 12, 1, tzinfo=timezone.utc))

    def detect(self, sender, kind='reply'):
        from .gmail import reader
        answer = json.dumps({'kind': kind, 'due_date': None, 'amount': None, 'currency': None, 'summary': 'Mensaje'})
        with patch('assistant.gmail.reader._ask', return_value=answer):
            return reader.detect(self.mail(sender), date(2026, 12, 1))

    def test_a_social_networks_notice_is_never_a_reply_to_make(self):
        for sender in ('TikTok <no-reply@account.tiktok.com>', 'Instagram <security@mail.instagram.com>',
                       'Facebook <notification@facebookmail.com>'):
            self.assertIsNone(self.detect(sender), sender)

    def test_a_person_or_another_kind_still_counts(self):
        self.assertEqual(self.detect('Ana <ana@gmail.com>')['kind'], 'reply')
        self.assertEqual(self.detect('TikTok <billing@tiktok.com>', kind='payment')['kind'], 'payment')
        self.assertEqual(self.detect('Fake <x@nottiktok.com>')['kind'], 'reply')
