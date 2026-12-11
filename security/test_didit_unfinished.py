"""A Didit session the person left unfinished is not "En revisión": the app
offers to continue the same session instead."""
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from security.didit import DiditAPIError, ensure_pending_didit_verification, resume_didit_resubmission, sync_didit_session
from security.models import UNFINISHED_DETAIL, IdentityVerification
from security.schema import SecurityQuery

User = get_user_model()
URL = 'https://verify.didit.me/session/unfinished1'


class UnfinishedSessionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='unfinished', password='x', firebase_uid='unfinished-uid')
        self.row = ensure_pending_didit_verification(user=self.user, session_id='sess-u')
        self.status = 'In Progress'
        patcher = patch('security.didit._didit_request', side_effect=self._didit)
        self.didit = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch('security.didit.create_notification')
        self.notify = patcher.start()
        self.addCleanup(patcher.stop)

    def _didit(self, method, path, **kwargs):
        if 'include=resubmissions' in path:
            return {'resubmissions': []}
        return {'session_id': 'sess-u', 'status': self.status, 'session_url': URL, 'reviews': [],
                'vendor_data': {'user_id': self.user.id, 'account_type': 'personal'}}

    def _sync(self):
        verification, _ = sync_didit_session(session_id='sess-u')
        return verification

    def _listed(self):
        info = SimpleNamespace(context=SimpleNamespace(user=self.user))
        return {doc.id: doc for doc in SecurityQuery().resolve_my_identity_documents(info)}[str(self.row.pk)]

    def test_in_progress_asks_the_person_to_continue(self):
        verification = self._sync()
        self.assertEqual(verification.status, 'pending')
        self.assertTrue(verification.is_unfinished)
        self.assertFalse(verification.needs_person_action)
        listed = self._listed()
        self.assertTrue(listed.action_required)
        self.assertEqual(listed.action_detail, UNFINISHED_DETAIL)
        self.assertEqual(verification.status_detail, UNFINISHED_DETAIL)

    def test_not_started_asks_too(self):
        self.status = 'Not Started'
        self.assertTrue(self._sync().is_unfinished)
        self.assertTrue(self._listed().action_required)

    def test_in_review_still_reads_as_review(self):
        self.status = 'In Review'
        verification = self._sync()
        self.assertFalse(verification.is_unfinished)
        listed = self._listed()
        self.assertFalse(listed.action_required)
        self.assertIsNone(listed.action_detail)

    def test_our_own_review_hold_is_not_unfinished(self):
        self._sync()
        row = IdentityVerification.all_documents.get(pk=self.row.pk)
        row.risk_factors = {**row.risk_factors, 'requires_review': True}
        row.save(update_fields=['risk_factors'])
        self.assertFalse(row.is_unfinished)
        self.assertFalse(self._listed().action_required)

    def test_no_push_for_an_unfinished_session(self):
        self._sync()
        self.notify.assert_not_called()

    def test_resume_reopens_the_same_session(self):
        self._sync()
        self.assertEqual(resume_didit_resubmission(user=self.user, verification_id=str(self.row.pk)), URL)
        self.assertEqual(IdentityVerification.all_documents.filter(user=self.user).count(), 1)

    def test_resume_refuses_once_the_person_finished(self):
        self._sync()
        self.status = 'In Review'
        with self.assertRaises(DiditAPIError):
            resume_didit_resubmission(user=self.user, verification_id=str(self.row.pk))
        self.assertFalse(self._listed().action_required)

    def test_a_sent_back_document_left_half_done_stays_listed(self):
        from django.utils import timezone
        IdentityVerification.all_documents.filter(pk=self.row.pk).update(status='verified', verified_at=timezone.now())
        self._sync()
        newer = ensure_pending_didit_verification(user=self.user, session_id='sess-u2')
        IdentityVerification.all_documents.filter(pk=newer.pk).update(status='verified', verified_at=timezone.now())
        self.assertTrue(self._listed().action_required)
