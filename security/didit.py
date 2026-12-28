import hashlib
import hmac
import json
import logging
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from notifications.models import NotificationType as NotificationTypeChoices
from notifications.utils import create_notification
from security.models import DIDIT_AWAITING_PERSON, PASSED_KYC, IdentityVerification, normalize_brazilian_cpf
from users.models import Business

logger = logging.getLogger(__name__)
User = get_user_model()

DIDIT_TIMEOUT_SECONDS = 20

ISO2_TO_ISO3 = {
    'AR': 'ARG',
    'BO': 'BOL',
    'BR': 'BRA',
    'CL': 'CHL',
    'CO': 'COL',
    'CR': 'CRI',
    'DO': 'DOM',
    'EC': 'ECU',
    'GT': 'GTM',
    'HN': 'HND',
    'MX': 'MEX',
    'NI': 'NIC',
    'PA': 'PAN',
    'PE': 'PER',
    'PY': 'PRY',
    'SV': 'SLV',
    'UY': 'URY',
    'VE': 'VEN',
    'US': 'USA',
}

# Didit's licence labels, e.g. "Driver's License". Deliberately NOT in
# DOCUMENT_TYPE_MAP: licence primaries are stored as national_id (a Brazilian
# CNH reaches Koywe as the CPF it carries, and identity_reuse matches on the
# stored type). The raw label is kept as extracted['document_is_licence'].
LICENCE_LABELS = frozenset({"driver's license", "driver's_license", 'drivers license', 'drivers_license',
                            'driver license', 'driver_license', 'driving license', 'driving_license'})
# The only licences that count as an additional document (they open local accounts).
LICENCE_COUNTRIES = frozenset({'USA', 'CAN'})

DOCUMENT_TYPE_MAP = {
    'passport': 'passport',
    'id': 'national_id',
    'identity_card': 'national_id',
    'identity card': 'national_id',
    'national_id': 'national_id',
    'driving_license': 'drivers_license',
    'driving license': 'drivers_license',
    'driver_license': 'drivers_license',
    'driver license': 'drivers_license',
    'residence_permit': 'foreign_id',
    'residence permit': 'foreign_id',
    'residence_card': 'foreign_id',
    'residence card': 'foreign_id',
    'foreigner_id': 'foreign_id',
    'foreigner id': 'foreign_id',
    'foreign_id': 'foreign_id',
    'foreign id': 'foreign_id',
}


class DiditConfigurationError(RuntimeError):
    pass


class DiditAPIError(RuntimeError):
    pass


def _normalize_iso3(value: Any, default: str = 'UNK') -> str:
    if not value:
        return default
    country = str(value).strip().upper()
    if len(country) == 3:
        return country
    if len(country) == 2:
        return ISO2_TO_ISO3.get(country, default)
    return default


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        if 'T' in raw:
            return datetime.fromisoformat(raw.replace('Z', '+00:00')).date()
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _first_non_empty(*values: Any) -> Any:
    for value in values:
        if value not in (None, '', [], {}):
            return value
    return None


def _parsed_address_component(parsed_address: dict[str, Any], *component_types: str) -> str:
    address_components = (
        (parsed_address.get('raw_results') or {}).get('address_components') or []
    )
    wanted_types = set(component_types)
    for component in address_components:
        if not isinstance(component, dict):
            continue
        if wanted_types.intersection(component.get('types') or []):
            return str(component.get('long_name') or component.get('short_name') or '').strip()
    return ''


def _document_postal_code(value: Any) -> str:
    matches = re.findall(r'(?<!\d)(\d{5})(?!\d)', str(value or ''))
    return matches[-1] if matches else ''


def _brazilian_cpfs_from_didit_payload(payload: dict[str, Any]) -> set[str]:
    """Extract CPF candidates only from Didit's CPF/tax-specific fields."""
    candidates: list[Any] = [
        payload.get('tax_number'),
        payload.get('taxNumber'),
        payload.get('cpf'),
        payload.get('personal_number'),
    ]
    id_verifications = payload.get('id_verifications') or []
    if not isinstance(id_verifications, list):
        id_verifications = []
    for item in id_verifications:
        if not isinstance(item, dict):
            continue
        extra_fields = item.get('extra_fields') or {}
        if not isinstance(extra_fields, dict):
            extra_fields = {}
        candidates.extend((
            item.get('tax_number'),
            item.get('taxNumber'),
            item.get('cpf'),
            item.get('personal_number'),
            extra_fields.get('tax_number'),
            extra_fields.get('taxNumber'),
            extra_fields.get('cpf'),
        ))
    return {cpf for value in candidates if (cpf := normalize_brazilian_cpf(value))}


def _authoritative_brazilian_cpf_from_database_validation(
    payload: dict[str, Any],
) -> tuple[bool, str | None]:
    """Return whether bra_cpf ran and its single fully matched CPF, if any."""
    raw_checks = payload.get('database_validations') or payload.get('database_validation') or []
    if isinstance(raw_checks, dict):
        raw_checks = [raw_checks]
    if not isinstance(raw_checks, list):
        raw_checks = []

    found_bra_cpf = False
    matched_cpfs: set[str] = set()
    for check in raw_checks:
        if not isinstance(check, dict):
            continue
        validations = check.get('validations') or []
        if not isinstance(validations, list):
            continue
        screened_data = check.get('screened_data') or {}
        if not isinstance(screened_data, dict):
            screened_data = {}
        for validation in validations:
            if not isinstance(validation, dict):
                continue
            if str(validation.get('service_id') or '').strip().lower() != 'bra_cpf':
                continue
            found_bra_cpf = True
            field_matches = validation.get('validation') or {}
            if not isinstance(field_matches, dict):
                field_matches = {}
            if not (
                str(check.get('status') or '').strip().lower() == 'approved'
                and str(check.get('match_type') or '').strip().lower() == 'full_match'
                and str(validation.get('outcome_code') or '').strip().upper() == 'MATCH'
                and str(field_matches.get('identification_number') or '').strip().lower() == 'full_match'
                and str(field_matches.get('date_of_birth') or '').strip().lower() == 'full_match'
            ):
                continue

            source_data = validation.get('source_data') or {}
            if not isinstance(source_data, dict):
                source_data = {}
            candidates = {
                cpf
                for value in (
                    screened_data.get('tax_number'),
                    source_data.get('identification_number'),
                )
                if (cpf := normalize_brazilian_cpf(value))
            }
            if len(candidates) == 1:
                matched_cpfs.update(candidates)

    return found_bra_cpf, next(iter(matched_cpfs)) if len(matched_cpfs) == 1 else None


def _single_brazilian_cpf_from_didit_payload(payload: dict[str, Any]) -> str | None:
    candidates = _brazilian_cpfs_from_didit_payload(payload)
    return next(iter(candidates)) if len(candidates) == 1 else None


def _enforce_brazilian_cpf_database_validation(
    *,
    status: str,
    document_issuing_country: str,
    extracted: dict[str, Any],
    risk_factors: dict[str, Any],
) -> str:
    """Route inconsistent bra_cpf approvals to review instead of trusting OCR."""
    if not (
        status == 'verified'
        and document_issuing_country == 'BRA'
        and extracted.get('brazilian_cpf_database_validation_present')
        and not extracted.get('brazilian_cpf_database_validation_valid')
    ):
        return status
    risk_factors['requires_review'] = True
    risk_factors['brazilian_cpf_validation'] = {
        'source': 'didit_bra_cpf',
        'result': 'not_full_match',
        'review_required_at': timezone.now().isoformat(),
    }
    return 'pending'


# Since 2026-10-29 every personal session runs on the General or the
# additional-document workflow, and neither ran bra_cpf until it was added
# on 2026-12-08: Brazilians were verified on a checksum-valid OCR CPF alone.
# A Brazilian document now stands only on a CPF the Receita Federal registry
# matched (number + date of birth): the session's own bra_cpf, an earlier
# lookup for the same CPF, or Didit's standalone lookup run here.
BRAZILIAN_CPF_REGISTRY_KEY = 'brazilian_cpf_registry'
BRAZILIAN_CPF_RETRY_KEY = 'brazilian_cpf_retry_since'
BRAZILIAN_CPF_RETRY_WINDOW_DAYS = 3
BRAZILIAN_CPF_MISSING_MESSAGE = (
    'No pudimos leer tu CPF en este documento. Verifícate con un documento brasileño '
    'que muestre tu CPF, como la CNH, el RG o el RNM.'
)


def _stored_brazilian_cpf_match(cpf: str, *evidence_sources: Any) -> bool:
    return any(is_authoritative_brazilian_cpf_backfill(evidence, cpf=cpf) for evidence in evidence_sources)


def _require_brazilian_registry_cpf(
    *,
    status: str,
    verification: IdentityVerification,
    extracted: dict[str, Any],
    risk_factors: dict[str, Any],
    previous_didit: dict[str, Any],
    response_payload: dict[str, Any],
    account_type: str,
) -> tuple[str, str]:
    """(status, rejection reason) for an approved Brazilian document whose
    session did not run bra_cpf. A registry mismatch goes to review, as the
    in-session check's does; an unreachable registry waits for the hourly retry."""
    if (
        status != 'verified'
        or account_type == 'business'
        or extracted.get('document_issuing_country') != 'BRA'
        or extracted.get('brazilian_cpf_database_validation_present')
    ):
        risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        return status, ''
    candidates = _brazilian_cpfs_from_didit_payload(response_payload)
    if len(candidates) > 1:
        risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        risk_factors['requires_review'] = True
        risk_factors['brazilian_cpf_validation'] = {'source': 'didit', 'result': 'conflicting_cpfs'}
        return 'pending', ''
    cpf = normalize_brazilian_cpf(extracted.get('document_number'))
    if not cpf:
        from security.cpf_ocr import BackImageUnavailable, read_back_cpf
        try:
            cpf = read_back_cpf(response_payload)
        except BackImageUnavailable:
            logger.warning('CPF back image unavailable: verification=%s', verification.pk)
            risk_factors.setdefault(BRAZILIAN_CPF_RETRY_KEY, timezone.now().isoformat())
            risk_factors['brazilian_cpf_validation'] = {'source': 'back_image', 'result': 'unavailable'}
            return 'pending', ''
        if cpf:
            # Keep downstream identity reuse and additional-document checks
            # on the same candidate that goes to the registry.
            verification.document_number = extracted['document_number'] = cpf
            risk_factors['didit']['cpf_source'] = 'back_image'
    if not cpf:
        risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        risk_factors['brazilian_cpf_validation'] = {
            'source': 'didit_bra_cpf_standalone', 'result': 'no_cpf_read',
            'rejected_at': timezone.now().isoformat(),
        }
        return 'rejected', BRAZILIAN_CPF_MISSING_MESSAGE
    if _stored_brazilian_cpf_match(cpf, risk_factors.get(BRAZILIAN_CPF_REGISTRY_KEY),
                                   previous_didit.get('cpf_database_validation_backfill')):
        risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        return status, ''
    stored = risk_factors.get(BRAZILIAN_CPF_REGISTRY_KEY) or {}
    if (isinstance(stored, dict) and stored.get('result') == 'review_required'
            and stored.get('cpf_sha256') == hashlib.sha256(cpf.encode('ascii')).hexdigest()):
        # Already refused by the registry: a resend of the same decision
        # stays in review without paying for the same lookup again.
        risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
        risk_factors['requires_review'] = True
        return 'pending', ''
    date_of_birth = extracted.get('verified_date_of_birth')
    result, evidence = 'retryable', {}
    if isinstance(date_of_birth, date) and date_of_birth != PLACEHOLDER_BIRTH_DATE:
        try:
            response = validate_brazilian_cpf_with_didit(
                cpf=cpf, date_of_birth=date_of_birth, vendor_data=f'confio-cpf-{verification.pk}')
            result, evidence = classify_brazilian_cpf_database_validation(response, expected_cpf=cpf)
        except DiditAPIError:
            logger.warning('Brazilian CPF lookup unavailable: verification=%s', verification.pk)
    else:
        result = 'review_required'
    checked_at = timezone.now().isoformat()
    if result == 'retryable':
        risk_factors['brazilian_cpf_validation'] = {'source': 'didit_bra_cpf_standalone', 'result': 'retryable'}
        risk_factors.setdefault(BRAZILIAN_CPF_RETRY_KEY, checked_at)
        return 'pending', ''
    risk_factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
    risk_factors[BRAZILIAN_CPF_REGISTRY_KEY] = {**evidence, 'result': result, 'checked_at': checked_at}
    risk_factors['brazilian_cpf_validation'] = {
        'source': 'didit_bra_cpf_standalone', 'result': result,
        'request_id': evidence.get('request_id', ''), 'checked_at': checked_at,
    }
    if result == 'full_match':
        return status, ''
    risk_factors['requires_review'] = True
    return 'pending', ''


CPF_CHECK_NOT_RUN = 'COULD_NOT_PERFORM_DATABASE_VALIDATION'


