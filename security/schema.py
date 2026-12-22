"""
Security-related GraphQL schema
"""
import graphene
from graphene_django import DjangoObjectType
from django.utils import timezone
from django.core.cache import cache
import logging

from .models import (
    IdentityVerification, UserDevice, DeviceFingerprint,
    UserSession, IPAddress, AMLCheck, SuspiciousActivity
)
from .utils import (
    calculate_device_fingerprint, check_kyc_required,
    perform_aml_check, create_suspicious_activity
)

logger = logging.getLogger(__name__)


class IdentityVerificationType(DjangoObjectType):
    status_detail = graphene.String()
    requires_manual_review = graphene.Boolean()

    class Meta:
        model = IdentityVerification
        fields = ('id', 'status', 'verified_at', 'verified_first_name', 
                 'verified_last_name', 'document_type', 'created_at', 'rejected_reason')

    def resolve_verified_at(self, info):
        try:
            return self.verified_at or getattr(self, 'updated_at', None) or getattr(self, 'created_at', None)
        except Exception:
            return None

    def resolve_status_detail(self, info):
        return getattr(self, 'status_detail', '')

    def resolve_requires_manual_review(self, info):
        return bool(getattr(self, 'requires_manual_review', False))


class UserDeviceType(DjangoObjectType):
    device_name = graphene.String()
    
    class Meta:
        model = UserDevice
        fields = ('id', 'device', 'is_trusted', 'first_used', 'last_used', 
                 'total_sessions', 'trusted_at')
    
    def resolve_device_name(self, info):
        """Generate a friendly device name from fingerprint details"""
        details = self.device.device_details
        browser = details.get('user_agent', '').split(' ')[0]
        os = 'Unknown OS'
        
        user_agent = details.get('user_agent', '')
        if 'Windows' in user_agent:
            os = 'Windows'
        elif 'Mac' in user_agent:
            os = 'macOS'
        elif 'Linux' in user_agent:
            os = 'Linux'
        elif 'Android' in user_agent:
            os = 'Android'
        elif 'iOS' in user_agent or 'iPhone' in user_agent:
            os = 'iOS'
        
        return f"{browser} on {os}"


class AMLCheckType(DjangoObjectType):
    class Meta:
        model = AMLCheck
        fields = ('id', 'risk_score', 'status', 'risk_factors', 
                 'actions_required', 'created_at')


class TrustDevice(graphene.Mutation):
    """Mark a device as trusted after verification"""
    class Arguments:
        verification_code = graphene.String(required=True)
        device_fingerprint = graphene.JSONString(required=True)
        trust_reason = graphene.String()
    
    success = graphene.Boolean()
    error = graphene.String()
    device = graphene.Field(UserDeviceType)
    
    @classmethod
    def mutate(cls, root, info, verification_code, device_fingerprint, trust_reason=None):
        user = info.context.user
        if not user.is_authenticated:
            return TrustDevice(success=False, error="Authentication required")
        
        try:
            # Verify the code (sent via email/SMS)
            cache_key = f"device_trust_code_{user.id}"
            stored_code = cache.get(cache_key)
            
            if not stored_code or stored_code != verification_code:
                # Track failed attempts
                failed_key = f"device_trust_failed_{user.id}"
                failed_count = cache.get(failed_key, 0) + 1
                cache.set(failed_key, failed_count, 3600)  # 1 hour
                
                if failed_count >= 5:
                    create_suspicious_activity(
                        user=user,
                        activity_type='excessive_device_trust_failures',
                        detection_data={
                            'failed_attempts': failed_count,
                            'device_fingerprint': device_fingerprint
                        },
                        severity=7
                    )
                
                return TrustDevice(success=False, error="Invalid verification code")
            
            # Calculate fingerprint hash
            fingerprint_hash = calculate_device_fingerprint(device_fingerprint)
            
            # Get or create device fingerprint
            device_obj, created = DeviceFingerprint.objects.get_or_create(
                fingerprint=fingerprint_hash,
                defaults={
                    'device_details': device_fingerprint,
                    'first_seen': timezone.now(),
                    'last_seen': timezone.now()
                }
            )
            
            # Get or create user device relationship
            user_device, created = UserDevice.objects.get_or_create(
                user=user,
                device=device_obj,
                defaults={
                    'first_used': timezone.now(),
                    'last_used': timezone.now()
                }
            )
            
            # Mark as trusted
            user_device.is_trusted = True
            user_device.trusted_at = timezone.now()
            user_device.save()
            
            # Clear the verification code
            cache.delete(cache_key)
            cache.delete(failed_key)
            
            return TrustDevice(
                success=True,
                device=user_device
            )
            
        except Exception as e:
            logger.error(f"Error trusting device: {str(e)}")
            return TrustDevice(success=False, error=str(e))


