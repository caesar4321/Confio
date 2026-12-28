from django.contrib.auth.models import AbstractUser, UserManager
from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxLengthValidator, MinValueValidator, MaxValueValidator
from django.db import IntegrityError, models, router, transaction
from django.db.models.functions import Lower
from django.db.models import Q
from django.conf import settings
from .country_codes import COUNTRY_CODES
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from django.utils import timezone
from django.core.exceptions import ValidationError
from datetime import timedelta
import logging
import uuid
from .phone_utils import normalize_phone, canonicalize_phone_digits
from ramps.breb import payout_rail

logger = logging.getLogger(__name__)

# Business category mapping utility
def get_business_category_display(category_id):
    """Get the display name for a business category ID"""
    BUSINESS_CATEGORIES = {
        'food': 'Comida y Bebidas',
        'retail': 'Comercio y Ventas',
        'services': 'Servicios Profesionales',
        'health': 'Belleza y Salud',
        'transport': 'Transporte y Delivery',
        'other': 'Otros Negocios',
    }
    return BUSINESS_CATEGORIES.get(category_id, category_id)

class SoftDeleteManager(models.Manager):
    """Manager that filters out soft-deleted objects by default"""
    
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)
    
    def with_deleted(self):
        """Return queryset including soft-deleted objects"""
        return super().get_queryset()
    
    def only_deleted(self):
        """Return queryset with only soft-deleted objects"""
        return super().get_queryset().filter(deleted_at__isnull=False)


class SoftDeleteUserManager(UserManager):
    """User manager that preserves create_user while hiding soft-deleted users."""

    use_in_migrations = True

    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)

    def with_deleted(self):
        return super().get_queryset()

    def only_deleted(self):
        return super().get_queryset().filter(deleted_at__isnull=False)


class AllObjectsUserManager(UserManager):
    use_in_migrations = True

class SoftDeleteModel(models.Model):
    """Base model with soft delete functionality"""
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, help_text="Soft delete timestamp")
    
    objects = SoftDeleteManager()
    all_objects = models.Manager()  # Access to all objects including deleted
    
    class Meta:
        abstract = True
    
    def soft_delete(self):
        """Soft delete the object"""
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at'])
    
    def restore(self):
        """Restore a soft-deleted object"""
        self.deleted_at = None
        self.save(update_fields=['deleted_at'])
    
    def hard_delete(self):
        """Permanently delete the object"""
        super().delete()
    
    @property
    def is_deleted(self):
        """Check if object is soft-deleted"""
        return self.deleted_at is not None

