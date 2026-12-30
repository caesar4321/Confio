import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Provider(models.TextChoices):
    COBRE = 'cobre', 'Cobre'
    INFINIA = 'infinia', 'Infinia'


class ResourceStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    ACTIVE = 'active', 'Active'
    SUSPENDED = 'suspended', 'Suspended'
    REJECTED = 'rejected', 'Rejected'
    CLOSED = 'closed', 'Closed'
    FAILED = 'failed', 'Failed'


class ProviderProfile(models.Model):
    """Provider-side representation of one isolated Confío account holder."""

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey(
        'users.Account', on_delete=models.PROTECT, related_name='payment_provider_profiles'
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    provider_owner_id = models.CharField(max_length=160, null=True, blank=True)
    owner_type = models.CharField(
        max_length=20,
        choices=[('individual', 'Individual'), ('business', 'Business')],
    )
    status = models.CharField(
        max_length=20, choices=ResourceStatus.choices, default=ResourceStatus.PENDING
    )
    kyc_mode = models.CharField(max_length=40, blank=True, default='')
    identity_verification = models.ForeignKey(
        'security.IdentityVerification',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='payment_provider_profiles',
    )
    identity_snapshot = models.JSONField(default=dict, blank=True)
    provider_status = models.CharField(max_length=80, blank=True, default='')
    provider_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['confio_account', 'provider'],
                name='payment_profile_account_provider_uniq',
            ),
            models.UniqueConstraint(
                fields=['provider', 'provider_owner_id'],
                condition=Q(provider_owner_id__isnull=False) & ~Q(provider_owner_id=''),
                name='payment_profile_provider_owner_uniq',
            ),
        ]
        indexes = [models.Index(fields=['provider', 'status'])]


class FinancialAccount(models.Model):
    """Persistent provider balance; legal ownership is recorded explicitly."""

    OWNERSHIP_CHOICES = [
        ('provider_named', 'Provider named account'),
        ('omnibus_subledger', 'Omnibus subledger'),
        ('platform_liquidity', 'Platform liquidity account'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    provider_profile = models.ForeignKey(
        ProviderProfile, on_delete=models.PROTECT, related_name='financial_accounts'
    )
    provider_account_id = models.CharField(max_length=160, null=True, blank=True)
    ownership_structure = models.CharField(max_length=30, choices=OWNERSHIP_CHOICES)
    country = models.CharField(max_length=3)
    asset = models.CharField(max_length=24)
    payin_rail = models.CharField(max_length=50, blank=True, default='', help_text='Verified receiving rail, e.g. SPEI or PIX. Leave blank if ambiguous.')
    payin_document_country = models.CharField(max_length=2, blank=True, default='', help_text='Legacy sender document jurisdiction (ISO-2), retained for historical reference. Not used by name-based pay-in admission.')
    status = models.CharField(
        max_length=20, choices=ResourceStatus.choices, default=ResourceStatus.PENDING
    )
    provider_status = models.CharField(max_length=80, blank=True, default='')
    available_balance = models.DecimalField(max_digits=38, decimal_places=18, default=0)
    current_balance = models.DecimalField(max_digits=38, decimal_places=18, default=0)
    balance_updated_at = models.DateTimeField(null=True, blank=True)
    provider_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider_profile', 'country', 'asset', 'ownership_structure'],
                name='payment_account_profile_asset_scope_uniq',
            ),
            models.UniqueConstraint(
                fields=['provider_account_id'],
                condition=Q(provider_account_id__isnull=False) & ~Q(provider_account_id=''),
                name='payment_account_provider_id_uniq',
            ),
        ]
        indexes = [
            models.Index(fields=['country', 'asset', 'status']),
            models.Index(fields=['provider_profile', 'status']),
        ]

    @property
    def provider(self):
        return self.provider_profile.provider


class ThirdPartyPayinSwitch(models.Model):
    """Explicit admission overrides; no user override of a country stop."""

    provider = models.CharField(max_length=20, choices=Provider.choices)
    country = models.CharField(max_length=2, help_text='Receiving country, ISO-2; not phone country.')
    rail = models.CharField(max_length=50, blank=True, default='', help_text='Blank for country switch; otherwise verified rail code.')
    confio_account = models.ForeignKey('users.Account', null=True, blank=True, on_delete=models.PROTECT)
    enabled = models.BooleanField(default=False)
    evidence = models.TextField(help_text='Approval reference, including required enhanced KYC/KYB review for user grants.')
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        from django.core.exceptions import ValidationError
        from .providers.common import iso_alpha2
        try:
            self.country = iso_alpha2(self.country)
        except ValueError as exc:
            raise ValidationError({'country': str(exc)})
        self.rail = self.rail.strip().upper()
        if self.confio_account_id and not self.rail:
            raise ValidationError('User switches require a country and rail.')
        if self.enabled and not self.evidence.strip():
            raise ValidationError('Enabling requires approval evidence.')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['provider', 'country', 'rail'], condition=Q(confio_account__isnull=True), name='payin_switch_global_uniq'),
            models.UniqueConstraint(fields=['provider', 'country', 'rail', 'confio_account'], condition=Q(confio_account__isnull=False), name='payin_switch_owner_uniq'),
            models.CheckConstraint(condition=Q(confio_account__isnull=True) | ~Q(rail=''), name='payin_switch_owner_rail'),
        ]