class RequestDeviceTrust(graphene.Mutation):
    """Request a verification code to trust a device"""
    class Arguments:
        device_fingerprint = graphene.JSONString(required=True)
        method = graphene.String(default_value="email")  # email or sms
    
    success = graphene.Boolean()
    error = graphene.String()
    message = graphene.String()
    
    @classmethod
    def mutate(cls, root, info, device_fingerprint, method):
        user = info.context.user
        if not user.is_authenticated:
            return RequestDeviceTrust(success=False, error="Authentication required")
        
        try:
            # Rate limit check
            rate_limit_key = f"device_trust_request_{user.id}"
            if cache.get(rate_limit_key):
                return RequestDeviceTrust(
                    success=False, 
                    error="Please wait before requesting another code"
                )
            
            # Generate verification code.
            # secrets, not random: this code authorizes trusting a new device,
            # so a Mersenne Twister stream an attacker can reconstruct from a
            # few observed codes would hand them device trust.
            import secrets
            code = ''.join([str(secrets.randbelow(10)) for _ in range(6)])
            
            # Store code in cache
            cache_key = f"device_trust_code_{user.id}"
            cache.set(cache_key, code, 600)  # 10 minutes
            
            # Set rate limit
            cache.set(rate_limit_key, True, 60)  # 1 minute cooldown
            
            # Send code based on method
            if method == "sms" and user.phone_number:
                # TODO: Implement SMS sending
                logger.info("Device trust code requested: user=%s method=sms (sending not implemented)", user.id)
                message = f"Code sent to {user.phone_country}{user.phone_number[-4:]}"
            else:
                # TODO: Implement email sending
                logger.info("Device trust code requested: user=%s method=email (sending not implemented)", user.id)
                message = f"Code sent to {user.email}"
            
            return RequestDeviceTrust(
                success=True,
                message=message
            )
            
        except Exception as e:
            logger.error(f"Error requesting device trust: {str(e)}")
            return RequestDeviceTrust(success=False, error=str(e))


class CheckKYCStatus(graphene.Mutation):
    """Check KYC status for current user"""
    class Arguments:
        operation_type = graphene.String(required=True)
        amount = graphene.Decimal()
    
    kyc_required = graphene.Boolean()
    reason = graphene.String()
    verification_status = graphene.String()
    status_detail = graphene.String()
    
    @classmethod
    def mutate(cls, root, info, operation_type, amount=None):
        user = info.context.user
        if not user.is_authenticated:
            return CheckKYCStatus(
                kyc_required=True,
                reason="Authentication required",
                verification_status="none",
                status_detail="Authentication required",
            )
        
        # Check KYC requirement
        required, reason = check_kyc_required(user, operation_type, amount)
        
        # Get current verification status
        try:
            verification = IdentityVerification.objects.filter(
                user=user
            ).order_by('-created_at').first()
            
            verification_status = verification.status if verification else "none"
            status_detail = verification.status_detail if verification else "Todavía no iniciaste una verificación de identidad."
        except Exception:
            verification_status = "none"
            status_detail = "Todavía no iniciaste una verificación de identidad."
        
        return CheckKYCStatus(
            kyc_required=required,
            reason=reason or status_detail,
            verification_status=verification_status,
            status_detail=status_detail,
        )


class IdentityDocumentType(graphene.ObjectType):
    """One personal identity document, primary or additional, on equal footing."""
    id = graphene.ID(required=True)
    document_type = graphene.String(required=True)
    issuing_country = graphene.String(required=True)  # ISO-2, '' while unknown
    status = graphene.String(required=True)
    rejected_reason = graphene.String()
    # Didit is waiting for the person to redo a step, not reviewing.
    action_required = graphene.Boolean(required=True)
    action_detail = graphene.String()
    is_additional = graphene.Boolean(required=True)
    verified_at = graphene.DateTime()
    # ISO-2 countries whose local account this document can open: the same
    # rule the rails use (payment_accounts.local_money.accepts_identity), plus
    # Colombia's Bre-B when Cobre takes the document type.
    local_countries = graphene.List(graphene.NonNull(graphene.String), required=True)