class User(AbstractUser, SoftDeleteModel):
    objects = SoftDeleteUserManager()
    all_objects = AllObjectsUserManager()

    firebase_uid = models.CharField(max_length=128, unique=True)
    # Public Drive IDs only. A stable create-only reservation coordinates
    # missing-backup recovery across devices without storing wallet secrets.
    wallet_recovery_drive_ids = models.JSONField(default=list, blank=True)
    # Unified activity timestamp for MAU/WAU/DAU (updated on any user activity)
    last_activity_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # The build and platform of the latest tracked visit, so a missing report
    # can be read as an old build rather than a silent failure.
    last_app_version = models.CharField(max_length=20, blank=True, default='')
    last_app_platform = models.CharField(max_length=10, blank=True, default='')
    # Finished signup: the phone OTP on builds that asked for one, first
    # arrival at Home on phone-less builds (markOnboarded). The "real users"
    # every metric counts (users/analytics.get_real_users_queryset).
    onboarded_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Google Play pre-launch report robots (security/platform_test_accounts.py).
    # Left out of analytics only; never used to block or restrict anything.
    is_platform_test_account = models.BooleanField(default=False, db_index=True)
    phone_country = models.CharField(
        max_length=2,
        blank=True,
        null=True,
        choices=[(code[2], f"{code[0]} ({code[1]})") for code in COUNTRY_CODES],
        help_text="User's country ISO code for phone number"
    )
    phone_number = models.CharField(max_length=15, blank=True, null=True, help_text="User's phone number without country code")
    # Canonical normalized phone key: "callingcode:digits" (e.g., "1:9293993619")
    phone_key = models.CharField(max_length=32, blank=True, null=True, help_text="Canonical phone key for uniqueness across ISO variations")
    # Where the user lives (ISO-2), the country every "where is this user"
    # question reads through security.geo.country_of. phone_country stays the
    # country of the phone number only. Written by signup/login IP, the daily
    # residence refresh (users.tasks.refresh_residence_countries) and the
    # store-review link; never by the client.
    COUNTRY_SOURCE_RESIDENCE = 'residence'
    COUNTRY_SOURCE_LEGACY_PHONE = 'legacy_phone'
    COUNTRY_SOURCE_SIGNUP_IP = 'signup_ip'
    COUNTRY_SOURCE_REVIEW = 'review'
    COUNTRY_SOURCE_GPS = 'gps'
    country = models.CharField(
        max_length=2, blank=True, null=True, db_index=True,
        help_text="ISO-2 residence country (IP majority); see security.geo.country_of")
    country_source = models.CharField(
        max_length=16, blank=True, default='',
        choices=[(COUNTRY_SOURCE_RESIDENCE, 'IP residence'), (COUNTRY_SOURCE_LEGACY_PHONE, 'Legacy phone'),
                 (COUNTRY_SOURCE_SIGNUP_IP, 'Signup IP'), (COUNTRY_SOURCE_REVIEW, 'Store review'),
                 (COUNTRY_SOURCE_GPS, 'Device location')])
    country_updated_at = models.DateTimeField(null=True, blank=True)
    # The country the user last picked in the Recibir/Enviar rail list.
    preferred_rail_country = models.CharField(max_length=2, blank=True, null=True)
    # Direct personal sends (@usuario, contacts, saved recipients, links) to
    # this account: nudged toward Cobrar, or refused (users/direct_receive.py).
    direct_receive_nudged_at = models.DateTimeField(null=True, blank=True)
    direct_receive_blocked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    direct_receive_block_reason = models.CharField(
        max_length=8, blank=True, default='', choices=[('auto', 'Automatic'), ('admin', 'Admin')])
    direct_receive_exempt = models.BooleanField(
        default=False, help_text='Never auto-block direct receiving (e.g. family remittances)')
    
    # Backup Tracking Fields (Added for KPI & Safety Monitoring)
    backup_provider = models.CharField(
        max_length=20, 
        blank=True, 
        null=True, 
        choices=[('google_drive', 'Google Drive'), ('icloud', 'iCloud')],
        help_text="Provider where the wallet backup was last verified"
    )
    # Not proof on iOS: the implicit 'icloud' report refreshes this at every
    # login. cloudkit_backup_verified_at below is the proven one.
    backup_verified_at = models.DateTimeField(
        null=True, 
        blank=True, 
        help_text="Timestamp of the last successful backup verification (Response 200 OK)"
    )
    backup_device_name = models.CharField(
        max_length=100, 
        blank=True, 
        null=True, 
        help_text="Name of the device that performed the backup (e.g. iPhone 15)"
    )
    # CloudKit proof, separate from backup_provider on purpose: 'icloud' is still
    # the implicit report, and a null backup_verified_at gates setup. None of
    # these fields ever gates anyone.
    cloudkit_backup_verified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last time the app read its CloudKit backup back from Apple's servers"
    )
    cloudkit_backup_wallet_hash = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text="SHA-256 of the registered address that proof covers; stale once the wallet changes"
    )
    cloudkit_backup_state = models.CharField(
        max_length=20,
        blank=True,
        default='',
        db_index=True,
        choices=[
            ('proven', 'Proven'),
            ('no_icloud_account', 'No iCloud account'),
            ('icloud_restricted', 'iCloud restricted'),
            ('icloud_full', 'iCloud storage full'),
            ('failed', 'Failed'),
            ('unavailable', 'iCloud unavailable'),
            ('skipped', 'Skipped on device'),
            ('wallet_mismatch', 'Device holds another wallet'),
        ],
        help_text="Empty means no report reached the server, for any reason"
    )
    
    # OS Tracking for Dashboard Stats
    platform_os = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        choices=[('ios', 'iOS'), ('android', 'Android'), ('web', 'Web')],
        help_text="Operating System of the user's primary device"
    )

    # ── Post-deposit ICP capture + Rating modal (office-hours session 3) ──
    # First confirmed cUSD acquisition (any source: Koywe, Guardarian, P2P receive).
    # Set by signal handlers on Conversion(COMPLETED, usdc_to_cusd) and
    # SendTransaction(CONFIRMED, token_type='CUSD', recipient_user=self).
    # Gates the ICP modal.
    first_cusd_acquired_at = models.DateTimeField(null=True, blank=True)

    # Denormalized rating-prompt arming timestamp. Set by signal handlers on
    # post-ICP cUSD activity, OR by daily Celery beat 14 days after ICP capture.
    rating_prompt_due_at = models.DateTimeField(null=True, blank=True)

    # ICP capture (user-submitted via submitConfioIcp mutation)
    confio_icp_tags = ArrayField(
        models.CharField(max_length=64), default=list, blank=True,
        help_text="ICP segmentation tags chosen by user (multi-select)"
    )
    confio_icp_other_text = models.TextField(
        null=True, blank=True, validators=[MaxLengthValidator(500)],
        help_text='Free-text "Otra razón" — 500-char cap, control chars stripped on save'
    )
    confio_icp_captured_at = models.DateTimeField(null=True, blank=True)

    # Rating capture (user-submitted via submitConfioRating mutation, single submit at Step 2)
    confio_rating_prompted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Set when submitConfioRating mutation succeeds. Gates modal re-fire."
    )
    confio_rating_star_count = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    confio_rating_action = models.CharField(
        max_length=10, null=True, blank=True,
        choices=[('FEEDBACK', 'Feedback'), ('STORE', 'Store'), ('SKIP', 'Skip')]
    )
    confio_rating_feedback_text = models.TextField(
        null=True, blank=True, validators=[MaxLengthValidator(500)]
    )

    auth_token_version = models.IntegerField(default=1, help_text="Version number for JWT tokens. Incrementing this invalidates all existing tokens.")
    groups = models.ManyToManyField(
        'auth.Group',
        verbose_name='groups',
        blank=True,
        help_text='The groups this user belongs to.',
        related_name='custom_user_set',
        related_query_name='custom_user',
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        verbose_name='user permissions',
        blank=True,
        help_text='Specific permissions for this user.',
        related_name='custom_user_set',
        related_query_name='custom_user',
    )
    
    def __str__(self):
        return self.username or self.email or self.firebase_uid

    _phone_fields = frozenset({'phone_number', 'phone_country', 'phone_key'})

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._loaded_phone = {
            name: instance.__dict__[name]
            for name in cls._phone_fields if name in instance.__dict__
        }
        return instance

    def refresh_from_db(self, using=None, fields=None, from_queryset=None):
        if fields is not None:
            fields = tuple(fields)
        super().refresh_from_db(using=using, fields=fields, from_queryset=from_queryset)
        snapshot = getattr(self, '_loaded_phone', {}).copy()
        refreshed = self._phone_fields if fields is None else self._phone_fields.intersection(fields)
        for name in refreshed:
            if name in self.__dict__:
                snapshot[name] = self.__dict__[name]
        self._loaded_phone = snapshot

    def save(self, *args, force_insert=False, force_update=False, using=None, update_fields=None):
        if args:
            force_insert, force_update, using, update_fields = self._parse_save_params(
                *args, method_name='save', force_insert=force_insert,
                force_update=force_update, using=using, update_fields=update_fields)
        if update_fields is not None:
            update_fields = frozenset(update_fields)

        # A phone can be transferred while an older request is in flight.
        # Unrelated full saves must not restore that request's stale phone.
        snapshot = getattr(self, '_loaded_phone', {})
        phone_changed = any(
            name in self.__dict__ and (
                name not in snapshot or self.__dict__[name] != snapshot[name])
            for name in self._phone_fields
        )
        # onboarded_at is written only by its own conditional UPDATEs
        # (markOnboarded, phone linking): a full save from a request that
        # loaded the user before it was set must not write it back to NULL.
        if not self._state.adding and update_fields is None:
            # A phone edit writes all three phone fields: phone_key is derived
            # below and phone_country may still be deferred on this instance.
            update_fields = {
                field.attname for field in self._meta.concrete_fields
                if not field.primary_key and field.attname != 'onboarded_at' and (
                    (field.attname in self.__dict__ and field.attname not in self._phone_fields)
                    or (phone_changed and field.attname in self._phone_fields))
            }

        # Only phone writes should normalize phone values or load deferred fields.
        writes_phone = update_fields is None or bool(self._phone_fields.intersection(update_fields))
        if writes_phone:
            if self.phone_number:
                self.phone_number = canonicalize_phone_digits(self.phone_number or '', self.phone_country or '')
                # Accept either ISO or calling code; we have ISO here
                # If admin passes a calling code into phone_country by mistake, still tolerant
                self.phone_key = normalize_phone(self.phone_number or '', self.phone_country or '')
            else:
                self.phone_key = None
        super().save(force_insert=force_insert, force_update=force_update,
                     using=using, update_fields=update_fields)
        for name in self._phone_fields:
            if name in self.__dict__ and (update_fields is None or name in update_fields):
                snapshot[name] = self.__dict__[name]
        self._loaded_phone = snapshot

    @property
    def phone_country_code(self):
        """Get the country code for the user's phone country"""
        if not self.phone_country:
            return None
        for country in COUNTRY_CODES:
            if country[2] == self.phone_country:
                return country[1]
        return None

    @property
    def phone_country_name(self):
        """Get the country name for the user's phone country"""
        if not self.phone_country:
            return None
        for country in COUNTRY_CODES:
            if country[2] == self.phone_country:
                return country[0]
        return None

    def increment_auth_token_version(self):
        """Increment the auth token version to invalidate all existing tokens"""
        self.auth_token_version += 1
        self.save(update_fields=['auth_token_version'])

    def soft_delete(self):
        """Deactivate the user and invalidate outstanding JWTs."""
        self.deleted_at = timezone.now()
        self.is_active = False
        self.auth_token_version += 1
        self.save(update_fields=['deleted_at', 'is_active', 'auth_token_version'])

    @property
    def requires_backup_completion(self):
        """
        Gate V2 setup on a confirmed backup, without trapping legacy-only
        accounts before they can reach the V1-to-V2 migration flow.
        """
        if self.backup_verified_at is not None:
            return False

        # V1 is reconstructed through authenticated derivation, not a V2
        # master-secret backup. Sending it to V2 backup setup makes the legacy
        # address an impossible V2 anchor. This is only a routing exemption:
        # do not mark a backup verified or a wallet migrated. Migration still
        # backs up its destination before moving funds; transaction guards
        # independently require is_keyless_migrated.
        accounts = list(self.accounts.filter(deleted_at__isnull=True).values(
            'account_type', 'account_index', 'algorand_address',
            'bsc_address', 'is_keyless_migrated',
        ))
        has_primary = any(
            row['account_type'] == 'personal' and row['account_index'] == 0
            for row in accounts
        )
        legacy_only = has_primary and all(
            row['algorand_address'] and not row['bsc_address']
            and not row['is_keyless_migrated']
            for row in accounts
        )
        return not legacy_only

    # ── Status tier (referral-count-gated) ──────────────────────────
    # Tier thresholds: 1 → early_supporter, 3 → community_builder, 10 → embajador
    # Tier is computed, not stored — always reflects live referral count.
    # A referral "counts" when the referrer's reward becomes claimable (eligible)
    # or has been claimed — i.e., the referred user signed up, completed KYC,
    # and made their first qualifying deposit.

    STATUS_TIER_THRESHOLDS = [
        (10, 'embajador'),
        (3, 'community_builder'),
        (1, 'early_supporter'),
    ]

    @property
    def referral_count(self) -> int:
        """Invited friends who are Didit-verified and made a first deposit
        (status 'converted'), or whose old US$5 bonus became claimable. The bonus statuses stopped
        moving when the fee-referral commission replaced the bonus; the
        deposit status keeps badges rising (users/status_badges.py agrees)."""
        from django.db.models import OuterRef, Q

        from achievements.models import UserReferral
        from security.identity_status import verified_exists
        return UserReferral.objects.filter(
            Q(referrer_reward_status__in=('eligible', 'claimed'))
            | (Q(status='converted') & verified_exists(OuterRef('referred_user_id'))),
            referrer_user=self,
            deleted_at__isnull=True,
        ).count()

    @property
    def is_referral_verified(self) -> bool:
        """Verified Badge: True when user has at least 1 referral whose reward
        became claimable. This is the Instagram-style checkmark — earned by
        bringing real people into Confio, not by passing KYC (which is a
        prerequisite, not a reward)."""
        return self.referral_count >= 1

    @property
    def status_tier(self) -> str:
        """Compute tier from referral count. Returns tier slug or 'member'."""
        count = self.referral_count
        for threshold, tier in self.STATUS_TIER_THRESHOLDS:
            if count >= threshold:
                return tier
        return 'member'

    @property
    def next_tier_info(self) -> dict:
        """Return info about the next tier: name and referrals needed."""
        count = self.referral_count
        # Walk thresholds ascending
        for threshold, tier in reversed(self.STATUS_TIER_THRESHOLDS):
            if count < threshold:
                return {'next_tier': tier, 'referrals_needed': threshold - count}
        return {'next_tier': None, 'referrals_needed': 0}



    # Who is verified: security/identity_status.py is the one answer; these
    # properties are thin aliases kept for existing callers and templates.
    @property
    def verification_status(self):
        """verified > pending > rejected > unverified, over every personal
        document (primary and additional; business-context rows excluded)."""
        from security.identity_status import identity_status
        return identity_status(self)

    @property
    def is_identity_verified(self):
        """"Identidad verificada": any current verified personal document,
        primary or additional (a passport or ID from another country counts)."""
        from security.identity_status import is_identity_verified
        return is_identity_verified(self)

    @property
    def has_verified_identity_document(self):
        """Alias of is_identity_verified."""
        return self.is_identity_verified

    @property
    def has_rail_identity(self):
        """A document for the user's primary rail country. Read ONLY where a
        provider requires it: Koywe's delegated KYC behind Recargar/Retirar."""
        from security.identity_status import has_rail_identity
        return has_rail_identity(self)

    @property
    def has_passed_identity_verification(self):
        """Ever passed KYC as a person: a verified personal document, or one
        that was verified and then expired (Didit "Kyc Expired"). Security
        gates that exist because someone went through KYC (Confío Face) read
        this, so a document expiring never switches them off."""
        from security.identity_status import has_ever_passed_kyc
        return has_ever_passed_kyc(self)

    @property
    def last_verified_date(self):
        """When the latest current personal document was verified."""
        from security.identity_status import verified_at
        return verified_at(self)

    @property
    def latest_verification(self):
        """Get the most recently updated verification record for this user"""
        # PERSONAL CONTEXT ONLY by default to reflect user's own status
        from security.identity_status import personal_documents
        return personal_documents(self).order_by('-updated_at', '-created_at').first()


    
    @property
    def is_phone_verified(self):
        """Check if user has a phone number stored"""
        return bool(self.phone_number)