def _cpf_only_review(payload, extracted, risk_factors, account_type):
    """Allow standalone validation only for an otherwise approved Brazilian ID."""
    if (payload.get('status') != 'In Review' or account_type != 'personal'
            or extracted.get('document_issuing_country') != 'BRA'
            or extracted.get('brazilian_cpf_database_validation_present')
            or risk_factors.get('requires_review') or risk_factors.get('duplicated_face')
            or risk_factors.get(DUPLICATED_FACE_RETRY_KEY)):
        return False
    trace = payload.get('decision_trace')
    warnings = trace.get('status_warnings') if isinstance(trace, dict) else None
    if not isinstance(warnings, list) or len(warnings) != 1:
        return False
    warning = warnings[0]
    if (not isinstance(warning, dict) or warning.get('risk') != CPF_CHECK_NOT_RUN
            or warning.get('feature', 'DATABASE_VALIDATION') != 'DATABASE_VALIDATION'):
        return False
    ids = payload.get('id_verifications')
    if not isinstance(ids, list) or len(ids) != 1:
        return False
    for key in ('id_verifications', 'face_matches', 'liveness_checks', 'aml_screenings',
                'ip_analyses', 'database_validations', 'database_validation'):
        steps = payload.get(key) or []
        if key == 'database_validation' and isinstance(steps, dict):
            steps = [steps]
        if not isinstance(steps, list):
            return False
        for step in steps:
            if not isinstance(step, dict):
                return False
            if key in ('database_validations', 'database_validation'):
                if step.get('status') != 'In Review' or step.get('validations') or step.get('match_type'):
                    return False
                if any(not isinstance(w, dict) or w.get('risk') != CPF_CHECK_NOT_RUN
                       for w in step.get('warnings') or []):
                    return False
            elif step.get('status') != 'Approved' or step.get('warnings'):
                return False
    return True


def _reject_unread_brazilian_cpf_in_review(
    *,
    status: str,
    verification: IdentityVerification,
    extracted: dict[str, Any],
    response_payload: dict[str, Any],
    risk_factors: dict[str, Any],
    account_type: str,
) -> tuple[str, str]:
    """(status, rejection reason) for a Brazilian extra document Didit holds in review only because its CPF
    registry check could not run: no CPF was read, so it can never stand (a Brazilian document needs a
    registry-matched CPF). The person hears it now, with the CPF message and its push, instead of waiting on a
    review that can only decline it (Guillermo sent the same residence permit four times, 2026-12-08). Any
    other warning keeps the review: its reason is never guessed."""
    if (
        status != 'pending'
        or account_type == 'business'
        or extracted.get('document_issuing_country') != 'BRA'
        or str(response_payload.get('status') or '') != 'In Review'
        or any(isinstance(check, dict) and check.get('status') == 'Approved'
               for check in response_payload.get('id_verifications') or [])
        or normalize_brazilian_cpf(extracted.get('document_number'))
        or _brazilian_cpfs_from_didit_payload(response_payload)
    ):
        return status, ''
    warnings = (response_payload.get('decision_trace') or {}).get('status_warnings') or []
    if not warnings or any(not isinstance(w, dict) or w.get('risk') != CPF_CHECK_NOT_RUN for w in warnings):
        return status, ''
    if not (verification.is_additional_document or IdentityVerification.all_documents.filter(
            pk=verification.pk, is_additional_document=True).exists()):
        return status, ''
    risk_factors.pop('requires_review', None)
    risk_factors['brazilian_cpf_validation'] = {
        'source': 'didit_in_review', 'result': 'no_cpf_read', 'rejected_at': timezone.now().isoformat(),
    }
    return 'rejected', BRAZILIAN_CPF_MISSING_MESSAGE


def approve_didit_cpf_review(verification_id, session_id):
    """Propagate only a committed, standalone registry match for this exact decision."""
    from .identity_reuse import _live_bans, outgoing_identity_restriction

    row = IdentityVerification.all_documents.select_related('user').filter(
        pk=verification_id, status='verified', verified_at__isnull=False,
        document_issuing_country='BRA', user__is_active=True,
        risk_factors__didit__session_id=session_id, risk_factors__didit__raw_status='In Review',
    ).first()
    if not row:
        return False
    factors = row.risk_factors
    evidence = factors.get(BRAZILIAN_CPF_REGISTRY_KEY) or {}
    validation = factors.get('brazilian_cpf_validation') or {}
    if (validation.get('source') != 'didit_bra_cpf_standalone'
            or validation.get('result') != 'full_match'
            or not is_authoritative_brazilian_cpf_backfill(evidence, cpf=row.document_number)
            or factors.get('account_type') == 'business' or factors.get('document_capture_holder')
            or factors.get(SAME_FACE_RETRY_KEY) or factors.get(SAME_FACE_EXHAUSTED_KEY)
            or _live_bans().filter(user_id=row.user_id).exists() or outgoing_identity_restriction(row.user)):
        return False

    # A reviewer may have intervened while OCR, registry or same-person checks ran.
    current = retrieve_didit_decision(session_id=session_id, expected_user=row.user,
                                      expected_account_type='personal')
    if (current.get('session_id') != session_id or current.get('reviews')
            or current.get('status') != 'In Review'
            or _without_transient_didit_media(current) != _without_transient_didit_media(
                factors['didit'].get('session'))):
        return False
    extracted = _extract_verification_payload(current)
    if (not _cpf_only_review(current, extracted, factors, 'personal')
            or not current.get('liveness_checks') or not current.get('face_matches')
            or extracted.get('verified_date_of_birth') != row.verified_date_of_birth
            or not IdentityVerification.all_documents.filter(
                pk=row.pk, status='verified', updated_at=row.updated_at).exists()):
        return False
    _didit_request('PATCH', f'/v3/session/{session_id}/update-status/', payload={
        'new_status': 'Approved',
        'comment': 'Confio automated review: standalone Brazilian CPF and date of birth fully matched. '
                   'All remaining verification checks passed.',
    })
    logger.info('Approved Didit CPF review: verification=%s', row.pk)
    return True


def _try_approve_didit_cpf_review(verification_id, session_id):
    try:
        approve_didit_cpf_review(verification_id, session_id)
    except DiditAPIError:
        from .tasks import retry_didit_cpf_approval
        logger.warning('Retrying Didit CPF approval: verification=%s', verification_id)
        retry_didit_cpf_approval.apply_async(args=[verification_id, session_id], countdown=60)


def retry_pending_brazilian_cpf() -> int:
    """Hourly: re-sync documents left pending because the CPF registry could
    not answer. Past the window a person reviews them instead."""
    from datetime import timedelta
    from django.contrib.auth import get_user_model
    from django.db import transaction
    cutoff = (timezone.now() - timedelta(days=BRAZILIAN_CPF_RETRY_WINDOW_DAYS)).isoformat()
    for verification_id in list(IdentityVerification.all_documents.filter(
            status='pending', **{f'risk_factors__{BRAZILIAN_CPF_RETRY_KEY}__lt': cutoff}).values_list('pk', flat=True)):
        with transaction.atomic():
            row = IdentityVerification.all_documents.select_for_update().filter(
                pk=verification_id, status='pending',
                **{f'risk_factors__{BRAZILIAN_CPF_RETRY_KEY}__lt': cutoff}).first()
            if row is None:
                continue
            factors = dict(row.risk_factors or {})
            factors.pop(BRAZILIAN_CPF_RETRY_KEY, None)
            factors['requires_review'] = True
            image_failed = (factors.get('brazilian_cpf_validation') or {}).get('source') == 'back_image'
            factors['brazilian_cpf_validation'] = {
                'source': 'back_image' if image_failed else 'didit_bra_cpf_standalone',
                'result': 'image_unavailable' if image_failed else 'registry_unavailable',
                'review_required_at': timezone.now().isoformat(),
            }
            row.risk_factors = factors
            row.save(update_fields=['risk_factors', 'updated_at'])
        logger.warning('Brazilian CPF retries exhausted, sent to review: verification=%s', verification_id)
    users = get_user_model().all_objects
    synced = 0
    for user_id, session_id in IdentityVerification.all_documents.filter(
            status='pending', **{f'risk_factors__{BRAZILIAN_CPF_RETRY_KEY}__gte': cutoff},
    ).values_list('user_id', 'risk_factors__didit__session_id'):
        if not session_id:
            continue
        try:
            sync_didit_session(session_id=session_id, expected_user=users.get(pk=user_id))
            synced += 1
        except Exception:
            logger.exception('Brazilian CPF retry failed: session=%s', session_id)
    return synced


# Didit snaps the front camera while the rear camera shoots the ID. Its
# workflow only compares the ID portrait with the selfie, so it approves a
# session where someone else holds the phone and the holder only appears for
# the selfie — the account-opening-for-others pattern. Below this similarity
# the person capturing the document is not the selfie's person.
DOCUMENT_CAPTURE_HOLDER_MIN_SIMILARITY = 20.0


def _document_capture_holder_scores(response_payload: dict[str, Any]) -> list[float]:
    checks = response_payload.get('id_verifications')
    id_check = checks[0] if isinstance(checks, list) and checks and isinstance(checks[0], dict) else {}
    scores = []
    for key in ('front_image_camera_front_face_match_score', 'back_image_camera_front_face_match_score'):
        value = id_check.get(key)
        if value is None:
            continue
        try:
            scores.append(float(value))
        except (TypeError, ValueError):
            continue
    return scores


def _enforce_document_capture_holder(
    *,
    status: str,
    response_payload: dict[str, Any],
    risk_factors: dict[str, Any],
) -> tuple[str, str]:
    """Reject an approval whose document was captured by someone else.

    Only a score Didit actually computed counts: no face in the front-camera
    frame yields no score, which is common and not evidence of anything.
    The reason stays internal (risk_factors + log): rejected_reason reaches
    the app, and naming the check would teach how to pass it.
    """
    if status != 'verified':
        return status, ''
    scores = _document_capture_holder_scores(response_payload)
    if not scores or max(scores) >= DOCUMENT_CAPTURE_HOLDER_MIN_SIMILARITY:
        return status, ''
    risk_factors['document_capture_holder'] = {
        'result': 'mismatch',
        'best_similarity': max(scores),
        'threshold': DOCUMENT_CAPTURE_HOLDER_MIN_SIMILARITY,
        'rejected_at': timezone.now().isoformat(),
    }
    logger.warning(
        'Didit approval rejected: document capture holder mismatch session=%s best_similarity=%s',
        response_payload.get('session_id'), max(scores),
    )
    return 'rejected', ''


# Didit warnings the person can fix on a retry, with the copy the app shows.
# Anything else stays behind the app's generic rejection copy: fraud signals
# (face mismatch, screen capture, duplicates, liveness) must never be named,
# or the message becomes instructions for passing the check.
USER_FIXABLE_DECLINE_REASONS = {
    'DOCUMENT_EXPIRED': 'Tu documento está vencido. Usa un documento de identidad vigente.',
    'DOCUMENT_NOT_SUPPORTED_FOR_APPLICATION': (
        'Este documento no es aceptado en esta verificación. Usa tu documento de identidad vigente.'),
    'COULD_NOT_RECOGNIZE_DOCUMENT': (
        'No pudimos reconocer tu documento. Usa tu documento de identidad original y vigente.'),
    'COULD_NOT_DETECT_DOCUMENT_TYPE': (
        'No pudimos reconocer tu documento. Usa tu documento de identidad original y vigente.'),
    'DOCUMENT_NOT_FULLY_VISIBLE': (
        'El documento no se ve completo. Toma la foto con las cuatro esquinas dentro del recuadro.'),
    'DOCUMENT_OCCLUSION_DETECTED': (
        'Parte del documento quedó tapada. Tómale la foto sin dedos ni objetos encima.'),
    'CRITICAL_FIELD_OCCLUSION_DETECTED': (
        'Parte del documento quedó tapada. Tómale la foto sin dedos ni objetos encima.'),
    'IMAGE_TOO_BLURRY': 'La foto del documento salió borrosa. Mantén el teléfono quieto y enfocado.',
    'IMAGE_TOO_DARK': 'La foto del documento salió muy oscura. Busca un lugar con más luz.',
    'IMAGE_TOO_BRIGHT': 'La foto del documento tiene demasiado brillo o reflejo. Evita la luz directa.',
    'IMAGE_RESOLUTION_TOO_LOW': (
        'La foto del documento no tiene suficiente calidad. Acércate y toma la foto con buena luz.'),
    'IMAGE_QUALITY_TOO_LOW': (
        'La foto del documento no tiene suficiente calidad. Acércate y toma la foto con buena luz.'),
    'PORTRAIT_IMAGE_NOT_DETECTED': (
        'No pudimos ver la foto de tu documento. Toma la foto de frente, sin reflejos.'),
    'NAME_NOT_DETECTED': 'No pudimos leer tu nombre en el documento. Toma la foto con buena luz y sin reflejos.',
    'NO_FACE_DETECTED': 'No detectamos tu rostro en la selfie. Mira de frente a la cámara con buena luz.',
    'MULTIPLE_FACES_DETECTED': 'Aparece más de una persona en la selfie. Tómala a solas.',
}
# Informational notes that say nothing about fraud and never decide a decline.
_BENIGN_DECLINE_NOTES = {
    'BARCODE_NOT_DETECTED', 'QR_NOT_DETECTED', 'UNPARSED_ADDRESS', 'DOCUMENT_BACK_SIDE_NOT_AVAILABLE',
}
_DECLINE_SEVERITY = {'error': 0, 'warning': 1, 'information': 2}