class PayinAdmission(models.Model):
    entry = models.OneToOneField('LedgerEntry', on_delete=models.PROTECT, related_name='payin_admission')
    allowed = models.BooleanField(default=False)
    reason = models.CharField(max_length=80)
    country = models.CharField(max_length=2, blank=True)
    rail = models.CharField(max_length=50, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class FundingInstruction(models.Model):
    KIND_CHOICES = [
        ('breb_key', 'Bre-B key'),
        ('bank_details', 'Bank details'),
        ('pix_key', 'PIX key'),
        ('qr', 'QR'),
        ('crypto_address', 'Crypto address'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name='funding_instructions'
    )
    provider_resource_id = models.CharField(max_length=160, null=True, blank=True)
    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    status = models.CharField(
        max_length=20, choices=ResourceStatus.choices, default=ResourceStatus.PENDING
    )
    reusable = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    display_value = models.TextField(blank=True, default='')
    holder_display_name = models.CharField(max_length=255, blank=True, default='')
    ownership_evidence_available = models.BooleanField(default=False)
    instruction_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['financial_account', 'kind'],
                condition=Q(status__in=['pending', 'active']),
                name='payment_instruction_one_open_kind_uniq',
            ),
            models.UniqueConstraint(
                fields=['financial_account', 'provider_resource_id'],
                condition=Q(provider_resource_id__isnull=False) & ~Q(provider_resource_id=''),
                name='payment_instruction_provider_resource_uniq',
            )
        ]
        indexes = [models.Index(fields=['financial_account', 'kind', 'status'])]


class AccountCapability(models.Model):
    CAPABILITY_CHOICES = [
        ('receive_same_name', 'Receive — same name'),
        ('receive_third_party', 'Receive — third party'),
        ('send_same_name', 'Send — same name'),
        ('send_third_party', 'Send — third party'),
        ('send_qr', 'Send — QR'),
        ('convert', 'Convert'),
        ('crypto_payout', 'Crypto payout'),
    ]
    STATUS_CHOICES = [
        ('enabled', 'Enabled'),
        ('pending', 'Pending approval'),
        ('disabled', 'Disabled'),
        ('not_applicable', 'Not applicable'),
    ]

    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.CASCADE, related_name='capabilities'
    )
    capability = models.CharField(max_length=40, choices=CAPABILITY_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    reason = models.CharField(max_length=255, blank=True, default='')
    provider_value = models.JSONField(default=dict, blank=True)
    evaluated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['financial_account', 'capability'],
                name='payment_account_capability_uniq',
            )
        ]


class PayoutDestination(models.Model):
    KIND_CHOICES = [
        ('breb_key', 'Bre-B key'),
        ('bank_account', 'Bank account'),
        ('crypto_wallet', 'Crypto wallet'),
        ('qr', 'QR'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey(
        'users.Account', on_delete=models.PROTECT, related_name='payment_payout_destinations'
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    country = models.CharField(max_length=3)
    asset = models.CharField(max_length=24)
    label = models.CharField(max_length=100)
    holder_name = models.CharField(max_length=255)
    holder_id_type = models.CharField(max_length=30, blank=True, default='')
    holder_id_number = models.CharField(max_length=100, blank=True, default='')
    provider_destination_id = models.CharField(max_length=160, null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=ResourceStatus.choices, default=ResourceStatus.PENDING
    )
    details = models.JSONField(default=dict)
    provider_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'provider_destination_id'],
                condition=Q(provider_destination_id__isnull=False)
                & ~Q(provider_destination_id=''),
                name='payment_destination_provider_id_uniq',
            )
        ]
        indexes = [models.Index(fields=['confio_account', 'provider', 'status'])]


class MoneyFlow(models.Model):
    KIND_CHOICES = [
        ('fund', 'Fund'),
        ('withdraw', 'Withdraw'),
        ('transfer', 'Transfer'),
        ('convert', 'Convert'),
    ]
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('processing', 'Processing'),
        ('succeeded', 'Succeeded'),
        ('failed', 'Failed'),
        ('reversed', 'Reversed'),
        ('needs_review', 'Needs review'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey(
        'users.Account', on_delete=models.PROTECT, related_name='money_flows'
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='created')
    source_asset = models.CharField(max_length=24)
    source_amount = models.DecimalField(max_digits=38, decimal_places=18)
    target_asset = models.CharField(max_length=24)
    target_amount = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    gross_amount = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    net_amount = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    provider_cost = models.DecimalField(max_digits=38, decimal_places=18, default=0)
    fee_asset = models.CharField(max_length=24, blank=True, default='')
    legacy_ramp_transaction = models.ForeignKey(
        'ramps.RampTransaction',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='money_flows',
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['confio_account', '-created_at']),
            models.Index(fields=['status', '-created_at']),
        ]


class PaymentBridgeQuote(models.Model):
    """Immutable pricing snapshot, not proof of a transfer or provider credit."""

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT)
    request_id = models.UUIDField()
    money_flow = models.OneToOneField(
        MoneyFlow, on_delete=models.PROTECT, related_name='bridge_quote'
    )
    funding_instruction = models.ForeignKey(FundingInstruction, on_delete=models.PROTECT)
    source_address = models.CharField(max_length=42)
    destination_address = models.CharField(max_length=42)
    source_token_id = models.CharField(max_length=24, default='BSC:USDT')
    destination_token_id = models.CharField(max_length=24, default='POL:USDC')
    amount_units = models.CharField(max_length=78)
    routes = models.JSONField()
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['confio_account', 'request_id'], name='payment_bridge_quote_request_uniq'
        )]