def _iso2(code):
    code = (code or '').strip().upper()
    if len(code) == 2:
        return code
    if len(code) != 3 or code == 'UNK':
        return ''
    import pycountry
    match = pycountry.countries.get(alpha_3=code)
    return match.alpha_2 if match else ''


def _local_countries(row):
    if row.status != 'verified':
        return []
    from django.conf import settings
    from payment_accounts.local_money import LOCAL_ACCOUNT_COUNTRIES, accepts_identity
    countries = {_iso2(country) for country in LOCAL_ACCOUNT_COUNTRIES if accepts_identity(row, country)}
    cobre_types = getattr(settings, 'COBRE_DOCUMENT_TYPE_MAP', {}) or {}
    if getattr(settings, 'COBRE_PAYMENT_ACCOUNTS_ENABLED', False) and (
            f'{row.document_issuing_country}:{row.document_type}' in cobre_types
            or f'*:{row.document_type}' in cobre_types):
        countries.add('CO')
    return sorted(country for country in countries if country)


class FaceStepUpStatusType(graphene.ObjectType):
    enabled = graphene.Boolean(required=True)
    available = graphene.Boolean(required=True)
    # Whether Confío Face is asked of THIS user (enabled and KYC'd); null
    # when signed out.
    required = graphene.Boolean()


class IdentityStatusType(graphene.ObjectType):
    """Who is verified (security/identity_status.py), for the signed-in person."""
    # Any current verified personal document, primary or additional.
    verified = graphene.Boolean(required=True)
    # A document issued by the country Recargar/Retirar runs in, for builds
    # that pick that country from the phone (utils/rampIdentity.ts): the
    # phone's country when there is one, else the primary rail country.
    phone_country_verified = graphene.Boolean(required=True)
    # ISO-2 countries that issued a current verified document: newer builds
    # check the country the person picked against this list.
    verified_document_countries = graphene.List(graphene.NonNull(graphene.String), required=True)
    # Verified now, or verified and later expired.
    ever_passed_kyc = graphene.Boolean(required=True)
    status = graphene.String(required=True)
    verified_at = graphene.DateTime()


