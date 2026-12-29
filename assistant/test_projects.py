from datetime import timedelta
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
                wb = load_workbook(io.BytesIO(data))
                self.assertEqual(wb.active.title,'Resumen')
                sheet = wb['Movimientos']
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


class ProjectReportTests(TestCase):
    def test_summary_preview_formulas_duplicates_and_locale(self):
        import csv
        from types import SimpleNamespace
        from openpyxl import load_workbook
        from .projects import render
        book = SimpleNamespace(kind='ledger', currency='MXN', title='Caja', entries=[
            dict(date='2026-12-24', note='Oxxo', amount='-500.00'),
            dict(date='2026-11-01', note='Cobro', amount='1200.50'),
            dict(date='2026-12-24', note=' OXXO', amount='-500'),
            dict(date='2026-12-26', note='Taxi', amount='-12.50'),
            dict(date='2026-12-27', note='@test', amount='-3'),
        ])
        for pt in (True, False):
            data = base64.b64decode(render(book,'xlsx',pt))
            live = load_workbook(io.BytesIO(data))
            self.assertEqual(live.active['C5'].value,'=A5-B5')
            self.assertEqual(len(live.active._images),1)
            self.assertEqual(live.worksheets[1]['F5'].value,'Possível duplicata' if pt else 'Posible duplicado')
            preview = load_workbook(io.BytesIO(data),data_only=True).active
            self.assertEqual([c.value for c in preview[5]], [1200.5,1015.5,185,5])
            self.assertEqual(preview['D21'].value,1200.5)
            self.assertEqual(preview['D22'].value,-1015.5)
            self.assertEqual(preview['B12'].value,1000)
            self.assertEqual(preview['B16'].value,3)
            csvdata = base64.b64decode(render(book,'csv',pt)).decode('utf-8-sig')
            rows = list(csv.reader(io.StringIO(csvdata),delimiter=';'))
            self.assertEqual(len(rows),6)
            self.assertTrue(all(len(x)==6 for x in rows))
            self.assertEqual(rows[-1][1],"'@test")
            self.assertEqual(rows[3][-1],live.worksheets[1]['F5'].value)
            self.assertTrue(base64.b64decode(render(book,'pdf',pt)).startswith(b'%PDF'))

    def test_nonfinancial_long_notes_and_blank_template(self):
        from types import SimpleNamespace
        from openpyxl import load_workbook
        from .projects import render
        book = SimpleNamespace(kind='ledger', currency='BRL', title='Caixa', entries=[])
        wb = load_workbook(io.BytesIO(base64.b64decode(render(book,'xlsx',True))),data_only=True)
        self.assertEqual(wb.active['C5'].value,0)
        book.kind, book.currency = 'trip',''
        book.entries = [dict(date='2026-12-22',note='W'*220)]*24
        self.assertTrue(base64.b64decode(render(book,'pdf',False)).startswith(b'%PDF'))
        detail = load_workbook(io.BytesIO(base64.b64decode(render(book,'xlsx',False)))).active
        self.assertEqual(detail.max_column,2)
        self.assertEqual(detail['B3'].value,'W'*220)


