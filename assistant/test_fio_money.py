from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from graphql import GraphQLError

from agent_tasks import offers
from inbox.models import SupportMessage
from users.models import User, Account
from . import fio_prices as prices
from .engine import Toolbelt


class MoneyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ana', email='ana@example.com', firebase_uid='money-1')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.item = dict(title='Sony XM5 negro', site='amazon.com.mx', store='Amazon', pay_text='test', price='$900.00')
        self.key = offers.post(self.user, 'Sony XM5', 'MX', [self.item])
        for target in ('agent_tasks.offers.available', 'assistant.conf.get'):
            mock = patch(target, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def follow(self):
        return prices.follow(self.user, self.account, self.key, 0, False)

    def test_api(self):
        from config.schema import schema
        with patch('inbox.schema.get_context_models', return_value=(self.user, self.account, None, {})):
            def run(query):
                res = schema.execute(query, context_value=SimpleNamespace(user=self.user))
                self.assertFalse(res.errors, res.errors)
                return res.data
            query = 'mutation { fioFollowPrice(offersId:"%s",index:0,pt:false){id} }' % self.key
            pk = run(query)['fioFollowPrice']['id']
            self.assertEqual(run(query)['fioFollowPrice']['id'], pk)
            self.assertEqual(run('{fioPriceWatches{id price}}')['fioPriceWatches'], [dict(id=pk, price='$900.00')])
            run('mutation {fioStopPrice(id:"%s"){ok}}' % pk)
            self.assertFalse(prices.Watch.objects.exists())

    def test_owner_and_index(self):
        user = User.objects.create_user(username='bob', email='bob@example.com', firebase_uid='money-2')
        account = Account.objects.create(user=user, account_type='personal', account_index=0)
        with self.assertRaises(GraphQLError):
            prices.follow(user, account, self.key, 0, False)
        with self.assertRaises(GraphQLError):
            prices.follow(self.user, self.account, self.key, -1, False)

    @patch('agent_tasks.offers.search')
    def test_drop_only_once(self, search):
        row = self.follow()
        search.return_value = [dict(self.item, price='$800.00')]
        for _ in range(2):
            prices.Watch.objects.update(next_check=timezone.now()-timedelta(seconds=1))
            prices.sweep()
            prices.sweep()
        self.assertEqual(search.call_count, 2)
        self.assertEqual(SupportMessage.objects.filter(body__contains='precio más bajo').count(), 1)
        row.refresh_from_db()
        self.assertEqual(row.best, 800)

    @patch('agent_tasks.offers.search')
    def test_wrong_variant_and_expiry(self, search):
        self.follow()
        search.return_value = [dict(self.item, title='Sony XM4', price='$20.00')]
        prices.Watch.objects.update(next_check=timezone.now())
        prices.sweep()
        self.assertEqual(prices.Watch.objects.get().best, 900)
        prices.Watch.objects.update(expires=timezone.now())
        prices.sweep()
        self.assertFalse(prices.Watch.objects.exists())

    @patch('users.cashflow.month_insights')
    def test_private_recurring(self, insights):
        v = SimpleNamespace(user=self.user, account=self.account, account_type='personal', business_id=None,
                            is_employee=True, tz=timezone.get_current_timezone())
        belt = SimpleNamespace(viewer=v)
        self.assertFalse(Toolbelt.get_recurring_payments(belt)['disponible'])
        insights.assert_not_called()
        v.is_employee = False
        insights.return_value.recurring = [SimpleNamespace(name='Gym', expected_day=2,
            expected_amount=Decimal(10), observations=[('2026-10-02', 10), ('2026-11-03', 10)])]
        self.assertIn('get_recurring_payments', Toolbelt.PERSONAL_DATA_TOOLS)
        result = Toolbelt.get_recurring_payments(belt)['posibles_pagos'][0]
        self.assertEqual(result['evidencia'][1]['total_mes_usd'], '10.00')
