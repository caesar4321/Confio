"""GraphQL for Cuenta inteligente. Implements the frozen contract
(smart_account_api.graphql, 2026-11-20) exactly; additions are marked
"ADDITION". Account context comes from the JWT only; no resolver takes an
account id or address as authority.
"""
from __future__ import annotations

import base64
import logging
from decimal import Decimal

import graphene
from django.conf import settings
from django.utils import timezone
from graphene import relay

from . import abi, assets as assets_mod, chain, context, offer, services
from .models import (
    SmartAccount as SmartAccountModel, SmartAccountBeneficiary as BeneficiaryModel,
    SmartAccountCharge as ChargeModel, SmartAccountClaim as ClaimModel, SmartAccountRule as RuleModel,
)

logger = logging.getLogger(__name__)
CHAIN_NAME = 'BNB Smart Chain'


# ── types ───────────────────────────────────────────────────────────────

class SmartAccountCallType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountCall'
    to = graphene.String(required=True)
    value_wei = graphene.String(required=True)
    data = graphene.String(required=True)


class SmartAccountPreparedBatchType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountPreparedBatch'
    success = graphene.Boolean(required=True)
    error_code = graphene.String()
    error_message = graphene.String()
    request_id = graphene.String()
    calls = graphene.List(graphene.NonNull(SmartAccountCallType))
    not_after = graphene.Int()
    summary = graphene.List(graphene.NonNull(graphene.String))
    # ADDITION: the kind the server stores this batch as. The signed intentId
    # may bind either this kind or the app's existing generic derivation.
    intent_kind = graphene.String()


class SmartAccountPlanType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountPlan'
    key = graphene.String(required=True)
    price_usd = graphene.String(required=True)
    period_days = graphene.Int(required=True)
    next_price_usd = graphene.String()
    next_price_effective_at = graphene.DateTime()
    is_default = graphene.Boolean(required=True)


class SmartAccountBenefitType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountBenefit'
    key = graphene.String(required=True)
    title = graphene.String(required=True)
    body = graphene.String(required=True)


class SmartAccountPayoutRailType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountPayoutRail'
    key = graphene.String(required=True)
    label = graphene.String(required=True)
    hint = graphene.String()


class SmartAccountOfferType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountOffer'
    available = graphene.Boolean(required=True)
    can_subscribe = graphene.Boolean(required=True)
    blocked_reason = graphene.String()
    plans = graphene.List(graphene.NonNull(SmartAccountPlanType), required=True)
    headline = graphene.String(required=True)
    benefits = graphene.List(graphene.NonNull(SmartAccountBenefitType), required=True)
    disclosures = graphene.List(graphene.NonNull(graphene.String), required=True)
    beneficiary_enabled = graphene.Boolean(required=True)
    investing_crypto_enabled = graphene.Boolean(required=True)
    payout_rails = graphene.List(graphene.NonNull(graphene.String), required=True)
    dollar = graphene.String(required=True)
    min_first_deposit_usd = graphene.String(required=True)
    # ADDITION: the residual-risk disclosure of the beneficiary setup screen
    # (8.3, item 7) as short sentences with {name} and {days} placeholders.
    beneficiary_risk_disclosure = graphene.List(graphene.NonNull(graphene.String), required=True)
    # ADDITION: stable machine code for blockedReason.
    blocked_code = graphene.String()
    # ADDITION: the payout rails with their names, so a rail turned on by the
    # server switch is named correctly with no app release.
    payout_rail_options = graphene.List(graphene.NonNull(SmartAccountPayoutRailType), required=True)


class SmartAccountAssetType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountAsset'
    key = graphene.String(required=True)
    kind = graphene.String(required=True)
    symbol = graphene.String(required=True)
    name = graphene.String(required=True)
    address = graphene.String(required=True)
    units = graphene.String(required=True)
    decimals = graphene.Int(required=True)
    value_usd = graphene.String()
    can_pay_fee = graphene.Boolean(required=True)


class SmartAccountRuleType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountRule'
    id = graphene.ID(required=True)
    onchain_id = graphene.String()
    kind = graphene.String(required=True)
    frequency = graphene.String(required=True)
    amount_usd = graphene.String(required=True)
    active = graphene.Boolean(required=True)
    next_run_at = graphene.DateTime()
    last_run_at = graphene.DateTime()
    last_run_status = graphene.String()
    last_run_message = graphene.String()
    payee_name = graphene.String()
    payee_handle = graphene.String()
    payout_method_id = graphene.String()
    payout_label = graphene.String()
    payout_rail = graphene.String()
    asset_key = graphene.String()
    asset_symbol = graphene.String()
    asset_name = graphene.String()


class SmartAccountCardPullType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountCardPull'
    pulled_at = graphene.DateTime(required=True)
    usd_spent = graphene.String(required=True, description='Gross US$ taken, the 0.9% exit fee included')
    usdt_out = graphene.String(required=True, description='US$ the card issuer received')
    tx_hash = graphene.String(required=True)


class SmartAccountCardRuleType(graphene.ObjectType):
    """ADDITION (decision 35): a Card rule's current period, read from the
    mirror. Its own query (smartAccountCardRules), so the shared account
    read never carries a field an older server lacks."""
    class Meta:
        name = 'SmartAccountCardRule'
    rule_id = graphene.ID(required=True)
    spender_label = graphene.String(required=True)
    active = graphene.Boolean(required=True)
    cap_usd = graphene.String(required=True, description='Most the card may take per period, gross')
    spent_usd = graphene.String(required=True, description='Taken in the current period, gross')
    remaining_usd = graphene.String(required=True)
    period_days = graphene.Int(required=True)
    period_start = graphene.DateTime()
    period_end = graphene.DateTime()
    recent_pulls = graphene.List(graphene.NonNull(SmartAccountCardPullType), required=True)


class SmartAccountChargeType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountCharge'
    id = graphene.ID(required=True)
    charged_at = graphene.DateTime(required=True)
    period_start = graphene.DateTime(required=True)
    period_end = graphene.DateTime(required=True)
    plan = graphene.String(required=True)
    fee_usd = graphene.String(required=True)
    paid_with = graphene.String(required=True)
    tx_hash = graphene.String()


class SmartAccountClaimType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountClaim'
    state = graphene.String(required=True)
    initiated_at = graphene.DateTime(required=True)
    executable_at = graphene.DateTime(required=True)
    cancelled_at = graphene.DateTime()
    executed_at = graphene.DateTime()


class SmartAccountBeneficiaryType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountBeneficiary'
    designation_id = graphene.String(required=True)
    state = graphene.String(required=True)
    name = graphene.String(required=True)
    handle = graphene.String()
    window_days = graphene.Int(required=True)
    designated_at = graphene.DateTime(required=True)
    accepted_at = graphene.DateTime()
    expires_at = graphene.DateTime()
    cooldown_until = graphene.DateTime()
    claim = graphene.Field(SmartAccountClaimType)


