"""
BSC invoice payment flow — via ConfioPayContract (Phase 2 of the cUSD
phase-out; presale/send bsc_flow shape).

Design (Julian, 2026-07-31, superseding the 07-30 contract-less batch):
fees sit IN each contract. A payment is one sponsored 7702 batch, atomic
under ConfioBatchDelegate.execute():

    [ token.approve(payContract, gross),
      payContract.pay(invoiceId, token, gross, merchant) ]

The CONTRACT computes fee = ceil(gross * 0.9%) (same ceiling-division
semantics as the Algorand builder and payment_fee_wei below), sends
net = gross − fee to the merchant, accrues the fee in itself per token
(owner Safe collects), and replay-guards the invoiceId on-chain.

Two charge denominations (2026-08-01, ChargeScreen migration off Algorand):

  DOLLAR invoice (token_type CUSD_PLUS; legacy CUSD rows still settle here)
      `token` follows the PAYER's converted Confío-dollar balance: cUSD+
      shares or universal cUSD. Raw USDT is transient input to the mandatory
      conversion perimeter, not a live Pay funding rail.
  CONFIO invoice (token_type CONFIO)
      the re-issued BEP-20 moves directly, and `amount` is a token COUNT,
      not USD. Same 0.9% fee and the same on-chain invoice guard.

Merchant token rule: the merchant receives the same token the payer spent,
EXCEPT that an Ondo-ineligible merchant is never handed cUSD+.

The v1 rule allowed it, reasoning that holding cUSD+ is compliant
secondary-market acquisition (only MINTING is geo-gated) and that the
merchant's own screen shows and redeems vault balances. The second half was
false: for an ineligible holder the home screen renders only the USDT figure
and drops the vault balance, so a real payment landed as an invisible
position its owner could not operate. Product decision 2026-08-02: an
ineligible merchant should not receive or handle cUSD+ at all.

The MERCHANT's geo decides the destination token; the payer is always
carried there, never refused. When an ineligible merchant cannot hold cUSD+
the Pay contract atomically unwraps the net shares to universal cUSD. The
EIP-712 names `redeemToUsdt`/`minUsdtOut` remain for wire compatibility, but
the current contract route is sponsor-authorized cUSD+ -> cUSD and does not
cross or charge the USDT perimeter.
"""
import json
import logging
import time
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

WAD = 10 ** 18
FEE_BPS = 90
BPS = 10_000

# Ondo's Instant Manager refuses redemptions under $1, so a conversion for an
# ineligible merchant converts at least this much and leaves the change with
# the payer as USDT.
ONDO_MIN_REDEEM_WEI = 10 ** 18
# Aim above the gap: the double flooring in redeemToUsdt makes an exact
# target land short. Mirrors presale/bsc_flow.
REDEEM_BUFFER_BPS = 50
REDEEM_TARGET_FLOOR_WEI = 105 * 10 ** 16  # $1.05 at Ondo's $1.00 floor
# The predicted redeem output is a prediction: pPlus only rises, but the chain
# floors twice, so minOut sits just under it. Mirrors send/bsc_flow.
REDEEM_SLIPPAGE_BPS = 50


def _uint_word(v: int) -> str:
    return format(int(v), 'x').rjust(64, '0')


def _addr_word(addr: str) -> str:
    return addr.lower().replace('0x', '').rjust(64, '0')


