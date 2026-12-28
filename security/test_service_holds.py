from django.test import TestCase
from django.utils import timezone
from users.models import User, Business, Account
from users.models_employee import BusinessEmployee
from financieras.models import Financiera
from .models import UserBan
from .service_holds import audit, reconcile, denied, review_matches


class HoldsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='hold',firebase_uid='hold')
        self.other = User.objects.create(username='other',firebase_uid='other')
        self.biz = Business.objects.create(name='shop')
        self.account = Account.objects.create(user=self.user,business=self.biz,account_type='business')
        self.role = BusinessEmployee.objects.create(user=self.user,business=self.biz,role='owner')
        self.listing = Financiera.objects.create(owner=self.user,name='shop',country_code='BR',whatsapp='5511223344')

    def test_save(self):
        ban = UserBan.objects.create(user=self.user,ban_type='permanent',reason='fraud')
        self.assertFalse(Financiera.objects.visible().exists())
        self.role.refresh_from_db()
        self.assertFalse(self.role.is_active)
        self.assertTrue(denied(self.other.pk,self.biz.pk))
        self.assertFalse(denied(self.other.pk))
        self.assertFalse(any(audit().values()))
        UserBan.objects.filter(pk=ban.pk).update(deleted_at=timezone.now())
        self.assertTrue(denied(business_id=self.biz.pk))

    def test_backfill(self):
        other = Financiera.objects.create(owner=self.other,name='other',country_code='BR',whatsapp='5511223344')
        UserBan.objects.bulk_create([UserBan(user=self.user,ban_type='permanent',reason='fraud')])
        self.assertTrue(denied(self.user.pk))
        self.assertEqual(audit()['financieras'],1)
        self.assertEqual(review_matches()['contact_listings'],[other.pk])
        self.assertEqual(reconcile()['accounts'],1)
        self.assertFalse(any(reconcile().values()))
        self.assertTrue(Financiera.objects.visible().filter(pk=other.pk).exists())

    def test_temporary(self):
        UserBan.objects.create(user=self.user,ban_type='temporary',reason='fraud')
        self.account.refresh_from_db()
        self.assertIsNone(self.account.owner_ban_suspended_at)
        self.assertFalse(any(audit().values()))

    def test_payment_and_prepared_send(self):
        from types import SimpleNamespace
        from payments.bsc_flow import prepare_bsc_payment
        from send.bsc_flow import submit_bsc_send
        UserBan.objects.create(user=self.user, ban_type='permanent', reason='fraud')
        invoice = SimpleNamespace(merchant_account=self.account, merchant_business_id=self.biz.pk)
        self.assertFalse(prepare_bsc_payment(self.other, {}, invoice)['success'])
        send = SimpleNamespace(sender_user_id=self.other.pk, recipient_user_id=self.user.pk)
        self.assertFalse(submit_bsc_send(self.other, send, 0, 1, 'unused')['success'])

    def test_connected_services_and_unrelated_business(self):
        from unittest.mock import patch
        from agent_mail.models import Mailbox
        from agent_api.models import AgentApiKey
        from whatsapp_link.models import WhatsAppLink
        from marketplace.models import Store
        shop = Store.objects.create(owner=self.user, owner_account=self.account, status='active', name='shop')
        key = AgentApiKey.objects.create(user=self.user, address='0x'+'ab'*20)
        box = Mailbox.objects.create(user=self.user, local_part='testhold')
        link = WhatsAppLink.objects.create(user=self.user, provider='whatsmeow', state='linked')
        separate = Business.objects.create(name='separate')
        Account.objects.create(user=self.other, business=separate, account_type='business')
        role = BusinessEmployee.objects.create(user=self.user, business=separate, role='manager')
        UserBan.objects.bulk_create([UserBan(user=self.user, ban_type='permanent', reason='fraud')])
        with patch('whatsapp_link.service.unlink') as unlink, self.captureOnCommitCallbacks(execute=True):
            reconcile()
        unlink.assert_called_once_with(self.user, grant=link.grant)
        for row in (box, key, role, shop):
            row.refresh_from_db()
        self.assertEqual(box.status, 'paused')
        self.assertIsNotNone(key.revoked_at)
        self.assertFalse(role.is_active)
        self.assertFalse(shop.is_open)
        self.assertFalse(denied(self.other.pk, separate.pk))