class SmartAccountBillingType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountBilling'
    status = graphene.String(required=True)
    plan = graphene.String(required=True)
    next_plan = graphene.String()
    fee_usd = graphene.String(required=True)
    paid_until = graphene.DateTime()
    cancel_requested = graphene.Boolean(required=True)
    returns_at = graphene.DateTime()
    shortfall_usd = graphene.String()
    notice_started_at = graphene.DateTime()
    sale_allowed_at = graphene.DateTime()
    sale_candidates = graphene.List(graphene.NonNull(graphene.String))


class SmartAccountType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccount'
    status = graphene.String(required=True)
    contract_address = graphene.String()
    total_usd = graphene.String()
    dollars_usd = graphene.String()
    billing = graphene.Field(SmartAccountBillingType)
    assets = graphene.List(graphene.NonNull(SmartAccountAssetType), required=True)
    rules = graphene.List(graphene.NonNull(SmartAccountRuleType), required=True)
    beneficiary = graphene.Field(SmartAccountBeneficiaryType)
    pending_beneficiary = graphene.Field(SmartAccountBeneficiaryType)
    window_options_days = graphene.List(graphene.NonNull(graphene.Int), required=True)
    default_window_days = graphene.Int(required=True)
    assistant_plus = graphene.Boolean(required=True)
    # ADDITION: may this viewer use the beneficiary screens now.
    beneficiary_enabled = graphene.Boolean(required=True)


class InheritedAccountType(graphene.ObjectType):
    class Meta:
        name = 'InheritedAccount'
    inherited_account_id = graphene.String(required=True)
    contract_address = graphene.String(required=True)
    from_name = graphene.String(required=True)
    inherited_at = graphene.DateTime(required=True)
    total_usd = graphene.String()
    assets = graphene.List(graphene.NonNull(SmartAccountAssetType), required=True)
    can_move_to_smart_account = graphene.Boolean(required=True)
    # ADDITION: the JWT account_index to switch to this account
    # (switchAccountToken(accountType: "smart", accountIndex: N)); 1 and up.
    account_index = graphene.Int(required=True)


class BeneficiaryDesignationType(graphene.ObjectType):
    class Meta:
        name = 'BeneficiaryDesignation'
    designation_id = graphene.String(required=True)
    state = graphene.String(required=True)
    owner_name = graphene.String(required=True)
    owner_handle = graphene.String()
    window_days = graphene.Int(required=True)
    designated_at = graphene.DateTime(required=True)
    accepted_at = graphene.DateTime()
    expires_at = graphene.DateTime()
    contract_address = graphene.String()
    chain_name = graphene.String()
    cooldown_until = graphene.DateTime()
    claim = graphene.Field(SmartAccountClaimType)
    can_claim = graphene.Boolean(required=True)
    can_execute = graphene.Boolean(required=True)


class SmartAccountClaimAlertType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountClaimAlert'
    beneficiary_name = graphene.String(required=True)
    initiated_at = graphene.DateTime(required=True)
    executable_at = graphene.DateTime(required=True)
    # The owner's own account: the app appends account.cancelClaim() to this
    # address at the end of every batch it builds from the personal wallet
    # while the alert is shown (spec 6.4, 7.4).
    contract_address = graphene.String()


class SmartAccountMoveAssetType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountMoveAsset'
    key = graphene.String(required=True)
    symbol = graphene.String(required=True)
    name = graphene.String(required=True)
    units = graphene.String(required=True)
    decimals = graphene.Int(required=True)
    value_usd = graphene.String()
    included = graphene.Boolean(required=True)
    reason = graphene.String()


class SmartAccountMovePreviewType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountMovePreview'
    direction = graphene.String(required=True)
    assets = graphene.List(graphene.NonNull(SmartAccountMoveAssetType), required=True)
    total_usd = graphene.String()
    batches = graphene.Int(required=True)


class SmartAccountPayoutMethodType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountPayoutMethod'
    payout_method_id = graphene.String(required=True)
    rail = graphene.String(required=True)
    label = graphene.String(required=True)
    holder_name = graphene.String(required=True)
    available = graphene.Boolean(required=True)
    holder_verified = graphene.Boolean(
        description='True: the bank verified the holder. False: not verified by the bank (the lookup is off); '
                    'holderName is then empty and the label carries what the owner typed, marked. Null: the rail has '
                    'no bank lookup.')


def _payout_method(row: dict) -> 'SmartAccountPayoutMethodType':
    """A services.payout_method_rows row as the app gets it."""
    return SmartAccountPayoutMethodType(
        payout_method_id=row['payout_method_id'], rail=row['rail'],
        label=services.marked_label(row['label'], row.get('owner_holder') or ''),
        holder_name=row['holder_name'], available=row['available'], holder_verified=row['holder_verified'])


def _pagomovil_method(destination, available: bool) -> 'SmartAccountPayoutMethodType':
    return _payout_method(services.pagomovil_row(destination, available))


class SmartAccountPagoMovilDestinationResultType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountPagoMovilDestinationResult'
    success = graphene.Boolean(required=True)
    error_code = graphene.String()
    error_message = graphene.String()
    payout_method = graphene.Field(SmartAccountPayoutMethodType)


class SmartAccountBuyableAssetType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountBuyableAsset'
    asset_key = graphene.String(required=True)
    kind = graphene.String(required=True)
    symbol = graphene.String(required=True)
    name = graphene.String(required=True)


class SmartAccountChargeEdge(graphene.ObjectType):
    node = graphene.Field(SmartAccountChargeType, required=True)
    cursor = graphene.String(required=True)


class SmartAccountChargeConnection(graphene.ObjectType):
    edges = graphene.List(graphene.NonNull(SmartAccountChargeEdge), required=True)
    page_info = graphene.Field(relay.PageInfo, required=True)


class SmartAccountBuyableAssetEdge(graphene.ObjectType):
    node = graphene.Field(SmartAccountBuyableAssetType, required=True)
    cursor = graphene.String(required=True)


class SmartAccountBuyableAssetConnection(graphene.ObjectType):
    edges = graphene.List(graphene.NonNull(SmartAccountBuyableAssetEdge), required=True)
    page_info = graphene.Field(relay.PageInfo, required=True)


class SmartAccountDepositInput(graphene.InputObjectType):
    asset_key = graphene.String(required=True)
    units = graphene.String(required=True)


class SmartAccountWatchType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountWatch'
    watch_id = graphene.String(required=True)
    text = graphene.String(required=True, description='The alert in plain Spanish')
    has_action = graphene.Boolean(required=True, description='A buy the owner chose is prepared on trigger')
    last_triggered_at = graphene.DateTime()
    created_at = graphene.DateTime(required=True)


class SmartAccountSimpleResultType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountSimpleResult'
    success = graphene.Boolean(required=True)
    error_code = graphene.String()
    error_message = graphene.String()


# ── builders ────────────────────────────────────────────────────────────

def _asset_type(asset) -> SmartAccountAssetType:
    return SmartAccountAssetType(
        key=asset.key, kind=asset.kind, symbol=asset.symbol, name=asset.name, address=asset.address,
        units=str(asset.units), decimals=asset.decimals, value_usd=assets_mod.money(asset.value_usd),
        can_pay_fee=asset.can_pay_fee)