class PaymentBridgeTransfer(models.Model):
    """A single authorized bridge, including durable source submission evidence."""
    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    quote = models.OneToOneField(PaymentBridgeQuote, on_delete=models.PROTECT, related_name='transfer')
    funding_mode = models.CharField(max_length=24, default='wallet', choices=[
        ('wallet', 'Wallet signature'), ('infinia', 'Infinia payout'),
    ])
    status = models.CharField(max_length=24, default='prepared', choices=[
        ('prepared', 'Awaiting authorization'), ('submitted', 'Source submitted'),
        ('bridging', 'Bridging'), ('delivered', 'Delivered on chain'),
        ('refunded', 'Refunded'), ('failed', 'Source failed'),
        ('expired', 'Authorization expired'), ('needs_review', 'Needs review'),
    ])
    deposit_address = models.CharField(max_length=42, unique=True)
    amount_out_min = models.CharField(max_length=78)
    amount_out = models.CharField(max_length=78)
    deadline = models.BigIntegerField()
    calls = models.JSONField(default=list)
    binding = models.JSONField(default=dict)
    source_tx_hash = models.CharField(max_length=66, blank=True)
    destination_tx_hash = models.CharField(max_length=66, blank=True)
    batch = models.OneToOneField('blockchain.SponsoredBatch', on_delete=models.PROTECT, null=True, blank=True)
    provider_credit = models.OneToOneField('LedgerEntry', on_delete=models.PROTECT, null=True, blank=True, related_name='bridge_transfer')
    # Source sponsorship. Persist signed bytes before broadcasting;
    # a worker can re-broadcast the SAME transaction after an ambiguous result.
    signed_raw_tx = models.TextField(blank=True)
    sponsor_address = models.CharField(max_length=42, blank=True)
    sponsor_nonce = models.BigIntegerField(null=True, blank=True)
    actual_out_units = models.CharField(max_length=78, blank=True)
    failure_code = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['sponsor_address', 'sponsor_nonce'],
            condition=Q(sponsor_nonce__isnull=False), name='payment_bridge_polygon_nonce_uniq',
        )]
        indexes = [models.Index(fields=['status', 'updated_at'], name='pay_bridge_status_idx')]


class MoneyOperation(models.Model):
    TYPE_CHOICES = [
        ('deposit', 'Deposit'),
        ('payin', 'Pay-in'),
        ('payout', 'Payout'),
        ('internal_transfer', 'Internal transfer'),
        ('conversion', 'Conversion'),
        ('refund', 'Refund'),
        ('reversal', 'Reversal'),
    ]
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('submitted', 'Submitted'),
        ('processing', 'Processing'),
        ('settling', 'Settling'),
        ('succeeded', 'Succeeded'),
        ('failed', 'Failed'),
        ('reversed', 'Reversed'),
        ('needs_review', 'Needs review'),
        ('unknown', 'Unknown'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    money_flow = models.ForeignKey(
        MoneyFlow, on_delete=models.PROTECT, null=True, blank=True, related_name='operations'
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    operation_type = models.CharField(max_length=30, choices=TYPE_CHOICES)
    source_account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='outgoing_operations',
    )
    destination_account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='incoming_operations',
    )
    external_destination = models.JSONField(default=dict, blank=True)
    provider_operation_id = models.CharField(max_length=160, null=True, blank=True)
    idempotency_key = models.CharField(max_length=160)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='created')
    provider_status = models.CharField(max_length=80, blank=True, default='')
    source_asset = models.CharField(max_length=24)
    source_amount = models.DecimalField(max_digits=38, decimal_places=18)
    target_asset = models.CharField(max_length=24, blank=True, default='')
    target_amount = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    provider_fee = models.DecimalField(max_digits=38, decimal_places=18, default=0)
    fee_asset = models.CharField(max_length=24, blank=True, default='')
    failure_code = models.CharField(max_length=100, blank=True, default='')
    failure_detail = models.TextField(blank=True, default='')
    provider_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'idempotency_key'],
                name='payment_operation_idempotency_uniq',
            ),
            models.UniqueConstraint(
                fields=['provider', 'provider_operation_id'],
                condition=Q(provider_operation_id__isnull=False) & ~Q(provider_operation_id=''),
                name='payment_operation_provider_id_uniq',
            ),
        ]
        indexes = [
            models.Index(fields=['provider', 'status']),
            models.Index(fields=['money_flow', 'created_at']),
        ]


class LedgerEntry(models.Model):
    DIRECTION_CHOICES = [('credit', 'Credit'), ('debit', 'Debit')]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    provider = models.CharField(max_length=20, choices=Provider.choices)
    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name='ledger_entries'
    )
    operation = models.ForeignKey(
        MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries'
    )
    provider_entry_id = models.CharField(max_length=160)
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    asset = models.CharField(max_length=24)
    amount = models.DecimalField(max_digits=38, decimal_places=18)
    balance_after = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    occurred_at = models.DateTimeField()
    provider_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['occurred_at', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'provider_entry_id'],
                name='payment_ledger_provider_entry_uniq',
            )
        ]
        indexes = [models.Index(fields=['financial_account', '-occurred_at'])]