def _store_face_reference(verification: IdentityVerification, response_payload: dict[str, Any]) -> None:
    from .face_step_up import FaceStepUpError, store_face_reference_from_didit
    try:
        store_face_reference_from_didit(verification, response_payload)
    except FaceStepUpError as exc:
        # Sanitized at the media boundary: never carries the signed URL.
        logger.error('Could not store face reference for verification %s: %s', verification.pk, exc)
    except Exception as exc:
        # Unknown errors may embed request details; log the type only.
        logger.error('Could not store face reference for verification %s: %s',
                     verification.pk, type(exc).__name__)


# Didit's 1:N face search: this face already passed in ANOTHER user's
# session (its own earlier sessions share vendor_data and never count).
# Informational by default in Didit; Confío holds the account for review.
DUPLICATED_FACE_RISKS = frozenset({'DUPLICATED_FACE', 'POSSIBLE_DUPLICATED_FACE'})


def duplicated_face_risks(response_payload: dict[str, Any]) -> list[str]:
    found = set()
    for key in ('liveness_checks', 'face_matches'):
        items = response_payload.get(key)
        for item in items if isinstance(items, list) else []:
            for warning in (item or {}).get('warnings') or []:
                if isinstance(warning, dict) and warning.get('risk') in DUPLICATED_FACE_RISKS:
                    found.add(warning['risk'])
    return sorted(found)


FACE_SEARCH_MIN_SIMILARITY = 70  # Didit: 70-89 "possible match", 90+ "strong match"


def other_users_with_face(user, response_payload: dict[str, Any]) -> list[int] | None:
    """Other Confío users whose approved Didit sessions show this session's
    face; None when Didit's face search cannot be run.

    The decision's duplicate warning does not say whose session matched, and
    Didit tells sessions apart by vendor_data, which differs between a
    person's KYC and their company's KYB or an EDD session. Face search
    (free, 1:N) returns each match's vendor_data, so the person's own
    sessions are left out and the others can be linked to the review case.
    """
    import math
    from .face_step_up import FaceStepUpError, _didit_selfie_url, _download_selfie
    try:
        url = _didit_selfie_url(response_payload)
        if not url:
            return None
        image, content_type = _download_selfie(url)
        headers = {key: value for key, value in _didit_headers().items() if key.lower() != 'content-type'}
        response = requests.post(_didit_url('/v3/face-search/'), headers=headers, timeout=DIDIT_TIMEOUT_SECONDS,
                                 files={'user_image': ('selfie', image, content_type)},
                                 data={'save_api_request': 'false'})
        response.raise_for_status()
        body = response.json()
        search = body.get('face_search') if isinstance(body, dict) else None
        matches = search.get('matches') if isinstance(search, dict) else None
        if not isinstance(matches, list):
            raise ValueError('Unexpected face search payload')
        for match in matches:
            if not isinstance(match, dict):
                raise ValueError('Unexpected face search match')
            score = match.get('similarity_percentage')
            if isinstance(score, bool) or not isinstance(score, (int, float, str)):
                raise ValueError('Missing face search similarity')
            similarity = float(score)
            if not math.isfinite(similarity) or not 0 <= similarity <= 100:
                raise ValueError('Invalid face search similarity')
    except (requests.RequestException, ValueError, FaceStepUpError, DiditConfigurationError) as exc:
        logger.error('Didit face search unavailable for session %s (%s)',
                     response_payload.get('session_id'), type(exc).__name__)
        return None
    others = set()
    for match in matches:
        similarity = float(match['similarity_percentage'])
        if similarity < FACE_SEARCH_MIN_SIMILARITY:
            continue
        owner = str(_safe_json_loads(match.get('vendor_data')).get('user_id') or '')
        if owner == str(user.pk):
            continue
        # A match without our vendor_data is someone else all the same.
        others.add(int(owner) if owner.isdigit() else 0)
    return sorted(others)


def user_facing_decline_reason(response_payload: dict[str, Any]) -> str:
    """The retry hint for a Didit decline, or '' for the generic copy."""
    warnings = []
    for key in ('id_verifications', 'liveness_checks', 'face_matches', 'aml_screenings',
                'database_validations', 'ip_analyses'):
        items = response_payload.get(key)
        for item in items if isinstance(items, list) else []:
            for warning in (item or {}).get('warnings') or []:
                if isinstance(warning, dict) and warning.get('risk'):
                    warnings.append(warning)
    # Fail closed: any unlisted warning, at any level, may be the real reason
    # (duplicated face arrives as "information"), so the copy stays generic.
    if any(w['risk'] not in USER_FIXABLE_DECLINE_REASONS and w['risk'] not in _BENIGN_DECLINE_NOTES
           for w in warnings):
        return ''
    fixable = sorted(
        (w for w in warnings if w['risk'] in USER_FIXABLE_DECLINE_REASONS),
        key=lambda w: _DECLINE_SEVERITY.get(w.get('log_type'), 3),
    )
    return USER_FIXABLE_DECLINE_REASONS[fixable[0]['risk']] if fixable else ''


def reviewer_decline_comment(response_payload: dict[str, Any]) -> str | None:
    """The note on the latest Console decline: '' when it has none, None when
    no reviewer declined.

    Reviewers write it to the person ("Hola, necesitamos que tu selfie…"), in
    their language, so it is what the app shows. Only the latest decline
    counts: an older one's note belongs to an attempt already redone.
    Declines our own API wrote ("API Client": compliance, the ban blocklist)
    carry internal notes that name fraud checks and cases; only a Console
    reviewer, signed in with an email, ever speaks to the person.
    """
    return _reviewer_comment(response_payload, 'declined')


def _reviewer_comment(response_payload: dict[str, Any], new_status: str) -> str | None:
    reviews = response_payload.get('reviews')
    matching = [
        review for review in (reviews if isinstance(reviews, list) else [])
        if isinstance(review, dict) and str(review.get('new_status') or '').strip().lower() == new_status
    ]
    if not matching:
        return None
    latest = max(matching, key=lambda review: str(review.get('created_at') or ''))
    if '@' not in str(latest.get('user') or ''):
        return ''
    return str(latest.get('comment') or '').strip()


def resubmission_reason(session_id: str, response_payload: dict[str, Any]) -> str:
    """Why a reviewer sent this session back, or '' for the generic copy: the
    reviewer's own note first, then Didit's reason when every step's reason is
    one the person can fix. Fails closed like user_facing_decline_reason."""
    note = _reviewer_comment(response_payload, 'resubmitted')
    if note:
        return note
    try:
        detail = _didit_request('GET', f'/v3/session/{session_id}/decision/?include=resubmissions')
    except DiditAPIError:
        return ''  # The next sync asks again; the steps themselves are on Didit's page.
    requests_made = [item for item in detail.get('resubmissions') or [] if isinstance(item, dict)]
    if not requests_made:
        return ''
    latest = max(requests_made, key=lambda item: item.get('number') or 0)
    reasons = latest.get('reasons')
    codes = [str(code).strip().upper() for code in reasons.values()] if isinstance(reasons, dict) else []
    if not codes or any(code not in USER_FIXABLE_DECLINE_REASONS for code in codes):
        return ''
    return USER_FIXABLE_DECLINE_REASONS[codes[0]]


def _safe_json_loads(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _extract_signature_value(signature_header: str | None) -> str:
    if not signature_header:
        return ''
    provided = signature_header.strip()
    if ',' in provided:
        last_piece = provided.split(',')[-1]
        provided = last_piece.split('=')[-1].strip()
    elif '=' in provided:
        provided = provided.split('=')[-1].strip()
    return provided


def _normalize_didit_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _normalize_didit_payload(value[key]) for key in sorted(value.keys())}
    if isinstance(value, list):
        return [_normalize_didit_payload(item) for item in value]
    if isinstance(value, float):
        decimal_value = Decimal(str(value))
        normalized = decimal_value.normalize()
        if normalized == normalized.to_integral():
            return int(normalized)
        return float(normalized)
    return value


_DIDIT_TRANSIENT_MEDIA_KEYS = {
    'source_image', 'target_image',
    'portrait_image', 'front_image', 'back_image', 'full_front_image',
    'full_back_image', 'front_video', 'back_video', 'reference_image',
    'video_url', 'file_url', 'session_url', 'kyc_session_url',
    'url', 'document_file', 'files', 'extra_files',
    'front_image_camera_front', 'back_image_camera_front',
}


def _without_transient_didit_media(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_transient_didit_media(item)
            for key, item in value.items()
            if key not in _DIDIT_TRANSIENT_MEDIA_KEYS
            and not key.endswith('_image_url')
        }
    if isinstance(value, list):
        return [_without_transient_didit_media(item) for item in value]
    return value


def _canonicalize_didit_payload(raw_body: bytes) -> str | None:
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    normalized = _normalize_didit_payload(payload)
    return json.dumps(normalized, separators=(',', ':'), ensure_ascii=False)


def _build_simple_signature_payload(raw_body: bytes) -> str | None:
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None

    session_id = payload.get('session_id')
    status = payload.get('status')
    webhook_type = payload.get('webhook_type')
    timestamp = payload.get('timestamp')
    if None in (timestamp, session_id, status, webhook_type):
        return None
    return f'{timestamp}:{session_id}:{status}:{webhook_type}'


def _didit_headers() -> dict[str, str]:
    api_key = getattr(settings, 'DIDIT_API_KEY', '') or ''
    if not api_key:
        raise DiditConfigurationError('DIDIT_API_KEY is not configured')
    return {
        'x-api-key': api_key,
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }


def _didit_url(path: str) -> str:
    base_url = (getattr(settings, 'DIDIT_API_URL', '') or 'https://verification.didit.me').rstrip('/')
    return f'{base_url}{path}'