class Business(SoftDeleteModel):
    """Business information for business accounts"""
    owner_ban_suspended_at = models.DateTimeField(null=True, blank=True, editable=False)
    
    BUSINESS_CATEGORY_CHOICES = [
        ('food', 'Comida y Bebidas'),
        ('retail', 'Comercio y Ventas'),
        ('services', 'Servicios Profesionales'),
        ('health', 'Belleza y Salud'),
        ('transport', 'Transporte y Delivery'),
        ('other', 'Otros Negocios'),
    ]
    
    # Business information
    name = models.CharField(
        max_length=255,
        help_text="Business name"
    )
    description = models.TextField(
        blank=True,
        null=True,
        help_text="Business description"
    )
    category = models.CharField(
        max_length=20,
        choices=BUSINESS_CATEGORY_CHOICES,
        help_text="Business category"
    )
    business_registration_number = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text="Business registration number or tax ID"
    )
    address = models.TextField(
        blank=True,
        null=True,
        help_text="Business address"
    )

    class Meta:
        verbose_name_plural = "Businesses"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.get_category_display()})"

    @property
    def category_display_name(self):
        """Get the display name for the category"""
        return self.get_category_display()

    @classmethod
    def get_category_choices(cls):
        """Get the category choices as a list of tuples"""
        return cls.BUSINESS_CATEGORY_CHOICES

    @classmethod
    def get_category_by_id(cls, category_id):
        """Get category display name by ID"""
        for choice_id, display_name in cls.BUSINESS_CATEGORY_CHOICES:
            if choice_id == category_id:
                return display_name
        return None

