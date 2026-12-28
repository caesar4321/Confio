from django.db import models
from django.conf import settings
from django.utils import timezone
from django.contrib.postgres.fields import ArrayField
from users.models import SoftDeleteManager, SoftDeleteModel
from django.db.models import Q
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
import re


def normalize_document_number(value: str | None) -> str:
    """Normalize identity document numbers for duplicate-person detection."""
    if not value:
        return ''
    return re.sub(r'[^A-Z0-9]', '', str(value).upper())


def normalize_brazilian_cpf(value: object) -> str | None:
    """Return a digits-only CPF when both check digits are valid."""
    cpf = re.sub(r'\D', '', str(value or ''))
    if len(cpf) != 11 or len(set(cpf)) == 1:
        return None
    for position in (9, 10):
        total = sum(
            int(cpf[index]) * ((position + 1) - index)
            for index in range(position)
        )
        check_digit = (total * 10 % 11) % 10
        if check_digit != int(cpf[position]):
            return None
    return cpf


class PrimaryIdentityManager(SoftDeleteManager):
    """The person's primary (phone-country, rail-enforced) documents only.

    Additional documents — a passport verified for a local-money rail — must
    never surface through the ~55 existing readers of IdentityVerification,
    Koywe's "latest verified identity" among them. Making exclusion the
    DEFAULT is what keeps that true for every current and future call site;
    the few readers that want every document ask `all_documents` explicitly.
    """

    def get_queryset(self):
        return super().get_queryset().filter(is_additional_document=False)

    def with_deleted(self):
        return super().with_deleted().filter(is_additional_document=False)

    def only_deleted(self):
        return super().only_deleted().filter(is_additional_document=False)


# A person who passed KYC with this document: verified now, or verified and
# later expired (Didit "Kyc Expired") or sent back to 'pending' by a reviewer
# (Didit "Resubmitted"), including when our own check then refused someone
# else's re-approval of it (a reviewer's decline does unbind it: a borrowed
# document). Links between people (bans, duplicate identities, rewards,
# same-person binding, Confío Face) use this; features that need a CURRENT
# document filter status='verified' only.
PASSED_KYC = (Q(status='verified') | Q(status__in=('expired', 'pending'), verified_at__isnull=False)
              | Q(status='rejected', verified_at__isnull=False, risk_factors__replacement_refused=True))

# Didit is waiting for the person, not reviewing: stored as 'pending', but
# nobody will decide anything until they redo what was asked.
DIDIT_AWAITING_PERSON = {
    'resubmitted', 'resubmission requested', 'resubmission required', 'resub_requested',
    'awaiting user', 'awaiting_user',
}
GENERIC_RESUBMISSION_DETAIL = 'Necesitamos que repitas un paso de tu verificación. No tienes que empezar de nuevo.'
# Didit is still waiting on the person: they opened the session and stopped,
# or never opened it. Nobody is reviewing anything yet.
DIDIT_UNFINISHED_SESSION = {'not started', 'in progress'}
UNFINISHED_DETAIL = 'No terminaste esta verificación. Continúa donde la dejaste para completarla.'

# Didit's raw status → why an attempt we store as 'expired' ended.
DIDIT_EXPIRED_REASONS = {
    'expired': 'session_timed_out',
    'abandoned': 'abandoned',
    'kyc expired': 'document_expired',
}
EXPIRED_DETAILS = {
    'session_timed_out': 'Tu sesión de verificación venció antes de completarse. Empieza una nueva cuando quieras.',
    'abandoned': 'Dejaste la verificación sin terminar. Empieza una nueva para continuar.',
    'document_expired': 'Tu documento venció. Verifícate de nuevo con un documento vigente.',
    '': 'La verificación expiró. Inicia una nueva sesión para continuar.',
}