class ProviderWebhookEvent(models.Model):
    STATUS_CHOICES = [
        ('received', 'Received'),
        ('processing', 'Processing'),
        ('processed', 'Processed'),
        ('failed', 'Failed'),
        ('ignored', 'Ignored'),
    ]

    provider = models.CharField(max_length=20, choices=Provider.choices)
    event_id = models.CharField(max_length=160)
    event_type = models.CharField(max_length=160, blank=True, default='')
    raw_body = models.TextField(blank=True, default='')
    payload = models.JSONField(default=dict, blank=True)
    signature = models.CharField(max_length=512, blank=True, default='')
    event_timestamp = models.CharField(max_length=100, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='received')
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default='')
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-received_at']
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'event_id'], name='payment_webhook_provider_event_uniq'
            )
        ]
        indexes = [
            models.Index(fields=['provider', 'status', 'received_at']),
            models.Index(fields=['event_type', 'received_at']),
        ]


class EligibilityPolicy(models.Model):
    SCOPE_CHOICES = [
        ('account_opening', 'Account opening'),
        ('funding_instruction', 'Funding instruction'),
        ('deposit', 'Deposit'),
        ('payin', 'Pay-in'),
        ('payout', 'Payout'),
        ('conversion', 'Conversion'),
    ]
    DECISION_CHOICES = [
        ('allow', 'Allow'),
        ('block', 'Block'),
        ('review', 'Manual review'),
    ]

    provider = models.CharField(max_length=20, choices=Provider.choices)
    scope = models.CharField(max_length=40, choices=SCOPE_CHOICES)
    version = models.PositiveIntegerField()
    is_active = models.BooleanField(default=False)
    default_decision = models.CharField(
        max_length=10, choices=DECISION_CHOICES, default='block'
    )
    default_reason_code = models.CharField(max_length=100, default='no_matching_eligibility_rule')
    description = models.TextField(blank=True, default='')
    effective_from = models.DateTimeField()
    effective_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'scope', 'version'],
                name='payment_eligibility_policy_version_uniq',
            ),
            models.UniqueConstraint(
                fields=['provider', 'scope'],
                condition=Q(is_active=True),
                name='payment_eligibility_one_active_policy_uniq',
            ),
        ]
        ordering = ['provider', 'scope', '-version']


class EligibilityRule(models.Model):
    """First matching rule wins; empty selector lists mean any value."""

    policy = models.ForeignKey(
        EligibilityPolicy, on_delete=models.CASCADE, related_name='rules'
    )
    priority = models.PositiveIntegerField()
    decision = models.CharField(max_length=10, choices=EligibilityPolicy.DECISION_CHOICES)
    reason_code = models.CharField(max_length=100)
    message = models.TextField(blank=True, default='')
    nationalities = models.JSONField(default=list, blank=True)
    residence_countries = models.JSONField(default=list, blank=True)
    account_countries = models.JSONField(default=list, blank=True)
    document_types = models.JSONField(default=list, blank=True)
    document_issuing_countries = models.JSONField(default=list, blank=True)
    destination_countries = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['policy', 'priority'], name='payment_eligibility_rule_priority_uniq'
            )
        ]
        ordering = ['priority', 'id']


class EligibilityDecision(models.Model):
    """Audit record containing the exact policy version and evaluated context."""

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey(
        'users.Account', on_delete=models.PROTECT, related_name='payment_eligibility_decisions'
    )
    policy = models.ForeignKey(
        EligibilityPolicy, on_delete=models.PROTECT, related_name='decisions'
    )
    matched_rule = models.ForeignKey(
        EligibilityRule,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='decisions',
    )
    money_flow = models.ForeignKey(
        MoneyFlow, on_delete=models.PROTECT, null=True, blank=True, related_name='eligibility_decisions'
    )
    decision = models.CharField(max_length=10, choices=EligibilityPolicy.DECISION_CHOICES)
    reason_code = models.CharField(max_length=100)
    policy_version = models.PositiveIntegerField()
    rule_snapshot = models.JSONField(default=dict, blank=True)
    context = models.JSONField(default=dict)
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-decided_at']
        indexes = [
            models.Index(fields=['confio_account', '-decided_at']),
            models.Index(fields=['decision', '-decided_at']),
        ]


class InfiniaJourney(models.Model):
    """Owner-authorized provider legs; a child success never completes the journey."""
    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    money_flow = models.OneToOneField(MoneyFlow, on_delete=models.PROTECT, related_name='infinia_journey')
    request_id = models.UUIDField()
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT)
    direction = models.CharField(max_length=16, choices=[('to_bank', 'To bank'), ('to_wallet', 'To wallet')])
    stage = models.CharField(max_length=32, default='awaiting_credit')
    local_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='+')
    crypto_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='+')
    funding_credit = models.OneToOneField('LedgerEntry', on_delete=models.PROTECT, null=True, blank=True, related_name='funded_journey')
    bridge = models.OneToOneField(PaymentBridgeTransfer, on_delete=models.PROTECT, null=True, blank=True, related_name='infinia_journey')
    minimum_fx_output = models.DecimalField(max_digits=38, decimal_places=18)
    minimum_wallet_output = models.DecimalField(max_digits=38, decimal_places=18, null=True, blank=True)
    destination_snapshot = models.JSONField(default=dict)
    wallet_address = models.CharField(max_length=42)
    wallet_arrival_units = models.CharField(max_length=78, blank=True)
    wallet_arrival_tx_hash = models.CharField(max_length=66, blank=True)
    wallet_conversion = models.OneToOneField('conversion.Conversion', null=True, blank=True,
        on_delete=models.PROTECT, related_name='local_transfer_journey')
    fx_quote = models.JSONField(default=dict)
    fx_operation = models.OneToOneField(MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    payout_operation = models.OneToOneField(MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    failure_code = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['confio_account', 'request_id'], name='infinia_journey_request_uniq')]
        indexes = [models.Index(fields=['stage', 'updated_at'], name='infinia_journey_stage_idx')]


