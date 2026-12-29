from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import uuid

from django.core.signing import BadSignature
from django.test import TestCase
from django.utils import timezone

from inbox.models import SupportConversation, SupportMessage
from users.models import User, Account
from users.models_analytics import FunnelEvent, UserActivityDay
from whatsapp_link.classify import quiet_update
from .fio_review import context, deposit_stage, ledger_funnel
from .fio_help import pairing_tip
from .models import AssistantTurn
from .projects import apply


class Review(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='taller', email='t@example.org', firebase_uid='rev29')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)

    def test_credit_boundary(self):
        row = NS(provider='vexpay', direction='on_ramp', status='PROCESSING', final_amount=None, metadata={})
        for step in ['pending','converting','waiting_release','sending']:
            row.status_detail = 'onward_' + step
            item = {}
            deposit_stage(row, item)
            self.assertIn('Pago recibido', item['etapa'])
        row.status = 'COMPLETED'
        row.status_detail = 'delivered'
        item = dict(completada='today', llego_usd='10')
        deposit_stage(row, item)
        self.assertNotIn('completada', item)
        self.assertNotIn('llego_usd', item)
        row.final_amount = 10
        deposit_stage(row, item := {})
        self.assertIn('Abono confirmado', item['etapa'])
        row.status_detail = 'needs_review:reversed_after_payout'
        deposit_stage(row, item := {})
        self.assertEqual(item['estado'], 'en revisión')

    def test_filter(self):
        def msg(t):
            return dict(nuevo=True, de='contacto', texto=t)
        for t in ['Ok!', '70', 'Hola bien y tu', 'Oi']:
            self.assertTrue(quiet_update([msg(t)]))
        self.assertFalse(quiet_update([msg('Hola'),msg('¿Me ayudas con el pedido?')]))
        self.assertFalse(quiet_update([dict(nuevo=False, de='ella', texto='¿Cuánto?'), msg('70')]))
        self.assertFalse(quiet_update([msg('Urgente')]))

    @patch('whatsapp_link.classify._ask')
    def test_mixed_batch(self, ask):
        from whatsapp_link.classify import important
        ask.return_value = {'items':[{'i':0, 'kind':'urgent'}]}
        rows = [dict(chat='Test',conversation=[dict(nuevo=True,de='contacto',texto=t)])
                for t in ['Ok','Necesito ayuda ahora','70']]
        self.assertEqual(important(rows[:1]),[None])
        ask.assert_not_called()
        found = important(rows)
        self.assertEqual([v and v['kind'] for v in found],[None,'urgent',None])
        ask.return_value = {'items':[{'i':0, 'kind':'payment','replies':['Sí']}]}
        rows[1]['conversation'][0]['texto'] = 'Me empresta 100 aí'
        result = important(rows)[1]
        self.assertEqual(result['kind'], 'reply')
        self.assertFalse(result['replies'])

    def test_pairing(self):
        for stage in ['code_asked','open_failed','failed','code_asked','code_copied','failed']:
            FunnelEvent.objects.create(user=self.user,event_name='whatsapp_link_funnel',
                                       properties={'stage':stage,'reason':'timeout'})
        tip = pairing_tip(NS(user_id=self.user.pk))
        self.assertIn('varios', tip)
        self.assertIn('copiaste', tip)
        self.assertNotIn('a mano', tip)

    def test_context(self):
        viewer = NS(user=self.user, account_type='personal', request_meta={'HTTP_X_FIO_PROJECTS':'1'})
        from .fio_review import driving_warning
        self.assertTrue(driving_warning('Mira la pantalla', 'es').startswith('Estaciona'))
        self.assertIn('estacionar', context(viewer,'Cuando conduzco con Android Auto'))
        from datetime import date
        UserActivityDay.objects.create(user=self.user, day=date(2026,11,1),first_seen_at=timezone.now())
        with patch('django.utils.timezone.localdate', return_value=date(2026,12,29)):
            self.assertIn('WhatsApp', context(viewer,'actualizaciones'))
            self.assertEqual(context(viewer,'saldo'), '')

    def test_funnel(self):
        start = timezone.now()
        conv = SupportConversation.objects.create(user=self.user,account=self.account)
        msg = SupportMessage.objects.create(conversation=conv, sender_type='USER', body='Necesito llevar la contabilidad')
        AssistantTurn.objects.create(user=self.user,conversation=conv,user_message=msg)
        def run(op, **kw):
            with self.captureOnCommitCallbacks(execute=True):
                return apply(self.user,self.account,op,kw)
        book = run('create',kind='ledger',title='Test',nonce=str(uuid.uuid4()),currency='USD')
        self.assertNotIn('receipt',run('export',**book,format='xlsx'))
        book = run('add',**book,amount='-1',note='Taxi',date=str(start.date()-timedelta(days=1)))
        receipt = run('export',**book,format='xlsx')['receipt']
        with self.assertRaises(BadSignature):
            run('received',receipt=receipt+'x')
        for _ in range(2):
            run('received',receipt=receipt)
        self.assertEqual(ledger_funnel({self.user.pk},start,timezone.now()),[1]*5)
        self.assertEqual(ledger_funnel(set(),start,timezone.now()),[0]*5)