class IdentityVerification(SoftDeleteModel):
    """Model for storing KYC/AML verification documents and information"""

    # Declared first, so it is the default manager (and the one reverse
    # relations such as user.security_verifications use).
    objects = PrimaryIdentityManager()
    all_documents = SoftDeleteManager()
    all_objects = models.Manager()
    
    VERIFICATION_STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('verified', 'Verificado'),
        ('rejected', 'Rechazado'),
        ('expired', 'Expirado'),
    ]
    
    DOCUMENT_TYPE_CHOICES = [
        ('national_id', 'Cédula de Identidad'),
        ('passport', 'Pasaporte'),
        ('drivers_license', 'Licencia de Conducir'),
        ('foreign_id', 'Documento de Identidad Extranjero'),
    ]
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='security_verifications',
        help_text="User being verified"
    )
    
    # Personal Information
    verified_first_name = models.CharField(
        max_length=100,
        help_text="First name as verified from documents"
    )
    verified_last_name = models.CharField(
        max_length=100,
        help_text="Last name as verified from documents"
    )
    verified_date_of_birth = models.DateField(
        help_text="Date of birth as verified from documents"
    )
    verified_nationality = models.CharField(
        max_length=3,
        help_text="Nationality ISO code (e.g., VEN, ARG, COL)"
    )
    
    # Address Information
    verified_address = models.TextField(
        help_text="Full address as verified from documents"
    )
    verified_address_neighborhood = models.CharField(
        max_length=120,
        blank=True,
        default='',
        help_text="Neighborhood/colonia as verified from documents"
    )
    verified_city = models.CharField(
        max_length=100,
        help_text="City as verified from documents"
    )
    verified_state = models.CharField(
        max_length=100,
        help_text="State/Province as verified from documents"
    )
    verified_country = models.CharField(
        max_length=3,
        help_text="Country ISO code as verified from documents"
    )
    verified_postal_code = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text="Postal code as verified from documents"
    )
    
    # Document Information
    document_type = models.CharField(
        max_length=20,
        choices=DOCUMENT_TYPE_CHOICES,
        help_text="Type of identification document"
    )
    document_number = models.CharField(
        max_length=50,
        help_text="Document number/ID"
    )
    document_number_normalized = models.CharField(
        max_length=64,
        blank=True,
        default='',
        db_index=True,
        help_text="Normalized document number used for duplicate identity detection"
    )
    document_issuing_country = models.CharField(
        max_length=3,
        help_text="Country that issued the document"
    )
    document_expiry_date = models.DateField(
        null=True,
        blank=True,
        help_text="Document expiry date if applicable"
    )
    
    # Document Files
    document_front_image = models.FileField(
        upload_to='verification_documents/',
        null=True,
        blank=True,
        help_text="Front side of identification document"
    )
    document_back_image = models.FileField(
        upload_to='verification_documents/',
        null=True,
        blank=True,
        help_text="Back side of identification document"
    )
    selfie_with_document = models.FileField(
        upload_to='verification_documents/',
        null=True,
        blank=True,
        help_text="Selfie holding the identification document"
    )

    # S3 direct-upload URL fields (optional for presigned upload flow)
    document_front_url = models.URLField(
        null=True,
        blank=True,
        help_text="S3 URL to front side of document (if uploaded directly)"
    )
    document_back_url = models.URLField(
        null=True,
        blank=True,
        help_text="S3 URL to back side of document (if uploaded directly)"
    )
    selfie_url = models.URLField(
        null=True,
        blank=True,
        help_text="S3 URL to selfie with document (if uploaded directly)"
    )

    # Optional payout ownership proof integrated into ID verification (screenshot/statement)
    payout_method_label = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="Label/name of payout method being proven (e.g., Nequi, Banco de Venezuela)"
    )
    payout_proof_url = models.URLField(
        null=True,
        blank=True,
        help_text="S3 URL to payout ownership proof (integrated with ID verification)"
    )
    
    is_additional_document = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "A second identity document of the same person (e.g. a passport for a "
            "local-money rail). Hidden from the default manager: every existing KYC "
            "reader, Koywe included, keeps seeing only the primary document."
        ),
    )

    # Verification Details
    status = models.CharField(
        max_length=20,
        choices=VERIFICATION_STATUS_CHOICES,
        default='pending',
        help_text="Current verification status"
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='security_verifications_approved',
        help_text="Admin user who approved the verification"
    )
    verified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Date and time when verification was approved"
    )
    rejected_reason = models.TextField(
        blank=True,
        null=True,
        help_text="Reason for rejection if verification was rejected"
    )
    
    # Risk Assessment
    risk_score = models.IntegerField(
        default=0,
        help_text="Risk score 0-100 based on various factors"
    )
    risk_factors = models.JSONField(
        default=dict,
        blank=True,
        help_text="Risk factors identified during verification"
    )
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "Identity Verification"
        verbose_name_plural = "Identity Verifications"
    
    def __str__(self):
        return f"Verification for {self.user.username} - {self.get_status_display()}"

    def save(self, *args, **kwargs):
        self.document_number_normalized = normalize_document_number(self.document_number)
        if self.document_issuing_country:
            self.document_issuing_country = str(self.document_issuing_country).strip().upper()[:3]
        super().save(*args, **kwargs)

    @property
    def requires_manual_review(self) -> bool:
        risk_factors = self.risk_factors or {}
        return bool(risk_factors.get('requires_review'))

    @property
    def status_detail(self) -> str:
        is_business = (self.risk_factors or {}).get('account_type') == 'business'
        if self.status == 'verified':
            return 'Tu negocio quedó verificado correctamente.' if is_business else 'Tu identidad quedó verificada correctamente.'
        if self.status == 'rejected':
            return self.rejected_reason or 'La verificación fue rechazada. Puedes intentar nuevamente.'
        if self.status == 'pending':
            if self.needs_person_action:
                if is_business:
                    return 'Se necesita información adicional. Continúa la verificación de tu negocio en Didit.'
                return self.action_detail
            if self.is_unfinished and not is_business:
                return UNFINISHED_DETAIL
            return 'Didit recibió tu sesión. Te avisaremos cuando termine la revisión.'
        if self.status == 'expired':
            return EXPIRED_DETAILS.get(self.expired_reason, EXPIRED_DETAILS[''])
        return 'Todavía no iniciaste una verificación de identidad.'

    @property
    def needs_person_action(self) -> bool:
        if self.status != 'pending':
            return False
        raw = str(((self.risk_factors or {}).get('didit') or {}).get('raw_status') or '').strip().lower()
        return raw in DIDIT_AWAITING_PERSON

    @property
    def is_unfinished(self) -> bool:
        """A pending attempt Didit still waits on the person to finish (not
        one in review): the app must not say "En revisión" for it."""
        if self.status != 'pending' or self.requires_manual_review:
            return False
        raw = str(((self.risk_factors or {}).get('didit') or {}).get('raw_status') or '').strip().lower()
        return raw in DIDIT_UNFINISHED_SESSION

    @property
    def can_continue(self) -> bool:
        """The person can reopen the same Didit session: sent back by a
        reviewer, or left unfinished."""
        return self.needs_person_action or self.is_unfinished

    @property
    def continue_detail(self) -> str:
        return self.action_detail or (UNFINISHED_DETAIL if self.is_unfinished else '')

    @property
    def action_detail(self) -> str:
        """What the person has to redo; '' when nothing is asked of them."""
        if not self.needs_person_action:
            return ''
        didit = (self.risk_factors or {}).get('didit') or {}
        return didit.get('resubmission_reason') or GENERIC_RESUBMISSION_DETAIL

    @property
    def expired_reason(self) -> str:
        """Why an 'expired' attempt ended, from Didit's own status:
        'session_timed_out' (Expired: nothing was submitted in time),
        'abandoned' (Abandoned: left mid-flow) or 'document_expired' (Kyc
        Expired: the document's validity date passed). '' when unknown."""
        if self.status != 'expired':
            return ''
        raw = str(((self.risk_factors or {}).get('didit') or {}).get('raw_status') or '').strip().lower()
        return DIDIT_EXPIRED_REASONS.get(raw, '')
    
    def approve_verification(self, approved_by):
        """Approve the verification and sync verified name with user profile"""
        self.status = 'verified'
        self.verified_by = approved_by
        self.verified_at = timezone.now()
        self.save()
        
        # A company name must never replace its owner's personal identity.
        if (self.risk_factors or {}).get('account_type') != 'business':
            self.user.first_name = self.verified_first_name
            self.user.last_name = self.verified_last_name
            self.user.save(update_fields=['first_name', 'last_name'])
    
    def reject_verification(self, rejected_by, reason):
        """Reject the verification"""
        self.status = 'rejected'
        self.verified_by = rejected_by
        self.rejected_reason = reason
        self.save()


