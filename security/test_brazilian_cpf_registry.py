"""A Brazilian document stands only on a registry-matched CPF (2026-12-08).

Since 2026-10-29 sessions ran on workflows without bra_cpf, so Brazilians were
verified on a checksum-valid OCR CPF alone. These tests cover the server's own
standalone lookup for sessions that did not run the check.
"""
import json
from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.test import TestCase
from django.utils import timezone

from security.didit import (
    BRAZILIAN_CPF_MISSING_MESSAGE,
    BRAZILIAN_CPF_REGISTRY_KEY,
    BRAZILIAN_CPF_RETRY_KEY,
    retry_pending_brazilian_cpf,
    sync_didit_session,
)
from security.models import IdentityVerification
from users.models import User

CPF = '52998224725'


def _response(payload):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


def _registry(match=True):
    return {
        'request_id': 'req-1',
        'database_validation': {
            'status': 'Approved' if match else 'Declined',
            'match_type': 'full_match' if match else 'no_match',
            'validations': [{
                'service_id': 'bra_cpf',
                'outcome_code': 'MATCH' if match else 'NO_MATCH',
                'validation': {
                    'identification_number': 'full_match' if match else 'no_match',
                    'date_of_birth': 'full_match' if match else 'no_match',
                },
                'source_data': {'identification_number': CPF} if match else {},
            }],
        },
    }


class _BrazilianSyncCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='br', firebase_uid='br-uid', phone_country='BR')
        self.posts = []

    def decision(self, session_id, *, country='BRA', tax_number=CPF, document_type='Identity Card'):
        id_check = {
            'nationality': country, 'document_type': document_type,
            'document_number': 'RG123456', 'issuing_state': country,
        }
        if tax_number:
            id_check['extra_fields'] = {'tax_number': tax_number}
        return {
            'session_id': session_id, 'status': 'Approved',
            'vendor_data': json.dumps({'user_id': self.user.id, 'account_type': 'personal'}),
            'first_name': 'Ana', 'last_name': 'Silva', 'date_of_birth': '1990-01-01',
            'id_verifications': [id_check],
        }

    def run_sync(self, decision, registry=None):
        def request(method, url, **kwargs):
            if '/database-validation/' in url:
                self.posts.append(kwargs.get('files'))
                if isinstance(registry, Exception):
                    raise registry
                return _response(registry)
            return _response(decision)
        with patch('security.didit.requests.request', side_effect=request):
            verification, _ = sync_didit_session(session_id=decision['session_id'], expected_user=self.user)
        return verification