class SecurityQuery(graphene.ObjectType):
    # Lets the app decide whether a client-enforced step must ask for Confío
    # Face: only while the server actually enforces it.
    face_step_up_status = graphene.Field(FaceStepUpStatusType)
    my_devices = graphene.List(UserDeviceType)
    my_kyc_status = graphene.Field(IdentityVerificationType)
    my_personal_kyc_status = graphene.Field(IdentityVerificationType)
    my_personal_verified_kyc = graphene.Field(IdentityVerificationType)
    my_identity_documents = graphene.List(graphene.NonNull(IdentityDocumentType), required=True)
    my_identity_status = graphene.Field(IdentityStatusType)
    business_kyc_status = graphene.Field(IdentityVerificationType, business_id=graphene.ID(required=True))
    
    def resolve_face_step_up_status(self, info):
        from .face_step_up import checks_available, step_up_applies, face_enforced
        user = getattr(info.context, 'user', None) if info is not None else None
        required = step_up_applies(user) if user is not None and user.is_authenticated else None
        return FaceStepUpStatusType(enabled=face_enforced(), available=checks_available(), required=required)

    def resolve_my_devices(self, info):
        user = info.context.user
        if not user.is_authenticated:
            return []
        
        return UserDevice.objects.filter(
            user=user
        ).select_related('device').order_by('-last_used')
    
    def resolve_my_kyc_status(self, info):
        user = info.context.user
        if not user.is_authenticated:
            return None
        
        return IdentityVerification.objects.filter(
            user=user
        ).order_by('-created_at').first()

    def resolve_my_personal_kyc_status(self, info):
        user = info.context.user
        if not user.is_authenticated:
            return None
        # The latest PRIMARY (phone-country) attempt, any status: the
        # Verification screen's country row. Additional documents are listed by
        # myIdentityDocuments; "is this person verified" is myIdentityStatus.
        # Exclude business-context verifications to reflect personal status only
        return IdentityVerification.objects.filter(
            user=user,
            risk_factors__account_type__isnull=True
        ).order_by('-created_at').first()

    def resolve_business_kyc_status(self, info, business_id):
        user = info.context.user
        if not user.is_authenticated:
            return None
        # Never expose another user's business verification by guessable ID.
        return IdentityVerification.objects.filter(
            user=user,
            risk_factors__account_type='business',
            risk_factors__business_id=str(business_id)
        ).order_by('-created_at').first()

    def resolve_my_personal_verified_kyc(self, info):
        user = info.context.user
        if not user.is_authenticated:
            return None
        # Any current personal document (additional ones included).
        from .identity_status import current_documents
        return current_documents(user).order_by('-verified_at', '-updated_at', '-created_at').first()

    def resolve_my_identity_status(self, info):
        user = info.context.user
        if not user.is_authenticated:
            return None
        from . import identity_status as ids
        return IdentityStatusType(
            verified=ids.is_identity_verified(user),
            phone_country_verified=ids.has_rail_identity(user, user.phone_country or None),
            verified_document_countries=ids.verified_document_countries(user),
            ever_passed_kyc=ids.has_ever_passed_kyc(user),
            status=ids.identity_status(user),
            verified_at=ids.verified_at(user),
        )

    def resolve_my_identity_documents(self, info):
        """Every personal document (additional ones included, which the default
        manager hides): verified ones, ones a reviewer sent back after passing,
        plus an attempt still in review or rejected when it is newer than the
        last verified document of its kind."""
        user = info.context.user
        if not user.is_authenticated:
            return []
        from django.db.models import Q
        rows = list(
            IdentityVerification.all_documents.filter(user=user)
            .filter(Q(risk_factors__account_type__isnull=True) | ~Q(risk_factors__account_type='business'))
            .order_by('is_additional_document', '-verified_at', '-created_at')
        )
        documents = [row for row in rows if row.status == 'verified']
        for additional in (False, True):
            kind = [row for row in rows if row.is_additional_document == additional]
            latest = max(kind, key=lambda row: row.created_at, default=None)
            newest_verified = max((row.created_at for row in kind if row.status == 'verified'), default=None)
            if latest and latest.status in ('pending', 'rejected') and (
                    newest_verified is None or latest.created_at > newest_verified):
                documents.append(latest)
        # A document that passed and was sent back: losing it is not a stale
        # attempt, whatever came after it.
        documents += [row for row in rows if row.can_continue and row.verified_at and row not in documents]
        return [IdentityDocumentType(
            id=str(row.pk), document_type=row.document_type or '', issuing_country=_iso2(row.document_issuing_country),
            status=row.status, is_additional=bool(row.is_additional_document), verified_at=row.verified_at,
            rejected_reason=row.rejected_reason if row.status == 'rejected' else None,
            action_required=row.can_continue, action_detail=row.continue_detail or None,
            local_countries=_local_countries(row),
        ) for row in documents]


class RequestIntegrityNonce(graphene.Mutation):
    """Generate a nonce for Play Integrity token request"""
    
    success = graphene.Boolean()
    nonce = graphene.String()
    error = graphene.String()
    
    @classmethod
    def mutate(cls, root, info):
        user = info.context.user
        if not user.is_authenticated:
            return RequestIntegrityNonce(success=False, error="Authentication required")
        
        try:
            from .integrity_service import play_integrity_service
            nonce = play_integrity_service.generate_nonce(user.id)
            return RequestIntegrityNonce(success=True, nonce=nonce)
        except Exception as e:
            logger.error(f"Error generating integrity nonce: {e}")
            return RequestIntegrityNonce(success=False, error=str(e))