class InfiniaMaintenanceState(models.Model):
    account = models.OneToOneField(FinancialAccount, on_delete=models.PROTECT)
    next_period = models.DateField()
    enabled = models.BooleanField(default=True)
    monthly_usd = models.DecimalField(max_digits=12, decimal_places=6)


class InfiniaMaintenanceCharge(models.Model):
    account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT)
    period = models.DateField()
    amount_usd = models.DecimalField(max_digits=12, decimal_places=6)
    reserved_flow = models.ForeignKey(MoneyFlow, null=True, blank=True, on_delete=models.PROTECT)
    collected_tx_hash = models.CharField(max_length=66, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'period'], name='infinia_maintenance_month_uniq')]


class InfiniaFeeDebt(models.Model):
    """Unpaid portion of a settled deposit invoice, carried once to another flow."""
    source_flow = models.OneToOneField(MoneyFlow, on_delete=models.PROTECT, related_name='infinia_fee_debt')
    amount_usd = models.DecimalField(max_digits=36, decimal_places=18)
    reserved_flow = models.ForeignKey(MoneyFlow, null=True, blank=True, on_delete=models.PROTECT, related_name='reserved_infinia_debts')
    settled_tx_hash = models.CharField(max_length=66, blank=True)


class AutomaticPayin(models.Model):
    """Durable, once-per-credit work; old ledger history is never auto-enqueued.

    A personal account's pay-in waits in ``awaiting_face`` until its person
    passes Confío Face (docs/plans/infinia-payin-face-hold.md); unconfirmed
    for 24 hours it is returned to the payer (``returning`` → ``returned`` or
    ``return_failed``).
    """
    entry = models.OneToOneField(LedgerEntry, on_delete=models.PROTECT, related_name='automatic_payin')
    status = models.CharField(max_length=20, default='pending', choices=[
        ('pending', 'Pending'), ('started', 'Started'), ('review', 'Review'),
        ('awaiting_face', 'Awaiting Confío Face'), ('returning', 'Returning to payer'),
        ('returned', 'Returned to payer'), ('return_failed', 'Return failed')])
    reason = models.CharField(max_length=100, blank=True)
    awaiting_since = models.DateTimeField(null=True, blank=True)
    # Durable consent: once the person's face released it, a slow conversion
    # never re-holds it and the 24h return no longer applies.
    released_at = models.DateTimeField(null=True, blank=True)
    return_method = models.CharField(max_length=20, blank=True)  # provider_refund | payout
    return_idempotency_key = models.CharField(max_length=128, blank=True)
    return_provider_id = models.CharField(max_length=100, blank=True)
    return_details = models.JSONField(default=dict, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class LimitIncreaseRequest(models.Model):
    """Enhanced due diligence to raise a provider's monthly limit.

    The documents live in one Didit session (proof of address + source-of-funds
    uploads). Completed submissions are automatically forwarded to Infinia;
    the new limit arrives through the provider's /limits/ endpoint and is never
    set from this row.
    """
    STATUS_CHOICES = [
        ('started', 'Verification started'),
        ('submitted', 'Submitted'),
        ('in_review', 'In review'),
        ('forwarded', 'Forwarded to provider'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('needs_more_info', 'Needs more information'),
    ]
    INCOME_CHOICES = [
        ('employed', 'Employed'),
        ('self_employed', 'Self-employed'),
        ('not_employed', 'Not employed'),
        ('business', 'Business'),
    ]
    SOURCE_CHOICES = [
        ('salary', 'Salary'),
        ('business_income', 'Business income'),
        ('savings', 'Savings'),
        ('investments', 'Investments'),
        ('family_support', 'Family support'),
        ('other', 'Other'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey(
        'users.Account', on_delete=models.PROTECT, related_name='limit_increase_requests'
    )
    provider = models.CharField(max_length=20, choices=Provider.choices, default=Provider.INFINIA)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='started')
    income_type = models.CharField(max_length=20, choices=INCOME_CHOICES)
    occupation = models.CharField(max_length=120, blank=True, default='')
    expected_monthly_usd = models.DecimalField(max_digits=20, decimal_places=2)
    source_of_funds = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    didit_session_id = models.CharField(max_length=80, unique=True, null=True, blank=True)
    didit_status = models.CharField(max_length=30, blank=True, default='')
    evidence = models.JSONField(default=dict, blank=True, help_text='Didit decision facts; never presigned media URLs.')
    provider_documents = models.JSONField(default=dict, blank=True, help_text='Provider document IDs after forwarding.')
    forwarded_at = models.DateTimeField(null=True, blank=True)
    reviewer_note = models.TextField(blank=True, default='', help_text='Internal only.')
    user_message = models.CharField(max_length=255, blank=True, default='', help_text='Shown to the user in the app.')
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['confio_account'],
                condition=Q(status__in=['started', 'submitted', 'in_review']),
                name='limit_increase_one_open_uniq',
            )
        ]
        indexes = [models.Index(fields=['status', 'created_at'], name='limit_increase_status_idx')]


class CobreJourney(models.Model):
    """Owner-authorized provider legs; a child success never completes the journey."""
    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    money_flow = models.OneToOneField(MoneyFlow, on_delete=models.PROTECT, related_name='cobre_journey')
    request_id = models.UUIDField()
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT)
    direction = models.CharField(max_length=16, choices=[('to_bank', 'To bank'), ('to_wallet', 'To wallet')])
    stage = models.CharField(max_length=32, default='awaiting_credit')
    local_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='+')
    crypto_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='+')
    copco_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name='+')
    ramp_operation = models.OneToOneField(MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    funding_credit = models.OneToOneField('LedgerEntry', on_delete=models.PROTECT, null=True, blank=True, related_name='cobre_funded_journey')
    bridge = models.OneToOneField(PaymentBridgeTransfer, on_delete=models.PROTECT, null=True, blank=True, related_name='cobre_journey')
    minimum_fx_output = models.DecimalField(max_digits=38, decimal_places=18)
    destination_snapshot = models.JSONField(default=dict)
    wallet_address = models.CharField(max_length=42)
    wallet_arrival_units = models.CharField(max_length=78, blank=True)
    wallet_arrival_tx_hash = models.CharField(max_length=66, blank=True)
    fx_quote = models.JSONField(default=dict)
    fx_operation = models.OneToOneField(MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    payout_operation = models.OneToOneField(MoneyOperation, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    failure_code = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['confio_account', 'request_id'], name='cobre_journey_request_uniq')]
        indexes = [models.Index(fields=['stage', 'updated_at'], name='cobre_journey_stage_idx')]


class BrebAppAttestKey(models.Model):
    key_id = models.CharField(max_length=44, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    public_key = models.TextField()
    receipt = models.BinaryField()
    counter = models.PositiveBigIntegerField(default=0)
    revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class BrebLocationCheck(models.Model):
    """Compliance record of every Bre-B location verification: when, from which
    IP/country, the device reading and the result. Never the device tokens."""
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    platform = models.CharField(max_length=8, blank=True)
    passed = models.BooleanField()
    reason = models.CharField(max_length=160, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    ip_country = models.CharField(max_length=2, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    accuracy_m = models.FloatField(null=True, blank=True)
    reading_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['confio_account', '-created_at'])]


class AccountActivation(models.Model):
    """One opening entitlement per owner/country/currency, shared by all rails."""
    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT)
    country = models.CharField(max_length=3)
    asset = models.CharField(max_length=12)
    method_id = models.CharField(max_length=40)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default='10.00')
    status = models.CharField(max_length=24, default='provisioning', choices=[
        ('provisioning', 'Opening account'), ('awaiting_payment', 'Account ready, payment due'),
        ('payment_pending', 'Payment pending'), ('active', 'Active'),
        ('legacy', 'Existing account'), ('failed', 'Opening failed'),
    ])
    payment = models.OneToOneField('send.SendTransaction', null=True, blank=True,
                                  on_delete=models.PROTECT, related_name='account_activation')
    collector_address = models.CharField(max_length=42, blank=True, default='')
    settlement_token_address = models.CharField(max_length=42, blank=True, default='')
    chain_id = models.PositiveIntegerField(default=56)
    accepted_at = models.DateTimeField(null=True, blank=True)
    attempt = models.PositiveIntegerField(default=0)
    opening_failures = models.PositiveIntegerField(default=0)
    opening_error = models.CharField(max_length=40, blank=True, default='')
    next_opening_retry_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['confio_account', 'country', 'asset'],
                                               name='activation_owner_country_asset_uniq')]