class Account(SoftDeleteModel):
    owner_ban_suspended_at = models.DateTimeField(null=True, blank=True, editable=False)
    ACCOUNT_TYPE_CHOICES = [
        ('personal', 'Personal'),
        ('business', 'Business'),
        # Cuenta inteligente (smart_account/): bsc_address is the account
        # CONTRACT; it has no key of its own. Index 0 = the user's own
        # account, 1 and up = inherited accounts in order received.
        ('smart', 'Cuenta inteligente'),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="accounts",
    )

    # —————————————————————————————
    # multi-account system fields
    # —————————————————————————————
    account_type = models.CharField(
        max_length=10,
        choices=ACCOUNT_TYPE_CHOICES,
        default='personal',
        help_text="Type of account (personal or business)"
    )
    account_index = models.PositiveIntegerField(
        default=0,
        help_text="Index of the account within its type (0, 1, 2, etc.)"
    )
    business = models.ForeignKey(
        Business,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accounts",
        help_text="Associated business for business accounts"
    )

    # —————————————————————————————
    # persistent per‑user state
    # —————————————————————————————
    algorand_address = models.CharField(
        max_length=58,  # Algorand addresses are 58 characters
        blank=True, null=True,
        help_text="Algorand address for this account"
    )
    bsc_address = models.CharField(
        max_length=42,  # 0x + 40 hex chars (EIP-55)
        blank=True, null=True,
        help_text="BSC (savings chain) address for this account — derived client-side from the same seed (confio/evm/v1)"
    )

    # —————————————————————————————
    # audit‑style timestamps
    # —————————————————————————————
    last_login_at = models.DateTimeField(null=True, blank=True)
    is_keyless_migrated = models.BooleanField(
        default=False,
        help_text="Whether this account has migrated to V2 keyless wallet (server-side tracking)"
    )
    wallet_reenrollment_assessment = models.JSONField(
        default=dict,
        blank=True,
        help_text="Background chain-safety assessment for legacy wallet reenrollment",
    )
    wallet_reenrollment_assessed_at = models.DateTimeField(null=True, blank=True)
    wallet_reenrollment_assessment_started_at = models.DateTimeField(null=True, blank=True)
    wallet_reenrollment_assessment_lease = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        unique_together = ['user', 'account_type', 'account_index']
        ordering = ['user', 'account_type', 'account_index']
        constraints = [
            # One BSC address, one account. The inbound deposit scanner keys a
            # dict on bsc_address.lower() (cusd_plus/tasks.py), so two accounts
            # sharing an address silently collapse to whichever one the dict
            # kept — deposits to that address would be credited to the wrong
            # user. Reward payouts have the same problem: entitlements
            # aggregated by address lose per-user attribution.
            #
            # Addresses are derived per account from the client's master
            # secret, so a collision is a derivation bug or an attempt to claim
            # someone else's address; neither should be storable. Compared
            # case-insensitively because callers register EIP-55 mixed case
            # while the scanner lowercases. Soft-deleted rows are excluded so a
            # Cuenta inteligente's contract address can pass to its heir's row.
            # That does NOT free a closed account's address for anyone else:
            # history is looked up by address, so the registration paths
            # (UpdateAccountBscAddress, wallet reconciliation, reenrollment)
            # refuse an address any row holds, closed ones included
            # (Account.all_objects), or a RetiredWalletAddress records;
            # Account.soft_delete() and ORM deletes of a keyed account retire
            # its address (a queryset-update close does not, but its row still
            # counts at registration).
            models.UniqueConstraint(
                Lower('bsc_address'),
                condition=models.Q(bsc_address__isnull=False)
                & ~models.Q(bsc_address='')
                & models.Q(deleted_at__isnull=True),
                name='uniq_account_bsc_address_ci',
            ),
        ]
        # Closed rows included: the registration check counts every row
        # that holds an address (the unique index above holds live ones).
        indexes = [
            models.Index(Lower('bsc_address'), name='account_bsc_lower_idx'),
        ]
        
    def save(self, *args, **kwargs):
        if self._state.adding and self.user_id:
            # Serialize new owned contexts with whole-wallet reconciliation.
            # A deferred PostgreSQL FK alone does not protect its inventory.
            using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
            with transaction.atomic(using=using):
                User.all_objects.using(using).select_for_update().get(pk=self.user_id)
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def soft_delete(self):
        """Close the account; its BSC address stays reserved to it.

        Portfolio, ledger and activity reads find history by address, so a
        closed account's address claimed by another account would show that
        account the closed one's trades and balances. The retired row keeps
        it out of every registration path and refuses raw-address sends to
        it; restoring the account lets sends through again when the retired
        row is this account's own."""
        using = router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            # Only an open row closes (a stale copy keeps the first close
            # time). Locked, then closed through save(): post_save erases the
            # account's assistant memory (assistant/memory.on_owner_saved).
            # After a purge the retired user is the only signer we know.
            # Read it and the address from the same locked row.
            closed_at, self.bsc_address, self.account_type, self.user_id = (
                type(self).all_objects.using(using).select_for_update()
                .values_list('deleted_at', 'bsc_address', 'account_type', 'user_id').get(pk=self.pk))
            if closed_at is not None:
                # Already closed: its close time stays; its address is retired
                # if it was not yet (closed by a queryset update). Idempotent.
                # post_save as a close would send it (assistant memory is
                # erased now, not at the nightly sweep), on every repeat
                # call: its receivers must be idempotent.
                self.deleted_at = closed_at
                retire_closed_account_address(self, using=using)
                post_save.send(sender=type(self), instance=self, created=False,
                               update_fields=frozenset({'deleted_at'}), raw=False, using=using)
                return
            super().soft_delete()
            retire_closed_account_address(self, using=using)

    def restore(self):
        """Reopen a closed account, unless its BSC address is another
        account's now: held by a live one (an answer, not the unique index's
        IntegrityError), or retired to another (raw-address sends to it
        would stay refused)."""
        using = router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            # A refused restore must leave even a stale instance marked closed.
            self.deleted_at, self.bsc_address = (
                type(self).all_objects.using(using).select_for_update()
                .values_list('deleted_at', 'bsc_address').get(pk=self.pk))
            if self.bsc_address:
                address = self.bsc_address.strip().lower()
                lock_bsc_address(address, using=using)   # reopening is a claim too
                if (Account.objects.using(using).annotate(_bsc=Lower('bsc_address'))
                        .filter(_bsc=address, bsc_address__isnull=False)
                        .exclude(bsc_address='').exclude(pk=self.pk).exists()):
                    raise ValueError(f'account {self.pk}: its BSC address is held by another live account')
                if (RetiredWalletAddress.objects.using(using).select_for_update()
                        .filter(chain=RetiredWalletAddress.CHAIN_BSC, address=address)
                        .exclude(account_id=self.pk).exists()):
                    raise ValueError(f'account {self.pk}: its BSC address is retired to another account')
            closed_at = self.deleted_at
            try:
                with transaction.atomic(using=using):
                    return super().restore()
            except IntegrityError as exc:
                self.deleted_at = closed_at   # still closed: nothing was saved
                constraint = getattr(getattr(exc.__cause__, 'diag', None), 'constraint_name', None)
                if self.bsc_address and constraint == 'uniq_account_bsc_address_ci':
                    # A path that does not take the lock (a signed one) took it.
                    raise ValueError(f'account {self.pk}: its BSC address is held by another live account') from exc
                raise

    def get_ordering_key(self):
        """Get a key for custom ordering: personal accounts first, then business accounts by index"""
        # Personal accounts get priority (0), business accounts get lower priority (1)
        type_priority = 0 if self.account_type == 'personal' else 1
        return (type_priority, self.account_index)

    def __str__(self):
        return f"{self.user.username} {self.account_type.capitalize()} Account {self.account_index}"

    @property
    def account_id(self):
        """Generate the account ID in the format used by the mobile app"""
        return f"{self.account_type}_{self.account_index}"

    @property
    def display_name(self):
        """Get the display name for this account"""
        if self.account_type == 'personal':
            # Always return a non-empty display name for personal accounts
            name = f"{self.user.first_name} {self.user.last_name}".strip()
            base_name = name if name else self.user.username or f"Personal {self.account_index}"
            return f"Personal - {base_name}"
        else:
            # For business accounts, get the business name
            business_name = self.business.name if self.business else f"Negocio {self.account_index}"
            return f"Negocio - {business_name}"


    @property
    def avatar_letter(self):
        """Get the avatar letter for this account"""
        if self.account_type == 'personal':
            # For personal accounts, use the first letter of the user's name
            name = f"{self.user.first_name} {self.user.last_name}".strip()
            if name:
                return name[0].upper()
            elif self.user.username:
                return self.user.username[0].upper()
            else:
                return 'U'
        else:
            # For business accounts, use the first letter of the business name
            if self.business and self.business.name:
                return self.business.name[0].upper()
            else:
                return 'N'  # Default for business accounts

    def get_business_info(self):
        """Get business information for this account if it's a business account"""
        if self.account_type == 'business':
            return self.business
        return None