class BrazilianRegistryCpfTests(_BrazilianSyncCase):
    def test_a_registry_match_verifies_and_is_kept(self):
        verification = self.run_sync(self.decision('s-match'), _registry(True))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(verification.document_number, CPF)
        self.assertEqual(verification.risk_factors[BRAZILIAN_CPF_REGISTRY_KEY]['result'], 'full_match')
        self.assertEqual(len(self.posts), 1)

        # A resync reuses the stored match: no second paid lookup.
        verification = self.run_sync(self.decision('s-match'), _registry(False))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(len(self.posts), 1)

    def test_a_registry_mismatch_goes_to_review(self):
        verification = self.run_sync(self.decision('s-nomatch'), _registry(False))
        self.assertEqual(verification.status, 'pending')
        self.assertTrue(verification.risk_factors['requires_review'])
        self.assertEqual(verification.risk_factors['brazilian_cpf_validation']['result'], 'review_required')

        # A webhook resend stays in review without a second paid lookup.
        verification = self.run_sync(self.decision('s-nomatch'), _registry(True))
        self.assertEqual(verification.status, 'pending')
        self.assertEqual(len(self.posts), 1)

    def test_no_cpf_on_the_document_is_rejected_without_a_lookup(self):
        verification = self.run_sync(
            self.decision('s-rnm', tax_number=None, document_type='Residence Permit'), _registry(True))
        self.assertEqual(verification.status, 'rejected')
        self.assertEqual(verification.rejected_reason, BRAZILIAN_CPF_MISSING_MESSAGE)
        self.assertEqual(self.posts, [])

    def test_a_missing_cpf_on_an_extra_document_is_pushed_once(self):
        from security.didit import ensure_pending_didit_verification
        decision = self.decision('s-extra-rnm', tax_number=None, document_type='Residence Permit')
        decision['workflow_id'] = 'ecfcc905-92cd-44a2-87fd-243149a5b8f7'
        ensure_pending_didit_verification(user=self.user, session_id='s-extra-rnm', account_type='personal',
                                          document_request={'id_country': '', 'document_types': ['DL', 'ID', 'P']})
        with patch('security.didit._notify_brazilian_cpf_missing') as push, \
                patch('security.didit._notify_verification_status_change') as generic:
            verification = self.run_sync(decision, _registry(True))
            self.run_sync(decision, _registry(True))  # Didit repeats the webhook
        self.assertTrue(verification.is_additional_document)
        self.assertEqual(verification.rejected_reason, BRAZILIAN_CPF_MISSING_MESSAGE)
        self.assertEqual(push.call_count, 1)
        generic.assert_not_called()

    def test_an_unreachable_registry_waits_for_the_hourly_retry(self):
        verification = self.run_sync(self.decision('s-down'), requests.ConnectionError('down'))
        self.assertEqual(verification.status, 'pending')
        self.assertIn(BRAZILIAN_CPF_RETRY_KEY, verification.risk_factors)
        self.assertFalse(verification.risk_factors.get('requires_review'))

        verification = self.run_sync(self.decision('s-down'), _registry(True))
        self.assertEqual(verification.status, 'verified')
        self.assertNotIn(BRAZILIAN_CPF_RETRY_KEY, verification.risk_factors)

    def test_retries_past_the_window_go_to_review(self):
        verification = self.run_sync(self.decision('s-old'), requests.ConnectionError('down'))
        factors = dict(verification.risk_factors)
        factors[BRAZILIAN_CPF_RETRY_KEY] = (timezone.now() - timedelta(days=4)).isoformat()
        IdentityVerification.all_documents.filter(pk=verification.pk).update(risk_factors=factors)
        retry_pending_brazilian_cpf()
        verification.refresh_from_db()
        self.assertEqual(verification.status, 'pending')
        self.assertTrue(verification.risk_factors['requires_review'])
        self.assertNotIn(BRAZILIAN_CPF_RETRY_KEY, verification.risk_factors)

    def test_an_in_session_registry_match_needs_no_lookup(self):
        decision = self.decision('s-insession')
        decision['database_validations'] = [{
            'status': 'Approved', 'match_type': 'full_match', 'screened_data': {'tax_number': CPF},
            'validations': [{'service_id': 'bra_cpf', 'outcome_code': 'MATCH',
                             'validation': {'identification_number': 'full_match', 'date_of_birth': 'full_match'},
                             'source_data': {'identification_number': CPF}}],
        }]
        verification = self.run_sync(decision, _registry(False))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(self.posts, [])

    def test_the_august_backfill_evidence_survives_a_resync(self):
        verification = self.run_sync(self.decision('s-backfill'), requests.ConnectionError('down'))
        factors = dict(verification.risk_factors)
        factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        factors['didit'] = {**factors['didit'], 'cpf_database_validation_backfill': {
            'result': 'full_match', 'service_id': 'bra_cpf', 'provider_status': 'Approved',
            'match_type': 'full_match', 'outcome_code': 'MATCH',
            'field_matches': {'identification_number': 'full_match', 'date_of_birth': 'full_match'},
            'cpf_sha256': __import__('hashlib').sha256(CPF.encode()).hexdigest(),
        }}
        IdentityVerification.all_documents.filter(pk=verification.pk).update(risk_factors=factors)
        self.posts.clear()
        verification = self.run_sync(self.decision('s-backfill'), _registry(False))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(self.posts, [])
        self.assertIn('cpf_database_validation_backfill', verification.risk_factors['didit'])

    def test_other_countries_are_untouched(self):
        verification = self.run_sync(self.decision('s-arg', country='ARG', tax_number=None), _registry(False))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(self.posts, [])


