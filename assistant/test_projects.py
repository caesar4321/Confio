import io, uuid, base64
from django.test import TestCase
from django.utils import timezone
from graphql import GraphQLError
from users.models import User, Account
from .models import FioWork, FioProject
from .projects import apply


class Projects(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='joa', email='joa@example.com', firebase_uid='project-test',
                                             onboarded_at=timezone.now())
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.input = dict(kind='ledger',currency='USD',nonce=str(uuid.uuid4()),title='Taller')
        self.p = self.call('create', self.input)

    def call(self, op, data):
        return apply(self.user,self.account,op,data)

    def test_files_and_retries(self):
        from openpyxl import load_workbook
        self.assertEqual(self.p,self.call('create',self.input))
        entry = dict(self.p,amount='-15.30',note='=1+1',date='2026-12-29')
        p = self.call('add',entry)
        with self.assertRaises(GraphQLError):
            self.call('add',entry)
        for fmt in ['csv','pdf','xlsx']:
            data = base64.b64decode(self.call('export',dict(p,format=fmt))['file'])
            self.assertTrue(data)
            if fmt=='pdf':
                self.assertTrue(data.startswith(b'%PDF'))
            elif fmt=='xlsx':
                sheet = load_workbook(io.BytesIO(data)).active
                self.assertEqual(sheet['B3'].data_type,'s')
                self.assertEqual(sheet['D3'].value,15.3)
            else:
                self.assertIn(b"'=1+1",data)
        self.assertEqual(FioWork.objects.filter(user=self.user).count(),2)
        p = self.call('remind',dict(p,enabled=True))
        self.assertTrue(p['reminder'])
        self.call('delete',p)
        self.assertFalse(FioProject.objects.exists())

    def test_blank_template_and_reminder_dedup(self):
        first = self.call('export',dict(self.p,format='xlsx'))
        p = self.call('remind',dict(self.p,enabled=True))
        self.assertEqual(first['work'], self.call('export',dict(p,format='xlsx'))['work'])

    def test_owner_and_invalid_input(self):
        with self.assertRaises(ValueError):
            self.call('add',dict(self.p,amount='NaN',note='abc',date='2026-12-28'))
        other = User.objects.create_user(username='oth', email='oth@example.com', firebase_uid='project-test2')
        account = Account.objects.create(user=other,account_type='personal',account_index=0)
        with self.assertRaises(FioProject.DoesNotExist):
            apply(other,account,'delete',self.p)
        self.assertEqual(apply(other,account,'list',{}),[])

    def test_opt_in_reminder_private_and_once(self):
        from datetime import timedelta
        from unittest.mock import patch
        from inbox.models import SupportMessage
        from .projects import remind
        tomorrow = (timezone.now()+timedelta(days=1)).replace(hour=15)
        with patch('assistant.daily_brief._local_now', side_effect=lambda user, stamp: stamp), \
                patch('assistant.daily_brief._banned',return_value=False), \
                patch('assistant.daily_brief._quiet',return_value=False):
            remind(tomorrow)
            notes = SupportMessage.objects.filter(conversation__user=self.user,metadata__notice__startswith='project-reminder:')
            self.assertFalse(notes.exists())
            enabled = self.call('remind',dict(self.p,enabled=True))
            self.call('remind',dict(enabled,enabled=False))
            remind(tomorrow)
            self.assertFalse(notes.exists())
            self.call('remind',dict(self.call('list',{})[0],enabled=True))
            remind(tomorrow)
            remind(tomorrow)
            self.assertEqual(notes.count(),1)
            self.assertNotIn('Taller',notes.get().body)

    def test_real_excel_question(self):
        from .fio_choices import ledger_answer
        q = 'Si escaneo facturas, puedes hacer contabilidad y darme Excel archivo?'
        build = {'HTTP_X_FIO_PROJECTS':'1'}
        self.assertIn('XLSX',ledger_answer(q,build))
        self.assertIn('No detecté',ledger_answer(q,{}))
        self.assertIn('Caixa',ledger_answer('Pode fazer planilha de despesas?',build))
        for task in ['¿Puedes pagar la factura de Excel?', 'Puedes enviar mis facturas de excel', '¿Puedes ver la factura 123 en Excel?']:
            self.assertIsNone(ledger_answer(task,build))

    def test_chat_to_ledger_routing(self):
        from unittest.mock import patch
        from . import service
        ctx = {'account_type':'personal','account_index':0,'business_id':None}
        with patch('assistant.service.run_turn') as model:
            for flag, phrase in [('1','XLSX'), ('','No detecté')]:
                response = service.ask(self.user,self.account,None,ctx,
                    'Si escaneo facturas, puedes hacer contabilidad y darme Excel archivo?',
                    request_meta={'HTTP_X_FIO_PROJECTS':flag,'HTTP_X_CONFIO_HOME':'conversation'})
                self.assertIn(phrase, response.reply_message.body)
            model.assert_not_called()
        self.assertFalse(FioWork.objects.exists())

    def test_scoped_chat_and_confirmation(self):
        from unittest.mock import patch
        from . import service
        ctx = {'account_type':'personal','account_index':0,'business_id':None}
        screen = 'project:ledger:'+self.p['id']+':es:0123456789abcdef'
        with patch('assistant.engine._openai_post') as model, patch('assistant.service.run_turn') as general:
            model.return_value = dict(output_text='{"action":"entry","note":"Taxi","date":"2026-12-29","currency":"USD","amount":"-25"}')
            r = service.ask(self.user,self.account,None,ctx,'Gasté 25 en taxi',screen=screen)
            self.assertEqual(r.project_draft['amount'],'-25',r.reply_message.body)
            self.assertEqual(model.call_args.args[0]['tools'],[])
            self.assertEqual(self.call('list',{})[0]['entries'],[])
            self.assertEqual(len(self.call('add',r.project_draft)['entries']),1)
            model.return_value = dict(output_text='{"action":"answer","text":"Sí, puedes exportar a Excel."}')
            r = service.ask(self.user,self.account,None,ctx,'¿Puedes hacer Excel?',screen='project:trip:0:es:1234567890abcdef')
            self.assertIsNone(r.project_draft)
            self.assertNotIn('Taxi',str(model.call_args))
            general.assert_not_called()
            with self.assertRaises(ValueError):
                service.ask(self.user,self.account,None,ctx,'hola',screen=screen.replace('ledger','trip'))

    def test_atomic_start(self):
        data = dict(self.input,nonce=str(uuid.uuid4()),date='2026-12-29',note='Comida',amount='0')
        with self.assertRaises(ValueError):
            self.call('start',data)
        self.assertEqual(len(self.call('list',{})),1)
        data['amount']='-40'
        self.assertEqual(self.call('start',data),self.call('start',data))
        self.assertEqual(len(self.call('start',data)['entries']),1)

    def test_project_media_and_followup_stay_in_scope(self):
        from unittest.mock import patch
        from . import service
        ctx = {'account_type':'personal','account_index':0,'business_id':None}
        screen='project:ledger:'+self.p['id']+':pt:0123456789abcdef'
        with patch('assistant.engine._openai_post') as post, patch('assistant.photos.prepare',return_value='data:image/jpeg;base64,YWJj'), patch('assistant.service.transcribe',return_value=('Ontem',2)):
            post.return_value = dict(output_text='{"action":"answer","text":"Qual é a data?"}')
            response = service.ask(self.user,self.account,None,ctx,photo=('abc','image/jpeg'),screen=screen)
            self.assertIn('input_image',str(post.call_args))
            self.assertIsNone(response.project_draft)
            post.return_value = dict(output_text='{"action":"entry","date":"2026-12-28","note":"Loja","amount":"-2","currency":"USD"}')
            result = service.ask(self.user,self.account,None,ctx,audio=('abc','audio/m4a',2000),screen=screen)
            self.assertEqual(result.project_draft['note'],'Loja')
            self.assertIn('Qual é a data?',str(post.call_args))
            self.assertIn('Ontem',str(post.call_args))
            self.assertEqual([m.sender_type for m in service._recent(response.user_message.conversation,5)], ['SYSTEM'])
            self.assertFalse(self.call('list',{})[0]['entries'])

    def test_notebook_never_consumes_an_unrelated_confirmation(self):
        from unittest.mock import patch
        from . import service
        ctx = {'account_type':'personal','account_index':0}
        screen = 'project:trip:0:es:0123456789abcdef'
        with patch('assistant.service.confirm.take') as take, patch('assistant.service.take_pending_watch') as watch, \
                patch('assistant.service.take_pending_categorization') as category, \
                patch('assistant.engine._openai_post', return_value=dict(output_text='{"action":"answer","text":"¿Qué fecha?"}')):
            r=service.ask(self.user,self.account,None,ctx,'Mercado',screen=screen)
            take.assert_not_called()
            watch.assert_not_called()
            category.assert_not_called()
            self.assertIsNone(service._last_message(r.user_message.conversation))
            with self.assertRaises(ValueError):
                service.ask(self.user,self.account,None,dict(ctx,is_employee=True),'hola',screen=screen)

    def test_changed_retry_does_not_claim_success(self):
        data = dict(self.input,nonce=str(uuid.uuid4()),date='2026-12-29',note='Taxi',amount='-4')
        self.call('start',data)
        with self.assertRaises(GraphQLError):
            self.call('start',dict(data,amount='-5'))

    def test_duplicate_and_currency_guard(self):
        from .project_chat import parse
        import json
        self.call('add', dict(self.p,date='2026-12-29',note='Taxi',amount='-4'))
        book=FioProject.objects.get(pk=self.p['id'])
        row=dict(action='entry',date='2026-12-29',note='Taxi',amount='-4.00',currency='USD')
        self.assertTrue(parse(json.dumps(row),'ledger',book,False)[1]['duplicate'])
        with self.assertRaises(ValueError):
            parse(json.dumps(dict(row,currency='MXN')),'ledger',book,False)

    def test_rejected_receipt_cannot_break_next_turn(self):
        from unittest.mock import patch
        from . import service, engine
        ctx={'account_type':'personal','account_index':0}
        screen='project:ledger:'+self.p['id']+':es:1234567890abcdef'
        with patch('assistant.engine._openai_post') as post, patch('assistant.photos.prepare',return_value='data:image/jpeg;base64,YWJj'):
            post.side_effect=[engine.AssistantUnavailable('rejected'),dict(output_text='{"action":"answer","text":"Hola"}')]
            first=service.ask(self.user,self.account,None,ctx,photo=('abc','image/jpeg'),screen=screen)
            self.assertIsNone(first.project_draft)
            second=service.ask(self.user,self.account,None,ctx,'Hola',screen=screen)
            self.assertNotIn('input_image',str(post.call_args))
            self.assertEqual(second.reply_message.body,'Hola')