class RetiredWalletAddress(models.Model):
    """A former wallet destination retained as an ownership audit record.

    These rows are intentionally not soft-deletable: forgetting a retired
    destination would let a later raw-address send strand funds there.
    Addresses are normalized before insertion (lowercase for BSC; uppercase
    for Algorand), so the simple database uniqueness constraint is also
    chain-canonical.
    """

    CHAIN_ALGORAND = 'algorand'
    CHAIN_BSC = 'bsc'
    CHAIN_CHOICES = (
        (CHAIN_ALGORAND, 'Algorand'),
        (CHAIN_BSC, 'BSC'),
    )

    chain = models.CharField(max_length=16, choices=CHAIN_CHOICES)
    address = models.CharField(max_length=66)
    account = models.ForeignKey(
        Account,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='retired_wallet_addresses',
    )
    user = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='retired_wallet_addresses',
    )
    retired_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('chain', 'address'),
                name='uniq_retired_wallet_chain_address',
            ),
        ]
        indexes = [
            models.Index(fields=('account', 'chain'), name='ret_wallet_account_chain_idx'),
            models.Index(fields=('user', 'chain'), name='ret_wallet_user_chain_idx'),
        ]

    @classmethod
    def normalize_address(cls, chain, address):
        value = str(address or '').strip()
        if chain == cls.CHAIN_BSC:
            return value.lower()
        if chain == cls.CHAIN_ALGORAND:
            return value.upper()
        raise ValueError('Unsupported wallet chain')

    @classmethod
    def is_retired(cls, chain, address):
        normalized = cls.normalize_address(chain, address)
        records = cls.objects.filter(
            chain=chain,
            address=normalized,
        )
        # Reconciliation can recover an address previously owned by this same
        # account. Keep its audit row, but do not reject sends to its now-active
        # destination. A different account can never reactivate that address.
        active_field = ('account__bsc_address__iexact' if chain == cls.CHAIN_BSC
                        else 'account__algorand_address__iexact')
        return bool(normalized) and records.exclude(**{
            active_field: normalized, 'account__deleted_at__isnull': True,
        }).exists()

    def save(self, *args, **kwargs):
        self.address = self.normalize_address(self.chain, self.address)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.chain}:{self.address}'


# Keyed accounts only. A Cuenta inteligente's bsc_address is its contract,
# which passes to the heir's row on inheritance (smart_account/reconcile.py);
# retiring it would refuse raw-address sends to the heir.
RETIRED_ON_CLOSE_ACCOUNT_TYPES = ('personal', 'business')


@receiver(pre_delete, sender='users.Account')
def _retire_on_hard_delete(sender, instance, using=None, **kwargs):
    """A hard delete (admin's delete action, a cascade) frees the row, so
    the registration check no longer sees the address: retire it first,
    as closing does. The stored address, type and owner,
    locked for the rest of the delete's transaction."""
    stored = (Account.all_objects.using(using).select_for_update().filter(pk=instance.pk)
              .values_list('bsc_address', 'account_type', 'user_id').first())
    if stored is None:
        return   # already gone: its own delete retired it then
    instance.bsc_address, instance.account_type, instance.user_id = stored
    retire_closed_account_address(instance, using=using)


def lock_bsc_address(address, using=None):
    """Serialize every claim and retirement of one BSC address until the
    current transaction ends (a PostgreSQL advisory lock; no-op elsewhere,
    and outside a transaction it holds for one statement only)."""
    from django.db import DEFAULT_DB_ALIAS, connections

    connection = connections[using or DEFAULT_DB_ALIAS]
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [bsc_address_lock_key(address)])