class BrazilianCpfUnreadInReviewTests(_BrazilianSyncCase):
    """Didit held Guillermo's fourth try with the same residence permit "In Review" only because its CPF check
    could not run (2026-12-08): no CPF was read, so it is declined at once with the CPF message."""

    def held(self, session_id, warnings=('COULD_NOT_PERFORM_DATABASE_VALIDATION',), tax_number=None):
        from security.didit import ensure_pending_didit_verification
        decision = self.decision(session_id, tax_number=tax_number, document_type='Residence Permit')
        decision['status'] = 'In Review'
        decision['workflow_id'] = 'ecfcc905-92cd-44a2-87fd-243149a5b8f7'
        decision['decision_trace'] = {'status': 'In Review', 'status_warnings': [
            {'risk': risk, 'feature': 'DATABASE_VALIDATION'} for risk in warnings]}
        ensure_pending_didit_verification(user=self.user, session_id=session_id, account_type='personal',
                                          document_request={'id_country': '', 'document_types': ['DL', 'ID', 'P']})
        return decision

    def test_an_extra_document_held_only_for_the_unrun_cpf_check_is_declined_and_pushed(self):
        decision = self.held('s-held')
        with patch('security.didit._notify_brazilian_cpf_missing') as push:
            verification = self.run_sync(decision)
            self.run_sync(decision)
        self.assertTrue(verification.is_additional_document)
        self.assertEqual(verification.status, 'rejected')
        self.assertEqual(verification.rejected_reason, BRAZILIAN_CPF_MISSING_MESSAGE)
        self.assertEqual(push.call_count, 1)
        self.assertEqual(self.posts, [])

    def test_any_other_review_reason_stays_in_review(self):
        decision = self.held('s-held-other', warnings=('COULD_NOT_PERFORM_DATABASE_VALIDATION', 'POSSIBLE_FRAUD'))
        verification = self.run_sync(decision)
        self.assertEqual(verification.status, 'pending')

    def test_a_cpf_that_was_read_stays_in_review(self):
        verification = self.run_sync(self.held('s-held-cpf', tax_number=CPF))
        self.assertNotEqual(verification.rejected_reason, BRAZILIAN_CPF_MISSING_MESSAGE)
        self.assertEqual(verification.status, 'pending')

    def test_a_first_document_in_review_is_left_to_the_review(self):
        decision = self.held('s-held-primary')
        IdentityVerification.all_documents.filter(user=self.user).update(is_additional_document=False)
        verification = self.run_sync(decision)
        self.assertEqual(verification.status, 'pending')