class VerifyAppCheck(graphene.Mutation):
    """Verify a Firebase App Check token and check historical violations"""
    
    class Arguments:
        token = graphene.String(required=True)
        action = graphene.String(required=True)  # 'signup', 'reward_claim', 'transfer'
        device_fingerprint = graphene.String()
    
    success = graphene.Boolean()
    passed = graphene.Boolean()
    is_blocked = graphene.Boolean()
    has_historical_violation = graphene.Boolean()
    error = graphene.String()
    
    @classmethod
    def mutate(cls, root, info, token, action, device_fingerprint=None):
        user = info.context.user
        if not user.is_authenticated:
            return VerifyAppCheck(
                success=False,
                passed=True,  # Fail-open
                is_blocked=False,
                has_historical_violation=False,
                error="Authentication required"
            )
        
        try:
            from .integrity_service import app_check_service
            result = app_check_service.verify_and_record(
                user=user,
                token=token,
                action=action,
                device_fingerprint=device_fingerprint or ''
            )
            
            return VerifyAppCheck(
                success=result['success'],
                passed=result['passed'],
                is_blocked=result['is_blocked'],
                has_historical_violation=result['has_historical_violation'],
                error=result.get('error')
            )
        except Exception as e:
            logger.error(f"Error verifying app check: {e}")
            return VerifyAppCheck(
                success=False,
                passed=True,  # Fail-open
                is_blocked=False,
                has_historical_violation=False,
                error=str(e)
            )


def _app_check_header(info) -> str:
    request = getattr(info, 'context', None)
    headers = getattr(request, 'headers', None)
    return (headers.get('X-Firebase-AppCheck', '') if headers is not None else '') or ''


class StartFaceCheck(graphene.Mutation):
    """Open a liveness session and hand the app single-action credentials."""

    class Arguments:
        purpose = graphene.String(required=True)
        # What the app is about to do, so a small movement inside Confío
        # gets the light challenge. A hint only: the gate that spends the
        # check applies the server's own terms (face_step_up._session_challenge).
        amount = graphene.String()
        token_type = graphene.String()
        leaves_confio = graphene.Boolean()

    success = graphene.Boolean()
    error = graphene.String()
    session_id = graphene.String()
    region = graphene.String()
    access_key_id = graphene.String()
    secret_access_key = graphene.String()
    session_token = graphene.String()
    expiration = graphene.String()

    def mutate(self, info, purpose, amount=None, token_type=None, leaves_confio=None):
        from .face_step_up import FaceStepUpError, start_face_check
        user = getattr(info.context, 'user', None)
        if not (user and user.is_authenticated):
            return StartFaceCheck(success=False, error='Authentication required')
        movement = (amount, token_type, leaves_confio) if amount is not None else None
        try:
            # App Check is recorded on the FaceCheck, never enforced here.
            data = start_face_check(user, purpose, app_check_token=_app_check_header(info), movement=movement)
        except FaceStepUpError as exc:
            return StartFaceCheck(success=False, error=str(exc))
        except Exception:
            logger.exception('Face check could not start for user %s', user.id)
            return StartFaceCheck(success=False, error='No pudimos iniciar la verificación. Intenta de nuevo.')
        return StartFaceCheck(success=True, **data)


class CompleteFaceCheck(graphene.Mutation):
    """Grade the session. Only pass/fail is returned, never the reason."""

    class Arguments:
        session_id = graphene.String(required=True)

    success = graphene.Boolean()
    passed = graphene.Boolean()
    error = graphene.String()

    def mutate(self, info, session_id):
        from .face_step_up import FaceStepUpError, complete_face_check
        user = getattr(info.context, 'user', None)
        if not (user and user.is_authenticated):
            return CompleteFaceCheck(success=False, passed=False, error='Authentication required')
        try:
            passed = complete_face_check(user, session_id, app_check_token=_app_check_header(info))
        except FaceStepUpError as exc:
            return CompleteFaceCheck(success=False, passed=False, error=str(exc))
        except Exception:
            logger.exception('Face check could not complete for user %s', user.id)
            return CompleteFaceCheck(success=False, passed=False,
                                     error='No pudimos completar la verificación. Intenta de nuevo.')
        return CompleteFaceCheck(
            success=True, passed=passed,
            error=None if passed else 'No pudimos confirmar tu identidad. Intenta de nuevo.',
        )


class SecurityMutation(graphene.ObjectType):
    check_kyc_status = CheckKYCStatus.Field()
    request_integrity_nonce = RequestIntegrityNonce.Field()
    verify_app_check = VerifyAppCheck.Field()
    start_face_check = StartFaceCheck.Field()
    complete_face_check = CompleteFaceCheck.Field()


# Export for main schema
Query = SecurityQuery
Mutation = SecurityMutation