def _is_personal_context(verification: IdentityVerification) -> bool:
    return (verification.risk_factors or {}).get('account_type') != 'business'


def _collect_duplicate_identity_context(user_ids):
    related_ips = set()
    related_devices = set()

    try:
        from achievements.models import UserAchievement

        related_ips.update(
            ip for ip in UserAchievement.objects.filter(
                user_id__in=user_ids,
                deleted_at__isnull=True,
            ).exclude(claim_ip_address__isnull=True).values_list('claim_ip_address', flat=True)
            if ip
        )
        related_devices.update(
            fp for fp in UserAchievement.objects.filter(
                user_id__in=user_ids,
                deleted_at__isnull=True,
            ).exclude(device_fingerprint_hash__isnull=True).values_list('device_fingerprint_hash', flat=True)
            if fp
        )
    except Exception:
        pass

    try:
        related_ips.update(
            ip for ip in IPDeviceUser.objects.filter(user_id__in=user_ids)
            .exclude(ip_address__ip_address__isnull=True)
            .values_list('ip_address__ip_address', flat=True)
            if ip
        )
        related_devices.update(
            fp for fp in IPDeviceUser.objects.filter(user_id__in=user_ids)
            .exclude(device_fingerprint__fingerprint__isnull=True)
            .values_list('device_fingerprint__fingerprint', flat=True)
            if fp
        )
    except Exception:
        pass

    return {
        'related_ips': sorted(related_ips),
        'related_devices': sorted(related_devices),
    }


@receiver(post_save, sender=IdentityVerification)
def flag_duplicate_personal_identity_verifications(sender, instance: 'IdentityVerification', created, **kwargs):
    """Flag duplicate personal identities but keep verification successful."""
    try:
        if instance.status != 'verified' or not _is_personal_context(instance):
            return
        if not instance.document_number_normalized or not instance.document_issuing_country or instance.document_issuing_country == 'UNK':
            return

        # all_documents: the default manager hides additional documents, and a
        # passport verified as an extra document is still that person's identity.
        duplicate_qs = IdentityVerification.all_documents.filter(PASSED_KYC).filter(
            document_number_normalized=instance.document_number_normalized,
            document_issuing_country=instance.document_issuing_country,
        ).filter(
            Q(risk_factors__account_type__isnull=True) | ~Q(risk_factors__account_type='business')
        ).exclude(user=instance.user)

        if not duplicate_qs.exists():
            return

        related_user_ids = list(duplicate_qs.values_list('user_id', flat=True).distinct())
        context = _collect_duplicate_identity_context([instance.user_id, *related_user_ids])
        risk_factors = dict(instance.risk_factors or {})
        risk_factors['duplicate_identity'] = {
            'document_issuing_country': instance.document_issuing_country,
            'document_number_normalized': instance.document_number_normalized,
            'related_user_ids': related_user_ids,
            'related_verification_ids': list(duplicate_qs.values_list('id', flat=True)),
            'related_ips': context['related_ips'],
            'related_devices': context['related_devices'],
        }

        IdentityVerification.all_documents.filter(pk=instance.pk).update(
            risk_factors=risk_factors,
            updated_at=timezone.now(),
        )

        from achievements.referral_security import (
            enforce_referee_reward_uniqueness_for_identity,
            person_key_for,
        )

        person_key = person_key_for(instance)
        transaction.on_commit(
            lambda: enforce_referee_reward_uniqueness_for_identity(
                instance.document_issuing_country,
                instance.document_number_normalized,
                person_key,
            )
        )

        def create_review_flag():
            activity = SuspiciousActivity.objects.create(
                user=instance.user,
                activity_type='multiple_accounts',
                status='pending',
                detection_data={
                    'trigger': 'duplicate_personal_identity',
                    'document_issuing_country': instance.document_issuing_country,
                    'document_number_normalized': instance.document_number_normalized,
                    'related_user_ids': related_user_ids,
                    'related_ips': context['related_ips'],
                    'related_devices': context['related_devices'],
                },
                severity_score=9,
                action_taken='Verified duplicate identity; duplicate referee rewards restricted.',
            )
            if related_user_ids:
                activity.related_users.add(*related_user_ids)
            if context['related_ips']:
                activity.related_ips = context['related_ips']
                activity.save(update_fields=['related_ips'])

        transaction.on_commit(create_review_flag)
    except Exception:
        # Never break verification persistence due to duplicate review helpers.
        pass


@receiver(post_save, sender=IdentityVerification)
def ensure_personal_verified_on_save(sender, instance: 'IdentityVerification', created, **kwargs):
    """Sync a verified person's name; business approvals never grant personal KYC."""
    if instance.status != 'verified' or not _is_personal_context(instance):
        return
    user = instance.user
    if user.first_name != instance.verified_first_name or user.last_name != instance.verified_last_name:
        user.first_name = instance.verified_first_name
        user.last_name = instance.verified_last_name
        user.save(update_fields=['first_name', 'last_name'])


