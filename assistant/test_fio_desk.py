from types import SimpleNamespace as Obj
from unittest.mock import patch, Mock
from graphql_jwt.decorators import ResolveInfo
from django.test import SimpleTestCase
from graphql import GraphQLError
from notifications.fcm_service import fio_push_allowed
from .fio_schema import MailReplyPreview, personal


class FioDeskTests(SimpleTestCase):
    def test_preferences_cannot_mute_finance_or_review(self):
        prefs = Obj(push_fio_daily=False, push_fio_updates=False)
        for source, event, allowed in [('assistant_daily', '', False), ('fio_price', '', False), ('whatsapp_link', 'result', False),
                                        ('whatsapp_link', 'review', True), ('agent_task', 'payment', True)]:
            notice = Obj(notification_type='SYSTEM', data={'type': source, 'fio_event': event})
            self.assertEqual(fio_push_allowed(prefs, notice), allowed)
            for name in ('PAYMENT_SENT', 'SECURITY'):
                notice.notification_type = name
                self.assertTrue(fio_push_allowed(prefs, notice))

    def test_account_boundary(self):
        with patch('inbox.schema.get_context_models', return_value=(
                Obj(pk=1), Obj(account_type='personal', user_id=2), None, {})):
            with self.assertRaises(GraphQLError):
                personal(Obj())

    def test_mail_rejects_private_or_stale_sources(self):
        user = Obj(pk=1, is_authenticated=True)
        info = Mock(spec=ResolveInfo, context=Obj(user=user))
        row = Obj(pk=42, sent=False, code_used_at=None, sealed='', mailbox=Obj(), key='file', received_at=None)
        with patch('assistant.fio_schema.personal', return_value=(user, Obj())), \
             patch('agent_mail.schema._personal', return_value=user), \
             patch('agent_mail.schema._mine', return_value=row), \
             patch('agent_mail.errands.crypto.unseal', return_value={'from':'sender@example.com'}), \
             patch('agent_mail.errands._signed_from', return_value=(Obj(pk=43), {})) as latest, \
             patch('agent_mail.store.read', return_value=b'') as read, \
             patch('agent_mail.mime.parse', return_value=Obj(claims_confio=False)), \
             patch('agent_mail.errands._private', return_value=True) as private, \
             patch('agent_mail.mime.thread_ids', return_value={'message_id':'abc'}), \
             patch('agent_mail.mime.shown_body', return_value=('Hi', False)), \
             patch('assistant.fio_intake.run', return_value=('Hello', None)) as draft:
            with self.assertRaises(GraphQLError):
                MailReplyPreview.mutate(None, info, mail_id='42')
            read.assert_not_called()
            latest.return_value = (row, {})
            with self.assertRaises(GraphQLError):
                MailReplyPreview.mutate(None, info, mail_id='42')
            draft.assert_not_called()
            private.return_value = False
            self.assertEqual(MailReplyPreview.mutate(None, info, mail_id='42').draft, 'Hello')
