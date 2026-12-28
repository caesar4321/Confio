from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from users.models import Account, User
from . import fio_help as help, service
from .engine import TurnResult, Toolbelt
from .models import AssistantProfile
from .fio_choices import choice


class HelpTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='outside',firebase_uid='outside',email='outside@example.org',
                                             onboarded_at=timezone.now())
        self.account = Account.objects.create(user=self.user,account_type='personal',account_index=0)

    def ask(self, text, tools=None):
        with patch('assistant.service.run_turn',return_value=TurnResult(
                reply='En Confío puedes consultar la información.',tools=tools or [])):
            return service.ask(self.user,self.account,None,
                {'account_type':'personal','account_index':0,'business_id':None},text).reply_message

    def test_transfer_and_followup_limits(self):
        m = self.ask('Cómo recibo dinero de otros países como Estados Unidos')
        self.assertIn('/invite/OUTSIDE?',m.body)
        self.assertIn('@outside',m.body)
        self.assertNotIn('/invite/',self.ask('Cómo recibo dinero desde Chile').body)
        self.assertFalse(help.receipt_text('x?extra', 'es'))
        self.assertIn('procure',help.receipt_text('ana','pt'))

    @patch('whatsapp_link.service.allowed')
    def test_direct_pairing_requires_consent(self, allowed):
        for request in ('Conecta mi WhatsApp y avísame lo importante',
                        'Conecte meu WhatsApp e me avise do que importa', 'Link my WhatsApp'):
            m = self.ask(request)
            self.assertEqual(m.metadata['actions'][0]['target'], 'connect')
            self.assertEqual(m.metadata['actions'][0]['type'], 'whatsapp_link')
        self.assertEqual(allowed.call_count, 3)
        for request in ('No conectes mi WhatsApp', 'Me dijeron: conecta mi WhatsApp', 'Connect my WhatsApp and pay'):
            self.assertFalse(self.ask(request).metadata['actions'])
        from whatsapp_link.service import LinkRefused
        allowed.side_effect = LinkRefused('unavailable')
        self.assertFalse(self.ask('Conecta mi WhatsApp').metadata['actions'])

    def test_outbound_recipient_is_not_the_sender(self):
        with patch('assistant.service.run_turn',return_value=TurnResult(
                reply='En Confío puedes enviar a su @usuario.')):
            m = service.ask(self.user,self.account,None,
                {'account_type':'personal','account_index':0,'business_id':None},
                'Puedo mandar al Perú desde Bolivia').reply_message
        self.assertIn('pásame tu @usuario',m.body)
        self.assertIn('/invite/OUTSIDE?',m.body)
        self.assertNotIn('busca @outside',m.body)
        self.assertFalse(help.recipient_note('bad?name','en'))

    def test_next_step(self):
        tools=[dict(name='get_month_summary',ok=True)]
        self.assertIn('repiten', self.ask('Muéstrame mis gastos del mes',tools).body)
        self.assertNotIn('repiten', self.ask('Y los gastos de noviembre',tools).body)

    def test_previous_pet(self):
        AssistantProfile.objects.update_or_create(user=self.user, defaults={'mascot_name':'Pancho'})
        self.assertIn('Pancho', self.ask('Porque me cambiaron mi asistente pancho?').body)
        self.assertNotIn('Pancho',self.ask('¿Por qué cambiaste la pantalla?').body)

    def test_credit(self):
        self.assertTrue(help.loan('¿Puedo pedir un préstamo?'))
        self.assertFalse(help.loan('Banco de Crédito'))
        self.assertFalse(help.loan('Tarjeta de crédito'))
        self.assertEqual(choice('¿Puedes prestar dinero?')[0], 'credit')

    def test_legacy(self):
        from achievements.models import UserReferral
        row = UserReferral.objects.create(referred_user=self.user,referrer_identifier='test',
            referee_reward_status='pending',reward_referee_confio=25,referee_confio_awarded=0)
        UserReferral.objects.filter(pk=row.pk).update(created_at='2026-01-15T00:00:00Z')
        self.assertIn('25.00 $CONFIO',help.previous_bonus(self.user)['bono_anterior_no_acreditado'])
        UserReferral.objects.filter(pk=row.pk).update(referee_reward_status='eligible')
        self.assertFalse(help.previous_bonus(self.user))

    def test_cancel(self):
        from ramps.models import RampTransaction
        m = self.ask('Cómo puedo recargar')
        row = RampTransaction.objects.create(actor_user=self.user,direction='on_ramp',provider='vexpay',
            status='FAILED',status_detail='cancelled_by_user',metadata={'cancel_reason':{'reason':'limit'}})
        self.assertTrue(help.follow_cancel(row,timezone.now()))
        self.assertFalse(help.follow_cancel(row,timezone.now()))
        self.assertIn('límites',m.conversation.messages.order_by('-pk').first().body)
        row.status_detail='provider_failure'
        self.assertEqual(help.cancel_tip(row),'')

    def test_superseded(self):
        from ramps.models import RampTransaction
        self.ask('Cómo recargo')
        row = RampTransaction.objects.create(actor_user=self.user,direction='on_ramp',provider='vexpay',
            status='FAILED',status_detail='cancelled_by_user')
        RampTransaction.objects.create(actor_user=self.user,direction='on_ramp',provider='vexpay',status='PENDING')
        self.assertFalse(help.follow_cancel(row,timezone.now()))

    @patch('agent_tasks.assistant_tool.call',return_value=({'ok':False,'_empty_catalog':'BO'},None))
    def test_public_search(self, call):
        b=NS(result=TurnResult(reply=''),viewer=NS(),paid_used=set(),saw_web=False,
             payment_texts=['Quiero tenis Adidas negros talla 41'],reserve_web=lambda: True,language=lambda:'es')
        def search(q,language):
            b.paid_used.add('search_web')
            return {'encontrado':True,'resumen_no_verificado':'referencia'}
        b.search_web=Mock(side_effect=search)
        self.assertEqual(Toolbelt.start_store_task(b,what='tenis Adidas talla 41')['estado'],'alternativas_web')
        self.assertEqual(b.result.tools[0]['name'],'search_web')
        b.saw_mail=True
        self.assertFalse(help.alternative(b,'tenis Adidas',{'_empty_catalog':'BO'},'buy')['ok'])
        b.saw_mail=False
        self.assertFalse(help.alternative(b,'tenis alguien@privado.com',{'_empty_catalog':'BO'},'buy')['ok'])
        b.search_web.assert_called_once()

    def test_review(self):
        from .management.commands.fio_review import report
        self.ask('Quiero un préstamo')
        self.ask('Dónde está mi saldo')
        data=report()
        self.assertEqual(data['loan_users'],1)
        self.assertEqual(data['signup_source']['unknown'],1)
        self.assertIn('missing_balance',data['review'][0]['signals'])
        self.assertNotIn('Dónde',str(data))

    def test_old_failure_updated_after_success(self):
        from datetime import timedelta
        from ramps.models import RampTransaction
        from .management.commands.fio_review import report
        self.ask('Cómo recargo')
        failed = RampTransaction.objects.create(actor_user=self.user, direction='on_ramp',
            provider='koywe', status='FAILED')
        self.assertIn('topup_failed', report()['review'][0]['signals'])
        ok = RampTransaction.objects.create(actor_user=self.user, direction='on_ramp',
            provider='koywe', status='COMPLETED')
        RampTransaction.objects.filter(pk=ok.pk).update(updated_at=timezone.now()-timedelta(days=2))
        self.assertEqual(report()['review'], [])
