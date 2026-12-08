"""Review 2026-12-08.

1. «Tu día» told Dirleu his $CONFIO purchase "no figura" when he had made it 8 minutes after asking: it now sees
   what the person did (confirmed movements), with times.
2. A mass-mailed conference invite was told as «una cita… ¿Le respondo?»: a mailing is a fact of its headers.
3. Alexander, stuck on 5.4.6 with 5.4.8 out, was told three times it was a fault nobody could fix: the assistant
   now knows the build and the store's latest.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from assistant import daily_brief
from assistant.gmail import chat, crypto, followups, reader, text
from assistant.gmail.models import MailNeed
from assistant.prompts import app_version_line, build_system_prompt
from assistant.test_gmail_chat import GmailChatTest
from assistant.test_gmail_pilot import gmail_message, model_answer
from users.models import Account

LOCAL = datetime(2026, 12, 8, 8, 0, tzinfo=dt_timezone(timedelta(hours=-3)))
NOW = LOCAL.astimezone(dt_timezone.utc)


class BriefSeesWhatTheyDidTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username='review34', firebase_uid='review34')
        Account.objects.create(user=self.user, account_type='personal', account_index=0)

    def _movements(self, *rows):
        return patch('assistant.engine.movements_data', side_effect=lambda viewer, back, *a: {
            'movimientos': list(rows) if back == 0 else []})

    def test_a_purchase_after_the_answer_comes_with_its_time(self):
        bought = {'id': 9, 'fecha': '2026-12-08 01:59', 'tipo': 'compra de CONFIO en la preventa', 'sentido': 'salió',
                  'monto_usd': '21.00'}
        old = {'id': 3, 'fecha': '2026-11-20 10:00', 'tipo': 'recarga desde tu banco', 'sentido': 'entró',
               'monto_usd': '5.00'}
        with self._movements(old, bought):
            items = daily_brief._done_items(self.user, NOW, LOCAL)
        self.assertEqual(items, [{'cuando': 'hoy', 'hora': '01:59', 'que': 'compra de CONFIO en la preventa',
                                  'sentido': 'salió', 'monto_usd': '21.00'}])

    def test_the_asset_comes_along_and_the_list_is_bounded(self):
        rows = [{'id': n, 'fecha': f'2026-12-0{1 + n % 7} 0{n % 10}:00', 'tipo': 'venta en Oro y Bitcoin',
                 'sentido': 'entró', 'monto_usd': '1.00', 'activo': 'Tether Gold (XAUT)'} for n in range(20)]
        with self._movements(*rows):
            items = daily_brief._done_items(self.user, NOW, LOCAL)
        self.assertEqual(len(items), 12)
        self.assertEqual(items[-1]['activo'], 'Tether Gold (XAUT)')
        self.assertEqual((items[-1]['cuando'], items[-1]['hora']), ('ayer', '06:00'))  # the newest twelve, oldest first

    def test_last_month_is_read_when_the_window_crosses_it(self):
        local = datetime(2026, 12, 2, 8, 0, tzinfo=LOCAL.tzinfo)
        calls = []
        with patch('assistant.engine.movements_data',
                   side_effect=lambda viewer, back, *a: calls.append(back) or {'movimientos': []}):
            daily_brief._done_items(self.user, local.astimezone(dt_timezone.utc), local)
        self.assertEqual(calls, [0, 1])

    def test_a_failure_or_no_personal_account_gives_nothing(self):
        with patch('assistant.engine.movements_data', side_effect=RuntimeError('db')):
            self.assertEqual(daily_brief._done_items(self.user, NOW, LOCAL), [])
        Account.objects.filter(user=self.user).update(account_index=1)
        self.assertEqual(daily_brief._done_items(self.user, NOW, LOCAL), [])

    def test_the_rule_says_a_done_action_is_not_pending(self):
        self.assertIn('"lo_que_hizo"', daily_brief.INSTRUCTIONS)
        self.assertIn('nunca digas que falta, que no figura o que no se registró', daily_brief.INSTRUCTIONS)


def _list_mail(**headers):
    extra = tuple(headers.items())
    return text.parse(gmail_message(subject='Invitación Conferencia: Peritaje', sender='Centro <info@cp.example>',
                                    extra=extra))


class MailingListFactTests(SimpleTestCase):
    def test_list_headers_make_a_mailing(self):
        self.assertTrue(_list_mail(**{'List-Unsubscribe': '<mailto:u@cp.example>'}).to_a_list)
        self.assertTrue(_list_mail(**{'List-Id': 'Novedades <news.cp.example>'}).to_a_list)
        self.assertTrue(_list_mail(Precedence='bulk').to_a_list)
        self.assertFalse(_list_mail().to_a_list)
        self.assertFalse(_list_mail(Precedence='first-class').to_a_list)
        self.assertTrue(_list_mail(Precedence='bulk').for_model(500)['enviado_a_una_lista'])
        self.assertFalse(_list_mail().for_model(500)['enviado_a_una_lista'])


class MailingListDetectTests(GmailChatTest):
    def detect(self, mail, **answer):
        fields = {'kind': 'reply', 'due_date': None, 'amount': None, 'currency': None, 'summary': None, **answer}
        self.openai_post.return_value = model_answer(**fields)
        return reader.detect(mail, datetime.now().date())

    def test_a_mailing_waits_for_nobodys_reply(self):
        mailing = _list_mail(**{'List-Unsubscribe': '<mailto:u@cp.example>'})
        self.assertIsNone(self.detect(mailing, kind='reply'))
        found = self.detect(mailing, kind='appointment', replies=['Ahí estaré'])
        self.assertEqual((found['kind'], found['replies'], found['to_a_list']), ('appointment', [], True))
        self.assertEqual(self.detect(mailing, kind='payment')['kind'], 'payment')  # Claro's own bill still counts
        self.assertFalse(self.detect(_list_mail(), kind='reply')['to_a_list'])

    def test_the_judge_is_told_what_the_fact_means(self):
        self.detect(_list_mail(Precedence='bulk'), kind='none')
        payload = self.openai_post.call_args.args[0]
        self.assertIn('enviado_a_una_lista true', payload['instructions'])
        self.assertIn('"enviado_a_una_lista": true', payload['input'])

    def test_no_reply_offer_or_follow_up_for_a_mailing(self):
        connection = self.connect()
        need = MailNeed.objects.create(connection=connection, source_key='k-list', kind='appointment',
                                       sealed=crypto.seal({'id': 'abc123', 'amount': None, 'currency': None,
                                                           'summary': 'Invitación a una conferencia.',
                                                           'sender': 'Centro', 'from_key': 'cp',
                                                           'to_a_list': True}))
        chat.tell(connection, need, self.mail(subject='Invitación Conferencia'))
        [post] = self.posts()
        self.assertIn('Parece una cita o una reunión.', post.body)
        self.assertNotIn('¿Le respondo?', post.body)
        self.assertEqual([a['type'] for a in post.metadata['actions']], ['mail_notice'])
        MailNeed.objects.filter(pk=need.pk).update(told_at=datetime.now(dt_timezone.utc) - timedelta(days=2))
        need.refresh_from_db()
        with patch.object(followups.config, 'thread_consented', return_value=True), \
                patch.object(followups, 'step', return_value=1):
            self.assertIsNone(followups._due_for([need], datetime.now(dt_timezone.utc)))


class AppVersionTests(SimpleTestCase):
    def test_an_old_build_is_named_with_the_store_and_the_latest(self):
        line = app_version_line(('5.4.6', '5.4.8', 'ios'))
        self.assertIn('versión 5.4.6', line)
        self.assertIn('la última en el App Store es la 5.4.8', line)
        self.assertIn('sigue en la 5.4.6', line)
        self.assertIn('Google Play', app_version_line(('5.4.6', '5.4.10', 'android')))  # 10 > 8, not text order

    def test_current_or_unknown(self):
        self.assertEqual(app_version_line(('5.4.8', '5.4.8', 'android')), ' Su app: versión 5.4.8 (la última).')
        self.assertEqual(app_version_line(('5.4.9', '5.4.8', 'android')), ' Su app: versión 5.4.9 (la última).')
        self.assertEqual(app_version_line(('5.4.6', '', 'ios')), '')  # store unknown: never "la última"
        self.assertEqual(app_version_line(('5.4.6', 'x.y', 'ios')), '')
        self.assertEqual(app_version_line(None), '')
        self.assertEqual(app_version_line(('beta', '5.4.8', 'ios')), '')

    def test_it_reaches_the_prompt(self):
        prompt = build_system_prompt(first_name='Alexander', account_label='personal', country='PE', screen='Home',
                                     local_now='2026-12-08 08:19', destinations=[],
                                     app_versions=('5.4.6', '5.4.8', 'android'))
        self.assertIn('Fecha y hora local: 2026-12-08 08:19. Su app: versión 5.4.6; la última en Google Play', prompt)


class AppVersionLookupTests(TestCase):
    def test_reads_the_request_and_the_policy(self):
        from security.models import AppVersionPolicy

        from assistant.engine import _app_versions

        AppVersionPolicy.objects.update_or_create(platform='android', defaults={'latest_version': '5.4.8'})
        viewer = SimpleNamespace(request_meta={'HTTP_X_CONFIO_PLATFORM': 'android'})
        with patch('users.paid_offers.app_version', return_value='5.4.6'):
            self.assertEqual(_app_versions(viewer), ('5.4.6', '5.4.8', 'android'))
        with patch('users.paid_offers.app_version', return_value=''):
            self.assertIsNone(_app_versions(viewer))
        with patch('users.paid_offers.app_version', side_effect=RuntimeError('x')):
            self.assertIsNone(_app_versions(viewer))


class PresaleCountsInDollarsTests(SimpleTestCase):
    """Dirleu's $CONFIO purchase: its ledger row is 104.7 CONFIO received, so no movements list ever showed it."""

    def _row(self, **purchase):
        from decimal import Decimal

        from users.test_cashflow import row

        fields = {'status': 'completed', 'cusd_amount_exact': Decimal('20.999999999994700746'),
                  'cusd_amount': Decimal('21.00'), **purchase}
        return row('presale', direction='received', token='CONFIO', amount='104.708603',
                   presale_purchase=SimpleNamespace(**fields) if fields.pop('exists', True) else None)

    def _ctx(self):
        from users.cashflow import ViewerContext

        return ViewerContext(user=SimpleNamespace(id=1, is_authenticated=True), account=None,
                             account_type='personal', business_id=None, owner_id=1)

    def test_a_completed_purchase_is_the_dollars_that_left(self):
        from decimal import Decimal

        from users.cashflow import classify

        m = classify(self._row(), self._ctx())
        self.assertEqual((m.kind, m.direction, m.amount, m.product, m.batch_id),
                         ('investment_in', 'sent', Decimal('21.00'), 'presale', None))

    def test_legacy_rows_use_the_plain_amount(self):
        from decimal import Decimal

        from users.cashflow import classify

        self.assertEqual(classify(self._row(cusd_amount_exact=None), self._ctx()).amount, Decimal('21.00'))

    def test_nothing_unless_completed(self):
        from users.cashflow import classify

        for status in ('pending', 'processing', 'failed', 'refunded'):
            self.assertIsNone(classify(self._row(status=status), self._ctx()), status)
        self.assertIsNone(classify(self._row(exists=False), self._ctx()))
        self.assertIsNone(classify(self._row(cusd_amount_exact=None, cusd_amount=None), self._ctx()))