def _didit_request(method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        response = requests.request(
            method,
            _didit_url(path),
            headers=_didit_headers(),
            json=payload,
            timeout=DIDIT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        logger.exception('Didit API request failed: %s %s', method, path)
        raise DiditAPIError(str(exc)) from exc
    except ValueError as exc:
        logger.exception('Didit API returned invalid JSON for %s %s', method, path)
        raise DiditAPIError('Didit API returned invalid JSON') from exc


def validate_brazilian_cpf_with_didit(
    *,
    cpf: str,
    date_of_birth: date,
    vendor_data: str,
) -> dict[str, Any]:
    """Run Didit's standalone Receita Federal CPF lookup."""
    normalized_cpf = normalize_brazilian_cpf(cpf)
    if not normalized_cpf:
        raise DiditAPIError('A valid Brazilian CPF is required')
    if not isinstance(date_of_birth, date):
        raise DiditAPIError('A valid date of birth is required')

    headers = _didit_headers()
    headers.pop('Content-Type', None)
    fields = {
        'issuing_state': (None, 'BRA'),
        'services': (None, 'bra_cpf'),
        'tax_number': (None, normalized_cpf),
        'date_of_birth': (None, date_of_birth.isoformat()),
        'vendor_data': (None, str(vendor_data)),
    }
    try:
        response = requests.request(
            'POST',
            _didit_url('/v3/database-validation/'),
            headers=headers,
            files=fields,
            timeout=DIDIT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError('response is not an object')
        return payload
    except requests.RequestException as exc:
        logger.exception('Didit API request failed: POST /v3/database-validation/')
        raise DiditAPIError(str(exc)) from exc
    except ValueError as exc:
        logger.exception('Didit API returned invalid CPF validation JSON')
        raise DiditAPIError('Didit API returned invalid JSON') from exc


_BRA_CPF_RETRYABLE_OUTCOMES = {'REGISTRY_UNAVAILABLE', 'REGISTRY_ERROR'}


def classify_brazilian_cpf_database_validation(
    payload: dict[str, Any],
    *,
    expected_cpf: str,
) -> tuple[str, dict[str, Any]]:
    """Classify a standalone bra_cpf result and return PII-minimized evidence."""
    normalized_expected = normalize_brazilian_cpf(expected_cpf)
    result_payload = payload.get('database_validation') or payload
    if not isinstance(result_payload, dict):
        result_payload = {}
    validations = result_payload.get('validations') or []
    if not isinstance(validations, list):
        validations = []
    service_results = [
        item for item in validations
        if isinstance(item, dict)
        and str(item.get('service_id') or '').strip().lower() == 'bra_cpf'
    ]
    validation = service_results[0] if len(service_results) == 1 else {}
    field_matches = validation.get('validation') or {}
    if not isinstance(field_matches, dict):
        field_matches = {}
    outcome_code = str(validation.get('outcome_code') or '').strip().upper()
    source_data = validation.get('source_data') or {}
    if not isinstance(source_data, dict):
        source_data = {}
    source_cpf = normalize_brazilian_cpf(source_data.get('identification_number'))

    evidence = {
        'service_id': 'bra_cpf',
        'cpf_sha256': hashlib.sha256((normalized_expected or '').encode('ascii')).hexdigest(),
        'request_id': str(payload.get('request_id') or result_payload.get('request_id') or ''),
        'provider_status': str(result_payload.get('status') or ''),
        'match_type': str(result_payload.get('match_type') or ''),
        'outcome_code': outcome_code,
        'field_matches': {
            key: str(field_matches.get(key) or '')
            for key in ('identification_number', 'date_of_birth')
        },
    }
    is_full_match = (
        bool(normalized_expected)
        and len(service_results) == 1
        and str(result_payload.get('status') or '').strip().lower() == 'approved'
        and str(result_payload.get('match_type') or '').strip().lower() == 'full_match'
        and outcome_code == 'MATCH'
        and str(field_matches.get('identification_number') or '').strip().lower() == 'full_match'
        and str(field_matches.get('date_of_birth') or '').strip().lower() == 'full_match'
        and source_cpf == normalized_expected
    )
    if is_full_match:
        return 'full_match', evidence
    if len(service_results) != 1 or not outcome_code or outcome_code in _BRA_CPF_RETRYABLE_OUTCOMES:
        return 'retryable', evidence
    return 'review_required', evidence


def is_authoritative_brazilian_cpf_backfill(evidence: Any, *, cpf: str) -> bool:
    """Verify that stored backfill evidence is a full match for the current CPF."""
    normalized_cpf = normalize_brazilian_cpf(cpf)
    if not normalized_cpf or not isinstance(evidence, dict):
        return False
    field_matches = evidence.get('field_matches') or {}
    return (
        evidence.get('result') == 'full_match'
        and evidence.get('service_id') == 'bra_cpf'
        and str(evidence.get('provider_status') or '').strip().lower() == 'approved'
        and str(evidence.get('match_type') or '').strip().lower() == 'full_match'
        and str(evidence.get('outcome_code') or '').strip().upper() == 'MATCH'
        and str(field_matches.get('identification_number') or '').strip().lower() == 'full_match'
        and str(field_matches.get('date_of_birth') or '').strip().lower() == 'full_match'
        and evidence.get('cpf_sha256') == hashlib.sha256(normalized_cpf.encode('ascii')).hexdigest()
    )


def _workflow_id_for_account(account_type: str) -> str:
    if account_type == 'business':
        business_workflow = (getattr(settings, 'DIDIT_BUSINESS_WORKFLOW_ID', '') or '').strip()
        if not business_workflow:
            raise DiditConfigurationError('La verificación de tu negocio no está disponible por ahora. Contacta a soporte.')
        return business_workflow

    # One personal workflow for every country (security/workflows/kyc/): the
    # person picks their document's country in Didit, pre-selected from the
    # IP. The per-phone-country map is gone with phone-less signup; which
    # document a rail needs is the rail's question (ramps.rail_country).
    workflow_id = str(getattr(settings, 'DIDIT_GENERAL_WORKFLOW_ID', '') or '').strip()
    if not workflow_id:
        raise DiditConfigurationError('La verificación de identidad no está disponible por ahora.')
    return workflow_id


def build_didit_callback_url(request=None) -> str | None:
    configured = (getattr(settings, 'DIDIT_WEBHOOK_URL', '') or '').strip()
    if configured:
        return configured
    if request is not None:
        return request.build_absolute_uri('/api/didit/webhook/')
    return None


# Didit expected_document_types codes. 'RP' (residence permit, stored as
# foreign_id) is what a foreign resident tops up with: Koywe takes it as e.g.
# CED_EXT in Colombia (ramps/koywe_client.py _COUNTRY_DOCUMENT_TYPE_MAP).
ADDITIONAL_DOCUMENT_TYPES = frozenset({'P', 'ID', 'DL', 'RP'})
_DOCUMENT_TYPE_CODES = {'passport': 'P', 'national_id': 'ID', 'drivers_license': 'DL', 'foreign_id': 'RP'}
# Where Koywe takes a residence permit (ramps/koywe_client.py foreign_id).
RESIDENCE_PERMIT_RAIL_COUNTRIES = frozenset({'ARG', 'BRA', 'CHL', 'COL', 'PER'})


def normalize_document_request(id_country: Any = None, document_types: Any = None) -> dict[str, Any]:
    """Validate what a rail asks for: an ISO3 issuing country (or any) and Didit type codes."""
    from security.geo import to_iso3
    import pycountry

    raw = str(id_country or '').strip().upper()
    country = ''
    if raw:
        country = to_iso3(raw) if len(raw) == 2 else (raw if pycountry.countries.get(alpha_3=raw) else '')
        if not country:
            raise DiditConfigurationError('País del documento no válido.')
    types = sorted({str(value).strip().upper() for value in (document_types or []) if str(value).strip()})
    if any(value not in ADDITIONAL_DOCUMENT_TYPES for value in types):
        raise DiditConfigurationError('Tipo de documento no válido.')
    # Recargar asks for ['ID', 'RP'] in every country; where the rail cannot
    # use a residence permit, ask for the ID alone instead of verifying a
    # document that then fails at the provider.
    if 'RP' in types and len(types) > 1 and country and country not in RESIDENCE_PERMIT_RAIL_COUNTRIES:
        types.remove('RP')
    return {'id_country': country, 'document_types': types}


def _personal_vendor_data(user) -> dict[str, Any]:
    # Byte-identical to the KYC session's vendor_data: Didit groups sessions by
    # it, which is how Face Match finds the face the user already verified.
    return {'user_id': user.id, 'account_type': 'personal'}


PLACEHOLDER_BIRTH_DATE = date(1900, 1, 1)


def _validated_didit_session_url(value: Any) -> str:
    url = str(value or '').strip()
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == 'https' and parsed.hostname == 'verify.didit.me'
                 and not parsed.username and not parsed.password and parsed.port in (None, 443)
                 and re.fullmatch(r'/(?:[a-z]{2}/)?session/[A-Za-z0-9_-]+/?', parsed.path))
    except ValueError:
        valid = False
    if not valid:
        raise DiditAPIError('Didit no devolvió un enlace de verificación seguro.')
    return url


def _start_session(payload: dict[str, Any]) -> dict[str, Any]:
    response = _didit_request('POST', '/v3/session/', payload=payload)
    session_id = _first_non_empty(response.get('session_id'), response.get('id'))
    session_token = response.get('session_token')
    if not session_id or not session_token:
        raise DiditAPIError('Didit session response did not include session_id/session_token')
    return {
        'session_id': str(session_id),
        'session_token': str(session_token),
        'session_url': response.get('url'),
        'status': str(response.get('status') or 'pending'),
        'raw': response,
    }


def create_didit_session(*, user, account_type: str = 'personal', business_id: str | None = None,
                         callback_url: str | None = None,
                         document_request: dict[str, Any] | None = None,
                         hosted: bool = False) -> dict[str, Any]:
    account_type = str(account_type or '').strip().lower()
    if account_type not in {'personal', 'business'}:
        raise DiditConfigurationError('Unsupported Didit account context')
    if account_type == 'business' and not business_id:
        raise DiditConfigurationError('Business verification requires a business ID')
    if account_type == 'personal':
        business_id = None
    vendor_data = {
        'user_id': user.id,
        'account_type': account_type,
    }
    if business_id:
        vendor_data['business_id'] = str(business_id)

    if document_request is not None:
        # A second document of the same person, for a rail its primary
        # document does not satisfy. One workflow for every country: the
        # session carries the country/types and the workflow DECLINES a
        # mismatch. Never replaces the primary (see PrimaryIdentityManager).
        if account_type != 'personal':
            raise DiditConfigurationError('Solo una cuenta personal puede agregar otro documento.')
        workflow_id = getattr(settings, 'DIDIT_ADDITIONAL_DOCUMENT_WORKFLOW_ID', '') or ''
        if not workflow_id:
            raise DiditConfigurationError('La verificación de otro documento no está disponible por ahora.')
        payload: dict[str, Any] = {
            'workflow_id': workflow_id,
            'vendor_data': json.dumps(vendor_data, separators=(',', ':')),
            'metadata': {'purpose': 'additional_document'},
        }
        expected = {}
        if document_request.get('id_country'):
            expected['id_country'] = document_request['id_country']
        if document_request.get('document_types'):
            expected['expected_document_types'] = list(document_request['document_types'])
        if expected:
            payload['expected_details'] = expected
    else:
        payload = {
            'workflow_id': _workflow_id_for_account(account_type),
            'vendor_data': json.dumps(vendor_data, separators=(',', ':')),
        }
    if callback_url:
        payload['callback'] = callback_url

    if account_type == 'business':
        # Resume this company's unfinished KYB, including requested corrections.
        # Fetch the fresh hosted link; bearer URLs are never stored in audit JSON.
        pending = IdentityVerification.objects.filter(
            user=user, status='pending', risk_factors__provider='didit',
            risk_factors__account_type='business', risk_factors__business_id=str(business_id),
        ).order_by('-created_at').first()
        previous_id = ((pending.risk_factors or {}).get('didit') or {}).get('session_id') if pending else None
        if previous_id:
            decision = _didit_request('GET', f'/v3/session/{previous_id}/decision/')
            # Old releases could bind a personal workflow to a business. Verify
            # ownership before skipping that legacy session; never hide an API
            # failure or a session belonging to another user/business.
            _resolve_user_from_payload(decision, expected_user=user)
            previous_binding = _safe_json_loads(decision.get('vendor_data'))
            if (previous_binding.get('account_type') != 'business'
                    or str(previous_binding.get('business_id') or '') != str(business_id)):
                raise DiditAPIError('Didit KYB session does not match the active business')
            if (decision.get('session_kind') == 'business'
                    and decision.get('workflow_id') == payload['workflow_id']
                    and _map_didit_status(decision) == 'pending'
                    and str(decision.get('status') or '').lower() not in {'expired', 'abandoned'}):
                return {'session_id': previous_id, 'session_token': None,
                        'session_url': _validated_didit_session_url(decision.get('session_url')),
                        'status': decision.get('status'), 'vendor_data': vendor_data}
    session = _start_session(payload)
    if account_type == 'business' or hosted:
        # The app opens this link in the browser; never hand it anything else.
        session['session_url'] = _validated_didit_session_url(session.get('session_url'))
    if account_type == 'business':
        ensure_pending_didit_verification(user=user, session_id=session['session_id'],
                                          account_type='business', business_id=business_id)
    if document_request is not None:
        # Record the role now: the decision webhook must never mistake this
        # document for the primary one, whatever Didit echoes back.
        ensure_pending_didit_verification(
            user=user, session_id=session['session_id'], account_type='personal',
            document_request=document_request,
        )
    return {**session, 'vendor_data': vendor_data}


def create_didit_workflow_session(*, user, workflow_id: str, expected_details: dict[str, Any] | None = None,
                                  metadata: dict[str, Any] | None = None, callback_url: str | None = None,
                                  language: str | None = None,
                                  session_reference: str | None = None) -> dict[str, Any]:
    """A personal session on an explicit workflow, optionally bound to a request."""
    if not workflow_id:
        raise DiditConfigurationError('Didit workflow is not configured')
    payload: dict[str, Any] = {
        'workflow_id': workflow_id,
        'vendor_data': json.dumps(_personal_vendor_data(user), separators=(',', ':')),
    }
    if session_reference:
        vendor = _personal_vendor_data(user)
        vendor['edd_request_id'] = session_reference
        payload['vendor_data'] = json.dumps(vendor, separators=(',', ':'))
    if expected_details:
        payload['expected_details'] = expected_details
    if metadata:
        payload['metadata'] = metadata
    if callback_url:
        payload['callback'] = callback_url
    if language:
        payload['language'] = language
    return _start_session(payload)


def _find_existing_verification(*, user, session_id: str) -> IdentityVerification | None:
    # Every document: an additional-document session must find its own row.
    return (
        IdentityVerification.all_documents
        .filter(user=user, risk_factors__didit__session_id=session_id)
        .order_by('-created_at')
        .first()
    )


def _placeholder_defaults(*, user, session_id: str, account_type: str, business_id: str | None,
                          document_request: dict[str, Any] | None = None) -> dict[str, Any]:
    risk_factors: dict[str, Any] = {
        'provider': 'didit',
        'didit': {
            'session_id': session_id,
            'status': 'pending',
        },
    }
    if account_type == 'business':
        risk_factors['account_type'] = 'business'
    if business_id:
        risk_factors['business_id'] = str(business_id)
    if document_request:
        # What the rail asked for; checked again on the decision.
        risk_factors['document_request'] = dict(document_request)

    return {
        'verified_first_name': user.first_name or 'Pending',
        'verified_last_name': user.last_name or 'Verification',
        'verified_date_of_birth': PLACEHOLDER_BIRTH_DATE,
        'verified_nationality': 'UNK',
        'verified_address': '',
        'verified_address_neighborhood': '',
        'verified_city': '',
        'verified_state': '',
        'verified_country': '',
        'document_type': 'national_id',
        'document_number': f'didit:{session_id}',
        'document_issuing_country': 'UNK',
        'status': 'pending',
        'risk_factors': risk_factors,
        'is_additional_document': bool(document_request),
    }


def ensure_pending_didit_verification(*, user, session_id: str, account_type: str = 'personal', business_id: str | None = None,
                                      document_request: dict[str, Any] | None = None,
                                      request_is_default: bool = False) -> IdentityVerification:
    from django.db import transaction
    with transaction.atomic():
        # One per-user lock (the one the sync holds) around the lookup AND the
        # creation: a registration and a webhook can never both create a row for
        # one session, and a decision committed meanwhile is never reverted.
        type(user).objects.select_for_update().filter(pk=user.pk).first()
        existing = _find_existing_verification(user=user, session_id=session_id)
        if existing is None:
            return IdentityVerification.objects.create(
                user=user,
                **_placeholder_defaults(
                    user=user,
                    session_id=session_id,
                    account_type=account_type,
                    business_id=business_id,
                    document_request=document_request,
                ),
            )
        existing = IdentityVerification.all_documents.select_for_update().get(pk=existing.pk)
        completed = existing.status in ('verified', 'rejected')
        risk_factors = dict(existing.risk_factors or {})
        if not completed:
            didit_risk = dict(risk_factors.get('didit') or {})
            didit_risk.update({'session_id': session_id, 'status': 'pending'})
            risk_factors['provider'] = 'didit'
            risk_factors['didit'] = didit_risk
        if account_type == 'business':
            risk_factors['account_type'] = 'business'
        if business_id:
            risk_factors['business_id'] = str(business_id)
        # A webhook's default never replaces a request already recorded; the
        # rail's own request (registration) always does.
        if document_request and not (request_is_default and risk_factors.get('document_request')):
            # The rail's request is authoritative (a webhook that came first only
            # knew the default): always record it. A not-yet-decided row becomes
            # additional; a verified extra document must still meet it.
            risk_factors['document_request'] = dict(document_request)
            if not existing.is_additional_document and not completed:
                existing.is_additional_document = True
            if existing.status == 'verified' and existing.is_additional_document:
                unmet = _unmet_request(existing.document_issuing_country, existing.document_type, document_request)
                if unmet:
                    existing.status, existing.rejected_reason = 'rejected', unmet
        existing.risk_factors = risk_factors
        if not completed:
            existing.status = 'pending'
        existing.save(update_fields=['risk_factors', 'status', 'is_additional_document', 'rejected_reason',
                                     'updated_at'])
        return existing


def _extract_verification_payload(response_payload: dict[str, Any]) -> dict[str, Any]:
    if response_payload.get('session_kind') == 'business':
        registry_checks = response_payload.get('registry_checks') or []
        # Use the canonical first registry result consistently with provider
        # handoff; never select an older approved company from later checks.
        registry = registry_checks[0] if registry_checks and isinstance(registry_checks[0], dict) else {}
        company = registry.get('company') or {}
        addresses = company.get('addresses') or []
        address = addresses[0] if addresses and isinstance(addresses[0], dict) else {}
        country = _normalize_iso3(
            _first_non_empty(address.get('country_code'), company.get('country_code'))
        )
        company_name = str(company.get('company_name') or 'Verified Business').strip()
        return {
            'verified_first_name': company_name[:100],
            'verified_last_name': 'Business',
            'verified_date_of_birth': _parse_date(company.get('incorporation_date')) or date(1900, 1, 1),
            'verified_nationality': country,
            'verified_address': _first_non_empty(
                address.get('address'), address.get('line_1'), company.get('registered_address'),
                'Verified by Didit',
            ),
            'verified_address_neighborhood': '',
            'verified_city': address.get('city') or 'Unknown City',
            'verified_state': address.get('state') or address.get('region') or 'Unknown State',
            'verified_country': country,
            'verified_postal_code': address.get('postal_code') or '',
            'document_type': 'national_id',
            'document_number': _first_non_empty(
                company.get('tax_number'), company.get('registration_number')
            ),
            'document_issuing_country': country,
            'document_expiry_date': None,
            'brazilian_cpf_database_validation_present': False,
            'brazilian_cpf_database_validation_valid': False,
        }
    id_verification = {}
    id_verifications = response_payload.get('id_verifications')
    if isinstance(id_verifications, list) and id_verifications:
        id_verification = id_verifications[0] or {}

    parsed_address = id_verification.get('parsed_address') or response_payload.get('parsed_address') or {}
    issuing_country = _first_non_empty(
        id_verification.get('issuing_state'),
        response_payload.get('issuing_state'),
        response_payload.get('issuing_country'),
    )
    issuing_country_iso3 = _normalize_iso3(issuing_country)
    document_type = _first_non_empty(
        id_verification.get('document_type'),
        response_payload.get('document_type'),
        response_payload.get('document_type_name'),
    )
    raw_document_address = _first_non_empty(
        id_verification.get('address'),
        id_verification.get('formatted_address'),
    )
    street = _first_non_empty(
        parsed_address.get('street'),
        parsed_address.get('street_1'),
        parsed_address.get('address_line1'),
        _parsed_address_component(parsed_address, 'route'),
    )
    street_number = _first_non_empty(
        parsed_address.get('street_number'),
        parsed_address.get('house_number'),
    )
    if not street_number and re.search(r'\bS/?N\b', str(raw_document_address or ''), flags=re.IGNORECASE):
        street_number = 'S/N'
    line_parts = [street, street_number]
    address_line = ' '.join(str(part).strip() for part in line_parts if part)
    address_neighborhood = _first_non_empty(
        parsed_address.get('neighborhood'),
        parsed_address.get('sublocality'),
        parsed_address.get('district'),
        _parsed_address_component(parsed_address, 'sublocality', 'sublocality_level_1', 'neighborhood'),
    )
    address_city = _first_non_empty(
        parsed_address.get('city'),
        parsed_address.get('locality'),
        _parsed_address_component(parsed_address, 'locality'),
        response_payload.get('city'),
    )
    address_state = _first_non_empty(
        parsed_address.get('state'),
        parsed_address.get('region'),
        _parsed_address_component(parsed_address, 'administrative_area_level_1'),
        response_payload.get('state'),
    )
    parsed_postal_code = _first_non_empty(
        parsed_address.get('postal_code'),
        _parsed_address_component(parsed_address, 'postal_code'),
        response_payload.get('postal_code'),
    )
    document_postal_code = _document_postal_code(raw_document_address)
    postal_code = (
        _first_non_empty(document_postal_code, parsed_postal_code)
        if issuing_country_iso3 == 'MEX'
        else parsed_postal_code
    )

    document_number = _first_non_empty(
        id_verification.get('document_number'),
        response_payload.get('document_number'),
        response_payload.get('personal_number'),
    )
    extra_fields = id_verification.get('extra_fields')
    if not isinstance(extra_fields, dict):
        extra_fields = {}
    if issuing_country_iso3 == 'BRA':
        database_validation_present, authoritative_cpf = (
            _authoritative_brazilian_cpf_from_database_validation(response_payload)
        )
        if authoritative_cpf:
            document_number = authoritative_cpf
        elif not database_validation_present:
            # Legacy Brazilian workflows expose CPF as OCR tax data. Keep this
            # checksum-validated fallback only when bra_cpf did not run.
            document_number = _first_non_empty(
                _single_brazilian_cpf_from_didit_payload(response_payload),
                document_number,
            )
    else:
        database_validation_present = False
        authoritative_cpf = None
    if issuing_country_iso3 in {'CHL', 'COL', 'MEX'}:
        document_number = _first_non_empty(
            id_verification.get('personal_number'),
            response_payload.get('personal_number'),
            document_number,
        )

    return {
        'verified_first_name': _first_non_empty(
            response_payload.get('first_name'),
            id_verification.get('first_name'),
            'Pending',
        ),
        'verified_last_name': _first_non_empty(
            response_payload.get('last_name'),
            id_verification.get('last_name'),
            'Verification',
        ),
        'verified_date_of_birth': _parse_date(
            _first_non_empty(response_payload.get('date_of_birth'), id_verification.get('date_of_birth'))
        ) or PLACEHOLDER_BIRTH_DATE,
        'verified_nationality': _normalize_iso3(
            _first_non_empty(id_verification.get('nationality'), response_payload.get('nationality'))
        ),
        'verified_address': address_line or _first_non_empty(
            raw_document_address,
            parsed_address.get('formatted_address'),
            response_payload.get('full_address'),
            'Verified by Didit',
        ),
        'verified_address_neighborhood': address_neighborhood or '',
        'verified_city': address_city or 'Unknown City',
        'verified_state': address_state or 'Unknown State',
        'verified_country': _normalize_iso3(
            _first_non_empty(parsed_address.get('country'), response_payload.get('country'), issuing_country)
        ),
        'verified_postal_code': postal_code,
        'document_type': DOCUMENT_TYPE_MAP.get(str(document_type or '').strip().lower(), 'national_id'),
        'document_number': document_number,
        'document_issuing_country': issuing_country_iso3,
        'document_expiry_date': _parse_date(
            _first_non_empty(id_verification.get('expiration_date'), response_payload.get('expiration_date'))
        ),
        'brazilian_cpf_database_validation_present': database_validation_present,
        'document_is_licence': str(document_type or '').strip().lower() in LICENCE_LABELS,
        'brazilian_cpf_database_validation_valid': bool(authoritative_cpf),
    }


# Didit statuses we store as 'expired'; the precise reason stays readable as
# IdentityVerification.expired_reason. "Expired": the session timed out with
# nothing submitted. "Abandoned": left mid-flow. "Kyc Expired": the identity
# document's validity date passed (the person must verify again).
DIDIT_DEAD_SESSION_STATUSES = {'expired', 'abandoned'}
DIDIT_DOCUMENT_EXPIRED_STATUSES = {'kyc expired'}


def _map_didit_status(response_payload: dict[str, Any]) -> str:
    raw_status = str(
        _first_non_empty(
            response_payload.get('status'),
            response_payload.get('decision'),
            response_payload.get('overall_status'),
        ) or 'pending'
    ).strip().lower()

    if raw_status in {'approved', 'verified', 'completed', 'success'}:
        return 'verified'
    if raw_status in {'declined', 'rejected', 'failed', 'denied'}:
        return 'rejected'
    if raw_status in DIDIT_DEAD_SESSION_STATUSES | DIDIT_DOCUMENT_EXPIRED_STATUSES:
        # Nothing is in review and the person has to verify again. 'pending'
        # made the app say "Estamos revisando tu documento" for dead sessions
        # and for approvals whose document had expired.
        return 'expired'
    return 'pending'


def _resolve_user_from_payload(response_payload: dict[str, Any], expected_user=None):
    vendor_data = _safe_json_loads(response_payload.get('vendor_data'))
    if expected_user is not None:
        vendor_user_id = vendor_data.get('user_id')
        if not vendor_user_id:
            raise DiditAPIError('Didit session is missing its Confio user binding')
        if str(vendor_user_id) != str(expected_user.id):
            raise DiditAPIError('Didit session belongs to a different Confio user')
        return expected_user

    user_id = vendor_data.get('user_id')
    if not user_id:
        return None
    try:
        return User.objects.get(id=user_id)
    except User.DoesNotExist:
        return None


def retrieve_didit_decision(
    *,
    session_id: str,
    expected_user=None,
    expected_account_type: str | None = None,
    expected_business_id: str | None = None,
) -> dict[str, Any]:
    response_payload = _didit_request('GET', f'/v3/session/{session_id}/decision/')
    user = _resolve_user_from_payload(response_payload, expected_user=expected_user)
    if user is None:
        raise DiditAPIError('Could not match Didit session to a Confio user')
    vendor_data = _safe_json_loads(response_payload.get('vendor_data'))
    account_type = str(vendor_data.get('account_type') or 'personal')
    business_id = str(vendor_data.get('business_id') or '')
    if expected_account_type and account_type != expected_account_type:
        raise DiditAPIError('Didit session does not match the active account type')
    if expected_business_id and business_id != str(expected_business_id):
        raise DiditAPIError('Didit KYB session does not match the active business')
    session_kind = str(response_payload.get('session_kind') or '').lower()
    if account_type == 'business':
        if not business_id:
            raise DiditAPIError('Didit KYB session is missing its business binding')
        if session_kind and session_kind != 'business':
            raise DiditAPIError('A personal verification cannot verify a business')
        if _map_didit_status(response_payload) == 'verified' and session_kind != 'business':
            raise DiditAPIError('Approved KYB decision is missing its business session kind')
    elif session_kind == 'business':
        raise DiditAPIError('A business verification cannot verify a personal account')
    return response_payload


def retrieve_linked_didit_decision(*, session_id: str) -> dict[str, Any]:
    """Fetch a child KYC session whose ID came from an authenticated KYB decision."""
    return _didit_request('GET', f'/v3/session/{session_id}/decision/')


def verification_values_from_didit_decision(response_payload: dict[str, Any]) -> dict[str, Any]:
    return _extract_verification_payload(response_payload)


def _notify_verification_status_change(
    *,
    verification: IdentityVerification,
    account_type: str,
    business_id: str | None,
    previous_status: str | None,
    new_status: str,
) -> None:
    if previous_status == new_status or new_status not in {'verified', 'rejected'}:
        return

    business = None
    if account_type == 'business' and business_id:
        business = Business.objects.filter(id=business_id).first()

    if new_status == 'verified' and account_type != 'business':
        # A payment they asked for in the chat and could not make yet goes on from here.
        from assistant.pay_later import step_done
        step_done(verification.user_id, 'verified')
    if new_status == 'verified':
        create_notification(
            user=verification.user,
            business=business,
            notification_type=NotificationTypeChoices.ACCOUNT_VERIFIED,
            title='Cuenta verificada',
            message='Tu verificacion de identidad fue aprobada. Ya puedes continuar en Confio.',
            data={'verification_id': str(verification.id)},
            related_object_type='IdentityVerification',
            related_object_id=str(verification.id),
            action_url='confio://verification',
        )
        return

    create_notification(
        user=verification.user,
        business=business,
        notification_type=NotificationTypeChoices.SECURITY_ALERT,
        title='Verificacion rechazada',
        # The reason itself stays off the lock screen: it can describe the ID.
        message=('Tu verificacion de identidad no pudo ser aprobada. Toca para ver el motivo.'
                 if verification.rejected_reason else
                 'Tu verificacion de identidad no pudo ser aprobada. Revisa los requisitos e intentalo de nuevo.'),
        data={
            'verification_id': str(verification.id),
            'reason': verification.rejected_reason or '',
        },
        related_object_type='IdentityVerification',
        related_object_id=str(verification.id),
        action_url='confio://verification',
    )


def _notify_brazilian_cpf_missing(*, verification: IdentityVerification) -> None:
    create_notification(
        user=verification.user,
        notification_type=NotificationTypeChoices.SECURITY_ALERT,
        title='No pudimos leer tu CPF',
        message='Tu documento brasileño no se verificó porque no vimos el CPF. Toca para ver cómo seguir.',
        data={'verification_id': str(verification.id), 'reason': verification.rejected_reason or ''},
        related_object_type='IdentityVerification',
        related_object_id=str(verification.id),
        action_url='confio://verification',
    )


def _notify_resubmission_requested(*, verification: IdentityVerification) -> None:
    create_notification(
        user=verification.user,
        notification_type=NotificationTypeChoices.SECURITY_ALERT,
        title='Falta un paso en tu verificación',
        # The reason itself stays off the lock screen: it can describe the ID.
        message='Necesitamos que repitas un paso para terminar. Toca para continuar.',
        data={'verification_id': str(verification.id)},
        related_object_type='IdentityVerification',
        related_object_id=str(verification.id),
        action_url='confio://verification',
    )


def _superseded(verification: IdentityVerification) -> bool:
    """An attempt that never passed, with a newer one of its kind: the app no
    longer lists it (resolve_my_identity_documents), so nothing can be asked."""
    from .identity_status import personal_documents
    return verification.verified_at is None and personal_documents(verification.user).filter(
        is_additional_document=verification.is_additional_document,
        created_at__gt=verification.created_at,
    ).exists()


def _name_tokens(value: Any) -> set[str]:
    import unicodedata
    text = unicodedata.normalize('NFKD', str(value or ''))
    # Any script's letters (Иван, 민) and one-letter names (Min O) are names too.
    # Accents go; every other mark (a Devanagari vowel sign) stays INSIDE its
    # word, never splits it: राम and राज are two names, not a shared र.
    text = ''.join(char for char in text if not unicodedata.combining(char)).casefold()
    tokens, word = set(), []
    for char in text + ' ':
        if char.isalpha() or (word and unicodedata.category(char).startswith('M')):
            word.append(char)
        elif word:
            tokens.add(''.join(word))
            word = []
    return tokens


def _same_person(primary: IdentityVerification, extracted: dict[str, Any]) -> bool:
    """Same date of birth and overlapping given names AND surnames.

    Token overlap, not equality: a passport and a cédula of the same person
    often differ in how many given names or surnames they print.
    """
    if primary.verified_date_of_birth != extracted.get('verified_date_of_birth'):
        return False
    return bool(
        _name_tokens(primary.verified_first_name) & _name_tokens(extracted.get('verified_first_name'))
        and _name_tokens(primary.verified_last_name) & _name_tokens(extracted.get('verified_last_name'))
    )


def _matches_anchor(anchor: IdentityVerification, extracted: dict[str, Any]) -> bool:
    # A document that lost its identity data can only be bound by its face.
    return anchor.verified_date_of_birth == PLACEHOLDER_BIRTH_DATE or _same_person(anchor, extracted)


NOT_SAME_PERSON_MESSAGE = 'El documento no coincide con tu identidad verificada.'
FACE_UNCONFIRMED_MESSAGE = 'No pudimos confirmar que el documento sea tuyo. Verifícalo de nuevo.'
# When a document started waiting for the face comparison (AWS or Didit was
# unreachable); retry_pending_same_face re-syncs those sessions for a week.
SAME_FACE_RETRY_KEY = 'same_face_retry_since'
SAME_FACE_EXHAUSTED_KEY = 'same_face_retry_exhausted'
SAME_FACE_RETRY_WINDOW_DAYS = 7
# Didit duplicate-face warning whose face search could not run: retried by
# re-syncing the session; "don't know" never holds the user.
DUPLICATED_FACE_RETRY_KEY = 'duplicated_face_search_retry_since'
DUPLICATED_FACE_UNVERIFIED_KEY = 'duplicated_face_unverified'


class _NoSelfie(Exception):
    """No selfie of the anchor exists anywhere (an account verified before
    selfies were kept, or whose Didit media is gone): retrying cannot help."""


# Set while a session holds a resubmitted attempt no approval has stood for.
SESSION_REOPENED_KEY = 'session_reopened'


def _anchor_selfie(anchor: IdentityVerification) -> bytes:
    """A selfie of the person the anchor document belongs to.

    In order: the KYC reference stored from the anchor itself; the account's
    active KYC reference (every verified personal document of an account is
    bound to that same person); the anchor session's selfie from Didit (an
    extra document verified before the primary, whose media links are fresh).
    Raises _NoSelfie when none exists, DiditAPIError/FaceStepUpError when it
    cannot be fetched right now.
    """
    from .face_step_up import _didit_selfie_url, _download_selfie, _reference_bytes
    from .models import FaceReference
    reference = (FaceReference.objects.filter(identity_verification=anchor).order_by('-is_active', '-pk').first()
                 or FaceReference.objects.filter(user_id=anchor.user_id, is_active=True).first())
    if reference is not None:
        from botocore.exceptions import ClientError
        try:
            return _reference_bytes(reference)
        except ClientError as exc:
            # The stored copy is gone: the anchor session's own selfie at
            # Didit still binds the person; never skip straight to no selfie.
            if exc.response.get('Error', {}).get('Code', '') not in ('NoSuchKey', '404'):
                raise
            logger.warning('Same-person face check: stored selfie missing for anchor=%s', anchor.pk)
    from .face_step_up import FaceStepUpError
    session_id = ((anchor.risk_factors or {}).get('didit') or {}).get('session_id')
    # A session that was reopened holds the new attempt's selfie, which proves
    # nothing about who passed: only an untouched session speaks for the person.
    if (not session_id or anchor.status not in ('verified', 'expired')
            or (anchor.risk_factors or {}).get(SESSION_REOPENED_KEY)):
        raise _NoSelfie()
    try:
        url = _didit_selfie_url(_didit_request('GET', f'/v3/session/{session_id}/decision/'))
        if not url:
            raise _NoSelfie()
        return _download_selfie(url)[0]
    except (DiditAPIError, FaceStepUpError) as exc:
        # Not found is gone for good (session or media deleted), not an outage.
        cause = exc.__cause__
        status = getattr(exc, 'status_code', None) or getattr(getattr(cause, 'response', None), 'status_code', None)
        if status == 404:
            raise _NoSelfie() from None
        raise


FACE_MATCH, FACE_MISMATCH, FACE_UNAVAILABLE, FACE_NO_REFERENCE = 'match', 'mismatch', 'unavailable', 'no_reference'
# This session's selfie cannot be compared at all (none, or no face AWS can
# read): a new session can fix it, a retry of this one cannot.
FACE_UNCONFIRMED = 'unconfirmed'
_UNREADABLE_IMAGE_ERRORS = {'InvalidParameterException', 'InvalidImageFormatException', 'ImageTooLargeException'}


def _same_face(anchor: IdentityVerification, response_payload: dict[str, Any]) -> str:
    """Whether this session's selfie is the anchor's person.

    FACE_MATCH / FACE_MISMATCH; FACE_UNAVAILABLE when it cannot be compared
    right now (the caller keeps the document pending and it is retried);
    FACE_NO_REFERENCE when no selfie of the anchor exists anywhere.

    Didit proves each document's portrait matches the selfie of ITS session.
    Only this proves both sessions had the same person in front of the camera:
    matching names and birth date alone let a namesake's or twin's document
    through. One Rekognition CompareFaces call.
    """
    from .face_step_up import (FACE_MIN_SIMILARITY, FaceStepUpError, _didit_selfie_url, _download_selfie,
                               _rekognition, _setting)
    from decimal import Decimal
    from botocore.exceptions import ClientError
    url = _didit_selfie_url(response_payload)
    if not url:
        logger.warning('Same-person face check: session %s has no selfie', response_payload.get('session_id'))
        return FACE_UNCONFIRMED
    try:
        current = _download_selfie(url)[0]
        reference = _anchor_selfie(anchor)
        matches = _rekognition().compare_faces(
            SourceImage={'Bytes': current}, TargetImage={'Bytes': reference},
            SimilarityThreshold=0,
        ).get('FaceMatches') or []
    except ClientError as exc:
        code = exc.response.get('Error', {}).get('Code', '')
        if code in ('NoSuchKey', '404'):  # the stored KYC selfie is gone
            logger.warning('Same-person face check: stored selfie missing for anchor=%s', anchor.pk)
            return FACE_NO_REFERENCE
        logger.error('Same-person face check failed: anchor=%s (%s)', anchor.pk, code or 'ClientError')
        return FACE_UNCONFIRMED if code in _UNREADABLE_IMAGE_ERRORS else FACE_UNAVAILABLE
    except _NoSelfie:
        logger.warning('Same-person face check: no selfie on file for anchor=%s', anchor.pk)
        return FACE_NO_REFERENCE
    except (DiditAPIError, FaceStepUpError) as exc:
        logger.error('Same-person face check unavailable: verification=%s anchor=%s (%s)',
                     response_payload.get('session_id'), anchor.pk, exc)
        return FACE_UNAVAILABLE
    except Exception as exc:  # Rekognition / S3 trouble; never log request details
        logger.error('Same-person face check failed: anchor=%s (%s)', anchor.pk, type(exc).__name__)
        return FACE_UNAVAILABLE
    similarity = max((Decimal(str(m.get('Similarity') or 0)) for m in matches), default=Decimal('0'))
    threshold = Decimal(str(_setting('FACE_MIN_SIMILARITY', FACE_MIN_SIMILARITY)))
    return FACE_MATCH if similarity >= threshold else FACE_MISMATCH


def retry_duplicated_face_search() -> int:
    """Hourly: re-sync sessions whose duplicate-face search could not run,
    for SAME_FACE_RETRY_WINDOW_DAYS. Past the window the search is given up
    WITHOUT a hold (noted for review): an outage never gates a user."""
    from datetime import timedelta
    from django.contrib.auth import get_user_model
    from django.db import transaction
    users = get_user_model().all_objects
    cutoff = (timezone.now() - timedelta(days=SAME_FACE_RETRY_WINDOW_DAYS)).isoformat()
    key = f'risk_factors__{DUPLICATED_FACE_RETRY_KEY}'
    for verification_id in list(IdentityVerification.all_documents.filter(
            **{f'{key}__lt': cutoff}).values_list('pk', flat=True)):
        with transaction.atomic():
            row = IdentityVerification.all_documents.select_for_update().filter(
                pk=verification_id, **{f'{key}__lt': cutoff}).first()
            if row is None:
                continue
            factors = dict(row.risk_factors or {})
            factors.pop(DUPLICATED_FACE_RETRY_KEY, None)
            factors['duplicated_face_checked'] = True
            factors[DUPLICATED_FACE_UNVERIFIED_KEY] = True
            row.risk_factors = factors
            row.save(update_fields=['risk_factors', 'updated_at'])
        logger.warning('Duplicate-face search gave up, no hold (review): verification=%s', verification_id)
    synced = 0
    for user_id, session_id in IdentityVerification.all_documents.filter(
            **{f'{key}__gte': cutoff}).values_list('user_id', 'risk_factors__didit__session_id'):
        if not session_id:
            continue
        try:
            sync_didit_session(session_id=session_id, expected_user=users.get(pk=user_id))
            synced += 1
        except Exception:
            logger.exception('Duplicate-face search retry failed: session=%s', session_id)
    return synced


def retry_pending_same_face() -> int:
    """Hourly: re-sync documents left pending because the face comparison
    could not run, for SAME_FACE_RETRY_WINDOW_DAYS. Returns how many synced."""
    from datetime import timedelta
    cutoff = (timezone.now() - timedelta(days=SAME_FACE_RETRY_WINDOW_DAYS)).isoformat()
    # Past the window: a new verification is the way forward, never an
    # endless "pending" the rail that asked for the document waits on.
    from django.db import transaction
    from django.contrib.auth import get_user_model
    users = get_user_model().all_objects
    expired_ids = IdentityVerification.all_documents.filter(
        status='pending', **{f'risk_factors__{SAME_FACE_RETRY_KEY}__lt': cutoff}).values_list('pk', 'user_id')
    for verification_id, user_id in list(expired_ids):
        with transaction.atomic():
            # Same order as a sync: serialize its final decision with expiry.
            users.select_for_update().filter(pk=user_id).first()
            expired = IdentityVerification.all_documents.select_for_update().filter(
                pk=verification_id, status='pending',
                **{f'risk_factors__{SAME_FACE_RETRY_KEY}__lt': cutoff}).first()
            if expired is None:  # a sync decided it meanwhile
                continue
            factors = dict(expired.risk_factors or {})
            factors.pop(SAME_FACE_RETRY_KEY, None)
            factors[SAME_FACE_EXHAUSTED_KEY] = True
            if expired.verified_at:  # As a sync's own refusal: it still binds the account.
                factors['replacement_refused'] = True
            expired.status, expired.rejected_reason, expired.risk_factors = (
                'rejected', FACE_UNCONFIRMED_MESSAGE, factors)
            expired.save(update_fields=['status', 'rejected_reason', 'risk_factors', 'updated_at'])
        logger.warning('Same-face retries exhausted: verification=%s', verification_id)
        if not expired.is_additional_document:
            # As a sync's rejection would: the user learns to verify again.
            try:
                _notify_verification_status_change(verification=expired, account_type='personal', business_id=None,
                                                   previous_status='pending', new_status='rejected')
            except Exception:
                logger.exception('Same-face rejection not notified: verification=%s', verification_id)
    waiting = IdentityVerification.all_documents.filter(
        status='pending', **{f'risk_factors__{SAME_FACE_RETRY_KEY}__gte': cutoff},
    ).values_list('user_id', 'risk_factors__didit__session_id')
    synced = 0
    for user_id, session_id in waiting:
        if not session_id:
            continue
        try:
            sync_didit_session(session_id=session_id, expected_user=users.get(pk=user_id))
            synced += 1
        except Exception:
            logger.exception('Same-face retry failed: session=%s', session_id)
    return synced


def _anchor_for(verification: IdentityVerification) -> IdentityVerification | None:
    from django.db.models import Q
    passed = (
        # A document that was verified and then expired still names the
        # person: re-verifying after expiry must be the same person.
        IdentityVerification.all_documents.filter(user=verification.user).filter(PASSED_KYC)
        .filter(Q(risk_factors__account_type__isnull=True) | ~Q(risk_factors__account_type='business'))
        # The personal copy a company verification creates (security.models
        # ensure_personal_verified_on_save: empty risk_factors, the company's
        # document number) describes the company, not the person.
        .exclude(risk_factors={}, document_number__in=IdentityVerification.all_documents.filter(
            user=verification.user, risk_factors__account_type='business').values('document_number'))
    )
    others = passed.exclude(pk=verification.pk).order_by('is_additional_document', 'verified_at', 'created_at')
    # A document that lost its identity to placeholders still binds by face
    # (_matches_anchor), so it only comes after any that kept theirs.
    other = others.exclude(verified_date_of_birth=PLACEHOLDER_BIRTH_DATE).first() or others.first()
    if other:
        return other
    # With no other, a document that passed answers for itself until an
    # approval sticks: not in PASSED_KYC once an attempt was refused.
    return (IdentityVerification.all_documents
            .filter(pk=verification.pk, verified_at__isnull=False).exclude(status='verified').first())


def precompute_same_face(verification: IdentityVerification, extracted: dict[str, Any],
                         response_payload: dict[str, Any]) -> tuple[int, str] | None:
    """(anchor id, _same_face result), run BEFORE the per-user lock: its
    downloads and AWS call must not hold the user's row (withdrawals lock it
    too). _bind_to_person uses it when the anchor is still the same."""
    if verification.status == 'verified' or (verification.risk_factors or {}).get(SAME_FACE_EXHAUSTED_KEY):
        return None
    anchor = _anchor_for(verification)
    if anchor is None or not _matches_anchor(anchor, extracted):
        return None
    return anchor.pk, _same_face(anchor, response_payload)


def _bind_to_person(verification: IdentityVerification, extracted: dict[str, Any],
                    response_payload: dict[str, Any] | None = None,
                    precomputed: tuple[int, str] | None = None) -> tuple[str, str]:
    """('verified', '') when this document is the same person as the user's other
    verified personal documents (or is the first one), ('rejected', why) when it
    is not, and ('pending', '') when the faces could not be compared yet.

    Applies to every personal document, primary or extra, whichever came first:
    an account belongs to one person. The anchor is the primary verification,
    else the earliest other verified personal document (all_documents, because
    the default manager hides extra ones). Null-safe: excluding a JSON key value
    also drops rows missing the key. Same identity data first (free), then the
    same face (_same_face) when a decision payload is given.
    """
    if (verification.risk_factors or {}).get(SAME_FACE_EXHAUSTED_KEY):
        return 'rejected', FACE_UNCONFIRMED_MESSAGE
    anchor = _anchor_for(verification)
    if anchor is None:
        return 'verified', ''
    if not _matches_anchor(anchor, extracted):
        return 'rejected', NOT_SAME_PERSON_MESSAGE
    # Once: a later sync of an already verified document neither pays for
    # another comparison nor drops the KYC to pending when AWS is unreachable.
    if response_payload is not None and verification.status != 'verified':
        factors = dict(verification.risk_factors or {})
        same = (precomputed[1] if precomputed and precomputed[0] == anchor.pk
                else _same_face(anchor, response_payload))
        if same == FACE_UNAVAILABLE:
            # retry_pending_same_face re-syncs it: Didit sends its webhook once.
            factors.setdefault(SAME_FACE_RETRY_KEY, timezone.now().isoformat())
            verification.risk_factors = factors
            return 'pending', ''
        factors.pop(SAME_FACE_RETRY_KEY, None)
        if same == FACE_NO_REFERENCE and anchor.verified_date_of_birth == PLACEHOLDER_BIRTH_DATE:
            # Neither its identity nor its face is left to compare with.
            verification.risk_factors = factors
            return 'rejected', FACE_UNCONFIRMED_MESSAGE
        if same == FACE_NO_REFERENCE:
            # An account verified before selfies were kept: bound by identity
            # data alone, as before; recorded for audit.
            factors['same_face'] = 'no_reference_selfie'
        verification.risk_factors = factors
        if same == FACE_MISMATCH:
            return 'rejected', NOT_SAME_PERSON_MESSAGE
        if same == FACE_UNCONFIRMED:
            return 'rejected', FACE_UNCONFIRMED_MESSAGE
    return 'verified', ''


def _unmet_request(issuing_country: Any, document_type: Any, request: dict[str, Any] | None,
                   is_licence: bool = False) -> str:
    """Why a document does not meet what the rail asked for ('' when it does).

    A licence is Didit's raw label (document_is_licence) or the stored
    drivers_license type. A request for 'DL' (made since 2026-11-13) takes
    only a US or Canadian one. A US/Canadian licence also meets 'ID', so one
    verified under an older ['ID', 'P'] request keeps passing on resync.
    Anything else is judged as before: a "Driver's License" stored as
    national_id is an 'ID', a stored drivers_license only a 'DL'. The real
    gate for new sessions is Didit: both personal workflows allow licences
    from USA and CAN only (security/workflows, 2026-11-13)."""
    request = request or {}
    wanted_country = str(request.get('id_country') or '')
    if wanted_country and issuing_country != wanted_country:
        return 'El documento no es del país que pide este medio.'
    is_licence = is_licence or document_type == 'drivers_license'
    wanted_types = set(request.get('document_types') or [])
    if is_licence and 'DL' in wanted_types and issuing_country not in LICENCE_COUNTRIES:
        return 'Solo aceptamos licencias de conducir de Estados Unidos o Canadá.'
    if is_licence and issuing_country in LICENCE_COUNTRIES:
        codes = {'DL', 'ID'}
    else:
        codes = {'DL' if is_licence else None, _DOCUMENT_TYPE_CODES.get(document_type)} - {None}
    if not wanted_country and 'ID' in wanted_types:
        # "Any country's ID" (Verificación's other document, the local-account
        # ask) takes a residence permit too: the additional-document workflow
        # accepts one, and refusing it here turned Didit's approval into our
        # rejection (2026-12-08, a Bolivian's Brazilian RNM). A rail that
        # names a country still decides for itself (RESIDENCE_PERMIT_RAIL_COUNTRIES).
        wanted_types = wanted_types | {'RP'}
    if wanted_types and not codes & wanted_types:
        return 'Ese tipo de documento no sirve para este medio.'
    return ''


def _review_additional_document(verification: IdentityVerification, extracted: dict[str, Any],
                                decision: dict[str, Any],
                                precomputed: tuple[int, str] | None = None) -> tuple[str, str]:
    """(status, rejection reason) for an extra document Didit approved.

    Didit's own session already proved the document is genuine and that its
    portrait matches the live selfie of THIS session. _bind_to_person then
    requires the same identity data and the same face as the user's verified
    document, which binds both documents to one person. Also checks the
    document is what the rail asked for.
    """
    request = (verification.risk_factors or {}).get('document_request') or {}
    unmet = _unmet_request(extracted.get('document_issuing_country'), extracted.get('document_type'), request,
                           is_licence=bool(extracted.get('document_is_licence')))
    if unmet:
        return 'rejected', unmet
    return _bind_to_person(verification, extracted, decision, precomputed)


_DEFAULT_ADDITIONAL_REQUEST = {'id_country': '', 'document_types': ['DL', 'ID', 'P', 'RP']}


def didit_session_purpose(payload: dict[str, Any]) -> str:
    """'edd', 'additional' or 'identity', from the workflow Didit actually ran.
    Our own placeholder alone is not enough: a webhook can arrive before it exists."""
    workflow = str((payload or {}).get('workflow_id') or '').strip()
    if workflow and workflow == str(getattr(settings, 'DIDIT_EDD_WORKFLOW_ID', '') or ''):
        return 'edd'
    if workflow and workflow == str(getattr(settings, 'DIDIT_ADDITIONAL_DOCUMENT_WORKFLOW_ID', '') or ''):
        return 'additional'
    return 'identity'


def _session_lock_id(session_id: str) -> int:
    import hashlib
    digest = hashlib.sha256(f'didit-session:{session_id}'.encode()).digest()
    return int.from_bytes(digest[:8], 'big', signed=True)


def sync_didit_session(*, session_id: str, expected_user=None, expected_account_type=None, expected_business_id=None) -> tuple[IdentityVerification, dict[str, Any]]:
    from django.db import connection, transaction
    # One sync per Didit session at a time, from asking Didit to saving: a later
    # sync always reads Didit's later answer, and a slower one can never land
    # after it (Didit's answers carry no revision to order them by).
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [_session_lock_id(session_id)])
        return _sync_didit_session(session_id=session_id, expected_user=expected_user,
                                   expected_account_type=expected_account_type,
                                   expected_business_id=expected_business_id)


_IDENTITY_FIELDS = (
    'verified_first_name', 'verified_last_name', 'verified_date_of_birth', 'verified_nationality',
    'verified_address', 'verified_address_neighborhood', 'verified_city', 'verified_state', 'verified_country',
    'verified_postal_code', 'document_type', 'document_number', 'document_issuing_country', 'document_expiry_date',
)


def _sync_didit_session(*, session_id: str, expected_user=None, expected_account_type=None, expected_business_id=None) -> tuple[IdentityVerification, dict[str, Any]]:
    # An EDD session (proof of address, source of funds) is not an identity
    # document. Refuse it here, whichever path delivers it (webhook or the
    # app's sync mutation), so it can never create or overwrite a verification.
    from payment_accounts.edd import is_edd_session
    if is_edd_session(session_id):
        raise DiditAPIError('Esta sesión no es una verificación de identidad.')
    response_payload = retrieve_didit_decision(
        session_id=session_id,
        expected_user=expected_user,
        expected_account_type=expected_account_type,
        expected_business_id=expected_business_id,
    )
    user = _resolve_user_from_payload(response_payload, expected_user=expected_user)
    if user is None:
        raise DiditAPIError('Could not match Didit session to a Confio user')

    vendor_data = _safe_json_loads(response_payload.get('vendor_data'))
    account_type = str(vendor_data.get('account_type') or 'personal')
    business_id = vendor_data.get('business_id')

    purpose = didit_session_purpose(response_payload)
    if purpose == 'edd':
        raise DiditAPIError('Esta sesión no es una verificación de identidad.')
    verification = _find_existing_verification(user=user, session_id=session_id)
    if verification is None:
        # A webhook that beats our own registration still files an extra
        # document as an extra document, never as the primary one.
        verification = ensure_pending_didit_verification(
            user=user,
            session_id=session_id,
            account_type=account_type,
            business_id=business_id,
            document_request=dict(_DEFAULT_ADDITIONAL_REQUEST) if purpose == 'additional' else None,
            request_is_default=True,
        )

    extracted = _extract_verification_payload(response_payload)
    status = _map_didit_status(response_payload)
    previous_status = verification.status
    previous_raw = str(((verification.risk_factors or {}).get('didit') or {}).get('raw_status') or '').strip().lower()
    risk_factors = dict(verification.risk_factors or {})
    previous_didit = dict(risk_factors.get('didit') or {})
    risk_factors['provider'] = 'didit'
    risk_factors['didit'] = {
        'session_id': session_id,
        'status': response_payload.get('status'),
        'raw_status': response_payload.get('status'),
        # Which workflow verified this person; Didit is otherwise the only
        # place that knows.
        'workflow_id': str(response_payload.get('workflow_id') or '') or None,
        # Didit media links are short-lived credentials. Persist the decision
        # facts needed for audit/backfills, never the signed media URLs.
        'session': _without_transient_didit_media(response_payload),
    }
    if previous_didit.get('cpf_database_validation_backfill'):
        # The August registry backfill's evidence: a resync must not erase it.
        risk_factors['didit']['cpf_database_validation_backfill'] = previous_didit['cpf_database_validation_backfill']
    reopened = str(response_payload.get('status') or '').strip().lower() in DIDIT_AWAITING_PERSON
    if reopened or previous_raw in DIDIT_AWAITING_PERSON:
        risk_factors[SESSION_REOPENED_KEY] = True
    if account_type != 'business' and reopened:
        risk_factors['didit']['resubmission_reason'] = resubmission_reason(session_id, response_payload)
    if account_type == 'business':
        risk_factors['account_type'] = 'business'
    if business_id:
        risk_factors['business_id'] = str(business_id)
    if account_type != 'business' and 'duplicated_face_checked' not in risk_factors:
        duplicated = duplicated_face_risks(response_payload)
        if duplicated:
            others = other_users_with_face(user, response_payload)
            if others is None:
                # Face search unavailable: no hold on "don't know". The next
                # sync (webhook or hourly retry_duplicated_face_search) runs it
                # again; Didit media links are short-lived, so it re-fetches.
                risk_factors.setdefault(DUPLICATED_FACE_RETRY_KEY, timezone.now().isoformat())
            else:
                # Once per session. Sticky: a later sync never clears the hold
                # (security/identity_reuse.py); support releases it. Only a
                # confirmed match with another user holds.
                risk_factors['duplicated_face_checked'] = True
                risk_factors.pop(DUPLICATED_FACE_RETRY_KEY, None)
                if others:
                    risk_factors['duplicated_face'] = {'risks': duplicated, 'matched_user_ids': others}

    # A document that once passed still names the person, whatever happens to
    # this attempt: Didit clears the steps it reopens, and a refused attempt
    # holds someone else. Only a new approval replaces that identity.
    kept_identity = ({field: getattr(verification, field) for field in _IDENTITY_FIELDS}
                     if verification.verified_at else None)
    verification.verified_first_name = extracted['verified_first_name']
    verification.verified_last_name = extracted['verified_last_name']
    verification.verified_date_of_birth = extracted['verified_date_of_birth']
    verification.verified_nationality = extracted['verified_nationality']
    verification.verified_address = extracted['verified_address']
    verification.verified_address_neighborhood = extracted['verified_address_neighborhood']
    verification.verified_city = extracted['verified_city']
    verification.verified_state = extracted['verified_state']
    verification.verified_country = extracted['verified_country']
    verification.verified_postal_code = extracted['verified_postal_code']
    verification.document_type = extracted['document_type']
    verification.document_number = extracted['document_number'] or verification.document_number
    verification.document_issuing_country = extracted['document_issuing_country']
    verification.document_expiry_date = extracted['document_expiry_date']
    verification.risk_factors = risk_factors
    # Read before our own checks can turn an approval into a rejection: only a
    # decline Didit itself returned carries a reviewer's note.
    reviewer_note = reviewer_decline_comment(response_payload) if status == 'rejected' else None
    # Preserve Didit's raw review status. Route this sole missing check through
    # the same holder, mandatory registry and identity checks as an approval.
    if status == 'pending' and _cpf_only_review(response_payload, extracted, risk_factors, account_type):
        status = 'verified'
    status = _enforce_brazilian_cpf_database_validation(
        status=status,
        document_issuing_country=verification.document_issuing_country,
        extracted=extracted,
        risk_factors=risk_factors,
    )
    status, review_reason = _enforce_document_capture_holder(
        status=status,
        response_payload=response_payload,
        risk_factors=risk_factors,
    )
    if not review_reason:
        status, review_reason = _reject_unread_brazilian_cpf_in_review(
            status=status,
            verification=verification,
            extracted=extracted,
            response_payload=response_payload,
            risk_factors=risk_factors,
            account_type=account_type,
        )
    if not review_reason:
        status, review_reason = _require_brazilian_registry_cpf(
            status=status,
            verification=verification,
            extracted=extracted,
            risk_factors=risk_factors,
            previous_didit=previous_didit,
            response_payload=response_payload,
            account_type=account_type,
        )
    if status == 'rejected' and not review_reason and reviewer_note:
        review_reason = reviewer_note
    elif status == 'rejected' and not review_reason and 'document_capture_holder' not in risk_factors:
        review_reason = user_facing_decline_reason(response_payload)
    precomputed_face = None
    if status == 'verified' and account_type != 'business':
        precomputed_face = precompute_same_face(verification, extracted, response_payload)
    from django.db import transaction
    # One per-user lock for everything that records a Didit result: extra
    # documents of different people can never both pass, and a registration
    # that ran meanwhile keeps what it recorded (the rail's request, the flag).
    with transaction.atomic():
        type(user).objects.select_for_update().filter(pk=user.pk).first()
        current = IdentityVerification.all_documents.filter(pk=verification.pk).values(
            'is_additional_document', 'risk_factors').first() or {}
        if (current.get('risk_factors') or {}).get(SAME_FACE_EXHAUSTED_KEY):
            # Expiry may have committed while this sync was fetching images.
            verification.risk_factors[SAME_FACE_EXHAUSTED_KEY] = True
            verification.risk_factors.pop(SAME_FACE_RETRY_KEY, None)
            status, review_reason = 'rejected', FACE_UNCONFIRMED_MESSAGE
        if current.get('is_additional_document'):
            verification.is_additional_document = True
        request_now = (current.get('risk_factors') or {}).get('document_request')
        if request_now:
            # The database's request is authoritative: a registration may have
            # replaced the webhook's default with the rail's exact requirement.
            verification.risk_factors = {**(verification.risk_factors or {}), 'document_request': request_now}
        if verification.is_additional_document and status == 'verified':
            status, review_reason = _review_additional_document(verification, extracted, response_payload,
                                                                precomputed_face)
        elif status == 'verified' and (verification.risk_factors or {}).get('account_type') != 'business':
            # A primary verified after an extra document must be the same person too.
            status, review_reason = _bind_to_person(verification, extracted, response_payload, precomputed_face)
        verification.status = status
        if kept_identity and status != 'verified':
            for field, value in kept_identity.items():
                setattr(verification, field, value)
        didit_says = _map_didit_status(response_payload)
        factors = dict(verification.risk_factors or {})
        if kept_identity and status == 'rejected' and didit_says == 'verified':
            # Our own checks refused this attempt, not a reviewer: the document
            # still binds the account, or a fresh session gets past it (PASSED_KYC).
            factors['replacement_refused'] = True
        elif status == 'verified' or didit_says == 'rejected':
            # Only an approval that stood or a reviewer's decline ends that.
            factors.pop('replacement_refused', None)
        if status == 'verified':
            factors.pop(SESSION_REOPENED_KEY, None)  # This selfie passed the same-person check.
        verification.risk_factors = factors
        if status == 'verified' and verification.verified_at is None:
            verification.verified_at = timezone.now()
        if status != 'rejected':
            verification.rejected_reason = None
        elif review_reason:
            verification.rejected_reason = review_reason
        elif reviewer_note is not None:
            # The latest decline said nothing: an earlier note is out of date.
            verification.rejected_reason = None
        verification.save()
        if (status == 'verified'
                and (verification.risk_factors or {}).get('account_type') != 'business'):
            # Didit's media links expire; keep the selfie the face step-up
            # compares against. An additional document's selfie is stored only
            # when no reference stands (someone verified by it alone still
            # needs Confío Face). A failure here is logged, not raised: KYC
            # stands, and the backfill command can copy it later.
            transaction.on_commit(lambda: _store_face_reference(verification, response_payload))
    try:
        # The face of a permanently banned person: this account is them again.
        from .didit_blocklist import ban_if_face_blocklisted
        with transaction.atomic():  # a savepoint: a DB error here never aborts the KYC result
            ban = ban_if_face_blocklisted(verification)
        if (not ban and status == 'verified' and response_payload.get('status') == 'In Review'
                and account_type == 'personal' and verification.document_issuing_country == 'BRA'):
            transaction.on_commit(
                lambda: _try_approve_didit_cpf_review(verification.pk, session_id), robust=True)
    except Exception:  # the hourly reconcile retries; KYC sync must not fail
        logger.exception('Face blocklist auto-ban failed: verification=%s', verification.pk)
    if not verification.is_additional_document:
        # An extra document is not "your account was verified"; the flow that
        # asked for it reads the result itself.
        _notify_verification_status_change(
            verification=verification,
            account_type=account_type,
            business_id=business_id,
            previous_status=previous_status,
            new_status=status,
        )
    elif status == 'verified' and previous_status != 'verified' and account_type != 'business':
        # A payment they asked for in the chat that needed this document goes on from here.
        from assistant.pay_later import step_done
        step_done(verification.user_id, 'verified')
    elif (status == 'rejected' and previous_status != 'rejected'
          and verification.rejected_reason == BRAZILIAN_CPF_MISSING_MESSAGE):
        # Didit approved, so the person thinks it worked; only we know the CPF
        # was not read. Once, on the transition: Didit repeats webhooks.
        _notify_brazilian_cpf_missing(verification=verification)
    # Once per request: Didit repeats webhooks. Business KYB waits on its owner
    # as a normal step of the flow, so it has no push.
    if (account_type != 'business' and verification.needs_person_action
            and previous_raw not in DIDIT_AWAITING_PERSON and not _superseded(verification)):
        _notify_resubmission_requested(verification=verification)

    return verification, response_payload


def resume_didit_resubmission(*, user, verification_id: Any) -> str:
    """The hosted link back into a session a reviewer sent back, or one the
    person left unfinished: Didit keeps it open, so they never start over. Asks Didit
    first, so a stale screen never reopens a session that already moved on."""
    gone = 'Esta verificación ya no necesita ningún paso.'
    verification = None
    if str(verification_id or '').isdigit():
        verification = IdentityVerification.all_documents.filter(
            pk=int(verification_id), user=user, status='pending',
        ).first()
    if (verification is None or not verification.can_continue
            or (verification.risk_factors or {}).get('account_type') == 'business'):
        raise DiditAPIError(gone)
    session_id = str(((verification.risk_factors or {}).get('didit') or {}).get('session_id') or '')
    verification, response_payload = sync_didit_session(
        session_id=session_id, expected_user=user, expected_account_type='personal')
    if not verification.can_continue:
        raise DiditAPIError(gone)
    return _validated_didit_session_url(response_payload.get('session_url'))


def verify_didit_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    *,
    signature_v2_header: str | None = None,
    signature_simple_header: str | None = None,
    timestamp_header: str | None = None,
) -> bool:
    secret = (getattr(settings, 'DIDIT_WEBHOOK_SECRET', '') or '').strip()
    if not secret:
        # Fail closed outside local development: no secret must never mean
        # "accept anything" for KYC decisions.
        if not settings.DEBUG:
            logger.error('Didit webhook rejected: DIDIT_WEBHOOK_SECRET is not configured')
        return bool(settings.DEBUG)

    secret_bytes = secret.encode('utf-8')

    if timestamp_header:
        try:
            timestamp = int(str(timestamp_header).strip())
        except (TypeError, ValueError):
            logger.warning('Didit webhook rejected due to invalid timestamp header')
            return False
        now_ts = int(timezone.now().timestamp())
        if abs(now_ts - timestamp) > 300:
            logger.warning('Didit webhook rejected due to stale timestamp header')
            return False

    provided_v2 = _extract_signature_value(signature_v2_header)
    if provided_v2:
        canonical_payload = _canonicalize_didit_payload(raw_body)
        if not canonical_payload:
            return False
        expected_v2 = hmac.new(
            secret_bytes,
            canonical_payload.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(expected_v2, provided_v2):
            return True

    provided_simple = _extract_signature_value(signature_simple_header)
    if provided_simple:
        simple_payload = _build_simple_signature_payload(raw_body)
        if not simple_payload:
            return False
        expected_simple = hmac.new(
            secret_bytes,
            simple_payload.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(expected_simple, provided_simple):
            return True

    provided_legacy = _extract_signature_value(signature_header)
    if not provided_legacy:
        return False
    expected_legacy = hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_legacy, provided_legacy)
