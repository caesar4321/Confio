from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from .fio_retention import seconds, referrals, report
from .models import FioPreferences, FioWork
from .fio_alerts import send, updates
from users.models import User, Account
from users.analytics import get_real_users_queryset


class RetentionTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.user = User.objects.create_user(username='real-fio', firebase_uid='real-fio', onboarded_at=self.now)
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)

    def test_wa_window(self):
        from inbox.models import SupportMessage, SupportConversation
        from whatsapp_link.models import WhatsAppLinkRecord
        from .models import FioWork
        from .fio_retention import wa_outcomes
        now = self.now
        start = now - timedelta(days=5)
        WhatsAppLinkRecord.objects.create(user=self.user, linked_at=start, ended_at=now,
            consent_version=1, phone='+10000', phone_key='mock', phone_hint='0000')
        conv = SupportConversation.objects.create(user=self.user, account=self.account)
        msg = SupportMessage.objects.create(conversation=conv, sender_type='AGENT', body='Resumen',
            metadata={'whatsapp_read': True})
        work = FioWork.objects.create(user=self.user, account=self.account, message=msg, kind='group', dedupe='first')
        FioWork.objects.filter(pk=work.pk).update(created_at=start + timedelta(minutes=2))
        tap = now - timedelta(hours=1)
        reply = SupportMessage.objects.create(conversation=conv, sender_type='AGENT',
            body='No se envió.', metadata={'ai': True, 'notice': f'whatsapp-sent:mock:{tap.timestamp()}'})
        q = SupportMessage.objects.filter(pk=reply.pk)
        q.update(created_at=tap)
        self.assertEqual(wa_outcomes({self.user.pk}, start, now)['reply'], 0)
        q.update(body='Listo, lo envié desde tu WhatsApp.')
        self.assertEqual(wa_outcomes({self.user.pk}, start, now), dict(linked=1, summary=1, reply=1, reuse=1))
        self.assertEqual(wa_outcomes(set(), start, now)['linked'], 0)

    def test_edges(self):
        day = timedelta(days=1)
        t = self.now - 4*day
        second = seconds([(1,t+day),(1,t),(1,t),(3,t),(3,t)])
        self.assertEqual(second,{1:t+day})
        edge = (1,2,t+2*day,self.now,t+2*day)
        self.assertEqual(referrals(second,{1,2},[edge,edge,(1,1,*edge[2:]),(1,3,*edge[2:])],self.now),(1,1))
        self.assertEqual(referrals(second,{2},[edge],self.now),(0,0))
        self.assertEqual(referrals(second,{1,2},[(*edge[:-1],t)],self.now),(0,0))

    def test_lookup_is_not_a_task(self):
        for kind in ('brief','rate','month','search'):
            FioWork.objects.create(user=self.user, account=self.account, kind=kind,dedupe=kind)
        for handle in ('confio4brasil','julianmoonluna','confio4world','robot'):
            User.objects.create_user(username=handle,firebase_uid=handle,onboarded_at=self.now,
                                     is_platform_test_account=handle=='robot')
        ids = set(get_real_users_queryset().values_list('pk', flat=True))
        self.assertEqual(ids, {self.user.pk})
        o = report(timezone.now(),ids,[],ids)
        self.assertEqual((o['support'],o['done'],o['repeat']),(1,0,0))

    @patch('notifications.utils.create_notification')
    def test_private_once(self, notify):
        pref = FioPreferences.objects.create(account=self.account, transfers=True, transfers_since=self.now)
        for _ in range(2):
            self.assertTrue(send(pref, 'test:fio', 'private details'))
        notify.assert_called_once()
        self.assertNotIn('private details',str(notify.call_args.kwargs['message']))
        FioPreferences.objects.filter(pk=pref.pk).update(transfers=False)
        self.assertFalse(send(pref, 'test:next', 'private details'))

    @patch('assistant.fio_alerts.send')
    def test_new_transfer_only(self, notify):
        from ramps.models import RampTransaction
        pref = FioPreferences.objects.create(account=self.account, transfers=True, transfers_since=self.now)
        tx = RampTransaction.objects.create(actor_user=self.user, status='PROCESSING',direction='off_ramp',provider='koywe')
        updates(pref,timezone.now())
        notify.assert_not_called()
        updates(pref,self.now+timedelta(minutes=20))
        self.assertIn('waiting',notify.call_args.args[1])
        tx.status='COMPLETED'
        tx.save()
        updates(pref,timezone.now())
        self.assertIn('completed',notify.call_args.args[1])

    def test_preferences_and_payout(self):
        from types import SimpleNamespace
        from config.schema import schema
        from ramps.models import RampTransaction
        ctx = SimpleNamespace(user=self.user)
        RampTransaction.objects.create(actor_user=self.user, status='COMPLETED', direction='off_ramp',
            provider='koywe', fiat_amount=350, fiat_currency='MXN', completed_at=timezone.now())
        query = '''mutation {fioSavePreferences(terse:true,transfers:true,rates:false,pnl:false,
            pt:false,hour:8,zone:"America/Mexico_City"){hour terse transfers}}'''
        with patch('inbox.schema.get_context_models', return_value=(self.user,self.account,None,{})), patch('assistant.conf.get',return_value=True):
            self.assertTrue(schema.execute(query.replace('hour:8','hour:25'),context_value=ctx).errors)
            res = schema.execute(query,context_value=ctx)
            self.assertFalse(res.errors,res.errors)
            res = schema.execute('{fioRecentPayout fioPreferences{terse hour}}',context_value=ctx)
            self.assertFalse(res.errors,res.errors)
            self.assertEqual(res.data['fioRecentPayout'],'350 MXN')
            self.assertEqual(res.data['fioPreferences'],dict(terse=True,hour=8))

    def test_repeat_to_attached_signup(self):
        from achievements.models import UserReferral
        user = self.user
        guest = User.objects.create_user(username='invitee',firebase_uid='invitee')
        guest.onboarded_at=timezone.now()
        guest.save(update_fields=['onboarded_at'])
        UserReferral.objects.create(referrer_user=user,referred_user=guest,referrer_identifier=user.username)
        for i in (1,2):
            work = FioWork.objects.create(user=user,account=self.account,kind='reply',dedupe=str(i))
            FioWork.objects.filter(pk=work.pk).update(created_at=self.now-timedelta(days=i))
        out = report(timezone.now(),{guest.pk,user.pk},[],set())
        self.assertEqual((out['repeat'],out['advocates'],out['signups']),(1,1,1))
        self.assertEqual(report(timezone.now(),{user.pk},[],set())['signups'],0)

    def test_refund_and_pix_remainder(self):
        from .fio_retention import transfer_stage
        from payment_accounts.models import InfiniaJourney, PaymentBridgeTransfer
        row = InfiniaJourney(direction='to_bank',stage='returning_remainder',destination_snapshot={'pix_charge':True})
        self.assertEqual(transfer_stage(row),'completed')
        row.bridge = PaymentBridgeTransfer(pk=10,status='refunded')
        self.assertEqual(transfer_stage(row),'refunded')

    @patch('notifications.utils.send_push_notification')
    def test_notification_is_atomic_and_deduplicated(self, push):
        from notifications.models import Notification
        pref = FioPreferences.objects.create(account=self.account,rates=True)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                send(pref,'fio-digest:2026-12-28','private')
            push.assert_not_called()
        push.assert_called_once()
        note = Notification.objects.get(user=self.user,data__type='fio_alert')
        self.assertEqual(note.data['fio_event'],'digest')
        self.assertNotIn('private',note.message)