class SuspiciousActivity(SoftDeleteModel):
    """Track suspicious patterns across the platform"""
    
    ACTIVITY_TYPE_CHOICES = [
        # Achievement/Referral related
        ('rapid_referrals', 'Referidos Rápidos'),
        ('duplicate_device', 'Dispositivo Duplicado'),
        ('unusual_pattern', 'Patrón Inusual'),
        ('fake_viral', 'Viral Falso'),
        ('account_farming', 'Farming de Cuentas'),
        # Transaction related
        ('money_laundering', 'Lavado de Dinero'),
        ('high_volume', 'Volumen Alto Inusual'),
        ('rapid_trades', 'Intercambios Rápidos'),
        ('price_manipulation', 'Manipulación de Precios'),
        # Security related
        ('multiple_accounts', 'Múltiples Cuentas'),
        ('vpn_abuse', 'Abuso de VPN'),
        ('location_mismatch', 'Ubicación No Coincide'),
        ('device_fingerprint', 'Huella Digital Sospechosa'),
    ]
    
    STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('investigating', 'Investigando'),
        ('confirmed', 'Confirmado'),
        ('dismissed', 'Descartado'),
        ('banned', 'Usuario Baneado'),
    ]
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='security_suspicious_activities'
    )
    activity_type = models.CharField(
        max_length=30,
        choices=ACTIVITY_TYPE_CHOICES
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )
    
    # Detection data
    detection_data = models.JSONField(
        help_text="Data that triggered the detection"
    )
    severity_score = models.PositiveIntegerField(
        default=1,
        help_text="Severity score 1-10"
    )
    
    # Investigation
    investigated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='security_investigated_activities'
    )
    investigation_notes = models.TextField(
        blank=True
    )
    action_taken = models.TextField(
        blank=True,
        help_text="What action was taken"
    )
    
    # Related entities
    related_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='related_suspicious_activities',
        help_text="Other users potentially involved"
    )
    related_ips = ArrayField(
        models.GenericIPAddressField(),
        blank=True,
        default=list,
        help_text="IP addresses involved"
    )
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "Suspicious Activity"
        verbose_name_plural = "Suspicious Activities"
        indexes = [
            models.Index(fields=['user', 'activity_type', 'status']),
            models.Index(fields=['severity_score', 'status']),
        ]
    
    def __str__(self):
        return f"{self.user.username} - {self.get_activity_type_display()} ({self.status})"


def banned_phone_hash(phone_key) -> str:
    """SHA-256 of a canonical phone key ('' for none or a shared review number).

    Unkeyed on purpose: a ban may have to match a number for years, and a key
    (SECRET_KEY) rotation would silently stop every match. It keeps the
    number out of the ban row, nothing more: phone numbers are few enough to
    enumerate, and the users table holds them in plain text anyway.
    """
    import hashlib
    from users.review_numbers import is_shared_reviewer_phone_key
    if not phone_key or is_shared_reviewer_phone_key(phone_key):
        return ''
    return hashlib.sha256(f'confio.banned-phone:{phone_key}'.encode()).hexdigest()


class UserBan(SoftDeleteModel):
    """Track banned users and reasons"""
    
    BAN_TYPE_CHOICES = [
        ('temporary', 'Temporal'),
        ('permanent', 'Permanente'),
        ('trading', 'Solo Trading'),
        ('withdrawal', 'Solo Retiros'),
    ]
    
    REASON_CHOICES = [
        ('fraud', 'Fraude'),
        ('money_laundering', 'Lavado de Dinero'),
        ('terms_violation', 'Violación de Términos'),
        ('multiple_accounts', 'Múltiples Cuentas'),
        ('suspicious_activity', 'Actividad Sospechosa'),
        ('document_fraud', 'Fraude Documental'),
    ]
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='bans'
    )
    ban_type = models.CharField(
        max_length=20,
        choices=BAN_TYPE_CHOICES
    )
    reason = models.CharField(
        max_length=30,
        choices=REASON_CHOICES
    )
    reason_details = models.TextField(
        help_text="Detailed explanation of the ban"
    )
    
    # Ban duration
    banned_at = models.DateTimeField(
        default=timezone.now
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the ban expires (null for permanent)"
    )
    
    # Admin who issued the ban
    banned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='bans_issued'
    )
    
    # Related suspicious activity
    suspicious_activity = models.ForeignKey(
        SuspiciousActivity,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resulting_bans'
    )
    
    # Appeal process
    appeal_submitted = models.BooleanField(default=False)
    appeal_text = models.TextField(blank=True)
    appeal_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ban_appeals_reviewed'
    )
    appeal_decision = models.TextField(blank=True)

    # The number the account held when banned (banned_phone_hash). A verified
    # phone moves to whichever account verifies it next, and a deleted
    # account's number is free at once, so the ban keeps it: another account
    # verifying it is held for review (security/identity_reuse.py).
    phone_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)

    class Meta:
        ordering = ['-banned_at']
        verbose_name = "User Ban"
        verbose_name_plural = "User Bans"
    
    def __str__(self):
        return f"{self.user.username} - {self.get_ban_type_display()} - {self.reason}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.phone_hash:
            self.phone_hash = banned_phone_hash(self.user.phone_key)
        with transaction.atomic():
            super().save(*args, **kwargs)
            if self.ban_type == 'permanent' and self.is_active:
                from .service_holds import reconcile
                reconcile(self.user_id)

    @property
    def is_active(self):
        """Check if ban is currently active"""
        if self.deleted_at:
            return False
        if self.expires_at:
            return timezone.now() < self.expires_at
        return True


APP_VERSION_PATTERN = r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}'