def _claim_type(claim) -> SmartAccountClaimType | None:
    if claim is None:
        return None
    return SmartAccountClaimType(
        state=claim.display_state(), initiated_at=claim.initiated_at, executable_at=claim.executable_at,
        cancelled_at=claim.cancelled_at, executed_at=claim.executed_at)


def _pending_claim(row):
    return row.claims.filter(state='pending').order_by('-initiated_at').first()


def _beneficiary_type(row) -> SmartAccountBeneficiaryType | None:
    if row is None:
        return None
    user = row.beneficiary_user
    return SmartAccountBeneficiaryType(
        designation_id=str(row.designation_id), state=row.state, name=services.display_name(user),
        handle=user.username or None, window_days=row.challenge_window_seconds // 86400,
        designated_at=row.designated_at or row.created_at, accepted_at=row.accepted_at,
        expires_at=row.expires_at if row.state == 'pending_acceptance' else None,
        cooldown_until=row.cooldown_until, claim=_claim_type(_pending_claim(row)))


def _rule_type(rule) -> SmartAccountRuleType:
    last = rule.runs.exclude(status__in=('pending', 'sent')).order_by('-scheduled_for').first()
    out = SmartAccountRuleType(
        id=str(rule.internal_id), onchain_id=str(rule.onchain_id) if rule.onchain_id is not None else None,
        kind=rule.kind, frequency=rule.frequency, amount_usd=format(rule.amount, 'f'), active=rule.active,
        next_run_at=services.next_run_shown(rule),
        last_run_at=last.updated_at if last else None, last_run_status=last.status if last else None,
        last_run_message=(last.message or None) if last else None)
    if rule.kind == 'send' and rule.payee_user is not None:
        out.payee_name = services.display_name(rule.payee_user)
        out.payee_handle = rule.payee_user.username or None
    if rule.kind == 'payout':
        out.payout_rail = rule.payout_rail or None
        if rule.payout_method is not None:
            out.payout_method_id = str(rule.payout_method.internal_id)
            out.payout_label = services.destination_title(rule.payout_method)
        elif rule.pagomovil_destination is not None:
            out.payout_method_id = str(rule.pagomovil_destination.internal_id)
            out.payout_label = services.destination_title(rule.pagomovil_destination)
    if rule.kind == 'card':
        # Pulled by the card issuer, never scheduled: no next run. The
        # card's name rides in payeeName so every build has a label.
        from . import cards
        out.next_run_at = None
        out.payee_name = cards.spender_label(rule.payee_address)
    if rule.kind == 'buy':
        out.asset_key = rule.asset_key or None
        resolved = assets_mod.resolve_asset_key(rule.asset_key) if rule.asset_key else None
        if resolved:
            symbol = resolved[1]
            out.asset_symbol = symbol.removesuffix('on') if resolved[0] == 'stock' else symbol
            out.asset_name = out.asset_symbol
    return out


def _offset_cursor(offset: int) -> str:
    return base64.b64encode(f'offset:{offset}'.encode()).decode()


def _cursor_offset(after) -> int:
    if not after:
        return 0
    try:
        text = base64.b64decode(after.encode()).decode()
        return max(0, int(text.split(':', 1)[1]) + 1)
    except Exception:  # noqa: BLE001 — a bad cursor is the first page
        return 0


def _page(items, first, after, edge_cls, connection_cls, node):
    start = _cursor_offset(after)
    size = max(1, min(int(first or 20), 100))
    window = list(items[start:start + size + 1])
    has_next = len(window) > size
    window = window[:size]
    edges = [edge_cls(node=node(item), cursor=_offset_cursor(start + i)) for i, item in enumerate(window)]
    return connection_cls(edges=edges, page_info=relay.PageInfo(
        has_next_page=has_next, has_previous_page=start > 0,
        start_cursor=edges[0].cursor if edges else None, end_cursor=edges[-1].cursor if edges else None))


def _viewer(info, *, require_wallet: bool = True):
    try:
        return context.resolve_viewer(info, require_wallet=require_wallet)
    except context.ContextError:
        return None


def _is_employee_context(info) -> bool:
    from users.jwt_context import get_jwt_business_context_with_validation, is_business_employee
    ctx = get_jwt_business_context_with_validation(info, required_permission=None, allow_smart=True)
    if not ctx or ctx.get('account_type') != 'business':
        return False
    return is_business_employee(info.context.user, ctx.get('business_id'))


def _has_balance(viewer) -> bool:
    """Display only (headline order): a failed read is 'no balance'."""
    try:
        signer = viewer.signer_address
        for token in (chain.cusd_plus_address(), chain.cusd_address()):
            if token and chain.balance_of(token, signer) > 0:
                return True
    except Exception:  # noqa: BLE001
        logger.info('smart account offer: balance read failed', exc_info=True)
    return False


# ── queries ─────────────────────────────────────────────────────────────

class SmartAccountInviteeType(graphene.ObjectType):
    class Meta:
        name = 'SmartAccountInvitee'
    username = graphene.String()
    # 'opening' while the opening holds the invitation, 'open' once used.
    state = graphene.String(required=True)


class SmartAccountInviterPreviewType(graphene.ObjectType):
    """Who an @usuario is before it is chosen (decision D22). The name only
    between people who have moved money with each other."""
    class Meta:
        name = 'SmartAccountInviterPreview'
    ok = graphene.Boolean(required=True)
    username = graphene.String()
    display_name = graphene.String()
    error_code = graphene.String()
    error_message = graphene.String()


