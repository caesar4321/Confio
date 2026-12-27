from datetime import timedelta
from django.test import SimpleTestCase
from django.utils import timezone

from whatsapp_link import checkout, errands, service
from whatsapp_link.models import WhatsAppDraft, WhatsAppErrand
from . import test_errands as fixtures

PHONE = '525500000001'
URL = 'https://mpago.la/Abcd12'
CARD = '4111 1111 1111 1111'


class Options(SimpleTestCase):
    def test_routes(self):
        self.assertEqual(checkout.inspect([URL])['provider'], 'Mercado Pago')
        self.assertEqual(checkout.inspect(['https://pago.clip.mx/12345678-1234-1234-1234-123456789012'])['provider'], 'Clip')
        for url in ['http://mpago.la/Abcd12', 'https://mpago.la.evil.test/Abcd12',
                    'https://mpago.la@evil.test/Abcd12', URL+'?url=bad', 'https://other.test/']:
            self.assertFalse(checkout.inspect([url])['url'])
        self.assertFalse(checkout.inspect([URL, URL+'x'])['url'])
        self.assertFalse(checkout.inspect(['No aceptamos efectivo'])['cash'])
        self.assertFalse(checkout.inspect(['CLABE 032180000118359710'])['clabe'])
        self.assertTrue(checkout.inspect(['CLABE: 032180000118359719'])['clabe'])
        self.assertNotIn('4111', checkout.scrub(CARD))

    def test_switches(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        belt = SimpleNamespace(viewer=SimpleNamespace())
        for phone, key, word in [('59171234567', 'bo_qr', 'QR'), ('584121234567', 'pagomovil', 'Pago Móvil'),
                                 ('5511991234567', 'pix_key', 'chave Pix'), ('573111234567', 'breb_key', 'Bre-B'),
                                 ('5491112345678', 'ar_cvu', 'CBU'), (PHONE, 'spei', 'CLABE')]:
            with patch('assistant.pay_rails.state', side_effect=lambda r,*_: 'screen' if r.key == key else 'off'):
                targets = [{'phone': phone}]
                msg = checkout.opener('Hola', targets, [], 600, belt)
                self.assertIn(word, msg)
                self.assertEqual(targets[0]['rails'], [key])
                if key != 'spei':
                    self.assertNotIn('CLABE', msg)
            with patch('assistant.pay_rails.state', return_value='paused'):
                self.assertEqual(checkout.opener('Hola',[{'phone':phone}],[],600,belt), 'Hola')

    def test_scope(self):
        for number, words in [('51912345678', []), (PHONE, ['no preguntes por pagos'])]:
            self.assertEqual(checkout.opener('Hola', [{'phone':number}], words, 600), 'Hola')


class Merchant(fixtures.ErrandBase):
    belt = fixtures.ErrandTests.belt
    propose = fixtures.ErrandTests.propose
    deliver = fixtures.ErrandTests.deliver
    reply = fixtures.ErrandTests.reply

    def receive(self, text, owner=False, retry=False):
        self.patch('assistant.pay_rails.state', return_value='on')
        belt, _ = self.propose(businesses=[{'name':'Tienda','phone':'+'+PHONE}], shown=[PHONE],
                               text='Hola, ¿cuánto cuesta el ramo?')
        pending = belt.result.pending_action
        self.assertIn(checkout.QUESTION, pending['question'])
        self.assertFalse(WhatsAppDraft.objects.exists())
        ok, _, _ = errands.confirmed(belt,pending['data'],'es')[2]['deferred']()
        self.assertTrue(ok)
        job = WhatsAppErrand.objects.get()
        self.deliver(job)
        self.reply(PHONE,text,'mx-01')
        decide = self.patch('whatsapp_link.errands._decide')
        decide.return_value = {'accion':'preguntar_a_ella' if owner else 'oferta_final',
                               'resumen':'MXN 250', 'pregunta':'¿Confirmas?', 'mensaje':''}
        self.patch('whatsapp_link.errands._allowed', return_value=True)
        errands.step(job.pk, PHONE)
        if retry:
            self.assertEqual(service._unseal(WhatsAppDraft.objects.get(status='sending').sealed)['body'], checkout.REQUEST)
            self.deliver(job)
            self.reply(PHONE, 'CLABE: 032180000118359719', 'mx-clabe', at=int(timezone.now().timestamp())+12)
            errands.step(job.pk, PHONE)
            self.assertEqual(WhatsAppDraft.objects.filter(errand=job).count(), 2)
        self.assertNotIn(URL, str(decide.call_args.args[2]))
        self.assertNotIn(CARD, str(decide.call_args.args[2]))
        action = next(a for m in self.thread() for a in m.metadata.get('actions',[]) if a['type']=='whatsapp_checkout')
        return action['target']

    def test_cash(self):
        token = self.receive('Solo efectivo, al recoger.', True)
        self.assertTrue(checkout.review(self.user, token)[-1]['cash'])
        result = checkout.draft(self.user, token,'reserve','dos lugares para mañana')
        self.assertEqual(WhatsAppDraft.objects.get(pk=result['id']).status, 'draft')
        with self.assertRaises(service.LinkRefused):
            checkout.draft(self.user,token,'order','otra')

    def test_one_retry(self):
        token = self.receive('Mi tarjeta: '+CARD, retry=True)
        self.assertEqual(checkout.review(self.user, token)[-1]['clabe'], '032180000118359719')

    def test_keep_existing(self):
        token = self.receive('Solo efectivo.')
        old = service.create_draft(self.user, phone='+'+PHONE, body='Hola')
        with self.assertRaises(service.LinkRefused):
            checkout.draft(self.user, token,'order','un ramo')
        self.assertTrue(WhatsAppDraft.objects.filter(pk=old['id']).exists())

    def test_card(self):
        token = self.receive('Mi tarjeta: '+CARD, owner=True)
        data = checkout.review(self.user, token)[-1]
        self.assertTrue(data['card'])
        self.assertFalse(data['clabe'])
        self.assertNotIn(CARD, str(data))
        result = checkout.draft(self.user, token,'details','')
        self.assertIn('CLABE', result['body'])

    def test_link(self):
        token = self.receive('Paga aquí '+URL)
        self.assertEqual(checkout.review(self.user,token)[-1]['url'],URL)
        with self.assertRaises(service.LinkRefused):
            checkout.draft(self.user,token,'order','un ramo')
        self.reply(PHONE,'Cambio de condiciones','mx-02',at=int(timezone.now().timestamp())+15)
        with self.assertRaises(service.LinkRefused):
            checkout.review(self.user,token)
        WhatsAppErrand.objects.update(created_at=timezone.now()-timedelta(days=2))
        with self.assertRaises(service.LinkRefused):
            checkout.review(self.user,token)
