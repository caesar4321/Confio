from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone
from users.models import Account, User
from . import fio_metrics as metrics, service
from .models import FioWork
from .fio_choices import choice
from .engine import verified_result
from .needs import CATEGORIES


class ActivationTests(TestCase):
    def test_no_finance_survey_on_fio_clients(self):
        from types import SimpleNamespace
        from . import guide, first_use
        user = User.objects.create_user(username='fio-guide', firebase_uid='fio-guide')
        meta = {'HTTP_X_FIO_ONBOARDING': '2'}
        viewer = SimpleNamespace(user=user, account_type='personal', is_employee=False, request_meta=meta)
        with patch('assistant.guide.conf.get', side_effect=lambda k: True if k == 'ASSISTANT_GUIDE_ENABLED' else []), patch(
                'assistant.guide._state', return_value=SimpleNamespace(personal=True, employee=False)):
            self.assertIsNone(guide.current_key(viewer, meta))
        self.assertFalse(first_use.due(viewer))

    def test_windows(self):
        now = timezone.now()
        d = timedelta(days=1)
        at = now-8*d
        starts = {1:at, 2:at, 3:now-d, 4:now, 5:at}
        events = [(1,at,'a'),(1,at,'a'),(1,at+2*d,'b'),(2,at+d,'a'),(2,at+6*d,'b'),
                  (3,now-d,'a'),(4,now,'a'),(5,at-d,'a'),(5,at,'b'),(5,at,'b'),(5,at+7*d,'c')]
        r = metrics.score(starts, events, now)
        self.assertEqual(r['first_24h'], dict(success=3,eligible=4,pct=75))
        self.assertEqual(r['second_7d'], dict(success=2,eligible=3,pct=66.67))
        self.assertEqual(r['second_after_first_day_7d'], dict(success=1,eligible=2,pct=50))
        self.assertIsNone(metrics.score({},[],now)['first_24h']['pct'])

    def test_real_signup_cohort(self):
        launch = metrics.begin().created_at
        self.assertEqual(metrics.begin().created_at, launch)
        for name in ['julianmoonluna','confio4world','confio4brasil','outside','inactivechat']:
            user = User.objects.create_user(username=name, firebase_uid=name, email=name+'@example.org',
                                            onboarded_at=timezone.now())
            account = Account.objects.create(user=user,account_type='personal',account_index=0)
            if name != 'inactivechat':
                for k in ['brief','reply']:
                    FioWork.objects.create(user=user,account=account,kind=k,dedupe=k)
        r = metrics.activation(timezone.now()+timedelta(days=8))
        self.assertEqual(r['first_24h'],dict(success=1,eligible=2,pct=50))
        self.assertEqual(r['second_7d']['success'],0)

    def test_tools(self):
        self.assertFalse(verified_result('get_exchange_rate', {'disponible':False}))
        self.assertFalse(verified_result('start_store_task', {'estado':'empezando'}))
        self.assertEqual(verified_result('start_store_task', {'estado':'ofertas','ofertas':3}),'comparison')
        self.assertTrue({'whatsapp','mail','reservation','receipt_split','price_watch'} <= CATEGORIES.keys())

    @patch('assistant.service.run_turn')
    def test_choice_in_real_thread(self, run):
        user = User.objects.create_user(username='outside',firebase_uid='aa',email='u@example.org')
        account = Account.objects.create(user=user,account_type='personal',account_index=0)
        for text, target in [('¿Qué es Confío?', 'discovery'),('Preciso de um empréstimo','credit')]:
            result = service.ask(user, account, None, {'account_type':'personal','account_index':0,'business_id':None}, text)
            self.assertEqual(result.actions,[{'type':'fio_choices','target':target}])
            self.assertLess(len(result.reply_message.body),200)
        run.assert_not_called()
        self.assertFalse(FioWork.objects.exists())
        self.assertIsNone(choice('Paga el crédito a Ana'))
        self.assertIsNone(choice('Quiero un préstamo de 500'))