class AppVersionPolicy(models.Model):
    """The newest app version live in each store, per platform.

    Read by GET /api/app-version/ (security/app_version.py). Apps below
    latest_version get a pop-up suggesting the update, which the user can
    put off. latest_version is auto-synced hourly from the App Store and the
    fully rolled-out Play production release (security/store_versions.py),
    which only ever raises it. Setting it by hand is an override that sticks
    until the store passes it; set it no higher than what the store serves,
    or users are sent to a store page that still shows the old build.
    Blank = no prompt until the next sync.

    minimum_version is set only by hand and is blank (off) by default.
    Apps below it are covered by "Actualiza Confío" until they update
    (except once Salida de emergencia opens). Raise it only after that
    build is live in BOTH stores; it may not exceed latest_version.
    """

    PLATFORM_CHOICES = [('ios', 'iOS'), ('android', 'Android')]

    platform = models.CharField(max_length=16, choices=PLATFORM_CHOICES, unique=True)
    latest_version = models.CharField(max_length=16, blank=True,
                                      help_text='Auto-synced hourly from the store (only ever raised). Edit only to override, e.g. 5.2.3')
    minimum_version = models.CharField(max_length=16, blank=True,
                                       help_text='Older versions must update before using the app. Blank = never block. Manual only, e.g. 5.2.6')
    message = models.CharField(max_length=280, blank=True,
                               help_text='Optional "Novedades" for the update pop-up, one per line, up to 4 (Spanish)')
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        from django.core.exceptions import ValidationError
        errors = {}
        for field in ('latest_version', 'minimum_version'):
            value = getattr(self, field)
            if value and not re.fullmatch(APP_VERSION_PATTERN, value):
                errors[field] = 'Use X.Y.Z, e.g. 5.2.3'
        if not errors and self.minimum_version:
            as_tuple = lambda v: tuple(int(p) for p in v.split('.'))
            # Above the store's version, users would be locked out with
            # nothing in the store to update to.
            if not self.latest_version or as_tuple(self.minimum_version) > as_tuple(self.latest_version):
                errors['minimum_version'] = 'Cannot be above the latest version live in the store'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.platform}: latest {self.latest_version or "-"}, min {self.minimum_version or "-"}'