class BrazilianCpfOnlyReviewTests(_BrazilianSyncCase):
    def held(self):
        decision = self.decision('s-review', tax_number=None, document_type='Residence Permit')
        decision['status'] = 'In Review'
        decision['id_verifications'][0]['status'] = 'Approved'
        warning = {'risk': 'COULD_NOT_PERFORM_DATABASE_VALIDATION', 'feature': 'DATABASE_VALIDATION'}
        decision['decision_trace'] = {'status': 'In Review', 'status_warnings': [warning]}
        decision['database_validations'] = [{'status': 'In Review', 'warnings': [warning], 'validations': []}]
        for key in ('face_matches', 'aml_screenings', 'liveness_checks'):
            decision[key] = [{'status': 'Approved'}]
        return decision

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_review_needs_registry_match_and_preserves_provider_status(self, read):
        row = self.run_sync(self.held(), _registry())
        self.assertEqual(row.status, 'verified')
        self.assertEqual(row.risk_factors['didit']['raw_status'], 'In Review')
        self.assertEqual(row.risk_factors[BRAZILIAN_CPF_REGISTRY_KEY]['result'], 'full_match')
        self.assertEqual(self.run_sync(self.held(), _registry()).status, 'verified')
        self.assertEqual(len(self.posts), 1)

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_mismatch_stays_held(self, read):
        row = self.run_sync(self.held(), _registry(False))
        self.assertEqual(row.status, 'pending')
        self.assertTrue(row.risk_factors['requires_review'])
        self.assertEqual(self.run_sync(self.held(), _registry()).status, 'pending')
        self.assertEqual(len(self.posts), 1)

    @patch('security.cpf_ocr.read_back_cpf')
    def test_other_holds_never_enter_ocr(self, read):
        for key in ('id_verifications', 'face_matches', 'aml_screenings', 'liveness_checks'):
            decision = self.held()
            decision[key][0]['status'] = 'Declined'
            self.assertEqual(self.run_sync(decision).status, 'pending')
        decision = self.held()
        decision['decision_trace']['status_warnings'].append({'risk': 'POSSIBLE_FRAUD'})
        self.assertEqual(self.run_sync(decision).status, 'pending')
        decision = self.held()
        decision['database_validations'] = [_registry(False)['database_validation']]
        self.assertEqual(self.run_sync(decision).status, 'pending')
        read.assert_not_called()
        self.assertFalse(self.posts)


    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_approval_after_commit_rechecks_provider_and_ignores_rotated_media(self, read):
        decision = self.held()
        decision['face_matches'][0]['source_image'] = 'expired'
        fresh = self.held()
        fresh['face_matches'][0]['source_image'] = 'renewed'
        with patch('security.didit._store_face_reference'), patch(
                'security.didit._didit_request', side_effect=[decision, fresh, {}]) as api:
            with self.captureOnCommitCallbacks(execute=True):
                row = self.run_sync(decision, _registry())
                self.assertEqual(api.call_count, 1)
            self.assertEqual(row.status, 'verified')
            self.assertEqual(api.call_count, 3)
            self.assertEqual(api.call_args.args, ('PATCH', '/v3/session/s-review/update-status/'))
            self.assertEqual(api.call_args.kwargs['payload']['new_status'], 'Approved')
            self.assertNotIn(CPF, str(api.call_args.kwargs))

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_no_write_after_reviewer_decision_or_changed_checks(self, read):
        from security.didit import approve_didit_cpf_review
        row = self.run_sync(self.held(), _registry())
        for changes in ({'status': 'Declined'}, {'status': 'Approved'}, {'reviews': [{'new_status': 'In Review'}]},
                        {'aml_screenings': [{'status': 'Declined'}]}, {'session_id': 'different'}):
            with patch('security.didit._didit_request', return_value={**self.held(), **changes}) as api:
                self.assertFalse(approve_didit_cpf_review(row.pk, 's-review'))
                api.assert_called_once_with('GET', '/v3/session/s-review/decision/')

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_registry_mismatch_or_local_rejection_never_writes(self, read):
        from security.didit import approve_didit_cpf_review
        row = self.run_sync(self.held(), _registry(False))
        with patch('security.didit._didit_request') as api:
            self.assertFalse(approve_didit_cpf_review(row.pk, 's-review'))
            IdentityVerification.all_documents.filter(pk=row.pk).update(status='verified', verified_at=timezone.now())
            self.assertFalse(approve_didit_cpf_review(row.pk, 's-review'))
            api.assert_not_called()

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    @patch('security.tasks.retry_didit_cpf_approval.apply_async')
    def test_write_failure_does_not_undo_local_verification(self, enqueue, read):
        from security.didit import DiditAPIError
        decision = self.held()
        with patch('security.didit._store_face_reference'), patch(
                'security.didit._didit_request', side_effect=[decision, decision, DiditAPIError('offline')]) as api:
            with self.assertLogs('security.didit', level='WARNING'), self.captureOnCommitCallbacks(execute=True):
                row = self.run_sync(decision, _registry())
            enqueue.assert_called_once_with(args=[row.pk, 's-review'], countdown=60)
            row.refresh_from_db()
            self.assertEqual(api.call_count, 3)
            self.assertEqual(row.status, 'verified')
            self.assertEqual(row.risk_factors['didit']['raw_status'], 'In Review')