def bsc_address_lock_key(address) -> int:
    import hashlib

    digest = hashlib.sha256(f'bsc-address:{(address or "").strip().lower()}'.encode()).digest()
    return int.from_bytes(digest[:8], 'big', signed=True)


def retire_closed_account_address(account, using=None):
    """Reserve a closed keyed account's BSC address to that account.

    Returns the RetiredWalletAddress row, or None when there is nothing to
    retire. A row already held by another account is left as it is: the
    address is reserved either way, and the first owner stays on record.
    An address another live account holds is not retired (that would refuse
    raw-address sends to that account); another person's is logged: a row
    closed before this fix and claimed since (migration 0067 reported those). The row
    outlives a purge of its account and user (SET_NULL) and keeps the
    address unclaimable: a purge that means to free the address deletes
    this row too."""
    if account.account_type not in RETIRED_ON_CLOSE_ACCOUNT_TYPES or not account.bsc_address:
        return None
    address = RetiredWalletAddress.normalize_address(RetiredWalletAddress.CHAIN_BSC, account.bsc_address)
    lock_bsc_address(address, using=using)   # against a registration of it in flight
    live = (Account.objects.db_manager(using).annotate(_bsc=Lower('bsc_address'))
            .filter(_bsc=address, bsc_address__isnull=False).exclude(bsc_address='')
            .exclude(pk=account.pk).values_list('pk', 'user_id').first())
    if live is not None:
        if live[1] != account.user_id:   # the same person's live row needs no review
            logger.warning(
                'closed account %s: BSC address held by live account %s, not retired (review by hand)',
                account.pk, live[0])
        return None
    retired, _ = RetiredWalletAddress.objects.db_manager(using).get_or_create(
        chain=RetiredWalletAddress.CHAIN_BSC,
        address=address,
        defaults={'account': account, 'user_id': account.user_id},
    )
    return retired

# --- Signals to sync display name ---
@receiver(post_save, sender=User)
def sync_personal_account_display_name(sender, instance, **kwargs):
    # Update the display name for the user's personal account(s) when the user profile is updated
    personal_accounts = instance.accounts.filter(account_type='personal')
    for account in personal_accounts:
        # This will ensure display_name property always reflects the latest user info
        account.save(update_fields=["last_login_at"])  # Touch the account to trigger any listeners

@receiver(post_save, sender=Business)
def sync_business_account_display_name(sender, instance, **kwargs):
    # Update the display name for all accounts linked to this business when the business is updated
    for account in instance.accounts.all():
        account.save(update_fields=["last_login_at"])  # Touch the account to trigger any listeners


class Country(SoftDeleteModel):
    """Country configuration for bank requirements and payment methods"""
    
    code = models.CharField(
        max_length=3,
        unique=True,
        help_text="ISO 3166-1 alpha-2 country code (e.g., VE, CO, AR)"
    )
    name = models.CharField(
        max_length=100,
        help_text="Country name"
    )
    flag_emoji = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        help_text="Country flag emoji (e.g., 🇻🇪)"
    )
    currency_code = models.CharField(
        max_length=3,
        help_text="Currency code (e.g., VES, COP, ARS)"
    )
    currency_symbol = models.CharField(
        max_length=10,
        help_text="Currency symbol (e.g., Bs., $)"
    )
    
    # ID/Cedula requirements
    requires_identification = models.BooleanField(
        default=True,
        help_text="Whether bank transfers require recipient ID number"
    )
    identification_name = models.CharField(
        max_length=50,
        default="Cédula",
        help_text="Local name for ID document (e.g., Cédula, DNI, RUT)"
    )
    identification_format = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Expected format for ID (e.g., 'V-12345678', '12345678-9')"
    )
    
    # Banking details
    account_number_length = models.PositiveIntegerField(
        default=20,
        help_text="Typical account number length"
    )
    supports_phone_payments = models.BooleanField(
        default=False,
        help_text="Whether country supports phone-based payments"
    )
    
    # Operational settings
    is_active = models.BooleanField(
        default=True,
        help_text="Whether Confío operates in this country"
    )
    display_order = models.PositiveIntegerField(
        default=1000,
        help_text="Display order in lists (lower numbers first)"
    )
    
    class Meta:
        ordering = ['display_order', 'name']
        verbose_name_plural = "Countries"
    
    def __str__(self):
        flag = f"{self.flag_emoji} " if self.flag_emoji else ""
        return f"{flag}{self.name} ({self.code})"


class Bank(SoftDeleteModel):
    """Bank information for different countries"""
    
    country = models.ForeignKey(
        Country,
        on_delete=models.CASCADE,
        related_name='banks',
        help_text="Country where this bank operates"
    )
    code = models.CharField(
        max_length=50,
        help_text="Bank code/identifier"
    )
    name = models.CharField(
        max_length=100,
        help_text="Bank name"
    )
    short_name = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Short/common name for the bank"
    )
    
    # Account type support
    supports_checking = models.BooleanField(
        default=True,
        help_text="Whether bank supports checking accounts"
    )
    supports_savings = models.BooleanField(
        default=True,
        help_text="Whether bank supports savings accounts"
    )
    supports_payroll = models.BooleanField(
        default=False,
        help_text="Whether bank supports payroll accounts"
    )
    
    # Operational settings
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this bank is currently supported"
    )
    display_order = models.PositiveIntegerField(
        default=1000,
        help_text="Display order in lists (lower numbers first)"
    )
    
    class Meta:
        ordering = ['country__display_order', 'display_order', 'name']
        unique_together = ['country', 'code']
    
    def __str__(self):
        return f"{self.name} ({self.country.code})"
    
    def get_account_type_choices(self):
        """Get available account types for this bank"""
        choices = []
        if self.supports_savings:
            choices.append(('ahorro', 'Cuenta de Ahorros'))
        if self.supports_checking:
            choices.append(('corriente', 'Cuenta Corriente'))
        if self.supports_payroll:
            choices.append(('nomina', 'Cuenta Nómina'))
        return choices