class SmartAccountInvitationsType(graphene.ObjectType):
    """Free with an invitation (spec decisions 43 to 45). Its own query, so
    an older server's missing field never fails the offer query."""
    class Meta:
        name = 'SmartAccountInvitations'
    is_free = graphene.Boolean(required=True)
    # This person must be invited to open an account (registered after the launch).
    required = graphene.Boolean(required=True)
    # 'invitation_needed' | 'invitation_full' while they may not open one yet.
    reason = graphene.String()
    reason_message = graphene.String()
    inviter_username = graphene.String()
    can_invite = graphene.Boolean(required=True)
    left = graphene.Int(required=True)
    per_person = graphene.Int(required=True)
    # The viewer's own @usuario: their invite link (decision I2).
    username = graphene.String()
    # Who holds the viewer's invitations (decision D10). Resolved only when
    # asked: the app reads it in its own query.
    invitees = graphene.List(graphene.NonNull(SmartAccountInviteeType))

    # Did any of the viewer's Cuenta inteligente charges take money (D15: the
    # one-time "Desde hoy es gratis" notice). Its own app query, like invitees.
    paid_before = graphene.Boolean()

    def resolve_paid_before(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        from .models import SmartAccountCharge
        return SmartAccountCharge.objects.filter(smart_account__owner_user=user, fee_usd__gt=0).exists()

    def resolve_invitees(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return []
        from . import invitations
        return [SmartAccountInviteeType(**row) for row in invitations.invitees(user)]


class Query(graphene.ObjectType):
    smart_account_offer = graphene.Field(SmartAccountOfferType)
    smart_account_invitations = graphene.Field(SmartAccountInvitationsType)
    smart_account_inviter_preview = graphene.Field(
        SmartAccountInviterPreviewType, username=graphene.String(required=True))
    # The "¿Qué te hizo esperar?" sheet after the subscribe screen closes (funnel.exit_question).
    smart_account_exit_question = graphene.Field(lambda: SmartAccountExitQuestionType)
    smart_account = graphene.Field(SmartAccountType)
    smart_account_charges = graphene.Field(
        SmartAccountChargeConnection, first=graphene.Int(default_value=20), after=graphene.String())
    smart_account_move_preview = graphene.Field(SmartAccountMovePreviewType, direction=graphene.String(required=True))
    smart_account_payout_methods = graphene.List(graphene.NonNull(SmartAccountPayoutMethodType))
    smart_account_buyable_assets = graphene.Field(
        SmartAccountBuyableAssetConnection, search=graphene.String(),
        first=graphene.Int(default_value=30), after=graphene.String())
    inherited_accounts = graphene.List(graphene.NonNull(InheritedAccountType))
    beneficiary_designations = graphene.List(graphene.NonNull(BeneficiaryDesignationType))
    smart_account_claim_alert = graphene.Field(SmartAccountClaimAlertType)
    # ADDITION (decision 34): the owner's alerts, set through Confío IA+.
    smart_account_watches = graphene.List(graphene.NonNull(SmartAccountWatchType))
    # ADDITION (decision 35): the owner's Card rules with this period's room.
    smart_account_card_rules = graphene.List(graphene.NonNull(SmartAccountCardRuleType))

    def resolve_smart_account_card_rules(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        from . import cards
        from .models import SmartAccountCardPull
        own = context.own_account(viewer.user)
        if own is None:
            return []
        out = []
        for rule in RuleModel.objects.filter(smart_account=own, state='onchain', kind='card').order_by('id'):
            start, end, spent = cards.current_period(rule)
            pulls = SmartAccountCardPull.objects.filter(rule=rule).order_by('-block_number', '-id')[:10]
            out.append(SmartAccountCardRuleType(
                rule_id=str(rule.internal_id), spender_label=cards.spender_label(rule.payee_address),
                active=rule.active, cap_usd=cards.money(rule.amount), spent_usd=cards.money(spent),
                remaining_usd=cards.money(cards.remaining_usd(rule.amount, spent)),
                period_days=cards.period_days(rule.frequency), period_start=start, period_end=end,
                recent_pulls=[SmartAccountCardPullType(
                    pulled_at=p.pulled_at, usd_spent=cards.money(p.usd_spent),
                    usdt_out=cards.money(chain.usd(int(p.usdt_out_wei))), tx_hash=p.tx_hash) for p in pulls]))
        return out

    def resolve_smart_account_watches(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        from . import watches
        from .models import SmartAccountWatch
        own = context.own_account(viewer.user)
        if own is None:
            return []
        return [SmartAccountWatchType(
            watch_id=str(w.internal_id), has_action=bool(w.action), last_triggered_at=w.last_triggered_at,
            created_at=w.created_at,
            text=watches.describe(w.kind, asset_key=w.asset_key, currency=w.currency, threshold=w.threshold,
                                  action=w.action or None, topic=w.topic))
            for w in SmartAccountWatch.objects.filter(smart_account=own, active=True).order_by('-created_at')]

    def resolve_smart_account_exit_question(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        from . import funnel
        question = funnel.exit_question(user)
        return SmartAccountExitQuestionType(
            title=question['title'], options=[SmartAccountExitOptionType(**o) for o in question['options']])

    def resolve_smart_account_invitations(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        from . import invitations
        st = invitations.state(user)
        return SmartAccountInvitationsType(
            is_free=offer.is_free(), required=st['required'], reason=st['reason'],
            reason_message=invitations.BLOCKED.get(st['reason']) if st['reason'] else None,
            inviter_username=st['inviter_username'], can_invite=st['can_invite'], left=st['left'],
            per_person=st['per_person'], username=getattr(user, 'username', None) or None)

    def resolve_smart_account_inviter_preview(self, info, username):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        from users.abuse_prevention import AbusePreventionService
        allowed, _wait = AbusePreventionService.check_rate_limit(user.id, 'smart_invite_preview')
        if not allowed:
            return SmartAccountInviterPreviewType(ok=False, error_code='rate_limited',
                                                  error_message='Demasiados intentos. Inténtalo más tarde.')
        from . import invitations
        try:
            found = invitations.preview(user, username)
        except invitations.InvitationError as exc:
            return SmartAccountInviterPreviewType(ok=False, error_code=exc.code, error_message=exc.message)
        return SmartAccountInviterPreviewType(ok=True, username=found['username'],
                                              display_name=found['display_name'])

    def resolve_smart_account_offer(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        meta = dict(getattr(info.context, 'META', {}) or {})
        viewer = _viewer(info, require_wallet=False)
        personal = viewer is not None
        block = offer.subscribe_block(user, personal_context=personal, meta=meta)
        own = context.own_account(user) if personal else None
        has_account = own is not None and own.status != 'none'
        headline = 'beneficiary_first' if (viewer is not None and viewer.signer_address
                                           and _has_balance(viewer)) else 'automation_first'
        beneficiary_on = offer.beneficiary_enabled(user.pk)
        order = [k for k in offer.HEADLINE_ORDER[headline]]
        if offer.is_free():
            # Nothing is sold: Confío IA leads the list (2026-12-07).
            order = ['assistant'] + [k for k in order if k != 'assistant']
        plans = offer.plans()
        cheapest = min(Decimal(p['price_usd']) for p in plans)
        if offer.is_free():
            # Released builds gate their fund screen on a minimum above zero
            # (SmartAccountFundScreen `minCents > 0`): one cent keeps their
            # "Revisar" reachable. New builds read isFree and need nothing.
            cheapest = max(cheapest, Decimal('0.01'))
        # The full pitch for every personal, non-employee viewer on a build
        # that has the real screens, whatever SMART_ACCOUNT_ENABLED or the
        # factory say (founder, 2026-11-21): those gate signing only
        # (canSubscribe, blockedReason), never what the offer shows.
        if block is None and personal and offer.subscribe_in_flight(user, own):
            block = 'opening'
        if block == 'identity':
            # Documents already with the reviewers: "verify" would send them to start again.
            try:
                from assistant.suggestions import waits_on_review
                if waits_on_review(user):
                    block = 'identity_review'
            except Exception:  # noqa: BLE001 - the plain reason stands
                logger.warning('smart account offer: review state unknown', exc_info=True)
        can_subscribe = block is None and not (own is not None and own.status in ('active', 'cancel_pending'))
        return SmartAccountOfferType(
            available=bool(personal and (offer.build_supported(meta) or has_account)),
            can_subscribe=can_subscribe,
            blocked_reason=offer.BLOCKED.get(block) if block else None,
            blocked_code=block,
            plans=[SmartAccountPlanType(**p) for p in plans],
            headline=headline,
            benefits=[SmartAccountBenefitType(key=k, **dict(zip(('title', 'body'), offer.benefit(
                k, crypto=offer.crypto_investing_enabled(user, meta), meta=meta)))) for k in order],
            disclosures=offer.disclosures(),
            beneficiary_risk_disclosure=list(offer.BENEFICIARY_RISK_DISCLOSURE),
            beneficiary_enabled=beneficiary_on,
            investing_crypto_enabled=offer.crypto_investing_enabled(user, meta),
            payout_rails=offer.payout_rails(),
            payout_rail_options=[SmartAccountPayoutRailType(**o) for o in offer.payout_rail_options()],
            dollar=offer.viewer_dollar(user, meta),
            min_first_deposit_usd=format(cheapest, 'f'),
        )

    def resolve_smart_account(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        from assistant.billing import has_plus
        own = context.own_account(viewer.user)
        base = dict(window_options_days=list(offer.WINDOW_OPTIONS_DAYS),
                    default_window_days=offer.DEFAULT_WINDOW_DAYS,
                    beneficiary_enabled=offer.beneficiary_enabled(viewer.user.pk))
        opening = offer.subscribe_in_flight(viewer.user, own)
        if own is None:
            return SmartAccountType(status='opening' if opening else 'none', assets=[], rules=[],
                                    assistant_plus=False, **base)
        from . import reconcile
        reconcile.refresh_derived(own)
        # Unknown holdings are an error for this field, never an empty list.
        held = assets_mod.assets_of(own.contract_address, include_zero_dollars=False)
        dollars = assets_mod.dollars_usd(held)
        billing = None
        if own.status in ('active', 'cancel_pending', 'expired') and own.plan:
            renewal = own.next_plan or own.plan
            try:
                fee = chain.usd(chain.account_view(own.contract_address, 'feeUsd'))
            except Exception:  # noqa: BLE001 — display falls back to the offer price
                fee = Decimal(offer.price_usd(renewal))
            due = own.billing_status != 'current'
            candidates = None
            if due and dollars < fee:
                from .automation import sale_candidate_symbols
                candidates = sale_candidate_symbols(own)
            billing = SmartAccountBillingType(
                status=own.billing_status, plan=own.plan, next_plan=own.next_plan or None,
                fee_usd=assets_mod.money(fee), paid_until=own.paid_until,
                cancel_requested=own.cancel_requested_at is not None,
                returns_at=own.paid_until if own.cancel_requested_at is not None else None,
                shortfall_usd=assets_mod.money(fee - dollars) if (due and dollars < fee) else None,
                notice_started_at=own.notice_started_at, sale_allowed_at=own.sale_allowed_at,
                sale_candidates=candidates)
        rows = BeneficiaryModel.objects.filter(smart_account=own).select_related('beneficiary_user')
        accepted = rows.filter(state__in=('active', 'stale_address')).order_by('-accepted_at').first()
        pending = rows.filter(state__in=('pending_acceptance', 'declined', 'lapsed')).order_by('-id').first()
        if pending is not None and accepted is not None and pending.id < accepted.id:
            pending = None
        rules = (RuleModel.objects.filter(smart_account=own, state='onchain')
                 .select_related('payee_user', 'payout_method', 'pagomovil_destination').order_by('id'))
        return SmartAccountType(
            status='opening' if opening else own.status, contract_address=own.contract_address,
            total_usd=assets_mod.money(assets_mod.total_usd(held)), dollars_usd=assets_mod.money(dollars),
            billing=billing, assets=[_asset_type(a) for a in held], rules=[_rule_type(r) for r in rules],
            beneficiary=_beneficiary_type(accepted), pending_beneficiary=_beneficiary_type(pending),
            assistant_plus=bool(own.subscription_current() and has_plus(viewer.user)), **base)

    def resolve_smart_account_charges(self, info, first=20, after=None):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        own = context.own_account(viewer.user)
        charges = ChargeModel.objects.filter(smart_account=own).order_by('-charged_at', '-id') if own else []
        return _page(charges, first, after, SmartAccountChargeEdge, SmartAccountChargeConnection,
                     lambda c: SmartAccountChargeType(
                         id=str(c.pk), charged_at=c.charged_at, period_start=c.period_start,
                         period_end=c.period_end, plan=c.plan, fee_usd=assets_mod.money(c.fee_usd),
                         paid_with=c.paid_with, tx_hash=c.tx_hash or None))

    def resolve_smart_account_move_preview(self, info, direction):
        viewer = _viewer(info)
        if viewer is None:
            return None
        try:
            # A first deposit is previewed before the account exists.
            preview = services.move_preview(viewer, direction, require_account=False)
        except services.PrepareError:
            return None
        rows = [SmartAccountMoveAssetType(
            key=r['asset'].key, symbol=r['asset'].symbol, name=r['asset'].name, units=str(r['asset'].units),
            decimals=r['asset'].decimals, value_usd=assets_mod.money(r['asset'].value_usd),
            included=r['included'], reason=r['reason']) for r in preview['rows']]
        rows += [SmartAccountMoveAssetType(key=n['key'], symbol=n['symbol'], name=n['name'], units='0',
                                           decimals=18, value_usd=None, included=False, reason=n['reason'])
                 for n in preview['notes']]
        return SmartAccountMovePreviewType(
            direction=direction, assets=rows,
            total_usd=assets_mod.money(assets_mod.total_usd(preview['included'])), batches=preview['batches'])

    def resolve_smart_account_payout_methods(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        return [_payout_method(row) for row in services.payout_method_rows(viewer)]

    def resolve_smart_account_buyable_assets(self, info, search=None, first=30, after=None):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        items = services.buyable_assets(viewer, search or '')
        return _page(items, first, after, SmartAccountBuyableAssetEdge, SmartAccountBuyableAssetConnection,
                     lambda a: SmartAccountBuyableAssetType(**a))

    def resolve_inherited_accounts(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        own = context.own_account(viewer.user)
        can_move = own is not None and own.status in ('active', 'cancel_pending')
        out = []
        for account in (SmartAccountModel.objects.filter(owner_user=viewer.user, status='inherited')
                        .filter(account__isnull=False)
                        .select_related('inherited_from_user', 'account').order_by('inherited_at')):
            held = assets_mod.assets_of(account.contract_address)
            out.append(InheritedAccountType(
                inherited_account_id=str(account.internal_id), contract_address=account.contract_address,
                from_name=services.display_name(account.inherited_from_user) if account.inherited_from_user else '',
                inherited_at=account.inherited_at, total_usd=assets_mod.money(assets_mod.total_usd(held)),
                assets=[_asset_type(a) for a in held], can_move_to_smart_account=can_move,
                account_index=account.account.account_index))
        return out

    def resolve_beneficiary_designations(self, info):
        viewer = _viewer(info, require_wallet=False)
        if viewer is None:
            return None
        now = timezone.now()
        out = []
        rows = (BeneficiaryModel.objects
                .filter(beneficiary_user=viewer.user, state__in=('pending_acceptance', 'active', 'declined', 'lapsed'))
                .select_related('smart_account', 'smart_account__owner_user').order_by('-id'))
        for row in rows:
            owner = row.smart_account.owner_user
            claim = _pending_claim(row)
            accepted = row.state == 'active'
            account_ok = row.smart_account.status in ('active', 'cancel_pending')
            cooling = row.cooldown_until is not None and row.cooldown_until > now
            out.append(BeneficiaryDesignationType(
                designation_id=str(row.designation_id), state=row.state,
                owner_name=services.display_name(owner), owner_handle=owner.username or None,
                window_days=row.challenge_window_seconds // 86400,
                designated_at=row.designated_at or row.created_at, accepted_at=row.accepted_at,
                expires_at=row.expires_at if row.state == 'pending_acceptance' else None,
                # Shown only after acceptance: the beneficiary's record for the direct path (6.7).
                contract_address=row.smart_account.contract_address if accepted else None,
                chain_name=CHAIN_NAME if accepted else None,
                cooldown_until=row.cooldown_until, claim=_claim_type(claim),
                can_claim=bool(accepted and account_ok and claim is None and not cooling),
                can_execute=bool(accepted and account_ok and claim is not None and claim.executable_at <= now)))
        return out

    def resolve_smart_account_claim_alert(self, info):
        """Owner-side alert, shown app-wide in EVERY account context: this
        one field therefore reads the user, not the active account."""
        user = getattr(info.context, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        own = context.own_account(user)
        if own is None:
            return None
        claim = (ClaimModel.objects.filter(beneficiary_row__smart_account=own, state='pending')
                 .select_related('beneficiary_row__beneficiary_user').order_by('-initiated_at').first())
        if claim is None:
            return None
        return SmartAccountClaimAlertType(
            beneficiary_name=services.display_name(claim.beneficiary_row.beneficiary_user),
            initiated_at=claim.initiated_at, executable_at=claim.executable_at,
            contract_address=own.contract_address.lower())


# ── mutations ───────────────────────────────────────────────────────────

def _batch_error(code: str, message: str) -> SmartAccountPreparedBatchType:
    return SmartAccountPreparedBatchType(success=False, error_code=code, error_message=message)


def _prepare(info, fn, *args, any_context: bool = False, **kwargs) -> SmartAccountPreparedBatchType:
    """Every prepare mutation: JWT viewer (personal or smart context only;
    business and employee contexts are refused), then the service.
    `any_context` is for prepareClaimCancel alone."""
    try:
        viewer = (context.resolve_owner_any_context(info) if any_context
                  else context.resolve_viewer(info))
    except context.ContextError as exc:
        return _batch_error(exc.code, exc.message)
    try:
        batch = fn(viewer, *args, **kwargs)
    except services.PrepareError as exc:
        return _batch_error(exc.code, exc.message)
    except Exception:  # noqa: BLE001 — nothing was prepared; the user retries
        logger.exception('smart account prepare failed (%s)', getattr(fn, '__name__', fn))
        return _batch_error('internal_error', 'No pudimos preparar la operación. Inténtalo de nuevo.')
    return SmartAccountPreparedBatchType(
        success=True, request_id=batch.request_id,
        calls=[SmartAccountCallType(to=c['to'], value_wei=str(c['value']), data=c['data']) for c in batch.calls],
        not_after=batch.not_after, summary=batch.summary, intent_kind=batch.kind)


def _prepare_mutation(name: str, fn, arguments: dict, doc: str = '', any_context: bool = False):
    """One Mutation class per SDL field, returning SmartAccountPreparedBatch."""
    def mutate(self, info, **kwargs):
        return _prepare(info, fn, any_context=any_context, **kwargs)
    attrs = {'Output': SmartAccountPreparedBatchType, 'mutate': mutate, '__doc__': doc or name,
             'Arguments': type('Arguments', (), arguments)}
    return type(name, (graphene.Mutation,), attrs)


def _subscribe(viewer, plan, disclosures_accepted, deposits=None):
    return services.prepare_subscribe(viewer, plan, deposits, disclosures_accepted)


def _move(viewer, direction, batch_index=0):
    return services.prepare_move_everything(viewer, direction, batch_index)


def _proposal(proposal_message_id, proposal_step):
    if proposal_message_id in (None, '') or proposal_step is None:
        return None
    return (proposal_message_id, proposal_step)


def _send_rule(viewer, payee_handle, amount_usd, frequency, rule_id=None, first_run_at=None,
               proposal_message_id=None, proposal_step=None):
    return services.prepare_send_rule(viewer, rule_id, payee_handle, amount_usd, frequency, first_run_at,
                                      proposal=_proposal(proposal_message_id, proposal_step))


def _payout_rule(viewer, payout_method_id, amount_usd, frequency, rule_id=None, first_run_at=None,
                 proposal_message_id=None, proposal_step=None):
    return services.prepare_payout_rule(viewer, rule_id, payout_method_id, amount_usd, frequency, first_run_at,
                                        proposal=_proposal(proposal_message_id, proposal_step))


def _buy_rule(viewer, asset_key, amount_usd, frequency, rule_id=None, first_run_at=None,
              proposal_message_id=None, proposal_step=None):
    return services.prepare_buy_rule(viewer, rule_id, asset_key, amount_usd, frequency, first_run_at,
                                     proposal=_proposal(proposal_message_id, proposal_step))


def _card_rule(viewer, spender, amount_usd, frequency, rule_id=None, first_run_at=None):
    return services.prepare_card_rule(viewer, rule_id, spender, amount_usd, frequency, first_run_at)


def _cancel_rule(viewer, rule_id, proposal_message_id=None, proposal_step=None):
    return services.prepare_cancel_rule(viewer, rule_id, proposal=_proposal(proposal_message_id, proposal_step))


def _inherited(viewer, inherited_account_id, destination, asset_keys=None):
    return services.prepare_inherited_withdraw(viewer, inherited_account_id, asset_keys, destination)


_S, _ID, _I, _B = graphene.String, graphene.ID, graphene.Int, graphene.Boolean
_DEPOSITS = graphene.List(graphene.NonNull(SmartAccountDepositInput))
# ADDITION (decision 34): the first run the owner chose, ISO-8601; optional,
# so builds that never send it are unchanged. Re-validated by the service.
_FIRST_RUN = _S(description='ISO-8601 first run (a weekday or a day of the month); null = from now')
# ADDITION: the Confío IA+ proposal step this rule screen came from (the
# assistant message id + the step's stepIndex), so a re-opened proposal
# skips the steps already signed. A label only; optional.
_PROPOSAL = {'proposal_message_id': _ID(), 'proposal_step': _I()}

PrepareSmartAccountSubscribe = _prepare_mutation('PrepareSmartAccountSubscribe', _subscribe, {
    'plan': _S(required=True), 'deposits': _DEPOSITS, 'disclosures_accepted': _B(required=True)})
PrepareSmartAccountDeposit = _prepare_mutation(
    'PrepareSmartAccountDeposit', lambda viewer, deposits: services.prepare_deposit(viewer, deposits),
    {'deposits': graphene.List(graphene.NonNull(SmartAccountDepositInput), required=True)})
PrepareSmartAccountMoveEverything = _prepare_mutation('PrepareSmartAccountMoveEverything', _move, {
    'direction': _S(required=True), 'batch_index': _I(default_value=0)})
PrepareSmartAccountWithdraw = _prepare_mutation(
    'PrepareSmartAccountWithdraw', lambda viewer, asset_key, units: services.prepare_withdraw(viewer, asset_key, units),
    {'asset_key': _S(required=True), 'units': _S(required=True)})
PrepareSmartAccountPlanChange = _prepare_mutation(
    'PrepareSmartAccountPlanChange', lambda viewer, plan: services.prepare_plan_change(viewer, plan),
    {'plan': _S(required=True)})
PrepareSmartAccountCancel = _prepare_mutation('PrepareSmartAccountCancel', services.prepare_cancel, {})
PrepareSmartAccountUndoCancel = _prepare_mutation('PrepareSmartAccountUndoCancel', services.prepare_undo_cancel, {})
PrepareSmartAccountSendRule = _prepare_mutation('PrepareSmartAccountSendRule', _send_rule, {
    'rule_id': _ID(), 'payee_handle': _S(required=True), 'amount_usd': _S(required=True),
    'frequency': _S(required=True), 'first_run_at': _FIRST_RUN, **_PROPOSAL})
PrepareSmartAccountPayoutRule = _prepare_mutation('PrepareSmartAccountPayoutRule', _payout_rule, {
    'rule_id': _ID(), 'payout_method_id': _S(required=True), 'amount_usd': _S(required=True),
    'frequency': _S(required=True), 'first_run_at': _FIRST_RUN, **_PROPOSAL})
PrepareSmartAccountBuyRule = _prepare_mutation('PrepareSmartAccountBuyRule', _buy_rule, {
    'rule_id': _ID(), 'asset_key': _S(required=True), 'amount_usd': _S(required=True),
    'frequency': _S(required=True), 'first_run_at': _FIRST_RUN, **_PROPOSAL})
# ADDITION (decision 35): its own mutation, off until
# SMART_ACCOUNT_CARD_RULES_ENABLED. No proposal tag: Confío IA+ never
# proposes a Card rule.
PrepareSmartAccountCardRule = _prepare_mutation('PrepareSmartAccountCardRule', _card_rule, {
    'rule_id': _ID(), 'spender': _S(required=True, description="The card issuer's allowlisted spender address"),
    'amount_usd': _S(required=True, description='Most the card may take per period, gross of the exit fee'),
    'frequency': _S(required=True), 'first_run_at': _FIRST_RUN})
PrepareSmartAccountCancelRule = _prepare_mutation(
    'PrepareSmartAccountCancelRule', _cancel_rule, {'rule_id': _ID(required=True), **_PROPOSAL})
# ADDITION (spec 7.3 lists it; the frozen SDL has no trade mutation): wraps a
# router call built from the existing quote flow in account.trade(...).
PrepareSmartAccountTrade = _prepare_mutation(
    'PrepareSmartAccountTrade', lambda viewer, venue, data: services.prepare_trade(viewer, venue, data),
    {'venue': _S(required=True, description="'stock' or 'crypto'"),
     'data': _S(required=True, description='Router calldata (buyWithSavings/sellToSavings or buy/sell)')})
PrepareBeneficiaryDesignation = _prepare_mutation(
    'PrepareBeneficiaryDesignation',
    lambda viewer, beneficiary_handle, window_days, disclosure_accepted: services.prepare_designation(
        viewer, beneficiary_handle, window_days, disclosure_accepted),
    {'beneficiary_handle': _S(required=True), 'window_days': _I(required=True),
     'disclosure_accepted': _B(required=True)})
PrepareBeneficiaryDesignationWithdrawal = _prepare_mutation(
    'PrepareBeneficiaryDesignationWithdrawal', services.prepare_designation_withdrawal, {})
PrepareBeneficiaryRemoval = _prepare_mutation('PrepareBeneficiaryRemoval', services.prepare_beneficiary_removal, {})
# From EVERY context of the owner (personal, business owner, employee, smart):
# it acts on the JWT user's own account and is signed with the personal key.
PrepareClaimCancel = _prepare_mutation('PrepareClaimCancel', services.prepare_claim_cancel, {},
                                       any_context=True)
# ADDITION: re-names the current beneficiary with a new window.
PrepareBeneficiaryWindowChange = _prepare_mutation(
    'PrepareBeneficiaryWindowChange',
    lambda viewer, window_days: services.prepare_window_change(viewer, window_days),
    {'window_days': _I(required=True)})
PrepareBeneficiaryAcceptance = _prepare_mutation(
    'PrepareBeneficiaryAcceptance', lambda viewer, designation_id: services.prepare_acceptance(viewer, designation_id),
    {'designation_id': _S(required=True)})
PrepareBeneficiaryClaim = _prepare_mutation(
    'PrepareBeneficiaryClaim', lambda viewer, designation_id: services.prepare_claim(viewer, designation_id),
    {'designation_id': _S(required=True)})
PrepareBeneficiaryClaimExecute = _prepare_mutation(
    'PrepareBeneficiaryClaimExecute',
    lambda viewer, designation_id: services.prepare_claim_execute(viewer, designation_id),
    {'designation_id': _S(required=True)})
PrepareInheritedWithdraw = _prepare_mutation('PrepareInheritedWithdraw', _inherited, {
    'inherited_account_id': _S(required=True), 'asset_keys': graphene.List(graphene.NonNull(graphene.String)),
    'destination': _S(required=True)})


class DeclineBeneficiaryDesignation(graphene.Mutation):
    """Server-only: records declined_at, tells the owner, sends no transaction."""
    class Arguments:
        designation_id = graphene.String(required=True)

    Output = SmartAccountSimpleResultType

    def mutate(self, info, designation_id):
        try:
            viewer = context.resolve_viewer(info)
            services.decline_designation(viewer, designation_id)
        except context.ContextError as exc:
            return SmartAccountSimpleResultType(success=False, error_code=exc.code, error_message=exc.message)
        except services.PrepareError as exc:
            return SmartAccountSimpleResultType(success=False, error_code=exc.code, error_message=exc.message)
        return SmartAccountSimpleResultType(success=True)


class SaveSmartAccountPagoMovilDestination(graphene.Mutation):
    """Server-only: saves a Venezuelan Pago Móvil beneficiary for bank
    payment rules (the VE send's validation). No transaction; a rule naming
    it is still created with prepareSmartAccountPayoutRule and Face."""
    class Arguments:
        phone = graphene.String(required=True)
        bank_code = graphene.String(required=True)
        id_number = graphene.String(required=True, description='Cédula, e.g. V12345678')
        holder_name = graphene.String(required=True)

    Output = SmartAccountPagoMovilDestinationResultType

    def mutate(self, info, phone, bank_code, id_number, holder_name):
        result = SmartAccountPagoMovilDestinationResultType
        try:
            viewer = context.resolve_viewer(info)
            row = services.save_pagomovil_destination(viewer, phone, bank_code, id_number, holder_name)
        except context.ContextError as exc:
            return result(success=False, error_code=exc.code, error_message=exc.message)
        except services.PrepareError as exc:
            return result(success=False, error_code=exc.code, error_message=exc.message)
        except Exception:  # noqa: BLE001 — nothing saved; the user retries
            logger.exception('smart account: saving a Pago Móvil destination failed')
            return result(success=False, error_code='internal_error',
                          error_message='No pudimos guardar el destino. Inténtalo de nuevo.')
        return result(success=True, payout_method=_pagomovil_method(row, True))


class SaveSmartAccountClabeDestination(graphene.Mutation):
    """Server-only: saves a Mexican CLABE to the owner's address book (the
    personal account's saved recipients, Enviar's own save path) for bank
    payment rules. No transaction; a rule naming it is still created with
    prepareSmartAccountPayoutRule and Face."""
    class Arguments:
        clabe = graphene.String(required=True, description='18 digits with a valid check digit')
        holder_name = graphene.String(description='Optional: the holder as the owner writes it (not bank-verified)')

    Output = SmartAccountPagoMovilDestinationResultType

    def mutate(self, info, clabe, holder_name=None):
        result = SmartAccountPagoMovilDestinationResultType
        try:
            viewer = context.resolve_viewer(info)
            row = services.save_clabe_destination(viewer, clabe, holder_name or '')
            method = services.payout_method_row(viewer, row.internal_id)
        except context.ContextError as exc:
            return result(success=False, error_code=exc.code, error_message=exc.message)
        except services.PrepareError as exc:
            return result(success=False, error_code=exc.code, error_message=exc.message)
        except Exception:  # noqa: BLE001 — nothing to undo; the user retries
            logger.exception('smart account: saving a CLABE destination failed')
            return result(success=False, error_code='internal_error',
                          error_message='No pudimos guardar la CLABE. Inténtalo de nuevo.')
        if method is None:
            return result(success=False, error_code='payout_method_unverified',
                          error_message=services.MESSAGES['payout_method_unverified'])
        return result(success=True, payout_method=_payout_method(method))


class DeleteSmartAccountWatch(graphene.Mutation):
    """Server-only: the owner deletes one of their alerts (moves no money)."""
    class Arguments:
        watch_id = graphene.String(required=True)

    Output = SmartAccountSimpleResultType

    def mutate(self, info, watch_id):
        from . import watches
        try:
            viewer = context.resolve_viewer(info, require_wallet=False)
        except context.ContextError as exc:
            return SmartAccountSimpleResultType(success=False, error_code=exc.code, error_message=exc.message)
        if not watches.delete(viewer.user, watch_id):
            return SmartAccountSimpleResultType(success=False, error_code='not_found',
                                                error_message='Esa alerta ya no existe.')
        return SmartAccountSimpleResultType(success=True)


class SmartAccountExitOptionType(graphene.ObjectType):
    key = graphene.String(required=True)
    label = graphene.String(required=True)


class SmartAccountExitQuestionType(graphene.ObjectType):
    title = graphene.String(required=True)
    options = graphene.List(graphene.NonNull(SmartAccountExitOptionType), required=True)


class SmartAccountExitReasonType(graphene.ObjectType):
    success = graphene.Boolean()


class RecordSmartAccountExitReason(graphene.Mutation):
    """Why the person left the subscribe screen without opening the account,
    one tap (smart_account.funnel.record_exit). Never an error to the user."""

    class Arguments:
        reason = graphene.String(required=True)
        plan = graphene.String(required=False)

    Output = SmartAccountExitReasonType

    def mutate(self, info, reason, plan=None):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return SmartAccountExitReasonType(success=False)
        from . import funnel
        return SmartAccountExitReasonType(
            success=funnel.record_exit(user, (reason or '').strip().lower(), plan=(plan or '').strip().lower()))


class ChooseSmartAccountInviter(graphene.Mutation):
    """The person names who invites them to Cuenta inteligente (open point
    I2), when their referrer cannot. Moves no money."""
    class Arguments:
        username = graphene.String(required=True)

    Output = SmartAccountSimpleResultType

    @classmethod
    def mutate(cls, root, info, username):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return SmartAccountSimpleResultType(success=False, error_code='auth', error_message='Inicia sesión.')
        from users.abuse_prevention import AbusePreventionService
        allowed, _wait = AbusePreventionService.check_rate_limit(user.id, 'smart_invite_choose')
        if not allowed:
            return SmartAccountSimpleResultType(success=False, error_code='rate_limited',
                                                error_message='Demasiados intentos. Inténtalo más tarde.')
        from . import invitations
        from users.jwt_context import get_jwt_business_context_with_validation
        try:
            context = get_jwt_business_context_with_validation(info, required_permission=None)
        except Exception:
            context = None
        # A business account never records a referral (SetReferrer refuses).
        business = bool(context and context.get('account_type') == 'business')
        try:
            invitations.choose(user, username, record_referral=not business)
        except invitations.InvitationError as exc:
            return SmartAccountSimpleResultType(success=False, error_code=exc.code, error_message=exc.message)
        return SmartAccountSimpleResultType(success=True)


class Mutation(graphene.ObjectType):
    choose_smart_account_inviter = ChooseSmartAccountInviter.Field()
    record_smart_account_exit_reason = RecordSmartAccountExitReason.Field()
    delete_smart_account_watch = DeleteSmartAccountWatch.Field()
    save_smart_account_pago_movil_destination = SaveSmartAccountPagoMovilDestination.Field()
    save_smart_account_clabe_destination = SaveSmartAccountClabeDestination.Field()
    prepare_smart_account_subscribe = PrepareSmartAccountSubscribe.Field()
    prepare_smart_account_deposit = PrepareSmartAccountDeposit.Field()
    prepare_smart_account_move_everything = PrepareSmartAccountMoveEverything.Field()
    prepare_smart_account_withdraw = PrepareSmartAccountWithdraw.Field()
    prepare_smart_account_plan_change = PrepareSmartAccountPlanChange.Field()
    prepare_smart_account_cancel = PrepareSmartAccountCancel.Field()
    prepare_smart_account_undo_cancel = PrepareSmartAccountUndoCancel.Field()
    prepare_smart_account_send_rule = PrepareSmartAccountSendRule.Field()
    prepare_smart_account_payout_rule = PrepareSmartAccountPayoutRule.Field()
    prepare_smart_account_buy_rule = PrepareSmartAccountBuyRule.Field()
    prepare_smart_account_cancel_rule = PrepareSmartAccountCancelRule.Field()
    prepare_smart_account_card_rule = PrepareSmartAccountCardRule.Field()
    prepare_smart_account_trade = PrepareSmartAccountTrade.Field()
    prepare_beneficiary_designation = PrepareBeneficiaryDesignation.Field()
    prepare_beneficiary_designation_withdrawal = PrepareBeneficiaryDesignationWithdrawal.Field()
    prepare_beneficiary_removal = PrepareBeneficiaryRemoval.Field()
    prepare_claim_cancel = PrepareClaimCancel.Field()
    prepare_beneficiary_window_change = PrepareBeneficiaryWindowChange.Field()
    prepare_beneficiary_acceptance = PrepareBeneficiaryAcceptance.Field()
    decline_beneficiary_designation = DeclineBeneficiaryDesignation.Field()
    prepare_beneficiary_claim = PrepareBeneficiaryClaim.Field()
    prepare_beneficiary_claim_execute = PrepareBeneficiaryClaimExecute.Field()
    prepare_inherited_withdraw = PrepareInheritedWithdraw.Field()