class InfiniaPayoutEstimateBinding(models.Model):
    """Old-app routing context only; executable prices are always refreshed."""
    confio_account = models.ForeignKey('users.Account', on_delete=models.CASCADE)
    funding_instruction = models.ForeignKey(FundingInstruction, on_delete=models.CASCADE)
    amount_units = models.CharField(max_length=78)
    destination = models.ForeignKey(PayoutDestination, on_delete=models.CASCADE)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['confio_account', 'funding_instruction', 'amount_units'],
            name='infinia_payout_estimate_binding_uniq')]


class AgendaEntry(models.Model):
    """One saved payment account in the person's Agenda: theirs or someone
    else's, on one rail (see payment_accounts/agenda.py). Provider-neutral;
    `bank_info` / `payout_destination` link the legacy row it mirrors so old
    app builds keep working on those (docs/plans/agenda-design.md)."""

    OWN = 'own'
    THIRD_PARTY = 'third_party'
    RELATIONSHIP_CHOICES = [(OWN, 'Own'), (THIRD_PARTY, 'Third party')]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey('users.Account', on_delete=models.CASCADE, related_name='agenda_entries')
    rail = models.CharField(max_length=40)
    country = models.CharField(max_length=2)
    relationship = models.CharField(max_length=20, choices=RELATIONSHIP_CHOICES)
    label = models.CharField(max_length=100)
    holder_name = models.CharField(max_length=255, blank=True, default='')
    holder_id_type = models.CharField(max_length=30, blank=True, default='')
    holder_id_number = models.CharField(max_length=100, blank=True, default='')
    details = models.JSONField(default=dict)
    bank_info = models.OneToOneField('users.BankInfo', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='agenda_entry')
    payout_destination = models.OneToOneField(PayoutDestination, on_delete=models.CASCADE, null=True, blank=True,
                                              related_name='agenda_entry')
    is_default = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['confio_account', 'deleted_at'])]
        constraints = [
            models.CheckConstraint(
                check=Q(relationship__in=['own', 'third_party']), name='agenda_entry_relationship_valid'),
        ]

    def __str__(self):
        return f'{self.rail}:{self.label}'


