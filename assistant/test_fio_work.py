from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from django.test import TestCase
from django.utils import timezone
from users.models import User, Account
from inbox.models import SupportConversation, SupportMessage
from .models import AssistantTurn
from . import fio_work as w
from . import fio_schema


class WorkTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user(username='ana', email='ana@example.com', firebase_uid='fw1',
                                          onboarded_at=timezone.now())
        self.a = Account.objects.create(user=self.u, account_type='personal', account_index=0)
        self.c = SupportConversation.objects.create(user=self.u, account=self.a)

    def msg(self, **marks):
        return SupportMessage.objects.create(conversation=self.c, sender_type='AGENT', body='private',
                                             metadata=dict(ai=True, **marks))

    def test_comparison_saved_next_day_is_one_task(self):
        from .fio_retention import report
        question = SupportMessage.objects.create(conversation=self.c, sender_type='USER', body='test')
        reply = self.msg()
        SupportMessage.objects.filter(pk__in=[question.pk, reply.pk]).update(
            created_at=timezone.now()-timedelta(days=1))
        AssistantTurn.objects.create(user=self.u, conversation=self.c, user_message=question,
            reply_message=reply, tools=[{'ok': True, 'name': 'start_store_task', 'fio_result': 'comparison'}])
        self.assertTrue(w.works(self.u, self.a).filter(kind='comparison').exists())
        stats = report(timezone.now(), {self.u.pk}, [], set())
        self.assertEqual((stats['done'], stats['repeat']), (1, 0))

    def test_proof(self):
        self.msg(fio_discount=True, notice='whatsapp-errand:2')
        self.msg(fio_offer=True, notice='whatsapp-errand:2:ask:1')
        self.assertEqual(w.week(self.u,self.a), {})
        for _ in range(2):
            self.msg(fio_offer=True, notice='whatsapp-errand:3')
        self.msg(daily_brief=True, notice='daily-brief:2026-12-24')
        self.msg(fio_mail_result=True, notice='agent-mail-errand:8')
        self.assertEqual(w.week(self.u,self.a), {'quote':1,'brief':1,'mail':1})
        self.assertEqual(w.issue(self.u,self.a,'week').kind,'week')

    def test_erase(self):
        m=self.msg(whatsapp_read=True)
        t=AssistantTurn.objects.create(user=self.u, conversation=self.c, tools=[{'name':'search_whatsapp_messages','ok':True}])
        self.assertFalse(w.works(self.u,self.a).exists())
        t.reply_message=m
        t.save()
        t.save()
        self.assertEqual(w.week(self.u,self.a), {'search':1})
        m.metadata={'whatsapp_erased':True}
        m.save()
        self.assertFalse(w.works(self.u,self.a).exists())

    def test_split(self):
        for n in range(2,31):
            self.assertEqual(sum(w.split(1031,n,100)),1031)
        self.assertEqual(w.split(114000,5,24000),[18000,24000,24000,24000,24000])
        with self.assertRaises(ValueError):
            w.split(100,0)
        k=str(uuid.uuid4())
        for _ in range(2):
            item,parts=w.create_split(self.u,self.a,k,111,2,0)
        self.assertEqual(len(w.works(self.u,self.a)),1)
        with self.assertRaises(ValueError):
            w.issue(self.u,self.a,'week')
        with self.assertRaises(w.FioWork.DoesNotExist):
            w.issue(self.u,None,str(item.pk))
        self.assertEqual(w.issue(self.u,self.a,str(item.pk)).kind,'split')

    def test_internal(self):
        self.assertTrue(w.real_people().filter(pk=self.u.pk).exists())
        for name in w.INTERNAL:
            self.u.username=name.upper()
            self.u.save(update_fields=['username'])
            self.assertFalse(w.real_people().filter(pk=self.u.pk).exists())

    def test_graphql(self):
        from config.schema import schema
        ctx=SimpleNamespace(user=self.u)
        with patch('inbox.schema.get_context_models',return_value=(self.u,self.a,None,{})), patch('assistant.conf.get',return_value=True):
            r=schema.execute('mutation { fioPrepare(total: 123, people: 2, nonce: "'+str(uuid.uuid4())+'") { parts item { id kind } } }',context_value=ctx)
            self.assertFalse(r.errors,r.errors)
            self.assertEqual(r.data['fioPrepare']['parts'],[62,61])
            r=schema.execute('{fioBoard { recent { kind } week {kind count} pending username }}',context_value=ctx)
            self.assertFalse(r.errors,r.errors)
            self.assertEqual(r.data['fioBoard']['recent'],[{'kind':'split'}])

    def test_welcome_exposure_is_one_time_and_legacy_start_is_compatible(self):
        from config.schema import schema
        ctx = SimpleNamespace(user=self.u)
        with patch('inbox.schema.get_context_models', return_value=(self.u,self.a,None,{})):
            for query, expected in [('mutation {fioStart{ok}}', True),
                                    ('mutation {fioStart(welcome:true){ok}}', False),
                                    ('mutation {fioStart(welcome:true){ok}}', False)]:
                result = schema.execute(query, context_value=ctx)
                self.assertFalse(result.errors, result.errors)
                board = schema.execute('{fioBoard {welcome}}',context_value=ctx)
                self.assertFalse(board.errors,board.errors)
                self.assertEqual(board.data['fioBoard']['welcome'],expected)

    def test_split_in_thread(self):
        from config.schema import schema
        ctx = SimpleNamespace(user=self.u)
        query = 'mutation { fioPrepare(inChat:true, total:100, people:3, nonce:"%s"){ parts item {id messageId} } }' % uuid.uuid4()
        with patch('inbox.schema.get_context_models', return_value=(self.u,self.a,None,{})), patch('assistant.conf.get',return_value=True):
            results = [schema.execute(query, context_value=ctx) for _ in range(2)]
            for result in results:
                self.assertFalse(result.errors, result.errors)
            self.assertEqual(results[0].data, results[1].data)
            row = results[0].data['fioPrepare']
            self.assertEqual(row['parts'], [34,33,33])
            self.assertTrue(row['item']['messageId'])
            result = schema.execute('{ fioBoard { jobs { state } } fioResult(workId:"%s") }' % row['item']['id'], context_value=ctx)
            self.assertFalse(result.errors, result.errors)
            self.assertIn('Persona 1: 0,34', result.data['fioResult'])

    def test_active_desk(self):
        from agent_tasks.models import AgentTask
        from config.schema import schema
        task = AgentTask.objects.create(user=self.u, account=self.a, goal='private', site='example.org',
            state='needs_person', wait_until=timezone.now()+timedelta(minutes=15))
        msg = self.msg(notice=f'agent_task:{task.internal_id}:start')
        ctx = SimpleNamespace(user=self.u)
        with patch('inbox.schema.get_context_models',return_value=(self.u,self.a,None,{})), patch('assistant.conf.get',return_value=True):
            r = schema.execute('{ fioEvents { kind } fioBoard { jobs { key site messageId state } } }',context_value=ctx)
            self.assertFalse(r.errors, r.errors)
            job, = r.data['fioBoard']['jobs']
            self.assertEqual((job['messageId'],job['site'],job['state']), (str(msg.pk),'example.org','review'))
            result = schema.execute('mutation { fioLater(key:"%s",later:true){ok} }'%job['key'],context_value=ctx)
            self.assertTrue(result.errors)

    def test_defer_only_live_question_for_current_link(self):
        from config.schema import schema
        from whatsapp_link.models import WhatsAppLink, WhatsAppErrand
        link = WhatsAppLink.objects.create(user=self.u, state='linked')
        row = WhatsAppErrand.objects.create(link=link,grant=link.grant,expires_at=timezone.now()+timedelta(hours=2))
        mid = self.msg(notice=f'whatsapp-errand:{row.pk}:ask:12345678:1').pk
        self.msg(notice=f'whatsapp-errand:{row.pk}:ask:88888888:2')
        ctx = SimpleNamespace(user=self.u)
        with patch('inbox.schema.get_context_models',return_value=(self.u,self.a,None,{})), patch('assistant.conf.get',return_value=True), patch('whatsapp_link.errands._fields',return_value={'targets':[{'state':'owner','phone':'12345678'}]}):
            query = '{ fioBoard { jobs { key state later messageId } } }'
            result = schema.execute(query,context_value=ctx)
            self.assertFalse(result.errors,result.errors)
            job, = result.data['fioBoard']['jobs']
            self.assertEqual(job['messageId'],str(mid))
            mutation = 'mutation { fioLater(key:"%s",later:true){ok} }' % job['key']
            self.assertFalse(schema.execute(mutation,context_value=ctx).errors)
            self.assertTrue(schema.execute(query,context_value=ctx).data['fioBoard']['jobs'][0]['later'])
            link.grant = uuid.uuid4()
            link.save()
            self.assertEqual(schema.execute(query,context_value=ctx).data['fioBoard']['jobs'],[])
            self.assertTrue(schema.execute(mutation,context_value=ctx).errors)

    def test_desk_notification_filters_before_paging(self):
        from config.schema import schema
        from notifications.models import Notification, NotificationRead
        ctx = SimpleNamespace(user=self.u)
        def create(tag):
            return Notification.objects.create(user=self.u, notification_type='SYSTEM',title=tag,message=tag,
                data={'type':'assistant_daily', 'fio_event':tag})
        review = create('review')
        create('summary')
        with patch('notifications.schema.get_jwt_business_context_with_validation', return_value={'account_type':'personal','account_index':0}), patch('notifications.schema._types_this_build_cannot_open',return_value=[]):
            def rows(kind):
                r = schema.execute('{notifications(first:1,deskFilter:"%s"){edges{node{title}}}}'%kind,context_value=ctx)
                self.assertFalse(r.errors,r.errors)
                return [edge['node']['title'] for edge in r.data['notifications']['edges']]
            self.assertEqual(rows('review'), ['review'])
            self.assertEqual(rows('fio'), ['summary'])
            NotificationRead.objects.create(notification=review,user=self.u,account=self.a)
            self.assertEqual(rows('review'), [])

    def test_funnel(self):
        from .management.commands.fio_funnel import funnel
        from achievements.models import UserReferral
        from users.models_analytics import FunnelEvent
        result,_=w.create_split(self.u,self.a,str(uuid.uuid4()),250,3,0)
        row=w.issue(self.u,self.a,str(result.pk))
        row.tapped_at=timezone.now()-timedelta(minutes=1)
        row.save()
        guest=User.objects.create_user(username='bob', email='bob@example.com', firebase_uid='fb-bob',
                                       onboarded_at=timezone.now())
        act=Account.objects.create(user=guest,account_type='personal',account_index=0)
        meta={'utm_medium':'fio','utm_campaign':'split','utm_term':row.token}
        FunnelEvent.objects.create(event_name='referral_link_clicked',properties=meta)
        UserReferral.objects.create(referred_user=guest,referrer_user=self.u,referrer_identifier='ana',
                                    attribution_data=meta)
        self.assertEqual(w.attribution(guest),row)
        self.assertEqual(funnel(7)['all']['onboarded_with_click'],1)
        w.create_split(guest,act,str(uuid.uuid4()),350,3,0)
        self.assertEqual(funnel(7)['split']['first_work_7d'],1)
        self.u.is_platform_test_account=True
        self.u.save(update_fields=['is_platform_test_account'])
        self.assertEqual(funnel(7)['all']['onboarded'],0)

    def test_soft_close(self):
        item,_=w.create_split(self.u,self.a,str(uuid.uuid4()),250,3,0)
        w.issue(self.u,self.a,str(item.pk))
        self.a.soft_delete()
        self.assertFalse(w.FioShare.objects.filter(user=self.u).exists())
        self.assertFalse(w.FioWork.objects.filter(user=self.u).exists())
