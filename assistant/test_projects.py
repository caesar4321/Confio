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