class PolygonReturn(models.Model):
    """Dollars stranded as USDC on the person's own Polygon address, returned
    to their BSC balance by one signature the person makes (EIP-3009
    ReceiveWithAuthorization) that only Relay's receiver contract can use.
    Relay submits it and pays the Polygon gas from the USDC: no sponsor."""
    STATUSES = [
        ('quoted', 'Awaiting signature'), ('submitted', 'Signed, sent to Relay'),
        ('delivered', 'Delivered on BSC'), ('refunded', 'Refunded on Polygon'),
        ('failed', 'Failed'), ('expired', 'Expired unused'), ('needs_review', 'Needs review'),
    ]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT, related_name='polygon_returns')
    address = models.CharField(max_length=42, db_index=True)
    # sweep: the silent Home return of stranded USDC. bridge: the signature
    # leg of a PaymentBridgeTransfer (provider journeys, Polygon -> wallet).
    purpose = models.CharField(max_length=10, default='sweep', choices=[('sweep', 'Home sweep'), ('bridge', 'Bridge')])
    status = models.CharField(max_length=20, choices=STATUSES, default='quoted', db_index=True)
    amount_units = models.CharField(max_length=78)          # USDC, 6 decimals
    amount_out = models.CharField(max_length=78)            # USDT expected, 18 decimals
    amount_out_min = models.CharField(max_length=78)
    request_id = models.CharField(max_length=66, unique=True)
    receiver = models.CharField(max_length=42)              # Relay contract allowed to use the signature
    nonce = models.CharField(max_length=66)
    valid_before = models.BigIntegerField()
    post_body = models.JSONField(default=dict)
    signature = models.CharField(max_length=132, blank=True, default='')
    post_attempted = models.BooleanField(default=False)
    post_accepted = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(null=True, blank=True)
    source_tx_hash = models.CharField(max_length=66, blank=True, default='')
    destination_tx_hash = models.CharField(max_length=66, blank=True, default='')
    actual_out_units = models.CharField(max_length=78, blank=True, default='')
    failure_code = models.CharField(max_length=60, blank=True, default='')
    alerted = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['confio_account', 'status'])]

    def __str__(self):
        return f'PolygonReturn {self.internal_id} {self.status}'