class BankInfo(SoftDeleteModel):
    """Payment method information for users to share payment details - supports banks and fintech"""
    
    ACCOUNT_TYPE_CHOICES = [
        ('ahorro', 'Cuenta de Ahorros'),
        ('corriente', 'Cuenta Corriente'),
        ('nomina', 'Cuenta Nómina'),
    ]
    
    # Link to account (supports multi-account system)
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name='bank_accounts',
        help_text="Account that owns this payment method"
    )
    
    # Link to payment method type (single source of truth)
    payment_method = models.ForeignKey(
        'p2p_exchange.P2PPaymentMethod',
        on_delete=models.CASCADE,
        related_name='user_payment_accounts',
        null=True,
        blank=True,
        help_text="Type of payment method (bank, fintech, etc.)"
    )
    ramp_payment_method = models.ForeignKey(
        'ramps.RampPaymentMethod',
        on_delete=models.SET_NULL,
        related_name='user_bank_infos',
        null=True,
        blank=True,
        help_text="Ramp payment method owned by the ramps domain"
    )
    
    # DEPRECATED: Legacy bank-specific fields (kept for backward compatibility)
    country = models.ForeignKey(
        Country,
        on_delete=models.CASCADE,
        related_name='bank_accounts',
        null=True,
        blank=True,
        help_text="DEPRECATED: Use payment_method.country_code instead"
    )
    bank = models.ForeignKey(
        Bank,
        on_delete=models.CASCADE,
        related_name='bank_accounts',
        null=True,
        blank=True,
        help_text="DEPRECATED: Use payment_method.bank instead"
    )
    
    # Universal payment method details
    account_holder_name = models.CharField(
        max_length=200,
        help_text="Full name of the account/payment method holder"
    )
    
    # Flexible recipient information (depends on payment method type)
    account_number = models.CharField(
        max_length=254,
        blank=True,
        null=True,
        help_text="Account number (for banks) or identifier (for some fintech)"
    )
    phone_number = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text="Phone number (for mobile wallets like Nequi, Yape, Pago Móvil)"
    )
    email = models.EmailField(
        blank=True,
        null=True,
        help_text="Email address (for PayPal, Wise, etc.)"
    )
    username = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Username/handle (for some fintech platforms)"
    )
    
    # Bank-specific details (only used if payment_method is bank type)
    account_type = models.CharField(
        max_length=20,
        choices=ACCOUNT_TYPE_CHOICES,
        blank=True,
        null=True,
        help_text="Type of bank account (only for banks)"
    )
    
    # Identification details (conditional based on country requirements)
    identification_number = models.CharField(
        max_length=30,
        blank=True,
        null=True,
        help_text="Identification number (required for some countries/banks)"
    )

    provider_metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Extra provider-specific fields required by some payout rails"
    )
    
    # Privacy and sharing settings
    is_default = models.BooleanField(
        default=False,
        help_text="Whether this is the default bank account for this account"
    )
    is_public = models.BooleanField(
        default=False,
        help_text="Whether this bank info can be shared with other users"
    )
    shared_with_users = models.ManyToManyField(
        User,
        blank=True,
        related_name='shared_bank_info',
        help_text="Users who have access to this bank information"
    )
    
    # Verification status
    is_verified = models.BooleanField(
        default=False,
        help_text="Whether this bank account has been verified"
    )
    verified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the bank account was verified"
    )
    verified_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='verified_bank_accounts',
        help_text="Admin user who verified this bank account"
    )

    
    class Meta:
        ordering = ['-is_default', '-created_at']
        verbose_name = "Payment Method"
        verbose_name_plural = "Payment Methods"
        # Remove the old unique constraint since we now support multiple payment types
    
    def __str__(self):
        if self.payment_method.is_bank_based:
            # For banks, show bank name and masked account
            identifier = self.get_masked_account_number() if self.account_number else 'No Account'
            return f"{self.payment_method.display_name} - {identifier} ({self.account.display_name})"
        else:
            # For fintech, show the primary identifier
            identifier = self.get_primary_identifier()
            return f"{self.payment_method.display_name} - {identifier} ({self.account.display_name})"
    
    def clean(self):
        """Validate payment method based on requirements"""
        super().clean()
        
        # Legacy validation for bank-based payments
        if self.payment_method and self.payment_method.is_bank_based:
            # Validate that bank belongs to the selected country
            if self.bank and self.country and self.bank.country != self.country:
                raise ValidationError(
                    f"Selected bank '{self.bank.name}' does not operate in {self.country.name}"
                )
            
            # Validate identification number requirement
            if self.country and self.country.requires_identification:
                if not self.identification_number:
                    raise ValidationError(
                        f"{self.country.identification_name} is required for bank accounts in {self.country.name}"
                    )
        
        # Validate required fields based on payment method
        if self.payment_method:
            if self.payment_method.requires_phone and not self.phone_number:
                raise ValidationError(
                    f"Phone number is required for {self.payment_method.display_name}"
                )
            if self.payment_method.requires_email and not self.email:
                raise ValidationError(
                    f"Email is required for {self.payment_method.display_name}"
                )
            if self.payment_method.requires_account_number and not self.account_number:
                raise ValidationError(
                    f"Account number is required for {self.payment_method.display_name}"
                )
    
    def save(self, *args, **kwargs):
        # Auto-set country from bank if not provided
        if self.bank and not self.country:
            self.country = self.bank.country
        super().save(*args, **kwargs)
    
    def get_masked_account_number(self):
        """Get masked account number for security (show only last 4 digits)"""
        if not self.account_number or len(self.account_number) <= 4:
            return self.account_number or 'N/A'
        return '*' * (len(self.account_number) - 4) + self.account_number[-4:]
    
    def get_primary_identifier(self):
        """Get the primary identifier based on payment method requirements"""
        if not self.payment_method:
            return 'Unknown'
            
        # For banks, always use account number
        if self.payment_method.is_bank_based and self.account_number:
            return self.get_masked_account_number()
        
        # For fintech, use the appropriate identifier
        if self.payment_method.requires_phone and self.phone_number:
            return f"+{self.phone_number}"
        elif self.payment_method.requires_email and self.email:
            return self.email
        elif self.username:
            return f"@{self.username}"
        elif self.account_number:
            return self.get_masked_account_number()
        
        return 'No identifier'
    
    def get_recipient_info(self):
        """Get formatted recipient information for sharing"""
        info = {
            'payment_method': self.payment_method.display_name,
            'account_holder': self.account_holder_name,
        }
        
        if self.payment_method.requires_phone and self.phone_number:
            info['phone'] = self.phone_number
        if self.payment_method.requires_email and self.email:
            info['email'] = self.email
        if self.payment_method.requires_account_number and self.account_number:
            info['account_number'] = self.account_number
        if self.username:
            info['username'] = self.username
        if self.account_type:
            info['account_type'] = self.get_account_type_display()
        if self.identification_number:
            info['identification'] = self.identification_number
        if self.provider_metadata:
            info['provider_metadata'] = self.provider_metadata

        return info
    
    def set_as_default(self):
        """Set this bank account as default and unset others"""
        # Remove default status from other bank accounts in the same account
        BankInfo.objects.filter(account=self.account, is_default=True).update(is_default=False)
        self.is_default = True
        self.save(update_fields=['is_default'])
    
    def share_with_user(self, user):
        """Share this bank info with a specific user"""
        self.shared_with_users.add(user)
    
    def unshare_with_user(self, user):
        """Stop sharing this bank info with a specific user"""
        self.shared_with_users.remove(user)
    
    def is_shared_with(self, user):
        """Check if this bank info is shared with a specific user"""
        return self.shared_with_users.filter(id=user.id).exists()
    
    @property
    def full_bank_name(self):
        """Get the full bank/payment method name"""
        if payout_rail(self.provider_metadata) == 'BREB':
            bank_name = (self.provider_metadata or {}).get('bankName')
            return f"Bre-B · {bank_name}" if bank_name else "Bre-B"
        if self.payment_method:
            return self.payment_method.display_name
        elif self.bank:
            return self.bank.name
        return "Payment Method"
    
    @property
    def summary_text(self):
        """Get a summary text for display in lists"""
        if payout_rail(self.provider_metadata) == 'BREB':
            return f"{self.full_bank_name} - {self.get_account_type_display()} - {self.get_masked_account_number()}"
        if self.payment_method:
            # Handle different payment method types
            if self.payment_method.provider_type == 'BANK' and self.account_number:
                return f"{self.payment_method.display_name} - {self.get_account_type_display()} - {self.get_masked_account_number()}"
            elif self.payment_method.requires_phone and self.phone_number:
                return f"{self.payment_method.display_name} - {self.phone_number}"
            elif self.payment_method.requires_email and self.email:
                return f"{self.payment_method.display_name} - {self.email}"
            elif self.username:
                return f"{self.payment_method.display_name} - @{self.username}"
            else:
                return f"{self.payment_method.display_name} - {self.account_holder_name}"
        elif self.bank:
            # Legacy support
            return f"{self.bank.name} - {self.get_account_type_display()} - {self.get_masked_account_number()}"
        return "Payment Method"
    
    @property
    def requires_identification(self):
        """Check if this payment method requires identification"""
        if self.payment_method and self.payment_method.bank:
            return self.payment_method.bank.country.requires_identification
        elif self.country:
            return self.country.requires_identification
        return False
    
    @property
    def identification_label(self):
        """Get the label for identification field"""
        if self.payment_method and self.payment_method.bank:
            return self.payment_method.bank.country.identification_name
        elif self.country:
            return self.country.identification_name
        return "ID"
    
    def get_payment_details(self):
        """Get formatted payment details for sharing"""
        details = {
            'account_holder_name': self.account_holder_name,
        }
        
        # Handle payment method details
        if self.payment_method:
            details['payment_method'] = self.payment_method.display_name
            details['provider_type'] = self.payment_method.provider_type
            
            # Add relevant fields based on payment method type
            if self.payment_method.provider_type == 'BANK':
                if self.payment_method.bank:
                    details['bank_name'] = self.payment_method.bank.name
                    details['country'] = self.payment_method.bank.country.name
                if self.account_number:
                    details['account_number'] = self.account_number
                if self.account_type:
                    details['account_type'] = self.get_account_type_display()
            
            if self.payment_method.requires_phone and self.phone_number:
                details['phone_number'] = self.phone_number
                
            if self.payment_method.requires_email and self.email:
                details['email'] = self.email
                
            if self.username:
                details['username'] = self.username
                
        # Legacy support for old bank-only system
        elif self.bank:
            details['bank_name'] = self.bank.name
            details['account_number'] = self.account_number
            details['account_type'] = self.get_account_type_display()
            if self.country:
                details['country'] = self.country.name
        
        # Add identification if required
        if self.requires_identification and self.identification_number:
            details['identification'] = {
                'label': self.identification_label,
                'number': self.identification_number
            }

        if self.provider_metadata:
            details['provider_metadata'] = self.provider_metadata
        
        # Add phone if available
        if self.phone_number:
            details['phone_number'] = self.phone_number
            
        return details