def _vault_address() -> str:
    return (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower()


def _cusd_address() -> str:
    return (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()


def _pay_contract() -> str:
    return (getattr(settings, 'BSC_PAY_CONTRACT_ADDRESS', '') or '').lower()


def _confio_token_address() -> str:
    return (getattr(settings, 'BSC_CONFIO_TOKEN_ADDRESS', '') or '').lower()


# Invoice token_type → what the BSC rail settles. 'CUSD' is the legacy
# dollar wire value; it means the same thing as CUSD_PLUS here — the DOLLAR,
# whose on-chain token the payer's funding source decides. Since the rail is
# pinned at creation, a CUSD invoice is always ALGORAND and cannot reach this
# module; 'CUSD' stays in the tuple only so a hand-edited row is settled
# correctly rather than mispriced.
DOLLAR_INVOICE_TOKENS = ('CUSD', 'CUSD_PLUS')


def invoice_id_bytes32(internal_id: str) -> str:
    """Deterministic bytes32 replay key for an invoice (uniform width;
    the contract keys paymentDone on it plus the payment terms)."""
    from eth_utils import keccak
    return '0x' + keccak(text=internal_id).hex()


def payment_fee_wei(gross_wei: int) -> int:
    """0.9% ceiling division — wei mirror of the Algorand builder's
    (amount*90 + 9999) // 10000 (payment_transaction_builder.py)."""
    return (gross_wei * FEE_BPS + BPS - 1) // BPS


# ── Server-signed payment authorization (audit 2026-07-31 P1) ─────────────
# The contract's invoice guard is GLOBAL on invoiceId and can only be
# consumed with the backend's EIP-712 signature over the exact terms — so a
# griefer can't brick an invoice and two honest payers can't both settle it.
# The backend signer is the sponsor KMS key (also the deployed
# paymentSigner); rotate on-chain via setPaymentSigner if the key changes.
from eth_utils import keccak, to_checksum_address  # noqa: E402
from eth_abi import encode as _abi_encode, decode as _abi_decode  # noqa: E402

# The DEPLOYED contract decides which of these is correct, so the backend must
# not switch until the new one is live. BSC_PAY_CONTRACT_V4 is the flag that
# flips both together; signing v4 against the v3 contract reverts every
# payment with "bad authorization".
_PAY_TYPEHASH_V3 = keccak(
    text='Pay(bytes32 invoiceId,address payer,address token,uint256 gross,address merchant,uint256 deadline)')
_PAY_TYPEHASH_V4 = keccak(
    text='Pay(bytes32 invoiceId,address payer,address token,uint256 gross,address merchant,bool redeemToUsdt,uint256 minUsdtOut,uint256 deadline)')


def _pay_contract_v4() -> bool:
    """Whether the DEPLOYED pay contract carries signed merchant routing.

    Flips three things together — the EIP-712 typehash, the pay() selector and
    its calldata, and the batch validator's decoder — because flipping any one
    alone signs or encodes for a contract that is not there. Must be set only
    once BSC_PAY_CONTRACT_ADDRESS points at a v4 deployment.
    """
    return bool(getattr(settings, 'BSC_PAY_CONTRACT_V4', False))
_PAY_DOMAIN_TYPEHASH = keccak(
    text='EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)')
_PAY_NAME_HASH = keccak(text='ConfioPay')
_PAY_VERSION_HASH = keccak(text='1')

# Server-signed authorization lifetime — the payer's 7702 batch must land
# before this expires (the contract reverts "authorization expired"). Wide
# enough for any realistic prepare→sign→submit; a stale one just reverts,
# and the global invoiceDone guard means it can never double-settle.
PAY_AUTH_TTL = 3600


def _pay_domain_separator(pay_contract: str, chain_id: int) -> bytes:
    return keccak(_abi_encode(
        ['bytes32', 'bytes32', 'bytes32', 'uint256', 'address'],
        [_PAY_DOMAIN_TYPEHASH, _PAY_NAME_HASH, _PAY_VERSION_HASH,
         int(chain_id), to_checksum_address(pay_contract)]))


def pay_authorization_digest(pay_contract: str, chain_id: int, invoice_id32: str,
                             payer: str, token: str, gross: int, merchant: str,
                             deadline: int, redeem_to_usdt: bool = False,
                             min_usdt_out: int = 0) -> bytes:
    """The EIP-712 digest ConfioPayContract.pay() verifies against
    paymentSigner. Recomputed byte-for-byte here and in the validator."""
    if _pay_contract_v4():
        struct_hash = keccak(_abi_encode(
            ['bytes32', 'bytes32', 'address', 'address', 'uint256', 'address',
             'bool', 'uint256', 'uint256'],
            [_PAY_TYPEHASH_V4, bytes.fromhex(invoice_id32[2:]),
             to_checksum_address(payer), to_checksum_address(token), int(gross),
             to_checksum_address(merchant), bool(redeem_to_usdt),
             int(min_usdt_out), int(deadline)]))
    else:
        struct_hash = keccak(_abi_encode(
            ['bytes32', 'bytes32', 'address', 'address', 'uint256', 'address', 'uint256'],
            [_PAY_TYPEHASH_V3, bytes.fromhex(invoice_id32[2:]),
             to_checksum_address(payer), to_checksum_address(token), int(gross),
             to_checksum_address(merchant), int(deadline)]))
    return keccak(b'\x19\x01' + _pay_domain_separator(pay_contract, chain_id) + struct_hash)


def _sign_pay_authorization(digest: bytes):
    """Sign the pay digest with the sponsor KMS key. Returns (sig_hex,
    signer_addr); signer_addr must equal the on-chain paymentSigner."""
    from blockchain.evm_kms_signer import get_bsc_sponsor_signer_from_settings
    signer = get_bsc_sponsor_signer_from_settings()
    v, r, s = signer.sign_digest(digest)  # v in {0,1}
    sig = r.to_bytes(32, 'big') + s.to_bytes(32, 'big') + bytes([27 + int(v)])
    return '0x' + sig.hex(), signer.address


def _recover_pay_signer(digest: bytes, sig_hex: str) -> str:
    from eth_account import Account
    return Account._recover_hash(digest, signature=bytes.fromhex(sig_hex[2:].lower())).lower()


def _notify_merchant_needs_app(invoice, payer_user) -> None:
    """Business registration is OWNER-only (users/schema.py guard), so the
    nudge goes to the invoice creator — in practice the owner or cashier
    who can relay it. Opening the app as the owner IS the registration.
    A personal merchant is the creator and registers by opening the app."""
    who = ('El dueño del negocio debe abrir' if invoice.merchant_business_id
           else 'Abre')
    try:
        from notifications import utils as notif_utils
        from notifications.models import NotificationType as NotifType
        notif_utils.create_notification(
            user=invoice.created_by_user,
            account=invoice.merchant_account,
            business=invoice.merchant_business,
            notification_type=NotifType.PAYMENT_RECEIVED,
            title='Un cliente quiere pagarte',
            message=(
                f'Alguien intentó pagarte con dólares digitales. {who} '
                'Confío para activar los cobros.'
            ),
            data={'transaction_type': 'payment_blocked', 'reason': 'no_bsc_address'},
        )
    except Exception:  # noqa: BLE001
        logger.exception('merchant-needs-app notification failed')


def _pays_own_business(user, merchant_business) -> bool:
    """The payer owns or works (or worked) for the merchant.

    No customer pays their own shop; a ring pools a recruited account's
    money that way. Soft-deleted records count too, so dropping the
    employee record right before paying does not help.
    """
    from users.models import Account
    from users.models_employee import BusinessEmployee
    return (Account.all_objects.filter(business=merchant_business, user=user).exists()
            or BusinessEmployee.all_objects.filter(business=merchant_business, user=user).exists())


def _merchant_kyb_verified(merchant_business) -> bool:
    from security.models import IdentityVerification
    return IdentityVerification.objects.filter(
        status='verified', risk_factors__account_type='business',
        risk_factors__business_id=str(merchant_business.id)).exists()


def _personal_merchant(invoice):
    """The person charging, or None when a business is the merchant."""
    if invoice is None or invoice.merchant_business_id:
        return None
    return getattr(invoice.merchant_account, 'user', None)


def _payment_face_terms(user, invoice) -> dict:
    """What decides a light or full Confío Face for a payment, as for a send
    (send/bsc_flow._send_face_terms): its dollar value, and whether it is a
    routing hop — into a business the payer owns or works for (a business
    may pay on without this face), or the payer charging themself."""
    from security.face_step_up import dollar_amount
    merchant_business = invoice.merchant_business
    if merchant_business is not None:
        cash_out = _pays_own_business(user, merchant_business)
    else:
        merchant_user = _personal_merchant(invoice)
        cash_out = merchant_user is None or merchant_user.id == user.id
    return {'amount_usd': dollar_amount(invoice.amount, invoice.token_type), 'cash_out': cash_out}


def _payment_step_up(user, invoice=None, **claim) -> str:
    """'' or the Confío Face message for a payment.

    The same rule as Send (send/bsc_flow._send_step_up): every payment by
    someone who went through KYC asks Confío Face, at a verified merchant as
    much as anywhere — a ring pools a recruited account's money through Pay
    as easily as through Send. From a business account it is the face of the
    signed-in owner or employee who holds pay permission. A small dollar
    payment that stays inside Confío gets the light check; a routing hop gets
    the full one.
    """
    from security.identity_reuse import outgoing_identity_restriction
    restriction = outgoing_identity_restriction(user)
    if restriction:
        return restriction
    from security.face_step_up import require_face_step_up, step_up_applies
    if not step_up_applies(user):
        return ''
    if invoice is not None:
        claim.update(_payment_face_terms(user, invoice))
    return require_face_step_up(user, 'withdrawal', **claim)


def prepare_bsc_payment(user, jwt_ctx, invoice, idempotency_key: str = '') -> dict:
    from security.service_holds import denied, merchant_denied
    if denied(user.id, jwt_ctx.get('business_id')) or merchant_denied(invoice):
        return {'success': False, 'error': 'permission_denied'}
    if getattr(invoice, 'billing_payment_intent', None) is None:
        return _prepare_bsc_payment_locked(user, jwt_ctx, invoice, idempotency_key)
    from billing.models import BillingInvoice, BillingObligation, BillingPayment, BillingPaymentIntent
    from .models import Invoice, PaymentTransaction

    class PreparationChanged(Exception):
        pass

    for _ in range(3):
        try:
            with transaction.atomic():
                payment_query = PaymentTransaction.objects.filter(invoice_id=invoice.pk)
                payment_ids = list(payment_query.order_by('id').values_list('id', flat=True))
                list(PaymentTransaction.objects.select_for_update().filter(
                    id__in=payment_ids).order_by('id'))
                persisted = Invoice.objects.select_for_update().get(pk=invoice.pk)
                if payment_ids != list(payment_query.order_by('id').values_list('id', flat=True)):
                    raise PreparationChanged()
                list(BillingPayment.objects.select_for_update().filter(
                    legacy_payment_id__in=payment_ids).order_by('id'))
                intent = BillingPaymentIntent.objects.select_for_update().get(legacy_invoice=persisted)
                billing_invoice = BillingInvoice.objects.select_for_update().get(pk=intent.billing_invoice_id)
                list(BillingObligation.objects.select_for_update().filter(
                    invoice_links__invoice=billing_invoice).order_by('id'))
                return _prepare_bsc_payment_locked(user, jwt_ctx, persisted, idempotency_key)
        except PreparationChanged:
            continue
    return {'success': False, 'error': 'payment_in_progress'}


def _prepare_bsc_payment_locked(user, jwt_ctx, invoice, idempotency_key: str = '') -> dict:
    from cusd_plus import vault as cp_vault
    from cusd_plus.sponsor_7702 import (SEL_APPROVE, SEL_PAY, SEL_PAY_V4,
                                        SEL_REDEEM_TO_USDT,
                                        SEL_UNWRAP_TO_CUSD, USDT_BSC)
    redeem_leg = None
    v4_redeem = False
    v4_min_out = 0
    from users.models import Account
    from .models import PaymentTransaction

    vault_addr = _vault_address()
    cusd_addr = _cusd_address()
    pay_contract = _pay_contract()
    if not vault_addr or not cusd_addr:
        return {'success': False, 'error': 'vault_not_configured'}
    if not pay_contract:
        return {'success': False, 'error': 'pay_contract_not_configured'}
    if not getattr(settings, 'BSC_PAY_ENABLED', False):
        return {'success': False, 'error': 'bsc_pay_disabled'}

    # Invoice gates (the QR is never trusted — this row is).
    if invoice.status != 'PENDING':
        return {'success': False, 'error': 'invoice_not_pending'}
    if getattr(invoice, 'is_expired', False):
        return {'success': False, 'error': 'invoice_expired'}
    # Institution-created invoices are private payment requests. The opaque
    # invoice id is not authorization to pay (or inspect) another member's
    # dues, so bind preparation to the payer chosen by the billing intent.
    billing_intent = getattr(invoice, 'billing_payment_intent', None)
    if billing_intent is not None:
        from billing.member_payments import MemberCheckoutError, require_member_payments_enabled
        try:
            require_member_payments_enabled(billing_intent.billing_invoice.subject)
        except MemberCheckoutError as exc:
            return {'success': False, 'error': str(exc)}
        if billing_intent.payer_user_id != user.id:
            return {'success': False, 'error': 'invoice_not_found'}
        if billing_intent.expires_at <= timezone.now():
            return {'success': False, 'error': 'invoice_expired'}
        from billing.models import ACTIVE_PAYMENT_INTENT_STATUSES, ObligationStatus
        if billing_intent.status not in ACTIVE_PAYMENT_INTENT_STATUSES:
            return {'success': False, 'error': 'invoice_not_pending'}
        if billing_intent.billing_invoice.obligation_links.exclude(obligation__status__in=(
                ObligationStatus.OPEN, ObligationStatus.PAST_DUE, ObligationStatus.PAYMENT_PENDING)).exists():
            return {'success': False, 'error': 'obligation_not_payable'}
    # The invoice names its rail (Codex audit 2026-08-01 [P1]). token_type
    # cannot: 'CONFIO' is the wire value on BOTH sides of the migration, so
    # keying off it left the same PENDING row preparable here AND on the
    # Algorand mutation at once — and invoiceDone is per-chain, blind to an
    # Algorand group. One authority, checked on both rails.
    if getattr(invoice, 'settlement_chain', 'ALGORAND') != 'BSC':
        return {'success': False, 'error': 'invoice_not_bsc'}
    invoice_token = (invoice.token_type or '').upper()
    if invoice_token not in DOLLAR_INVOICE_TOKENS and invoice_token != 'CONFIO':
        return {'success': False, 'error': 'unsupported_token'}

    # Nobody pays their own charge, from any of their accounts: for a person
    # it would only shuttle money between their own wallets at 0.9%.
    personal_merchant = _personal_merchant(invoice)
    if personal_merchant is not None and personal_merchant.id == user.id:
        return {'success': False, 'error': 'self_pay_not_allowed'}

    # Payer account from the JWT context only.
    if jwt_ctx['account_type'] == 'business' and jwt_ctx.get('business_id'):
        if jwt_ctx['business_id'] == invoice.merchant_business_id:
            return {'success': False, 'error': 'self_pay_not_allowed'}
        payer_account = Account.objects.filter(
            business_id=jwt_ctx['business_id'], account_type='business',
            deleted_at__isnull=True,
            account_index=jwt_ctx.get('account_index', 0)).first()
        payer_business = payer_account.business if payer_account else None
    else:
        payer_account = user.accounts.filter(
            account_type='personal',
            deleted_at__isnull=True,
            account_index=jwt_ctx.get('account_index', 0)).first()
        payer_business = None
    payer_addr = (getattr(payer_account, 'bsc_address', None) or '').lower()
    if not payer_addr:
        return {'success': False, 'error': 'no_bsc_address'}

    # Merchant destination: the business account's registered address, or
    # for a person the very account they charged from.
    if invoice.merchant_business_id:
        merchant_account = Account.objects.filter(
            business=invoice.merchant_business, account_type='business',
            deleted_at__isnull=True,
        ).order_by('account_index').first()
    else:
        merchant_account = Account.objects.filter(
            id=invoice.merchant_account_id, account_type='personal',
            deleted_at__isnull=True,
        ).first()
    merchant_addr = (getattr(merchant_account, 'bsc_address', None) or '').lower()
    if not merchant_addr:
        _notify_merchant_needs_app(invoice, user)
        return {'success': False, 'error': 'merchant_no_bsc_address'}
    step_up = _payment_step_up(user, invoice=invoice)
    if step_up:
        return {'success': False, 'error': step_up}

    # `gross_amount` is USD on a dollar invoice and a CONFIO COUNT on a
    # CONFIO one; gross_wei is that amount in the token's 18 decimals.
    gross_amount = Decimal(str(invoice.amount))
    gross_wei = int(gross_amount * WAD)
    fee_wei = payment_fee_wei(gross_wei)
    net_wei = gross_wei - fee_wei
    if net_wei <= 0 or fee_wei <= 0:
        return {'success': False, 'error': 'invalid_amount'}

    if billing_intent is not None:
        from blockchain.models import LIVE_SPONSORED_BATCH_STATUSES, PAYMENT_BATCH_KINDS, SponsoredBatch
        prepared_payment = PaymentTransaction.objects.filter(
            invoice=invoice, payer_user=user, deleted_at__isnull=True).first()
        if prepared_payment and prepared_payment.blockchain_data:
            if (prepared_payment.status != 'PENDING_BLOCKCHAIN'
                    or SponsoredBatch.objects.filter(source_id=prepared_payment.id,
                        kind__in=PAYMENT_BATCH_KINDS,
                        status__in=LIVE_SPONSORED_BATCH_STATUSES).exists()):
                return {'success': False, 'error': 'payment_in_progress'}
            if (prepared_payment.payer_account_id != payer_account.id
                    or prepared_payment.payer_address.lower() != payer_addr):
                return {'success': False, 'error': 'payment_account_changed'}
            meta = prepared_payment.blockchain_data
            if int(meta.get('pay_deadline') or 0) <= int(time.time()):
                return {'success': False, 'error': 'invoice_expired'}
            if not _invoice_terms_unchanged(invoice, prepared_payment):
                return {'success': False, 'error': 'invoice_terms_changed'}
            # An earlier device may still submit the server-authorized call.
            # Preserve its payer, asset and units until expiry, even if the
            # oracle or currently preferred funding asset has changed.
            from cusd_plus.sponsor_7702 import intent_id_hex
            return {'success': True, 'payment_id': prepared_payment.internal_id,
                    'calls': meta['bsc_calls'], 'token_type': prepared_payment.token_type,
                    'net': str(Decimal(net_wei) / WAD),
                    'fee': str(Decimal(fee_wei) / WAD),
                    'intent_id': intent_id_hex(meta['kind'], prepared_payment.id)}

    if invoice_token == 'CONFIO':
        # The token IS the denomination — no funding fork, no share price.
        confio_addr = _confio_token_address()
        if not confio_addr:
            return {'success': False, 'error': 'confio_not_configured'}
        try:
            confio_raw = cp_vault.erc20_balance_raw(confio_addr, payer_addr)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[PAY][BSC] balance rpc failed: %s', exc)
            return {'success': False, 'error': 'balance_unavailable'}
        if confio_raw < gross_wei:
            return {'success': False, 'error': 'insufficient_balance'}
        kind = 'pay_confio'
        token_type = 'CONFIO'
        token = confio_addr
        gross_units = gross_wei
    else:
        # Funding source: prefer cUSD, then the yield position. Raw USDT is a
        # transient compatibility fallback only while the perimeter is dark.
        try:
            pps_wad = cp_vault.p_plus_wad()
            shares_raw = cp_vault.erc20_balance_raw(vault_addr, payer_addr)
            shares_value_wei = (shares_raw * pps_wad) // WAD
            cusd_raw = cp_vault.erc20_balance_raw(cusd_addr, payer_addr)
            usdt_raw = cp_vault.usdt_balance_raw(payer_addr, fresh=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[PAY][BSC] balance rpc failed: %s', exc)
            return {'success': False, 'error': 'balance_unavailable'}

        # An ineligible merchant must never be handed cUSD+. The pay contract
        # moves ONE token — payer's token straight through to merchant, no
        # redeem leg — so the only way to keep shares away from them is to
        # refuse the cUSD+ rail for this payment entirely.
        #
        # Phone-only on purpose: this is the RECIPIENT, not the caller, so
        # there is no request of theirs to read an IP from (see
        # cusd_plus/eligibility.is_ondo_eligible).
        #
        # This reverses the v1 "merchant receives the same token the payer
        # spent" rule for ineligible merchants only. That rule assumed the
        # merchant's account screen shows and redeems vault balances; for an
        # ineligible holder it does neither, so the money looked stuck.
        from cusd_plus.eligibility import is_ondo_eligible
        merchant_user = getattr(merchant_account, 'user', None)
        merchant_eligible = bool(merchant_user) and is_ondo_eligible(merchant_user)

        if cusd_raw >= gross_wei:
            # cUSD is the universal payment dollar. Pay charges its own 0.9%
            # and transfers net cUSD to any merchant; an eligible recipient
            # can wrap it into cUSD+ later without a conversion fee.
            kind = 'pay_cusd'
            token_type = 'CUSD'
            token = cusd_addr
            gross_units = gross_wei
        elif merchant_eligible and shares_value_wei >= gross_wei:
            kind = 'pay_cusd_plus'
            token_type = 'CUSD_PLUS'
            token = vault_addr
            gross_units = (gross_wei * WAD) // pps_wad  # shares at the live price
        elif (not merchant_eligible and _pay_contract_v4()
                and shares_value_wei >= gross_wei):
            # v4 routes INSIDE pay(): the payer spends cUSD+, the contract
            # unwraps the net payment into universal cUSD for the ineligible
            # merchant. This stays inside the perimeter: only Pay's 0.9% is
            # charged, never an external conversion fee.
            kind = 'pay_cusd_plus'
            token_type = 'CUSD_PLUS'
            token = vault_addr
            gross_units = (gross_wei * WAD) // pps_wad
            net_wei = gross_wei - payment_fee_wei(gross_wei)
            oracle_p_wad = cp_vault.last_oracle_price_wad()
            net_shares = (net_wei * WAD) // pps_wad
            predicted = cp_vault.redeem_gross_usdt_out(
                net_shares, pps_wad, oracle_p_wad)
            if predicted < ONDO_MIN_REDEEM_WEI:
                return {'success': False, 'error': 'redeem_below_minimum'}
            v4_redeem = True
            v4_min_out = predicted * (10_000 - REDEEM_SLIPPAGE_BPS) // 10_000
        elif cusd_raw + shares_value_wei >= gross_wei:
            # The app displays cUSD+cUSD+ as one dollar balance. Normalize
            # just the shortfall to cUSD inside this batch, then Pay once in
            # cUSD. No conversion fee applies because the perimeter is not
            # crossed; only Pay's own 0.9% is charged.
            shortfall = gross_wei - cusd_raw
            oracle_p_wad = cp_vault.last_oracle_price_wad()
            shares_needed = -(-shortfall * WAD // pps_wad)
            for _ in range(8):
                if shares_needed >= shares_raw:
                    break
                if cp_vault.redeem_gross_usdt_out(
                        shares_needed, pps_wad, oracle_p_wad) >= shortfall:
                    break
                shares_needed += 1
            shares_needed = min(shares_needed, shares_raw)
            predicted = cp_vault.redeem_gross_usdt_out(
                shares_needed, pps_wad, oracle_p_wad)
            if predicted < shortfall:
                return {'success': False, 'error': 'insufficient_balance'}
            if predicted < ONDO_MIN_REDEEM_WEI:
                return {'success': False, 'error': 'redeem_below_minimum'}
            kind = 'pay_cusd'
            token_type = 'CUSD'
            token = cusd_addr
            gross_units = gross_wei
            redeem_leg = {
                'to': vault_addr, 'value': '0',
                'data': '0x' + SEL_UNWRAP_TO_CUSD + _uint_word(shares_needed)
                        + _uint_word(shortfall) + _addr_word(payer_addr),
            }
        elif not merchant_eligible and usdt_raw < gross_wei and shares_value_wei > 0:
            # Legacy pre-v4 compatibility only. Once the cUSD perimeter and
            # v4 Pay contract are active, the branch above routes internally
            # to cUSD and this raw-USDT path is never authorized.
            #
            # Ondo rejects redemptions under $1, so convert at least that
            # floor even when the invoice is smaller and leave the change as
            # the payer's USDT — refusing a 50-cent payment because the floor
            # is a dollar would be the same dead end in a different place.
            shortfall = gross_wei - usdt_raw
            # Aim ABOVE the gap, never exactly at it. redeemToUsdt floors
            # TWICE (shares -> USDY -> USDT), so converting exactly enough
            # lands a wei or two short and the check below then reported
            # "saldo insuficiente" to a payer holding nine times the invoice.
            # Same buffer and floor the presale funding leg uses.
            target_out = max(
                shortfall * (10_000 + REDEEM_BUFFER_BPS) // 10_000,
                REDEEM_TARGET_FLOOR_WEI,
            )
            oracle_p_wad = cp_vault.last_oracle_price_wad()
            shares_needed = -(-(target_out * WAD) // pps_wad)  # ceil
            if shares_needed > shares_raw:
                shares_needed = shares_raw
            predicted = cp_vault.redeem_usdt_out(shares_needed, pps_wad, oracle_p_wad)
            if predicted < ONDO_MIN_REDEEM_WEI:
                # The payer's whole position cannot clear Ondo's $1 minimum.
                # Say so: calling it insufficient_balance sent a payer with
                # enough money hunting for a top-up that would not help.
                return {'success': False, 'error': 'redeem_below_minimum'}
            if predicted < shortfall:
                return {'success': False, 'error': 'insufficient_balance'}
            kind = 'pay_usdt'
            token_type = 'USDT'
            token = USDT_BSC
            gross_units = gross_wei
            redeem_leg = {
                'to': vault_addr, 'value': '0',
                'data': '0x' + SEL_REDEEM_TO_USDT + _uint_word(shares_needed)
                        + _uint_word(predicted * (10_000 - REDEEM_SLIPPAGE_BPS) // 10_000)
                        + _addr_word(payer_addr),
            }
            logger.info('[PAY][BSC] invoice %s: merchant is Ondo-ineligible — redeeming '
                        '%s shares to USDT for the payer before paying',
                        invoice.internal_id, shares_needed)
        elif (not getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False)
              and usdt_raw >= gross_wei):
            kind = 'pay_usdt'
            token_type = 'USDT'
            token = USDT_BSC
            gross_units = gross_wei
        elif usdt_raw >= gross_wei:
            # Raw USDT is only an arrival state once the cUSD perimeter is
            # live. Authorizing it directly here would skip the universal
            # entry conversion fee. The foreground sweep converts it and a
            # retry then pays from cUSD/cUSD+.
            return {'success': False, 'error': 'conversion_pending'}
        else:
            return {'success': False, 'error': 'insufficient_balance'}
    if gross_units <= 1:
        # The contract needs at least 1 unit of fee AND 1 of net.
        return {'success': False, 'error': 'invalid_amount'}

    # The contract splits net/fee itself (feeFor = the same ceiling rule);
    # the batch carries the approval and the server-authorized pay() call.
    invoice_id32 = invoice_id_bytes32(invoice.internal_id)
    chain_id = int(getattr(settings, 'BSC_CHAIN_ID', 56))
    pay_deadline = int(time.time()) + PAY_AUTH_TTL
    if billing_intent is not None:
        pay_deadline = min(pay_deadline, int(billing_intent.expires_at.timestamp()))
    digest = pay_authorization_digest(
        pay_contract, chain_id, invoice_id32, payer_addr, token,
        gross_units, merchant_addr, pay_deadline,
        redeem_to_usdt=v4_redeem, min_usdt_out=v4_min_out)
    try:
        auth_sig, signer_addr = _sign_pay_authorization(digest)
    except Exception:  # noqa: BLE001
        logger.exception('[PAY][BSC] authorization signing failed for %s', invoice.internal_id)
        return {'success': False, 'error': 'authorization_signing_failed'}
    if _pay_contract_v4():
        pay_args = _abi_encode(
            ['bytes32', 'address', 'uint256', 'address', 'bool', 'uint256',
             'uint256', 'bytes'],
            [bytes.fromhex(invoice_id32[2:]), to_checksum_address(token),
             int(gross_units), to_checksum_address(merchant_addr), bool(v4_redeem),
             int(v4_min_out), pay_deadline, bytes.fromhex(auth_sig[2:])])
        pay_selector = SEL_PAY_V4
    else:
        pay_args = _abi_encode(
            ['bytes32', 'address', 'uint256', 'address', 'uint256', 'bytes'],
            [bytes.fromhex(invoice_id32[2:]), to_checksum_address(token), int(gross_units),
             to_checksum_address(merchant_addr), pay_deadline, bytes.fromhex(auth_sig[2:])])
        pay_selector = SEL_PAY
    calls = ([redeem_leg] if redeem_leg else []) + [
        {'to': token, 'value': '0',
         'data': '0x' + SEL_APPROVE + _addr_word(pay_contract) + _uint_word(gross_units)},
        {'to': pay_contract, 'value': '0',
         'data': '0x' + pay_selector + pay_args.hex()},
    ]
    # Cuenta inteligente (spec 6.4): while a claim is pending on the payer's
    # own account, the payment they sign also cancels it (owner key only;
    # submit sets it aside before the byte-exact validation).
    from smart_account.relay_policy import pending_cancel_claim_calls
    calls = calls + pending_cancel_claim_calls(user, payer_addr)

    # Idempotent row per (invoice, payer): re-prepare refreshes the batch
    # (prices move) without duplicating rows — the placeholder-hash pattern
    # from the Algorand prepare.
    payment_tx, created = PaymentTransaction.objects.get_or_create(
        invoice=invoice,
        payer_user=user,
        deleted_at__isnull=True,
        defaults={
            'payer_business': payer_business,
            'payer_type': 'business' if payer_business else 'user',
            'payer_display_name': (
                payer_business.name if payer_business
                else (user.get_full_name() or user.username or '')),
            # Never the payer's verified number: it would reach the merchant.
            'payer_phone': '',
            'merchant_account_user': invoice.created_by_user,
            'merchant_business': invoice.merchant_business,
            'merchant_type': invoice.merchant_type,
            'merchant_display_name': invoice.merchant_display_name or (
                invoice.merchant_business.name if invoice.merchant_business_id else ''),
            'payer_account': payer_account,
            'merchant_account': invoice.merchant_account,
            'payer_address': payer_addr,
            'merchant_address': merchant_addr,
            'amount': gross_amount,
            'token_type': token_type,
            'description': invoice.description or '',
            'status': 'PENDING_BLOCKCHAIN',
            'transaction_hash': f'pending_blockchain_{invoice.internal_id}_{int(time.time() * 1000)}',
            'idempotency_key': idempotency_key or None,
        },
    )
    if payment_tx.status == 'CONFIRMED':
        return {'success': False, 'error': 'invoice_already_paid'}
    # Never rebuild an in-flight payment (audit 2026-07-31 P1): a re-prepare
    # while SUBMITTED would reset the row to PENDING and let a second submit
    # broadcast a duplicate batch. The chain's global invoiceDone would
    # revert the loser, but we refuse to waste a sponsor tx over it.
    if payment_tx.status == 'SUBMITTED':
        return {'success': False, 'error': 'payment_in_progress'}
    if billing_intent is not None:
        from blockchain.models import LIVE_SPONSORED_BATCH_STATUSES, PAYMENT_BATCH_KINDS, SponsoredBatch
        if SponsoredBatch.objects.filter(
                source_id=payment_tx.id, kind__in=PAYMENT_BATCH_KINDS,
                status__in=LIVE_SPONSORED_BATCH_STATUSES).exists():
            return {'success': False, 'error': 'payment_in_progress'}
    payment_tx.token_type = token_type
    payment_tx.payer_address = payer_addr
    payment_tx.merchant_address = merchant_addr
    payment_tx.payer_account = payer_account
    payment_tx.payer_business = payer_business
    payment_tx.payer_type = 'business' if payer_business else 'user'
    payment_tx.blockchain_data = {
        'bsc_calls': calls, 'kind': kind,
        'pay_deadline': pay_deadline,
        'v4_redeem': bool(v4_redeem),
        'v4_min_out': int(v4_min_out), 'pay_signer': signer_addr,
    }
    payment_tx.status = 'PENDING_BLOCKCHAIN'
    payment_tx.save(update_fields=[
        'token_type', 'payer_address', 'merchant_address', 'blockchain_data',
        'payer_account', 'payer_business', 'payer_type', 'status', 'updated_at',
    ])
    if billing_intent is not None:
        # The BillingPayment snapshots what Pay will actually consume. A
        # dollar invoice may be funded with cUSD, cUSD+ shares, or USDT, so
        # use the selected input asset/units rather than the quote label.
        from billing.member_payments import attach_prepared_bsc_payment
        attach_prepared_bsc_payment(
            payment_intent_id=billing_intent.id, legacy_payment=payment_tx,
            payer_account=payer_account, payer_business=payer_business,
            token_type=token_type, gross_units=gross_units, funding_kind=kind)
    # Unified row via the existing payment post_save signal.

    from cusd_plus.sponsor_7702 import intent_id_hex
    return {
        'success': True,
        'payment_id': payment_tx.internal_id,
        'calls': calls,
        'token_type': token_type,
        'net': str(Decimal(net_wei) / WAD),
        'fee': str(Decimal(fee_wei) / WAD),
        'intent_id': intent_id_hex(kind, payment_tx.id),
    }


def _payer_still_authorized(user, payment_tx) -> bool:
    """Is this user STILL allowed to spend from the payer account?

    prepare ran the full JWT business gate; submit only checked that the row
    belonged to the same user. Between the two, an employee can be
    deactivated, demoted, or have send_funds revoked — and the prepared batch
    would still broadcast. Re-check at the point money actually moves.

    Mirrors get_jwt_business_context_with_validation deliberately: the Account
    is ownership, is_active is the deactivation signal, and an explicit False
    override denies. There is no request here, so the IP-bearing gate itself
    cannot be reused.
    """
    biz_id = getattr(payment_tx, 'payer_business_id', None)
    if not biz_id:
        return True  # personal payer — payer_user_id was already matched
    from users.models import Account
    from users.models_employee import BusinessEmployee
    from users.jwt_context import check_role_permission

    if Account.objects.filter(
            user=user, business_id=biz_id, account_type='business',
            deleted_at__isnull=True).exists():
        return True
    emp = BusinessEmployee.objects.filter(
        user=user, business_id=biz_id, is_active=True,
        deleted_at__isnull=True).first()
    if emp is None:
        return False
    overrides = emp.permissions or {}
    if 'send_funds' in overrides and not overrides['send_funds']:
        return False
    return check_role_permission(emp.role, 'send_funds')


def _invoice_terms_unchanged(invoice, payment_tx) -> bool:
    """Do the invoice's terms still match what the payer authorized?

    Only settlement_chain was immutable; amount, token_type and the merchant
    could all be edited after preparation while batch validation compared
    against the payment row's OWN snapshot. The old amount could then settle
    to the old address and mark the modified invoice PAID — payer, invoice,
    ledger and recipient each describing a different transaction.
    """
    from decimal import Decimal
    try:
        if Decimal(str(invoice.amount)) != Decimal(str(payment_tx.amount)):
            return False
    except Exception:  # noqa: BLE001 — unparseable means do not proceed
        return False
    # The invoice's DENOMINATION must not have changed class. A dollar
    # invoice settles in cUSD+ or USDT depending on the payer's funding, so
    # comparing it to payment_tx.token_type directly would be wrong; what
    # must hold is that a dollar invoice is still a dollar invoice and a
    # CONFIO invoice still a CONFIO one.
    settled = (payment_tx.token_type or '').upper()
    invoice_token = (invoice.token_type or '').upper()
    if settled == 'CONFIO':
        if invoice_token != 'CONFIO':
            return False
    elif invoice_token not in DOLLAR_INVOICE_TOKENS:
        return False
    if invoice.merchant_business_id != payment_tx.merchant_business_id:
        return False
    if invoice.merchant_account_id != payment_tx.merchant_account_id:
        return False
    return True


def _validate_payment_batch(calls: list, payment_tx) -> None:
    """Defense in depth on the STORED batch:
    [approve(payContract, gross),
     payContract.pay(invoiceId, token, gross, merchant, deadline, authSig)].

    A third, LEADING call is allowed when the merchant cannot hold cUSD+ and
    the payer converted savings first:
    [vault.redeemToUsdt(shares, minOut, payer), approve(...), pay(...)].

    Every field is pinned to the stored row, the approval matches the pay()
    amount, the deadline hasn't lapsed, and the embedded server authorization
    recovers to the expected paymentSigner — the contract re-enforces all of
    it on-chain, but a bad batch never reaches the sponsor."""
    from cusd_plus.sponsor_7702 import (PolicyError, SEL_APPROVE, SEL_PAY,
                                        SEL_PAY_V4, SEL_REDEEM_TO_USDT,
                                        SEL_UNWRAP_TO_CUSD, USDT_BSC)
    payer_addr = (getattr(payment_tx, 'payer_address', '') or '').lower()
    if not payer_addr:
        raise PolicyError('payer_address_missing')

    vault = _vault_address()
    pay_contract = _pay_contract()
    # Token pinned to the row's KIND, not merely to the contract's allowlist:
    # a CONFIO payment row can only ever move CONFIO (send/bsc_flow shape).
    expected_token = {
        'pay_cusd_plus': vault,
        'pay_cusd': _cusd_address(),
        'pay_usdt': USDT_BSC,
        'pay_confio': _confio_token_address(),
    }.get((payment_tx.blockchain_data or {}).get('kind'))
    if len(calls) not in (2, 3):
        raise PolicyError('bad_batch_size')
    for call in calls:
        if int(call.get('value') or 0) != 0:
            raise PolicyError('value_not_allowed')
        if not (call.get('data') or '').lower().startswith('0x'):
            raise PolicyError('bad_calldata')

    # Three calls means a leading savings normalization/settlement leg.
    if len(calls) == 3:
        redeem, approve, pay = calls
        if (redeem.get('to') or '').lower() != _vault_address():
            raise PolicyError('destination_not_allowed')
        r_data = (redeem.get('data') or '').lower()
        expected_leading = (
            SEL_UNWRAP_TO_CUSD
            if (payment_tx.blockchain_data or {}).get('kind') == 'pay_cusd'
            else SEL_REDEEM_TO_USDT
        )
        if len(r_data) != 2 + 8 + 192 or r_data[2:10] != expected_leading:
            raise PolicyError('bad_calldata')
        if r_data[138:202] != _addr_word(payer_addr):
            raise PolicyError('redeem_recipient_not_allowed')
    else:
        approve, pay = calls
    token = (approve.get('to') or '').lower()
    if not expected_token or token != expected_token:
        raise PolicyError('destination_not_allowed')
    a_data = approve['data'].lower()
    if (len(a_data) != 2 + 8 + 128 or a_data[2:10] != SEL_APPROVE
            or a_data[10:74] != _addr_word(pay_contract)):
        raise PolicyError('bad_calldata')
    gross = int(a_data[74:138], 16)

    if (pay.get('to') or '').lower() != pay_contract:
        raise PolicyError('destination_not_allowed')
    p_data = pay['data'].lower()
    expected_sel = SEL_PAY_V4 if _pay_contract_v4() else SEL_PAY
    if p_data[2:10] != expected_sel:
        raise PolicyError('bad_calldata')
    d_redeem, d_min_out = False, 0
    try:
        if _pay_contract_v4():
            (invoice_id_b, d_token, d_gross, d_merchant, d_redeem, d_min_out,
             d_deadline, auth_sig) = _abi_decode(
                ['bytes32', 'address', 'uint256', 'address', 'bool', 'uint256',
                 'uint256', 'bytes'],
                bytes.fromhex(p_data[10:]))
        else:
            invoice_id_b, d_token, d_gross, d_merchant, d_deadline, auth_sig = _abi_decode(
                ['bytes32', 'address', 'uint256', 'address', 'uint256', 'bytes'],
                bytes.fromhex(p_data[10:]))
    except Exception:  # noqa: BLE001
        raise PolicyError('bad_calldata')

    invoice_id32 = invoice_id_bytes32(payment_tx.invoice.internal_id)
    meta = payment_tx.blockchain_data or {}
    if ('0x' + invoice_id_b.hex() != invoice_id32          # invoiceId
            or d_token.lower() != token                    # token == approved
            or int(d_gross) != gross                        # gross == approval
            or d_merchant.lower() != (payment_tx.merchant_address or '').lower()):
        raise PolicyError('bad_calldata')
    if int(d_deadline) != int(meta.get('pay_deadline') or 0):
        raise PolicyError('bad_calldata')
    # The routing is signed, so a client cannot flip it — but pin it to the
    # stored decision anyway so a mismatch fails here rather than on chain.
    if _pay_contract_v4():
        if bool(d_redeem) != bool(meta.get('v4_redeem')) or \
                int(d_min_out) != int(meta.get('v4_min_out') or 0):
            raise PolicyError('bad_calldata')
    if int(d_deadline) <= int(time.time()):
        raise PolicyError('authorization_expired')

    # Re-verify the server's own authorization recovers to the paymentSigner.
    chain_id = int(getattr(settings, 'BSC_CHAIN_ID', 56))
    # The routing is part of what was SIGNED, so it must be part of what is
    # reconstructed. Omitting it defaulted to (False, 0) here while prepare had
    # signed (True, min_out), so every v4 redeem payment failed validation with
    # bad_authorization — a 100% failure rate on the path this whole change
    # exists to enable.
    digest = pay_authorization_digest(
        pay_contract, chain_id, invoice_id32, payment_tx.payer_address, token,
        gross, payment_tx.merchant_address, int(d_deadline),
        redeem_to_usdt=bool(d_redeem), min_usdt_out=int(d_min_out))
    try:
        recovered = _recover_pay_signer(digest, '0x' + auth_sig.hex())
    except Exception:  # noqa: BLE001
        raise PolicyError('bad_authorization')
    expected = (meta.get('pay_signer') or '').lower()
    if not expected or recovered != expected:
        raise PolicyError('bad_authorization')


def _same_payment_batch(sponsor_7702, batch, payment_tx, payer_addr, kind, calls):
    """Can a losing submit safely adopt this database-winning batch?"""
    return bool(
        batch
        and batch.source_id == payment_tx.id
        and (batch.user_bsc_address or '').lower() == payer_addr
        and sponsor_7702.batch_matches_calls(batch, kind, calls)
    )


def submit_bsc_payment(user, payment_tx, nonce, deadline, intent_signature,
                       authorization=None) -> dict:
    from cusd_plus import sponsor_7702

    if payment_tx.payer_user_id != user.id:
        return {'success': False, 'error': 'not_your_payment'}
    if payment_tx.status != 'PENDING_BLOCKCHAIN' or not payment_tx.blockchain_data:
        return {'success': False, 'error': 'payment_not_pending'}
    invoice = payment_tx.invoice
    from security.service_holds import denied, merchant_denied
    if denied(user.id, getattr(payment_tx, 'payer_business_id', None)) or merchant_denied(invoice):
        return {'success': False, 'error': 'permission_denied'}
    billing_intent = getattr(invoice, 'billing_payment_intent', None)
    if billing_intent is not None:
        from billing.member_payments import MemberCheckoutError, require_member_payments_enabled
        try:
            require_member_payments_enabled(billing_intent.billing_invoice.subject)
        except MemberCheckoutError as exc:
            return {'success': False, 'error': str(exc)}
        if (billing_intent.status not in ('requires_confirmation', 'processing')
                or billing_intent.expires_at <= timezone.now()
                or billing_intent.payer_user_id != user.id
                or billing_intent.payer_account_id != payment_tx.payer_account_id):
            return {'success': False, 'error': 'billing_payment_not_pending'}
    if invoice.status != 'PENDING' or getattr(invoice, 'is_expired', False):
        return {'success': False, 'error': 'invoice_not_pending'}
    # Rail re-checked at BROADCAST time, mirroring the Algorand submit: the
    # prepare-time check alone leaves a window an admin/ORM edit could use
    # to point a prepared invoice at the other chain (Codex audit [P1]).
    if getattr(invoice, 'settlement_chain', 'ALGORAND') != 'BSC':
        return {'success': False, 'error': 'invoice_not_bsc'}
    # The invoice can be edited between prepare and submit; only the rail was
    # re-checked. Everything the payer agreed to is re-checked here.
    if not _invoice_terms_unchanged(invoice, payment_tx):
        logger.warning('[PAY][BSC] invoice %s changed after preparation — refusing',
                       invoice.internal_id)
        return {'success': False, 'error': 'invoice_terms_changed'}
    # And the payer's authority can be revoked in that same window.
    if not _payer_still_authorized(user, payment_tx):
        logger.warning('[PAY][BSC] user %s no longer authorized to spend from the '
                       'payer account for invoice %s', user.id, invoice.internal_id)
        return {'success': False, 'error': 'not_authorized'}
    # Rechecked here, like sends: a payment prepared earlier must not leave
    # once the face window has lapsed.
    from security.face_step_up import withdrawal_action_key
    face_action = withdrawal_action_key('payment', payment_tx.id, [
        int(getattr(settings, 'BSC_CHAIN_ID', 56)),
        (payment_tx.payer_address or '').lower(), payment_tx.blockchain_data or {}])
    step_up = _payment_step_up(user, action_key=face_action, invoice=invoice)
    if step_up:
        return {'success': False, 'error': step_up}

    payer_addr = (payment_tx.payer_address or '').lower()
    chain_id = int(getattr(settings, 'BSC_CHAIN_ID', 56))

    now = int(time.time())
    if not (now + 30 <= int(deadline) <= now + 1800):
        return {'success': False, 'error': 'bad_deadline'}

    meta = payment_tx.blockchain_data or {}
    kind = meta.get('kind') or 'pay_usdt'
    calls = meta.get('bsc_calls') or []

    try:
        from smart_account.relay_policy import strip_cancel_claim
        _validate_payment_batch(strip_cancel_claim(calls, user, payer_addr), payment_tx)

        intent_id = sponsor_7702.intent_id_for(kind, payment_tx.id)
        digest = sponsor_7702.intent_digest(
            calls, int(nonce), int(deadline), payer_addr, chain_id, intent_id)
        signer = sponsor_7702.recover_intent_signer(digest, intent_signature)
        if signer != payer_addr:
            return {'success': False, 'error': 'bad_intent_signature'}

        auth_dict = None
        if not sponsor_7702.is_delegated(payer_addr):
            if authorization is None:
                return {'success': False, 'error': 'authorization_required',
                        'authorization_required': True}
            auth_dict = sponsor_7702.normalize_and_validate_authorization(
                authorization, payer_addr, chain_id)

        step_up = _payment_step_up(user, action_key=face_action, consume=True, invoice=invoice)
        if step_up:
            return {'success': False, 'error': step_up}
        tx_hash, batch = sponsor_7702.send_sponsored_batch(
            user, payer_addr, calls, int(nonce), int(deadline),
            intent_signature, auth_dict, kind, source_id=payment_tx.id)
    except sponsor_7702.ExistingSponsoredBatch as exc:
        existing = exc.batch
        if not _same_payment_batch(
                sponsor_7702, existing, payment_tx, payer_addr, kind, calls):
            return {'success': False, 'error': 'payment_already_in_flight'}
        # The database winner owns this economic payment. Adopt it exactly as
        # send/bsc_flow does instead of reporting a failure that invites the
        # payer to retry money already in flight.
        tx_hash, batch = existing.tx_hash, existing
    except IntegrityError:
        # send_sponsored_batch historically recognized source collisions only
        # for send kinds. The payment source constraint can therefore surface
        # as a raw IntegrityError when two payment submits use different
        # delegate nonces. Resolve and validate the durable winner here.
        from blockchain.models import (LIVE_SPONSORED_BATCH_STATUSES,
                                       PAYMENT_BATCH_KINDS, SponsoredBatch)
        existing = SponsoredBatch.objects.filter(
            source_id=payment_tx.id,
            kind__in=PAYMENT_BATCH_KINDS,
            status__in=LIVE_SPONSORED_BATCH_STATUSES,
        ).order_by('-id').first()
        if not _same_payment_batch(
                sponsor_7702, existing, payment_tx, payer_addr, kind, calls):
            logger.exception('[PAY][BSC] unresolved sponsored-batch conflict for %s',
                             payment_tx.internal_id)
            return {'success': False, 'error': 'payment_already_in_flight'}
        tx_hash, batch = existing.tx_hash, existing
    except sponsor_7702.PolicyError as exc:
        if exc.code == 'stale_auth_nonce':
            return {'success': False, 'error': exc.code, 'authorization_required': True}
        return {'success': False, 'error': exc.code}
    except Exception as exc:  # noqa: BLE001 — surface node rejections honestly
        logger.exception('[PAY][BSC] sponsored payment failed for %s', payment_tx.internal_id)
        return {'success': False, 'error': str(exc)[:200]}

    _record_submitted_payment(payment_tx.id, tx_hash)

    try:
        from cusd_plus.vault import invalidate_position
        invalidate_position(payer_addr)
        invalidate_position(payment_tx.merchant_address or '')
    except Exception:  # noqa: BLE001
        pass

    from .tasks import confirm_bsc_payment
    confirm_bsc_payment.apply_async(args=[payment_tx.id, batch.id], countdown=8)

    # See send/bsc_flow.py: sponsor-observed execution, not settlement.
    return {'success': True, 'transaction_hash': tx_hash,
            'execution': getattr(batch, 'executed_early', None)}


def _record_submitted_payment(payment_id, tx_hash):
    """A late broadcast response must not undo concurrent confirmation."""
    from .models import PaymentTransaction
    return PaymentTransaction.objects.filter(
        pk=payment_id, status='PENDING_BLOCKCHAIN', deleted_at__isnull=True,
    ).update(transaction_hash=tx_hash, status='SUBMITTED', updated_at=timezone.now())