class DiditFaceBlocklistEntry(models.Model):
    """A verified Didit session whose face Confío put on Didit's face blocklist.

    Only for permanently banned accounts (security/didit_blocklist.py): a
    match declines the KYC of any new account with that face, whatever
    document it brings. Kept so the entry can be removed if the ban is lifted.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='didit_face_blocklist_entries')
    session_id = models.CharField(max_length=64)
    list_uuid = models.CharField(max_length=64)
    entry_uuid = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['session_id'], condition=Q(removed_at__isnull=True),
            name='one_active_face_block_per_session')]

    def __str__(self):
        return f'{self.user_id} {self.session_id}'


@receiver(post_save, sender='security.UserBan')
def _sync_face_blocklist_on_ban_change(sender, instance, **kwargs):
    """Issuing or lifting a ban updates Didit after commit; the hourly
    reconcile (security.reconcile_face_blocklist) retries what fails here."""
    def enqueue(user_id=instance.user_id):
        try:
            from .tasks import sync_face_blocklist
            sync_face_blocklist.delay(user_id)
        except Exception:  # broker trouble: the reconcile picks it up
            import logging
            logging.getLogger(__name__).exception('Face blocklist sync not queued: user=%s', user_id)
    transaction.on_commit(enqueue, robust=True)


class RegistrationRestriction(models.Model):
    """Exact source denylist for new accounts; existing users keep access."""

    kind = models.CharField(max_length=16, choices=[('ip', 'IP'), ('device', 'Device fingerprint')])
    value = models.CharField(max_length=255)
    reason = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind', 'value'], name='unique_registration_source')]


class IPAddress(models.Model):
    """Track IP addresses for security and fraud detection"""
    
    ip_address = models.GenericIPAddressField(
        unique=True
    )
    country_code = models.CharField(
        max_length=2,
        blank=True,
        help_text="ISO country code"
    )
    country_name = models.CharField(
        max_length=100,
        blank=True
    )
    region = models.CharField(
        max_length=100,
        blank=True
    )
    city = models.CharField(
        max_length=100,
        blank=True
    )
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True
    )
    
    # Risk indicators
    is_vpn = models.BooleanField(
        default=False,
        help_text="Detected as VPN/Proxy"
    )
    is_tor = models.BooleanField(
        default=False,
        help_text="Detected as Tor exit node"
    )
    is_datacenter = models.BooleanField(
        default=False,
        help_text="Detected as datacenter IP"
    )
    risk_score = models.IntegerField(
        default=0,
        help_text="Risk score 0-100"
    )
    
    # Tracking
    first_seen = models.DateTimeField(
        default=timezone.now
    )
    last_seen = models.DateTimeField(
        default=timezone.now
    )
    total_users = models.IntegerField(
        default=0,
        help_text="Total unique users from this IP"
    )
    
    # Blocking
    is_blocked = models.BooleanField(
        default=False
    )
    blocked_reason = models.TextField(
        blank=True
    )
    blocked_at = models.DateTimeField(
        null=True,
        blank=True
    )
    blocked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ips_blocked'
    )
    
    class Meta:
        verbose_name = "IP Address"
        verbose_name_plural = "IP Addresses"
        indexes = [
            models.Index(fields=['country_code']),
            models.Index(fields=['is_vpn', 'is_tor', 'is_datacenter']),
            models.Index(fields=['risk_score']),
        ]
    
    def __str__(self):
        return f"{self.ip_address} ({self.country_code})"


class IPDeviceUser(models.Model):
    """Track associations between IPs, Devices, and Users for fraud detection"""
    
    ip_address = models.ForeignKey(
        IPAddress,
        on_delete=models.CASCADE,
        related_name='device_user_associations'
    )
    device_fingerprint = models.ForeignKey(
        'DeviceFingerprint',
        on_delete=models.CASCADE,
        related_name='ip_user_associations'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='ip_device_associations'
    )
    
    # Activity tracking
    first_seen = models.DateTimeField(
        default=timezone.now,
        help_text="First time this IP-Device-User combination was seen"
    )
    last_seen = models.DateTimeField(
        default=timezone.now,
        help_text="Last activity from this combination"
    )
    total_sessions = models.IntegerField(
        default=1,
        help_text="Total sessions from this combination"
    )
    daily_sessions = models.JSONField(
        default=dict,
        blank=True,
        help_text="Sessions per UTC day (YYYY-MM-DD -> count), last 120 days: residence counts recent sessions"
    )
    
    # Location info at time of association
    location_info = models.JSONField(
        default=dict,
        blank=True,
        help_text="Location data: city, region, coordinates, etc."
    )
    
    # Risk indicators
    is_suspicious = models.BooleanField(
        default=False,
        help_text="Flagged as suspicious combination"
    )
    risk_factors = models.JSONField(
        default=list,
        blank=True,
        help_text="List of risk factors: rapid_location_change, multiple_users_same_ip, etc."
    )
    
    # Authentication context
    auth_method = models.CharField(
        max_length=50,
        blank=True,
        help_text="How user authenticated: google, apple, etc."
    )
    
    class Meta:
        verbose_name = "IP-Device-User Association"
        verbose_name_plural = "IP-Device-User Associations"
        unique_together = ['ip_address', 'device_fingerprint', 'user']
        indexes = [
            models.Index(fields=['user', 'last_seen']),
            models.Index(fields=['device_fingerprint', 'last_seen']),
            models.Index(fields=['ip_address', 'last_seen']),
            models.Index(fields=['is_suspicious']),
            models.Index(fields=['first_seen', 'last_seen']),
        ]
    
    def __str__(self):
        return f"{self.user.username} - {self.device_fingerprint.fingerprint[:8]}... - {self.ip_address.ip_address}"
    
    def calculate_risk_factors(self):
        """Calculate and update risk factors for this association"""
        risk_factors = []
        
        # Check if this IP has multiple users
        ip_user_count = IPDeviceUser.objects.filter(
            ip_address=self.ip_address
        ).values('user').distinct().count()
        
        if ip_user_count > 5:  # More than 5 users on same IP
            risk_factors.append('high_user_count_on_ip')
        
        # Check if this device has multiple users
        device_user_count = self.device_fingerprint.users.count()
        if device_user_count > 1:
            risk_factors.append('multiple_users_same_device')
        
        # Check rapid location changes
        # (This would need to be implemented based on session history)
        
        # Check if IP is VPN/Tor/Datacenter
        if self.ip_address.is_vpn:
            risk_factors.append('vpn_detected')
        if self.ip_address.is_tor:
            risk_factors.append('tor_detected')
        if self.ip_address.is_datacenter:
            risk_factors.append('datacenter_ip')
        
        self.risk_factors = risk_factors
        self.is_suspicious = len(risk_factors) > 0
        self.save(update_fields=['risk_factors', 'is_suspicious'])
        
        return risk_factors


class UserSession(models.Model):
    """Track user sessions for security monitoring"""
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='security_sessions'
    )
    
    # Session info
    session_key = models.CharField(
        max_length=255,
        unique=True,
        help_text="Django session key"
    )
    started_at = models.DateTimeField(
        default=timezone.now
    )
    last_activity = models.DateTimeField(
        default=timezone.now
    )
    ended_at = models.DateTimeField(
        null=True,
        blank=True
    )
    
    # Device info
    device_fingerprint = models.CharField(
        max_length=255,
        help_text="Browser/device fingerprint"
    )
    user_agent = models.TextField()
    device_type = models.CharField(
        max_length=20,
        choices=[
            ('mobile', 'Mobile'),
            ('tablet', 'Tablet'),
            ('desktop', 'Desktop'),
            ('unknown', 'Unknown'),
        ],
        default='unknown'
    )
    os_name = models.CharField(
        max_length=50,
        blank=True
    )
    browser_name = models.CharField(
        max_length=50,
        blank=True
    )
    
    # Location info
    ip_address = models.ForeignKey(
        IPAddress,
        on_delete=models.SET_NULL,
        null=True,
        related_name='sessions'
    )
    
    # Security flags
    is_suspicious = models.BooleanField(
        default=False,
        help_text="Flagged as suspicious session"
    )
    suspicious_reasons = models.JSONField(
        default=list,
        blank=True
    )
    
    class Meta:
        ordering = ['-started_at']
        verbose_name = "User Session"
        verbose_name_plural = "User Sessions"
        indexes = [
            models.Index(fields=['user', 'started_at']),
            models.Index(fields=['device_fingerprint']),
            models.Index(fields=['is_suspicious']),
        ]
    
    def __str__(self):
        return f"{self.user.username} - {self.started_at} - {self.device_type}"


class DeviceFingerprint(models.Model):
    """Track unique device fingerprints for fraud detection"""
    
    fingerprint = models.CharField(
        max_length=255,
        unique=True,
        help_text="Unique device fingerprint hash"
    )
    
    # Device details
    device_details = models.JSONField(
        default=dict,
        help_text="Detailed device information"
    )
    
    # User associations
    users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through='UserDevice',
        related_name='device_fingerprints'
    )
    
    # Risk assessment
    risk_score = models.IntegerField(
        default=0,
        help_text="Risk score 0-100"
    )
    total_users = models.IntegerField(
        default=0,
        help_text="Total unique users on this device"
    )
    
    # Tracking
    first_seen = models.DateTimeField(
        default=timezone.now
    )
    last_seen = models.DateTimeField(
        default=timezone.now
    )
    
    # Blocking
    is_blocked = models.BooleanField(
        default=False
    )
    blocked_reason = models.TextField(
        blank=True
    )
    
    class Meta:
        verbose_name = "Device Fingerprint"
        verbose_name_plural = "Device Fingerprints"
        indexes = [
            models.Index(fields=['risk_score']),
            models.Index(fields=['total_users']),
        ]
    
    def __str__(self):
        return f"{self.fingerprint[:20]}... ({self.total_users} users)"


class UserDevice(models.Model):
    """Link users to their devices"""
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )
    device = models.ForeignKey(
        DeviceFingerprint,
        on_delete=models.CASCADE
    )
    
    # Usage tracking
    first_used = models.DateTimeField(
        default=timezone.now
    )
    last_used = models.DateTimeField(
        default=timezone.now
    )
    total_sessions = models.IntegerField(
        default=1
    )
    
    # Trust level
    is_trusted = models.BooleanField(
        default=False,
        help_text="User has verified this device"
    )
    trusted_at = models.DateTimeField(
        null=True,
        blank=True
    )
    
    class Meta:
        unique_together = [['user', 'device']]
        verbose_name = "User Device"
        verbose_name_plural = "User Devices"
    
    def __str__(self):
        return f"{self.user.username} - Device {self.device.fingerprint[:20]}..."


class AMLCheck(SoftDeleteModel):
    """Anti-Money Laundering checks and monitoring"""
    
    CHECK_TYPE_CHOICES = [
        ('manual', 'Manual Review'),
        ('automated', 'Automated Check'),
        ('periodic', 'Periodic Review'),
        ('triggered', 'Triggered by Activity'),
    ]
    
    STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('cleared', 'Aprobado'),
        ('flagged', 'Marcado'),
        ('escalated', 'Escalado'),
        ('blocked', 'Bloqueado'),
    ]
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='aml_checks'
    )
    
    check_type = models.CharField(
        max_length=20,
        choices=CHECK_TYPE_CHOICES
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )
    
    # Check details
    risk_score = models.IntegerField(
        default=0,
        help_text="AML risk score 0-100"
    )
    risk_factors = models.JSONField(
        default=dict,
        help_text="Identified risk factors"
    )
    
    # Transaction analysis
    transaction_volume_30d = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=0,
        help_text="Total transaction volume in last 30 days (USD)"
    )
    transaction_count_30d = models.IntegerField(
        default=0,
        help_text="Number of transactions in last 30 days"
    )
    unusual_patterns = models.JSONField(
        default=list,
        blank=True,
        help_text="Detected unusual transaction patterns"
    )
    
    # Review process
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='aml_checks_reviewed'
    )
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True
    )
    review_notes = models.TextField(
        blank=True
    )
    
    # Actions taken
    actions_required = models.JSONField(
        default=list,
        blank=True,
        help_text="Required actions based on check"
    )
    actions_taken = models.JSONField(
        default=list,
        blank=True,
        help_text="Actions taken after review"
    )
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "AML Check"
        verbose_name_plural = "AML Checks"
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['risk_score', 'status']),
        ]
    
    def __str__(self):
        return f"AML Check for {self.user.username} - {self.get_status_display()}"


class IntegrityVerdict(models.Model):
    """
    Play Integrity API verification results.
    Tracks every integrity check for each user to detect historical violations.
    
    Key feature: When claiming rewards, we check both current device AND
    historical records to prevent emulator->legit device abuse.
    """
    
    TRIGGER_ACTION_CHOICES = [
        ('signup', 'Signup'),
        ('reward_claim', 'Reward Claim'),
        ('transfer', 'Transfer/Withdrawal'),
        ('login', 'Login'),
        ('payroll', 'Payroll'),
        ('topup_sell', 'TopUp/Sell'),
        ('payment', 'Payment'),
        ('face_check_start', 'Confío Face start'),
        ('face_check_complete', 'Confío Face grading'),
        # Legacy: the emergency-exit ban route was removed 2026-10-05 (the exit
        # now opens only after ConfioHeartbeat goes silent). Kept for old rows.
        ('emergency_exit_face', 'Emergency exit (ban route)'),
    ]
    
    # Recorded for review, never a verdict against the user (see
    # has_historical_violation and face_step_up.record_app_check).
    RECORD_ONLY_ACTIONS = ('face_check_start', 'face_check_complete')

    APP_RECOGNITION_CHOICES = [
        ('PLAY_RECOGNIZED', 'Play Recognized'),
        ('UNRECOGNIZED_VERSION', 'Unrecognized Version'),
        ('UNEVALUATED', 'Unevaluated'),
    ]
    
    APP_LICENSING_CHOICES = [
        ('LICENSED', 'Licensed'),
        ('UNLICENSED', 'Unlicensed'),
        ('UNEVALUATED', 'Unevaluated'),
    ]
    
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='integrity_verdicts',
        null=True, blank=True,
        help_text="User being verified"
    )
    device_fingerprint = models.CharField(
        max_length=255,
        blank=True,
        help_text="Device fingerprint hash at time of check"
    )
    
    # Integrity Verdicts from Google
    app_recognition = models.CharField(
        max_length=50,
        choices=APP_RECOGNITION_CHOICES,
        default='UNEVALUATED',
        help_text="Whether app is recognized by Play Store"
    )
    device_integrity = models.JSONField(
        default=list,
        help_text="Device integrity labels: MEETS_DEVICE_INTEGRITY, MEETS_BASIC_INTEGRITY, etc."
    )
    app_licensing = models.CharField(
        max_length=50,
        choices=APP_LICENSING_CHOICES,
        default='UNEVALUATED',
        help_text="Whether app is licensed from Play Store"
    )
    
    # Computed flags for quick querying
    is_emulator = models.BooleanField(
        default=False,
        help_text="No device integrity = likely emulator"
    )
    is_rooted = models.BooleanField(
        default=False,
        help_text="Only MEETS_BASIC_INTEGRITY = likely rooted"
    )
    passed = models.BooleanField(
        default=False,
        help_text="Did this check pass our requirements?"
    )
    
    # Context
    trigger_action = models.CharField(
        max_length=20,
        choices=TRIGGER_ACTION_CHOICES,
        help_text="What action triggered this check"
    )
    raw_response = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw decoded response from Google (for debugging)"
    )
    error_message = models.TextField(
        blank=True,
        help_text="Error message if verification failed"
    )
    
    # Metadata
    created_at = models.DateTimeField(
        default=timezone.now,
        db_index=True
    )
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = "Integrity Verdict"
        verbose_name_plural = "Integrity Verdicts"
        indexes = [
            models.Index(fields=['user', 'passed']),
            # Pre-launch robot tagging looks up a device's App Check history.
            models.Index(fields=['device_fingerprint', 'passed']),
            models.Index(fields=['user', 'trigger_action', 'created_at']),
            models.Index(fields=['is_emulator']),
            models.Index(fields=['is_rooted']),
        ]
    
    def __str__(self):
        status = "✓" if self.passed else "✗"
        username = self.user.username if self.user_id else 'Pre-signup'
        return f"{status} {username} - {self.trigger_action} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"
    
    @classmethod
    def has_historical_violation(cls, user) -> bool:
        """
        Check if user has ANY failed integrity check in their history.
        Used to block reward claims from users who previously used
        emulator/rooted devices.

        Confío Face verdicts are evidence only (recorded, never enforced):
        a failed one — a Motorola phone, a token that timed out — must not
        quietly cost the user their rewards.
        """
        return cls.objects.filter(
            user=user,
            passed=False
        ).exclude(trigger_action__in=cls.RECORD_ONLY_ACTIONS).exists()
    
    @classmethod
    def has_emulator_history(cls, user) -> bool:
        """Check if user ever used an emulator."""
        return cls.objects.filter(
            user=user,
            is_emulator=True
        ).exists()


class FaceReference(models.Model):
    """The KYC selfie a face step-up is compared against.

    Didit media URLs are short-lived, so the liveness frame is copied into our
    own verification bucket when the identity is approved. Only the S3 key is
    kept here; the image itself never leaves the bucket except to be compared.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='face_references')
    identity_verification = models.ForeignKey(
        IdentityVerification, on_delete=models.SET_NULL, null=True, blank=True, related_name='face_references')
    s3_key = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)
    source = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'is_active'])]
        constraints = [
            models.UniqueConstraint(fields=['user'], condition=Q(is_active=True),
                                    name='face_reference_one_active_per_user'),
        ]