class PaymentIntent(models.Model):
    """One prepared payment the owner may review and sign (payment_intents.py).

    Preparing one moves no money: it is the server's record of what a payment
    card and its signing sheet show. Every displayed fact is read from this
    row, never from assistant text, and `display_hash` binds what was shown to
    what is signed. Money moves only through the bridge the owner signs and
    the journey that carries this row's `request_id`.
    """
    CREATED_BY = [('assistant', 'Assistant'), ('scan', 'Scan'), ('share', 'Share'), ('paste', 'Paste'),
                  ('contact', 'Picked from the phone contacts')]
    SOURCES = [('pasted_code', 'Pasted code'), ('shared_qr', 'Shared QR'), ('scanned_qr', 'Scanned QR'),
               ('owner_words', 'Details in the owner\'s own words'), ('form', 'Details typed in the app'),
               ('saved_payee', 'A saved recipient'),
               ('agent_checkout', 'A checkout the owner finished in the assistant browser'),
               # Server-only: a phone contact the owner picked from a contact card in the chat.
               ('contact_pick', 'A contact the owner picked in the chat')]
    # How far the rail vouches for who is paid (payment_intents.LEVELS and the rails).
    PAYEE_LEVELS = [('holder_verified', 'Registered holder, verified by the bank lookup'),
                    ('confio_account', 'A Confío account'),
                    ('provider_named', 'Holder named by the paying provider from the code'),
                    ('institution_charge', 'Charge and receiver signed by a known payment institution'),
                    ('institution_amount', 'Charge signed by a known payment institution, name from the code'),
                    ('signed_charge', 'Charge and receiver signed by the site of the charge'),
                    ('signed_amount', 'Charge signed by the site of the charge, name from the code'),
                    ('saved_payee', 'A recipient in the owner\'s own agenda'),
                    ('store_checkout', 'A store order\'s account read off the store\'s own checkout, no lookup'),
                    ('self_reported', 'Name from the code, unverified'),
                    ('unverified', 'Identifier as given, no holder lookup')]
    # What kind of payment it is, whoever carries it: an exact local amount
    # (a charge), a dollar amount sent to a local key or account, a provider
    # order, or a send to another Confío account. `provider` says who carries it.
    FAMILIES = [('local_charge', 'Exact local charge'), ('local_transfer', 'Dollar transfer to a local account'),
                ('ramp_order', 'Provider order'), ('confio_send', 'Confío send')]
    STATES = [('quoted', 'Quoted'), ('awaiting_signature', 'Awaiting signature'), ('submitted', 'Submitted'),
              ('cancelled', 'Cancelled'), ('expired', 'Expired')]
    OUTCOMES = [('', 'Open'), ('paid', 'Paid'), ('refunded', 'Refunded'), ('failed', 'Failed')]

    internal_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    confio_account = models.ForeignKey('users.Account', on_delete=models.PROTECT, related_name='payment_intents')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_by = models.CharField(max_length=12, choices=CREATED_BY)
    source = models.CharField(max_length=16, choices=SOURCES)
    rail_method_id = models.CharField(max_length=32)
    family = models.CharField(max_length=20, choices=FAMILIES, default='local_charge')
    # The provider the card was priced with (intent_rails.provider_for): the
    # rail is what the person pays with, the provider is who carries it, and
    # the same rail can move to another provider by configuration.
    provider = models.CharField(max_length=32, default='', blank=True)
    # Infinia rails only: the recipient the journey pays.
    destination = models.ForeignKey(PayoutDestination, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+')
    # What the rail needs again at confirmation (never shown as such): the
    # code, the recipient's details, the Confío recipient. Read only by the rail.
    params = models.JSONField(default=dict, blank=True)
    # The order or send this intent became, for rails without a journey
    # (ramps.RampTransaction internal id, send.SendTransaction id).
    order_ref = models.CharField(max_length=64, blank=True, default='', db_index=True)
    # The bridge quote and the journey of this payment carry this id.
    request_id = models.UUIDField(default=uuid.uuid4, editable=False)
    payee_name = models.CharField(max_length=140)
    payee_level = models.CharField(max_length=24, choices=PAYEE_LEVELS)
    # The identifier being paid, as shown (a key, a masked account, phone and bank).
    payee_account = models.CharField(max_length=140, blank=True, default='')
    payee_document = models.CharField(max_length=32, blank=True, default='')
    institution = models.CharField(max_length=140, blank=True, default='')
    # exact: the payee receives exactly amount_local (a charge). Otherwise the
    # dollars are fixed, amount_local is what should arrive and minimum_local
    # the least the owner authorizes.
    amount_exact = models.BooleanField(default=True)
    amount_local = models.DecimalField(max_digits=18, decimal_places=2)
    minimum_local = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=8)
    total_usd = models.DecimalField(max_digits=18, decimal_places=2)
    fee_usd = models.DecimalField(max_digits=18, decimal_places=2)
    estimated_return_usd = models.DecimalField(max_digits=18, decimal_places=2)
    rate = models.DecimalField(max_digits=18, decimal_places=4)
    charge_expires_at = models.DateTimeField(null=True, blank=True)
    # Last moment these figures may be confirmed; a later confirmation needs a new quote.
    expires_at = models.DateTimeField()
    display_hash = models.CharField(max_length=64)
    state = models.CharField(max_length=20, choices=STATES, default='quoted', db_index=True)
    state_reason = models.CharField(max_length=40, blank=True, default='')
    # Written once, when the journey is first seen finished (analytics; the card reads the journey).
    outcome = models.CharField(max_length=10, choices=OUTCOMES, blank=True, default='')
    bridge = models.OneToOneField(PaymentBridgeTransfer, on_delete=models.PROTECT, null=True, blank=True,
                                  related_name='payment_intent')
    # inbox.SupportMessage pk of the assistant message that shows the card.
    message_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    supersedes = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        from django.conf import settings
        if self._state.adding and getattr(settings, 'FIO_LOCAL_KEYS', False):
            from .chat_recipient import guard
            guard(self)
        return super().save(*args, **kwargs)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['confio_account', 'request_id'],
                                               name='payment_intent_request_uniq')]
        indexes = [models.Index(fields=['confio_account', 'created_at'], name='payment_intent_owner_idx')]

    def __str__(self):
        return f'PaymentIntent {self.internal_id} {self.state}'


class PixParticipant(models.Model):
    """One institution on the Central Bank's public list of Pix participants
    (pix_participants.refresh). Used to tell which institution hosts a charge."""
    ispb = models.CharField(max_length=8, unique=True)
    cnpj = models.CharField(max_length=14, db_index=True)
    name = models.CharField(max_length=140)
    kind = models.CharField(max_length=80, blank=True, default='')
    participation = models.CharField(max_length=80, blank=True, default='')
    listed_on = models.DateField()
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField()

    def __str__(self):
        return f'{self.name} ({self.ispb})'


class PixChargeHost(models.Model):
    """A charge site reviewed by hand: one whose certificate cannot be tied to
    a participant by itself (a foreign parent company, a sponsor that hosts
    another institution's charges). Staff add it after checking the site."""
    host = models.CharField(max_length=253, unique=True)
    participant = models.ForeignKey(PixParticipant, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    institution_name = models.CharField(max_length=140, blank=True, default='')
    note = models.CharField(max_length=255, blank=True, default='')
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.host = (self.host or '').lower().strip().strip('.')
        super().save(*args, **kwargs)

    def __str__(self):
        return self.host