class BrazilianBackImageTests(_BrazilianSyncCase):
    def back(self):
        decision = self.decision('s-back', tax_number=None)
        decision['id_verifications'][0]['back_image'] = 'https://media.didit.me/back?signature=secret'
        return decision

    @patch('security.face_step_up._rekognition')
    @patch('payment_accounts.compliance.fetch_didit_evidence')
    def test_read_back_then_require_registry_match(self, get, rekognition):
        get.return_value.content = b'\xff\xd8\xffmock'
        rekognition.return_value.detect_text.return_value = {'TextDetections': [
            {'Type': 'LINE', 'DetectedText': 'CPF 529.982.247-25', 'Confidence': 99},
        ]}
        verification = self.run_sync(self.back(), _registry(True))
        self.assertEqual(verification.status, 'verified')
        self.assertEqual(verification.document_number, CPF)
        self.assertEqual(self.posts[0]['tax_number'], (None, CPF))
        self.assertEqual(verification.risk_factors['didit']['cpf_source'], 'back_image')
        self.assertNotIn('signature=secret', str(verification.risk_factors))

    @patch('security.cpf_ocr.read_back_cpf', return_value=CPF)
    def test_back_alone_cannot_approve(self, read):
        verification = self.run_sync(self.back(), _registry(False))
        self.assertEqual(verification.status, 'pending')
        self.assertTrue(verification.risk_factors['requires_review'])

    @patch('security.cpf_ocr.read_back_cpf')
    def test_unavailable_retries(self, read):
        from security.cpf_ocr import BackImageUnavailable
        read.side_effect = [BackImageUnavailable(), CPF]
        verification = self.run_sync(self.back())
        self.assertEqual(verification.status, 'pending')
        self.assertIn(BRAZILIAN_CPF_RETRY_KEY, verification.risk_factors)
        self.assertFalse(self.posts)
        verification = self.run_sync(self.back(), _registry(True))
        self.assertEqual(verification.status, 'verified')
        self.assertNotIn(BRAZILIAN_CPF_RETRY_KEY, verification.risk_factors)

    @patch('security.cpf_ocr.read_back_cpf')
    def test_never_override_review_or_existing_check(self, read):
        decision = self.back()
        decision['status'] = 'In Review'
        self.assertEqual(self.run_sync(decision).status, 'pending')
        decision['status'] = 'Approved'
        decision.update(_registry(False))
        self.assertEqual(self.run_sync(decision).status, 'pending')
        read.assert_not_called()
        self.assertFalse(self.posts)

    def test_ocr_spaces_after_separators_preserve_confidence_and_checksum_rules(self):
        from security.cpf_ocr import _candidate
        item = {'Type': 'LINE', 'DetectedText': 'CPF: 529. 982.247-25', 'Confidence': 92.5}
        self.assertEqual(_candidate([item]), CPF)
        self.assertIsNone(_candidate([{**item, 'Confidence': 89}]))
        self.assertIsNone(_candidate([{**item, 'DetectedText': 'CPF: 529. 982.247-24'}]))

    def test_candidate_requires_unambiguous_high_confidence_cpf(self):
        from security.cpf_ocr import _candidate
        def line(text, confidence=99):
            return {'Type': 'LINE', 'DetectedText': text, 'Confidence': confidence}
        self.assertEqual(_candidate([line('CPF: 52998224725')]), CPF)
        self.assertEqual(_candidate([line('529.982.247-25')]), CPF)
        self.assertIsNone(_candidate([line('CNH 52998224725')]))
        self.assertIsNone(_candidate([line('CPF 52998224724')]))
        self.assertIsNone(_candidate([line('CPF 52998224725', 65)]))
        self.assertIsNone(_candidate([line('CPF 52998224725'), line('CPF 12345678909')]))

    @patch('security.cpf_ocr.read_back_cpf')
    def test_conflicting_provider_fields_require_review(self, read):
        decision = self.back()
        decision.update(tax_number=CPF, cpf='12345678909')
        verification = self.run_sync(decision)
        self.assertEqual(verification.status, 'pending')
        self.assertTrue(verification.risk_factors['requires_review'])
        read.assert_not_called()
        self.assertFalse(self.posts)
