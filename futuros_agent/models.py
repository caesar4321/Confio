"""Futuros for agents (docs/designs/futuros-agent-account.md): the member's
ConfioHyperAccount on HyperEVM, the owner-signed Grant/Revoke the server
carries, each round trip (one open per pull, 0.9% out and in), and the
durable record of every HyperEVM transaction Confío's relayer sends."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class HyperEvmTx(models.Model):
    """One HyperEVM transaction from Confío's relayer (hyperevm.send). Written with its signed hash BEFORE the
    broadcast; resolved from the chain (hyperevm.resolve)."""
    STATUSES = [('signed', 'Signed, broadcast unknown'), ('sent', 'Sent'), ('confirmed', 'Confirmed'),
                ('reverted', 'Reverted'), ('dropped', 'Dropped (nonce passed)')]
    LIVE_STATUSES = ('signed', 'sent', 'confirmed')

    kind = models.CharField(max_length=32)
    source_id = models.CharField(max_length=80)
    role = models.CharField(max_length=10, default='relayer')
    to_address = models.CharField(max_length=42)
    calldata = models.TextField()
    value_wei = models.CharField(max_length=80, default='0')
    signed_tx_hash = models.CharField(max_length=66, unique=True)
    sender = models.CharField(max_length=42)
    nonce = models.BigIntegerField(null=True, blank=True)
    gas_limit = models.BigIntegerField()
    max_fee_wei = models.CharField(max_length=80)
    status = models.CharField(max_length=10, choices=STATUSES, default='signed')
    block_number = models.BigIntegerField(null=True, blank=True)
    logs = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind', 'source_id'],
                                               condition=Q(status__in=('signed', 'sent', 'confirmed')),
                                               name='hyperevm_one_live_tx_per_source')]
        indexes = [models.Index(fields=['status', 'updated_at'], name='hyperevm_tx_status_idx')]


class FuturosAgentAccount(models.Model):
    """A member's ConfioHyperAccount: owner = their personal wallet, home = their Cuenta inteligente."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    owner = models.CharField(max_length=42)
    home = models.CharField(max_length=42)
    factory = models.CharField(max_length=42)
    address = models.CharField(max_length=42)
    create_tx = models.ForeignKey(HyperEvmTx, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    deployed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['factory', 'owner', 'home'], name='futuros_agent_one_account'),
                       models.UniqueConstraint(fields=['address'], name='futuros_agent_address_uniq')]


class FuturosAgentSignature(models.Model):
    """A Grant or a Revoke the server prepared for the owner to sign (EIP-712, the Hyper account's domain), then
    carries to the chain. The typed data is the server's; the app only signs it."""
    KINDS = [('grant', 'Grant'), ('revoke', 'Revoke')]
    STATES = [('prepared', 'Prepared'), ('sent', 'Sent'), ('done', 'Confirmed'), ('failed', 'Failed'),
              ('expired', 'Expired')]

    internal_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    account = models.ForeignKey(FuturosAgentAccount, on_delete=models.PROTECT, related_name='signatures')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', db_index=False)
    kind = models.CharField(max_length=6, choices=KINDS)
    key = models.CharField(max_length=42)
    terms = models.JSONField(default=dict)   # maxLeverage, maxMargin, assets (grant)
    nonce = models.CharField(max_length=80)
    deadline = models.BigIntegerField()
    signature = models.CharField(max_length=140, blank=True, default='')
    state = models.CharField(max_length=8, choices=STATES, default='prepared')
    tx = models.ForeignKey(HyperEvmTx, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    error_code = models.CharField(max_length=60, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'created_at'], name='futuros_agent_sig_user_idx')]


class FuturosRound(models.Model):
    """One round trip: a fresh Card pull (0.9% exit) → Relay → the Hyper account on HyperCore → one open (the
    bot's signed instruction) → its close → sweep → sendHome → USDT on the Cuenta inteligente, which the
    existing convertUsdt sweep re-enters (0.9% entry). Moves only on observed facts (flow.reconcile)."""
    STATES = [
        ('pulling', 'Card pull and Relay deposit sent'),
        ('bridging', 'Pulled; Relay crediting HyperCore'),
        ('funded', 'Credited on HyperCore'),
        ('opening', 'Open sent'),
        ('open', 'Position open'),
        ('unfilled', 'The IOC did not fill'),
        ('closing', 'Close sent'),
        ('flat', 'No position left'),
        ('sweeping', 'Moving the money to HyperEVM'),
        ('returning', 'sendHome sent'),
        ('done', 'Back home'),
        ('failed', 'Nothing moved'),
        ('attention', 'Needs ops'),
    ]
    LIVE = ('pulling', 'bridging', 'funded', 'opening', 'open', 'unfilled', 'closing', 'flat', 'sweeping',
            'returning', 'attention')

    internal_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    account = models.ForeignKey(FuturosAgentAccount, on_delete=models.PROTECT, related_name='rounds')
    agent_key = models.ForeignKey('agent_api.AgentApiKey', on_delete=models.PROTECT, related_name='futuros_rounds')
    client_order_id = models.CharField(max_length=36)
    request_id = models.CharField(max_length=40)
    state = models.CharField(max_length=10, choices=STATES, default='pulling')
    error_code = models.CharField(max_length=60, blank=True, default='')
    # The open's money, BSC USDT wei (18 decimals), net of the 0.9% exit the Card pull charges.
    margin_usdt_wei = models.CharField(max_length=80)
    asset = models.PositiveIntegerField()
    open_instruction = models.JSONField(default=dict)
    open_signature = models.CharField(max_length=140)
    # Who signed the Open / the Close ('' = the round's API key; the owner from the app).
    open_signer = models.CharField(max_length=42, blank=True, default='')
    close_signer = models.CharField(max_length=42, blank=True, default='')
    close_instruction = models.JSONField(default=dict, blank=True)
    close_signature = models.CharField(max_length=140, blank=True, default='')
    relay_out = models.JSONField(default=dict, blank=True)    # order id, request id, minimum, the order itself
    relay_home = models.JSONField(default=dict, blank=True)
    pull_tx = models.ForeignKey('smart_account.SmartAccountRelayTx', on_delete=models.PROTECT, null=True,
                                blank=True, related_name='+')
    open_tx = models.ForeignKey(HyperEvmTx, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    close_tx = models.ForeignKey(HyperEvmTx, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    home_tx = models.ForeignKey(HyperEvmTx, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    sweeps = models.PositiveSmallIntegerField(default=0)
    credited_usd6 = models.BigIntegerField(null=True, blank=True)
    returned_usdc6 = models.BigIntegerField(null=True, blank=True)
    facts = models.JSONField(default=dict, blank=True)        # what the reconciler read, with times
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'client_order_id'], name='futuros_round_client_id_uniq'),
            # One open per round trip, enforced by the contract; one live round per account here too.
            models.UniqueConstraint(fields=['account'], condition=~Q(state__in=('done', 'failed')),
                                    name='futuros_one_live_round_per_account'),
        ]
        indexes = [models.Index(fields=['state', 'updated_at'], name='futuros_round_state_idx')]