# Signal to ensure only one default bank account per account
@receiver(post_save, sender=BankInfo)
def ensure_single_default_bank_account(sender, instance, **kwargs):
    """Ensure only one bank account is marked as default per account"""
    if instance.is_default:
        # Remove default status from other bank accounts in the same account
        BankInfo.objects.filter(
            account=instance.account,
            is_default=True
        ).exclude(id=instance.id).update(is_default=False)


# Achievement System Models have been moved to achievements/models.py

# Import wallet models
from .models_wallet import WalletPepper, WalletDerivationPepper

# Import analytics models to register them with Django
from .models_analytics import (  # noqa: F401
    DailyMetrics,
    CountryMetrics,
    FunnelEvent,
    FunnelDailyRollup,
    UserActivityDay,
    TrackedReferralAccount,
)

# Store-review deep link grants (users/review_access.py)
from .models_review_access import ReviewAccess  # noqa: F401,E402

# Waitlist behind the "Próximamente" local rail rows
from .models_rail_waitlist import LocalRailWaitlistEntry  # noqa: F401,E402

# Waitlist behind the paid-offer probes (Confío IA+, Cuenta inteligente)
from .models_product_waitlist import ProductWaitlistEntry  # noqa: F401,E402

# Month-summary ("Tu mes") spending categories
from .models_cashflow import (  # noqa: F401,E402
    CounterpartyRule,
    MovementOverride,
    CounterpartyPromptState,
    CusdPlusPriceSnapshot,
    CusdPlusHoldingSnapshot,
)


class WalletRecoveryDiagnostic(models.Model):
    """What the device saw when wallet recovery failed during sign-in.

    Recovery runs entirely on the device, so a lockout leaves no trace here:
    user 2785 retried eight times in 35 minutes on 2026-10-14 and the only
    server-side evidence was a repeated Web3Auth login. This records the
    SHAPE of what the device found in Drive, never ciphertext, key material
    or file contents, so support can tell "no backup" from "a backup we
    cannot read", and one damaged file from an ambiguous Drive.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='wallet_recovery_diagnostics',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    # WalletRecoveryFailure in the app: missing | unreadable | mismatch |
    # local_corrupt | drive_access | unexpected; bsc_* when the app could not
    # register the account's BSC address (ReportWalletRecoveryDiagnostic)
    code = models.CharField(max_length=32)
    found_any = models.BooleanField(default=False)
    found_decryptable = models.BooleanField(default=False)
    candidate_count = models.PositiveIntegerField(default=0)
    # One small record per Drive candidate: name shape, byte length, format
    # class and why it was rejected. The mutation validates and truncates it.
    inventory = models.JSONField(default=list, blank=True)
    # No client-supplied free text is stored here at all. Both a device name
    # and an "app version" are strings a modified client controls, and any
    # pattern loose enough to accept real versions also accepts a phone
    # number or a name. The inventory below carries the diagnosis; the
    # platform and timing we already know from the user record.

    class Meta:
        indexes = [
            models.Index(fields=('user', '-created_at'), name='wallet_recov_user_time_idx'),
        ]

    def __str__(self):
        return f'{self.user_id} {self.code} {self.created_at:%Y-%m-%d %H:%M}'