class LedgerTests(TestCase):
    def setUp(self):
        self.user=User.objects.create_user(username='ledger29',email='ledger29@example.com',firebase_uid='ledger29',onboarded_at=timezone.now())
        self.account=Account.objects.create(user=self.user,account_type='personal',account_index=0)
        self.b=apply(self.user,self.account,'create',dict(kind='ledger',title='Caja',currency='USD',nonce=str(uuid.uuid4())))

    def op(self,op,**kwargs):
        return apply(self.user,self.account,op,dict(id=self.b['id'],version=self.b['version'],**kwargs))

    def test_files_pending_and_review(self):
        import csv
        from zipfile import ZipFile
        from openpyxl import load_workbook
        self.b=self.op('add',note='Private',date='2025-01-01',amount='490',purpose='personal')
        self.b=self.op('add',note='Taxi',date='2025-01-10',amount='-12',purpose='business',pending=True,due='2025-01-20',taxes={'IVA':'2'},subtotal='10',vendor='Taxi')
        stats=self.op('analysis')
        self.assertEqual(stats['payable'],'12')
        self.assertFalse(stats['matches'])
        z=ZipFile(io.BytesIO(base64.b64decode(self.op('package',scope='business')['file'])))
        self.assertNotIn(b'Private',z.read('Confio-Fio.csv'))
        self.assertIn(b'IVA 2',z.read('Confio-Fio.csv'))
        wb=load_workbook(io.BytesIO(z.read('Confio-Fio.xlsx')),data_only=True)
        self.assertEqual(wb.active['C5'].value,0)
        self.assertIn('Registro',wb.sheetnames)
        self.assertTrue(z.read('Confio-Fio.pdf').startswith(b'%PDF'))
        rows=list(csv.reader(io.StringIO(z.read('Revision.csv').decode('utf-8-sig')),delimiter=';'))
        rows[1][-1]='Revisar IVA'
        f=io.StringIO()
        csv.writer(f,delimiter=';').writerows(rows)
        file=base64.b64encode(f.getvalue().encode()).decode()
        key=self.b['entries'][1]['key']
        self.assertEqual(self.op('review',file=file),{key:'Revisar IVA'})
        self.b=self.op('feedback',file=file)
        self.assertEqual(self.b['entries'][1]['comment'],'Revisar IVA')
        self.b=self.op('settle',key=key)
        self.assertEqual(self.op('analysis')['payable'],'0')
        with self.assertRaises(ValueError):
            self.op('settle',key=key)
        self.b=self.op('classify',key=key,category='food',purpose='business')
        from .project_chat import parse
        book=FioProject.objects.get(pk=self.b['id'])
        draft=parse('{"action":"entry","amount":"-10","date":"2026-01-10","currency":"USD","note":"Comida","vendor":"Taxi"}','ledger',book,False)[1]
        self.assertEqual(draft['category'],'food')
        self.assertEqual(draft['purpose'],'business')

    def test_xml(self):
        xml=b'''<Comprobante xmlns="http://www.sat.gob.mx/cfd/4" Version="4.0" TipoDeComprobante="I" Fecha="2026-12-01T11:20:00" Moneda="USD" Total="116" SubTotal="100">
        <Emisor Nombre="Demo"/><Impuestos><Traslados><Traslado Impuesto="002" Importe="16.00"/></Traslados></Impuestos>
        <Complemento><TimbreFiscalDigital xmlns="http://www.sat.gob.mx/TimbreFiscalDigital" UUID="11111111-1111-1111-1111-111111111111"/></Complemento></Comprobante>'''
        draft=self.op('xml',file=base64.b64encode(xml).decode())
        self.assertEqual(draft['taxes'],{'IVA':'16.00'})
        self.assertEqual(draft['amount'],'-116')
        self.assertTrue(draft['pending'])
        self.assertFalse(FioProject.objects.get(pk=self.b['id']).entries)
        for bad in [b'<!DOCTYPE a>'+xml,xml.replace(b'USD',b'MXN'),b'bad']:
            with self.assertRaises(GraphQLError):
                self.op('xml',file=base64.b64encode(bad).decode())
        self.b=apply(self.user,self.account,'add',draft)
        with self.assertRaises(GraphQLError):
            apply(self.user,self.account,'add',dict(draft,version=self.b['version']))
        from .ledger import invoice
        br=b'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe versao="4.00" Id="NFe'+b'1'*44+b'"><ide><dhEmi>2026-02-01</dhEmi></ide><emit><xNome>Loja</xNome></emit><total><ICMSTot><vNF>99.00</vNF><vICMS>5</vICMS></ICMSTot></total></infNFe></NFe>'
        self.assertEqual(invoice(br)['taxes'],{'ICMS':'5'})
        self.assertEqual(invoice(br.replace(b'<total>',b'<cobr><dup><dVenc>2026-05-01</dVenc></dup></cobr><total>'))['due'],'2026-05-01')

    def test_months_and_alert(self):
        from .ledger import analyze
        from datetime import date
        data=analyze([dict(date='2026-11-20',amount='-10',purpose='business'),
                      dict(date='2026-12-01',amount='-21',purpose='business'),
                      dict(date='2026-12-02',amount='-40',purpose='personal'),
                      dict(date='2026-12-02',amount='90',pending=True)],date(2026,12,10))
        self.assertEqual(data['months'][0]['net'],'-21')
        self.assertTrue(data['months'][0]['spike'])
        self.assertEqual(data['receivable'],'90')

    def test_match_owner_currency_and_duplicate(self):
        from payments.models import Invoice, PaymentTransaction
        from .daily_brief import _local_now
        other=User.objects.create_user(username='ledger30',email='ledger30@example.com',firebase_uid='ledger30')
        merchant=Account.objects.create(user=other,account_type='personal',account_index=0)
        invoice=Invoice.objects.create(merchant_account=merchant,created_by_user=other,amount=12,
            token_type='CUSD',expires_at=timezone.now()+timedelta(days=1))
        tx=PaymentTransaction.objects.create(invoice=invoice,payer_account=self.account,payer_user=self.user,
            merchant_account=merchant,token_type='CUSD',amount=12,status='PENDING',transaction_hash=uuid.uuid4().hex)
        day=str(_local_now(self.user,tx.created_at).date())
        self.b=self.op('add',date=day,amount='-12',note='Taxi')
        self.assertEqual(self.op('analysis')['matches'],{})
        PaymentTransaction.objects.filter(pk=tx.pk).update(status='CONFIRMED')
        self.assertEqual(list(self.op('analysis')['matches'].values()),['possible'])
        self.b=self.op('add',date=day,amount='-12',note='Uber')
        self.assertEqual(list(self.op('analysis')['matches'].values()),['ambiguous','ambiguous'])
        with self.assertRaises(FioProject.DoesNotExist):
            apply(other,merchant,'analysis',self.b)

    def test_due_once_no_sensitive_push(self):
        from unittest.mock import patch
        from .projects import remind
        from inbox.models import SupportMessage
        now=timezone.now().replace(hour=14)
        self.b=self.op('add',date=str(now.date()),note='No personal detail',amount='30',pending=True,due=str(now.date()))
        with patch('assistant.daily_brief._local_now',side_effect=lambda user,stamp:stamp), patch('assistant.daily_brief._banned',return_value=False), patch('assistant.daily_brief._quiet',return_value=False):
            remind(now)
            remind(now+timedelta(days=1))
        notes=SupportMessage.objects.filter(conversation__user=self.user,metadata__notice__startswith='project-reminder:')
        self.assertEqual(notes.count(),1)
        self.assertNotIn('No personal detail',notes.get().body)

    def test_chat_edit_scoped_and_versioned(self):
        import json
        from .project_chat import scope, parse
        self.b=self.op('add',date='2025-01-02',amount='-10',purpose='personal',note='Taxi')
        screen='project:ledger:'+self.b['id']+':es:aaaaaaaaaaaaaaaa'
        for suffix in ('',':v2'):
            kind,book,pt=scope(self.user,self.account,None,{},screen+suffix)
        response=json.dumps({'action':'edit','index':1,'changes':{'amount':'-18','category':'transport'}})
        _,draft=parse(response,kind,book,pt)
        self.assertEqual(draft['before']['amount'],'-10')
        self.assertEqual(self.op('analysis')['payable'],'0')
        for op,d in [('add',draft),('edit',dict(draft,editKey='unknown')),('edit',dict(draft,currency='BRL'))]:
            with self.assertRaises((ValueError,StopIteration)):
                apply(self.user,self.account,op,d)
        self.b=apply(self.user,self.account,'edit',draft)
        self.assertEqual(len(self.b['entries']),1)
        self.assertEqual(self.b['entries'][0]['amount'],'-18')
        self.assertEqual(set(self.b['entries'][0]['learned']),{'category'})
        with self.assertRaises(GraphQLError):
            apply(self.user,self.account,'edit',draft)
        book.refresh_from_db()
        _,new=parse('{"action":"entry","currency":"USD","amount":"-11","note":"Taxi","date":"2025-01-03"}',kind,book,pt)
        self.assertEqual(new['category'],'transport')
        self.assertNotIn('purpose',new)

    def test_date_edges_and_pending_only(self):
        from openpyxl import load_workbook
        from .ledger import revision
        for d in ('0001-01-01','9999-01-01'):
            with self.assertRaises(ValueError):
                self.op('add',date=d,amount='-12',note='Taxi')
        self.b=self.op('add',date='2025-01-02',amount='-12',note='Taxi',pending=True)
        data=self.op('export',format='xlsx')
        w=load_workbook(io.BytesIO(base64.b64decode(data['file'])),data_only=True)
        self.assertIn('1 pendientes',w.active['A2'].value)
        row=self.b['entries'][0]
        self.b=self.op('settle',key=row['key'])
        self.assertNotEqual(revision(row),revision(self.b['entries'][0]))
        data=self.op('export',format='xlsx')
        w=load_workbook(io.BytesIO(base64.b64decode(data['file'])),data_only=True)
        self.assertEqual(w['Registro']['M3'].value,'2025-01-02')

    def test_reopen_and_stale_review(self):
        import json
        from .project_chat import parse
        from .ledger import revision
        self.b=self.op('add',date='2025-01-02',amount='-12',note='Taxi',pending=True,taxes={'IVA':'2'},subtotal='10')
        row=self.b['entries'][0]
        self.assertEqual(revision(row),revision(dict(row,notified=True)))
        self.b=self.op('settle',key=row['key'])
        def draft(fields):
            book=FioProject.objects.get(pk=self.b['id'])
            return parse(json.dumps(dict(action='edit',index=1,changes=fields)),'ledger',book,False)[1]
        with self.assertRaises(ValueError):
            apply(self.user,self.account,'edit',draft(dict(date='2024-12-31')))
        self.b=apply(self.user,self.account,'edit',draft(dict(pending=True)))
        self.assertEqual(self.b['entries'][0]['date'],'2025-01-02')
        self.b=self.op('settle',key=row['key'])
        self.assertEqual(self.b['entries'][0]['issued'],'2025-01-02')
        self.b=apply(self.user,self.account,'edit',draft(dict(amount=-24)))
        self.assertNotIn('taxes',self.b['entries'][0])
        self.assertNotIn('subtotal',self.b['entries'][0])