class FaceCheck(models.Model):
    """One liveness + face-match step-up before moving money.

    The outcome (scores, reason) stays internal: the app only learns pass/fail,
    so a failure never explains how to pass.
    """

    PURPOSE_CHOICES = [
        ('app_unlock', 'App unlock'),
        ('on_ramp', 'Deposit order'),
        ('withdrawal', 'Withdrawal'),
        # Legacy: no longer started (emergency-exit ban route removed
        # 2026-10-05). Kept for old rows; removing it needs a migration.
        ('emergency_exit', 'Emergency exit'),
        ('payin_release', 'Receive held pay-in'),
        # Granting payroll delegation / setup: someone else may then move the
        # business's money. Its own purpose so it never stands in for a
        # withdrawal check (missing_face_step_up only counts 'withdrawal').
        ('payroll_authority', 'Payroll authority change'),
        # Creating, showing again or rotating an agent API key
        # (agent_api/keys.py). Its own purpose: it never approves a
        # withdrawal, and a withdrawal check never shows a key.
        ('agent_api_key', 'Agent API key'),
    ]
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('passed', 'Passed'),
        ('failed', 'Failed'),
    ]
    # Which AWS liveness challenge ran (face_step_up.required_challenge):
    # 'light' is FaceMovementChallenge (no colour lights), allowed only for
    # small movements inside Confío; 'full' is FaceMovementAndLightChallenge.
    CHALLENGE_CHOICES = [
        ('full', 'Movement and light'),
        ('light', 'Movement only'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='face_checks')
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES)
    liveness_session_id = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='created')
    liveness_confidence = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    similarity = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    failure_reason = models.CharField(max_length=60, blank=True)
    face_reference = models.ForeignKey(FaceReference, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    consumed_by = models.CharField(max_length=80, blank=True)
    challenge = models.CharField(max_length=5, choices=CHALLENGE_CHOICES, default='full')
    # Dollar value of the movement that spent this check (null when unknown
    # or not in dollars); feeds the 24h total that decides light vs full.
    amount_usd = models.DecimalField(max_digits=19, decimal_places=6, null=True, blank=True)
    # Frames AWS returns for the check (reference + audit images), kept in the
    # verification bucket to investigate abuse. Purged after EVIDENCE_RETENTION
    # unless the user has a ban or an undismissed fraud case on record
    # (security/face_step_up.purge_expired_evidence).
    evidence_keys = models.JSONField(default=list, blank=True)
    evidence_purged_at = models.DateTimeField(null=True, blank=True)
    # App Check (Play Integrity / App Attest) verdicts of the requests that
    # opened and graded this check. Recorded, never enforced
    # (face_step_up.record_app_check); null when no token could be read.
    start_integrity = models.ForeignKey(
        'IntegrityVerdict', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    complete_integrity = models.ForeignKey(
        'IntegrityVerdict', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        indexes = [models.Index(fields=['user', 'status', 'completed_at'])]


class LocationReading(models.Model):
    """Every device location the app sent, whatever asked for it (Bre-B,
    Comprar, residence): the coordinates as given, kept as evidence for geo
    eligibility (partners, regulators) and for residence (users/residence.py).
    Written only through security/location.record_reading."""
    PURPOSE_RESIDENCE = 'residence'
    PURPOSE_BREB = 'breb'
    PURPOSE_COMPRAR_CITY = 'comprar_city'
    PURPOSES = [(PURPOSE_RESIDENCE, 'Residence'), (PURPOSE_BREB, 'Bre-B check'),
                (PURPOSE_COMPRAR_CITY, 'Comprar city')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='location_readings')
    purpose = models.CharField(max_length=16, choices=PURPOSES)
    latitude = models.FloatField()
    longitude = models.FloatField()
    accuracy_m = models.FloatField(null=True, blank=True)
    # From the time zone the point falls in (one country per IANA zone).
    country = models.CharField(max_length=2, blank=True, db_index=True)
    mocked = models.BooleanField(null=True, blank=True, help_text='Device said mock provider; None = not reported')
    # Device integrity proved the reading (Play Integrity / App Attest).
    verified = models.BooleanField(default=False)
    platform = models.CharField(max_length=8, blank=True)
    provider = models.CharField(max_length=16, blank=True)
    reading_at = models.DateTimeField(null=True, blank=True, help_text='When the device took the fix')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    ip_country = models.CharField(max_length=2, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['user', '-created_at'])]

    def __str__(self):
        return f'{self.purpose} {self.country or "??"} @ {self.created_at:%Y-%m-%d}'
