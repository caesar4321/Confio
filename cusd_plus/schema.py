# Confío Dollar+ (cUSD+) — GraphQL seam for the savings product.
#
# STATUS: live cUSD+ and Ondo Stocks query/mutation seam. Execution remains
# operationally fail-closed behind deployment/configuration flags; the schema
# itself is shared by the Daphne API and the mobile client.
#
# Contract for the real implementation (locked decisions):
# - net_apy_pct is SERVER-DERIVED: USDY oracle gross (RWADynamicOracle) minus
#   Confío's 15% share. Never hardcoded — rates float with US Treasuries.
# - balance_usd is the USD value of the user's accumulating shares. Share
#   counts are NEVER exposed anywhere in the API (decision A).
# - Account context comes from the JWT (get_jwt_business_context_with_validation
#   for business accounts) — never from client parameters.
# - Quoting is CLIENT-side (decision (b)): the app prices the Allbridge leg
#   with ported pool math; cusdPlusConvertParams supplies threshold/fee/kill
#   switch. `paused` maps to the amber state in ConvertAhorroScreen.

import functools
import json
import logging
import re
import secrets
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from pathlib import Path

import graphene
from django.utils import timezone

logger = logging.getLogger(__name__)

_GM_SYMBOL_RE = re.compile(r'^[A-Za-z0-9]{1,24}$')
_GM_ADDRESS_RE = re.compile(r'^0x[0-9a-fA-F]{40}$')
_GM_BYTES32_RE = re.compile(r'^0x[0-9a-fA-F]{64}$')
_SPONSOR_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9_-]{16,80}$')


def _stock_execution_ready():
    """Return True only when every Confío app execution rail is wired."""
    from django.conf import settings

    return bool(
        getattr(settings, 'CUSD_PLUS_STOCK_TRADING_ENABLED', False)
        and getattr(settings, 'CUSD_PLUS_STOCK_ROUTER_ADDRESS', '')
        and getattr(settings, 'CUSD_PLUS_7702_ENABLED', False)
        and getattr(settings, 'CUSD_PLUS_BATCH_DELEGATE_ADDRESS', '')
        and _stock_fee_policy_ready()
    )


def _stock_fee_policy_ready():
    """At least one fee cap is sponsorable (legacy 30 bps and/or router v2)."""
    from .stock_fees import accepted_fee_caps

    return bool(accepted_fee_caps())


def _trading_stats_type(stats):
    if stats is None:
        return None
    return GmTradingStatsType(
        total_usd=stats.total_usd, buy_usd=stats.buy_usd, sell_usd=stats.sell_usd,
        buy_count=stats.buy_count, sell_count=stats.sell_count, trader_count=stats.trader_count,
        median_buy_usd=stats.median_buy_usd, since=stats.since,
        top_assets=[GmTradingTopAssetType(
            symbol=a.symbol, ticker=a.ticker,
            name=_display_name(a.name) if getattr(a, 'kind', 'stock') == 'stock' else a.name,
            trade_count=a.trade_count, trader_count=a.trader_count,
            asset_kind=getattr(a, 'kind', 'stock')) for a in stats.top_assets],
    )


def _invest_surfaces_enabled(user, info) -> bool:
    """Stocks (Ondo eligibility) or Bitcoin & gold (crypto policy)."""
    from . import crypto_risk

    meta = getattr(info.context, 'META', {}) or {}
    return _stock_surfaces_enabled(user, meta) or crypto_risk.surfaces_enabled(user, meta)


def _stock_surfaces_enabled(user, request_meta) -> bool:
    """Issuer eligibility plus the global discovery kill switch."""
    from django.conf import settings

    return bool(
        getattr(settings, 'CUSD_PLUS_STOCKS_ENABLED', False)
        and _stock_issuer_eligible(user, request_meta)
    )


def _stock_issuer_eligible(user, request_meta) -> bool:
    """Ondo's acquisition/redemption policy, independent of UI switches.

    Without the minors layer: a known minor who already holds stocks can
    still see and SELL them. Buys add it back through
    check_stock_buy_eligibility (security/minors.py)."""
    from .eligibility import ONDO_POLICY

    return ONDO_POLICY.evaluate(user, request_meta or {}, include_age=False).allowed


def _stock_buy_enabled(user, request_meta) -> bool:
    """All visibility and country policy gates for a new stock purchase."""
    from .eligibility import check_stock_buy_eligibility

    return (
        _stock_surfaces_enabled(user, request_meta)
        and check_stock_buy_eligibility(user, request_meta)
    )


def _acquire_gm_quote_lock(cache, lock_key, timeout=30):
    """Acquire an owner-safe quote lock and return its release callback.

    Production uses django-redis' token-owned Lua lock. LocMemCache has no
    distributed lock API, so tests/local development use a unique cache token
    and only remove the key while they still own it.
    """
    if hasattr(cache, 'lock'):
        lock = cache.lock(lock_key, timeout=timeout, blocking_timeout=0)
        if not lock.acquire(blocking=False):
            return None

        def release():
            try:
                lock.release()
            except Exception:  # expired/reacquired locks are not ours to delete
                logger.warning('GM quote lock expired before release: %s', lock_key)

        return release

    token = secrets.token_urlsafe(24)
    if not cache.add(lock_key, token, timeout):
        return None

    def release():
        if cache.get(lock_key) == token:
            cache.delete(lock_key)

    return release


def _validated_gm_trade_request(symbol, side, notional_value, duration):
    from django.conf import settings

    symbol = (symbol or '').strip()
    side = (side or '').strip().lower()
    duration = (duration or '').strip().lower()
    if not _GM_SYMBOL_RE.fullmatch(symbol):
        raise ValueError('BAD_SYMBOL')
    if side not in ('buy', 'sell'):
        raise ValueError('BAD_SIDE')
    if duration not in ('short', 'long'):
        raise ValueError('BAD_DURATION')
    try:
        amount = Decimal(str(notional_value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError('BAD_NOTIONAL') from exc
    if not amount.is_finite() or amount < Decimal('1'):
        raise ValueError('BAD_NOTIONAL')
    if amount > Decimal(str(getattr(settings, 'CUSD_PLUS_GM_MAX_TRADE_USD', 100_000))):
        raise ValueError('TRADE_TOO_LARGE')
    amount = amount.quantize(Decimal('0.000000000000000001'), rounding=ROUND_DOWN)
    return {
        'symbol': symbol,
        'side': side,
        'notional_value': format(amount, 'f'),
        'duration': duration,
    }


def _normalize_gm_quote(data, request, *, binding):
    from . import gm_api

    chain_id = str(data.get('chainId') or '')
    # Ondo documents this as the strings "0"/"1", but accepting the JSON
    # number 0 as an equivalent response avoids treating a valid buy as
    # missing merely because an upstream serializer changed representation.
    side_value = data.get('side')
    side = '' if side_value is None else str(side_value)
    asset = str(data.get('assetAddress') or '')
    quantity = int(data.get('tokenAmount') or 0)
    price = int(data.get('price') or 0)
    notional_wei = int(Decimal(request['notional_value']) * Decimal(10 ** 18))
    quote_cost = quantity * price // 10 ** 18
    if chain_id != '56' or side != ('0' if request['side'] == 'buy' else '1'):
        raise gm_api.GmApiError('BAD_ONDO_RESPONSE', 'Ondo returned a mismatched chain or side', 502)
    if str(data.get('symbol') or '') != request['symbol'] or not _GM_ADDRESS_RE.fullmatch(asset):
        raise gm_api.GmApiError('BAD_ONDO_RESPONSE', 'Ondo returned a mismatched asset', 502)
    # Ondo may round the signed token quantity a few wei above or below the
    # requested notional. Mirror the router's one-micro-USDT tolerance in
    # either direction, and settle at no less than the signed quote cost.
    if quantity <= 0 or price <= 0 or abs(notional_wei - quote_cost) > 10 ** 12:
        raise gm_api.GmApiError('BAD_ONDO_RESPONSE', 'Ondo returned inconsistent quote arithmetic', 502)
    notional_wei = max(notional_wei, quote_cost)

    result = {
        'success': True,
        'chain_id': chain_id,
        'symbol': request['symbol'],
        'ticker': str(data.get('ticker') or ''),
        'asset_address': asset,
        'side': side,
        'token_amount': str(quantity),
        'price': str(price),
        'notional_wei': str(notional_wei),
    }
    if binding:
        attestation_id = int(data.get('attestationId') or 0)
        expiration = int(data.get('expiration') or 0)
        user_id = str(data.get('userId') or '')
        signature = gm_api.decode_attestation_bytes(str(data.get('signature') or ''))
        additional = gm_api.decode_attestation_bytes(str(data.get('additionalData') or ''), size=32)
        if attestation_id <= 0 or expiration <= int(timezone.now().timestamp()):
            raise gm_api.GmApiError('BAD_ONDO_RESPONSE', 'Ondo returned an expired attestation', 502)
        if not _GM_BYTES32_RE.fullmatch(user_id) or len(bytes.fromhex(signature[2:])) != 65:
            raise gm_api.GmApiError('BAD_ONDO_RESPONSE', 'Ondo returned malformed authentication fields', 502)
        result.update({
            'attestation_id': str(attestation_id),
            'user_id': user_id,
            'expiration': float(expiration),
            'signature_hex': signature,
            'additional_data_hex': additional,
        })
    return result


def _gm_quote_error(exc):
    from .gm_api import GmApiError

    if isinstance(exc, GmApiError):
        logger.warning('Ondo GM quote rejected: %s', exc)
        return GmTradeQuoteType(success=False, error_code=exc.code, error_message=exc.message)
    code = str(exc) if isinstance(exc, ValueError) else 'QUOTE_UNAVAILABLE'
    if not isinstance(exc, ValueError):
        logger.exception('Ondo GM quote failed')
    return GmTradeQuoteType(success=False, error_code=code[:80], error_message='Quote unavailable')


def _sweepable_usdt_wei(user, bsc_address) -> int:
    """Exact sweepable amount for the summary, in BSC-USDT wei.

    Any failure degrades to 0 — mint NOTHING. The alternative is falling back
    to the displayed balance, which is exactly the stale/over-committed figure
    this field exists to replace.
    """
    if not bsc_address:
        return 0
    try:
        from . import vault as _v
        return _v.sweepable_usdt_wei(user, bsc_address)
    except Exception:  # noqa: BLE001
        logger.warning('sweepable usdt unavailable for %s — reporting 0', bsc_address)
        return 0


def _sweepable_usdt_usd(user, bsc_address) -> float:
    """Display-only compatibility projection of the exact wei amount."""
    return _sweepable_usdt_wei(user, bsc_address) / (10 ** 18)


class CusdPlusSummaryType(graphene.ObjectType):
    """Savings position for the active account (JWT context)."""
    balance_usd = graphene.Float(description="USD value of the position; share counts are never exposed")
    net_apy_pct = graphene.Float(description="Oracle gross minus Confío share; floats daily")
    gross_apy_pct = graphene.Float(description="USDY gross APY before Confío's share — for the transparency split (gross / fee / net)")
    earned_today_usd = graphene.Float()
    earned_month_usd = graphene.Float()
    sweepable_usdt_usd = graphene.Float(
        description='Raw USDT that may be auto-minted: a FRESH balance minus everything already committed (prepared sends, in-flight off-ramps, in-flight sagas). The client mints this, never the displayed balance.')
    sweepable_usdt_wei = graphene.String(
        description='Exact auto-mintable raw USDT in 18-decimal base units. Money-moving clients must use this string, never the Float projection.')
    savings_enabled = graphene.Boolean(description="Issuer geo-eligibility (Ondo): phone country AND request IP country, the same full set the mint gate enforces. Gates ENTRY only — exits are never gated")
    conversion_fee_bps = graphene.Int(description="Live USDT perimeter fee for client disclosure; 0 while rollout is disabled")
    stocks_enabled = graphene.Boolean(description="Server flag gating the Ondo Stocks surfaces (geofence-aware AND dark-launch flag)")
    stocks_trading_enabled = graphene.Boolean(description="Binding GM attestations and router settlement are enabled")
    stocks_buy_enabled = graphene.Boolean(description="Trading is enabled and this request is Ondo-entry eligible")
    cusd_deposits_paused = graphene.Boolean(description="cUSD phase-out: when True the app stops promoting new cUSD ramp deposits (UX steering only; the ramp stays operational)")
    usdt_balance_usd = graphene.Float(description="Transient raw wallet USDT-BSC awaiting foreground auto-conversion — display-grade, cached")
    usdt_balance_wei = graphene.String(description="Same balance in exact wei (string; 18dp) for MAX-send and mint math")
    cusd_balance_usd = graphene.Float(description="Universal cUSD-BSC payment balance; 1 token = 1 USD")
    cusd_balance_wei = graphene.String(description="Same cUSD balance in exact 18-decimal base units")
    confio_balance = graphene.Float(description="BEP-20 CONFIO held by the account (token count, not USD) — display-grade; 0 until the token address is configured")







class FeeReferralFriendType(graphene.ObjectType):
    """One friend this member invited, and whether they earn commission now.
    status: earning | needs_friend_verification | needs_your_verification |
    ended | same_person (the referrer's own other account) | unavailable (a
    suspension on either side or an unconfirmed same-person match,
    deliberately vague)."""
    referral_id = graphene.ID(required=True)
    display_name = graphene.String(required=True)
    status = graphene.String(required=True)
    ends_at = graphene.DateTime()
    can_remind = graphene.Boolean(required=True)


class FeeReferralPayoutType(graphene.ObjectType):
    """One of the member's own commissions: amount and time only."""
    id = graphene.ID(required=True)
    amount_usd = graphene.String(required=True)
    paid_at = graphene.DateTime(required=True)
    local_date = graphene.String(required=True, description="YYYY-MM-DD in the member's time zone")
    local_time = graphene.String(required=True, description="HH:MM in the member's time zone")


class RemindFeeReferralFriend(graphene.Mutation):
    """'Recordarle': push an invited friend a verification reminder (once a
    week per friend). error: not_found | already_verified | not_allowed | too_soon."""

    class Arguments:
        referral_id = graphene.ID(required=True)

    success = graphene.Boolean(required=True)
    error = graphene.String()

    @classmethod
    def mutate(cls, root, info, referral_id):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return cls(success=False, error='not_authenticated')
        from .fee_referral import ReminderError, remind_friend
        try:
            remind_friend(user, int(referral_id))
        except (ValueError, TypeError):
            return cls(success=False, error='not_found')
        except ReminderError as exc:
            return cls(success=False, error=exc.code)
        return cls(success=True)


class FeeReferralSummaryType(graphene.ObjectType):
    """The invite screens' commission card (cusd_plus/fee_referral.py)."""
    enabled = graphene.Boolean(required=True)
    share_bps = graphene.Int(required=True)
    fee_bps = graphene.Int(required=True)
    window_days = graphene.Int(required=True)
    viewer_verified = graphene.Boolean(required=True)
    month_total_usd = graphene.String(required=True)
    total_earned_usd = graphene.String(required=True)
    friends = graphene.List(graphene.NonNull(FeeReferralFriendType), required=True,
                            description="Newest invitations first, at most FRIENDS_LIST_MAX")
    friend_count = graphene.Int(required=True, description="All invitations, beyond the list cap")
    waiting_count = graphene.Int(required=True, description="Invited friends who still need to verify")
    earning_count = graphene.Int(required=True, description="Invitations earning commission now")
    no_commission_count = graphene.Int(required=True, description="Ended or not eligible")
    today = graphene.String(required=True, description="Today, YYYY-MM-DD in the member's time zone")
    monthly = graphene.List(graphene.NonNull(lambda: FeeReferralMonthType), required=True,
                            description="Last 6 calendar months (referrer's time zone), oldest first")


class FeeReferralMonthType(graphene.ObjectType):
    month = graphene.String(required=True, description="YYYY-MM")
    amount_usd = graphene.String(required=True)


class FeeReferralFriendsPageType(graphene.ObjectType):
    """One page of the member's invitations (newest first)."""
    total_count = graphene.Int(required=True)
    friends = graphene.List(graphene.NonNull(FeeReferralFriendType), required=True)


class FeeReferralArmType(graphene.ObjectType):
    """The call a fee-bearing sponsored batch puts FIRST so half of the cUSD
    border fee goes to the member's referrer (cusd_plus/fee_referral.py)."""
    to = graphene.String(required=True)
    data = graphene.String(required=True)
    share_bps = graphene.Int(required=True)


class CusdPlusConvertParamsType(graphene.ObjectType):
    """Decision (b), 2026-07-04: the CLIENT prices the bridge leg with the
    ported Allbridge pool math (apps/src/services/allbridgeQuote.ts, validated
    against the official SDK); the server owns only these guard/fee knobs.
    Contract-side floors (minUsdyOut / receive minimums) remain the hard
    protection — these params shape UX, they don't secure funds."""
    spread_threshold_bps = graphene.Int(description="Guard: max total conversion cost in bps (remote config)")
    confio_fee_bps = graphene.Int(description="Confío conversion fee — open pricing decision, 0 until set")
    min_amount_usd = graphene.Float()
    paused = graphene.Boolean(description="Kill switch: pause all conversions regardless of cost")
    gm_trade_fee_bps = graphene.Int(description="Stock trade fee for quote display; the router's on-chain stockFeeBps is authoritative")
    stock_router_address = graphene.String(description="Standalone ConfioStockRouter on BSC; null until deployed")
    vault_address = graphene.String(description="cUSD+ vault (proxy) on BSC — client targets this for leg C (subscribeAndMint/redeem)")
    cusd_address = graphene.String(description="cUSD vault (UUPS proxy) on BSC — universal non-yield dollar mint/redeem perimeter")
    # BNB auto-convert (mis-deposited BNB → USDT, the BSC mirror of the
    # ALGO→USDC auto-swap). Wei values travel as strings: they overflow
    # GraphQL Int and Float loses integer precision.
    bnb_auto_convert_enabled = graphene.Boolean(description="Master gate for the client-signed BNB→USDT auto-convert")
    pancake_router = graphene.String(description="PancakeSwap V2 router the swap targets (also relay-allowlisted, selector-guarded)")
    bnb_auto_convert_min_swap_wei = graphene.String(description="Skip swaps smaller than this (wei, as string)")
    bnb_auto_convert_keep_wei = graphene.String(description="BNB to leave at the address (live gas-dust target, wei as string; '0' once 7702 sponsorship is on)")
    bnb_auto_convert_slippage_bps = graphene.Int(description="Slippage floor applied to the getAmountsOut quote")
    # EIP-7702 sponsored batches (successor to gas dusting): when enabled,
    # the client signs one intent per action and the sponsor pays all gas.
    sponsored_7702_enabled = graphene.Boolean(description="Master gate for sponsor-paid type-4 batches")
    batch_delegate_address = graphene.String(description="ConfioBatchDelegate the EOA designates via 7702")
    bsc_send_enabled = graphene.Boolean(description="send/bsc_flow.py master gate — full-dollar sends (cUSD+ redeemed server-side when wallet USDT doesn't cover)")


# ── Ondo Stocks (GM) market data — server proxy of api.gm.ondo.finance ──
# Display data only (chain-first): execution prices come from attestation
# quotes at trade time; nothing money-touching reads these fields.

class GmAssetType(graphene.ObjectType):
    symbol = graphene.String(description="GM token symbol, e.g. TSLAon — the on-chain/trading id")
    ticker = graphene.String(description="Underlying ticker, e.g. TSLA — the display id")
    name = graphene.String()
    price_usd = graphene.Float()
    day_change_pct = graphene.Float()
    off_hours = graphene.Boolean(description="Tradable on weekends/holidays (per-asset, per Ondo)")
    sparkline24h = graphene.List(graphene.Float, description="Downsampled 24h price series for charts")
    logo_url = graphene.String(description="Served from OUR S3 mirror — the app never hotlinks third parties")


class GmShelfItemType(graphene.ObjectType):
    ticker = graphene.String()
    tagline = graphene.String()


class GmShelfType(graphene.ObjectType):
    key = graphene.String()
    title = graphene.String()
    subtitle = graphene.String()
    items = graphene.List(graphene.NonNull(GmShelfItemType))


class GmAssetWarningType(graphene.ObjectType):
    ticker = graphene.String()
    badge = graphene.String(description="Short label for list rows, e.g. 'Riesgo alto'")
    message = graphene.String(description="Plain-language banner shown on the asset's detail screen")


class GmHighlightsType(graphene.ObjectType):
    shelves = graphene.List(graphene.NonNull(GmShelfType))
    warnings = graphene.List(graphene.NonNull(GmAssetWarningType))


class GmComplexProductType(graphene.ObjectType):
    ticker = graphene.String()
    factor = graphene.Int(description="Daily exposure: 3 = three times the index, -3 = three times its fall, -1 = inverse")


class GmComplexProductsType(graphene.ObjectType):
    """Leveraged and inverse funds, and whether the signed-in person already
    confirmed they understand them (asked once, before the first purchase)."""
    version = graphene.Int(description="Disclosure version an acknowledgement must carry")
    acknowledged = graphene.Boolean()
    title = graphene.String(description="Heading of the disclosure the app shows before the first purchase")
    points = graphene.List(graphene.NonNull(graphene.String), description="The disclosure, one statement per item")
    products = graphene.List(graphene.NonNull(GmComplexProductType))


class GmHomeTileType(graphene.ObjectType):
    asset_count = graphene.Int(description="U.S. assets on offer (priced rows of the cached market)")
    invested_usd = graphene.Float(
        description="Marked-to-market total held by Confío users; null below GM_HOME_INVESTED_MIN_USD",
    )
    traded_usd = graphene.Float(
        description="All-time settled U.S. stock volume (buys + sales) traded in Confío; null when unreadable",
    )


def _legacy_display_fee_bps():
    from .stock_fees import legacy_display_fee_bps

    return legacy_display_fee_bps()


class StockFeePolicyType(graphene.ObjectType):
    """The single Confío fee a current build quotes and signs for stocks."""

    fee_bps = graphene.Int(required=True, description='Value to sign as maxFeeBps')
    mode = graphene.String(
        required=True,
        description="'perimeter' = cUSD's fee on the cUSD+ exit/entry (router v2); "
        "'router' = legacy 30 bps accrued by the router (router v1)",
    )


class PublicFeesType(graphene.ObjectType):
    """Confío's own fees, for the website's fee section."""

    conversion_fee_bps = graphene.Int(
        description="Fee to convert into or out of Confío dollars, read from the cUSD vault; "
        "0 while the fee is switched off; null when the chain is unreadable",
    )
    pay_fee_bps = graphene.Int(required=True, description="Confío Pay fee per payment")


class GmMarketType(graphene.ObjectType):
    session = graphene.String(description="core | extended | off-hours | closed")
    assets = graphene.List(graphene.NonNull(GmAssetType))


class GmTradeQuoteType(graphene.ObjectType):
    success = graphene.Boolean(required=True)
    error_code = graphene.String()
    error_message = graphene.String()
    attestation_id = graphene.String()
    user_id = graphene.String()
    chain_id = graphene.String()
    symbol = graphene.String()
    ticker = graphene.String()
    asset_address = graphene.String()
    side = graphene.String()
    token_amount = graphene.String()
    price = graphene.String()
    expiration = graphene.Float()
    signature_hex = graphene.String()
    additional_data_hex = graphene.String()
    notional_wei = graphene.String(description="Exact USDT notional supplied to GM and the router")


class GmCandleType(graphene.ObjectType):
    timestamp = graphene.Float(description="ms epoch")
    open = graphene.Float()
    high = graphene.Float()
    low = graphene.Float()
    close = graphene.Float()


class GmHoldingType(graphene.ObjectType):
    """One tokenized-stock position of the JWT account. Units are fine to
    expose for stocks (market convention) — the never-expose-share-counts
    rule is specific to cUSD+ (decision A)."""
    symbol = graphene.String(description="GM token symbol, e.g. TSLAon")
    ticker = graphene.String()
    name = graphene.String()
    units = graphene.Float()
    value_usd = graphene.Float(description="units × cached GM display price — display only, never settlement")
    day_change_pct = graphene.Float()


class ExitHeldTokenType(graphene.ObjectType):
    """A token the account holds, for the app's Emergency Exit memory: the
    exit's compiled lists miss tokens listed after the app's build, so the
    app remembers the address of everything it sees held."""
    symbol = graphene.String(required=True)
    address = graphene.String(required=True)
    kind = graphene.String(required=True, description="'ondo' or 'crypto'")


class GmCommunityAssetType(graphene.ObjectType):
    """Privacy-safe aggregate position. Wallets and per-asset holder counts
    stay on the staff dashboard, not in the client API."""
    symbol = graphene.String(required=True)
    ticker = graphene.String(required=True)
    name = graphene.String(required=True)
    value_usd = graphene.Float(required=True)
    share_pct = graphene.Float(required=True)


class GmCommunityType(graphene.ObjectType):
    value_usd = graphene.Float(required=True)
    holder_wallets = graphene.Int(required=True)
    positions = graphene.Int(required=True)
    as_of_block = graphene.Int()
    updated_at = graphene.DateTime(required=True)
    assets = graphene.NonNull(
        graphene.List(graphene.NonNull(GmCommunityAssetType))
    )


GM_COMMUNITY_MIN_ASSET_HOLDERS = 3


class GmTradingTopAssetType(graphene.ObjectType):
    symbol = graphene.String(required=True)
    ticker = graphene.String(required=True)
    name = graphene.String(required=True)
    trade_count = graphene.Int(required=True)
    trader_count = graphene.Int(required=True)
    asset_kind = graphene.String(description="'stock' | 'crypto': which detail screen the row opens")


class GmTradingStatsType(graphene.ObjectType):
    total_usd = graphene.Float(required=True)
    # Null unless both sides have enough distinct traders (privacy floor).
    buy_usd = graphene.Float()
    sell_usd = graphene.Float()
    buy_count = graphene.Int(required=True)
    sell_count = graphene.Int(required=True)
    trader_count = graphene.Int(required=True)
    median_buy_usd = graphene.Float(description="Typical purchase; null below enough purchases")
    since = graphene.DateTime()
    top_assets = graphene.NonNull(graphene.List(graphene.NonNull(GmTradingTopAssetType)),
                                  description="Most traded stocks, only those traded by enough people")


_NAME_NOISE = (
    ' Common Stock', ' Class A', ' Class B', ' Class C', ', Inc.', ' Inc.',
    ' Corporation', ' Corp.', ' Holdings', ' Ltd.', ' PLC', ' N.V.', ' S.A.',
)


def _display_name(raw: str) -> str:
    name = raw or ''
    for noise in _NAME_NOISE:
        name = name.replace(noise, '')
    return name.strip(' ,')


@functools.lru_cache(maxsize=1)
def _gm_descriptions() -> dict:
    """Curated plain-Spanish 'what is this' copy per underlying ticker.

    Written for people who have never bought a stock: what the company does
    or what the fund holds, in neutral words — no forecasts, no "seguro".
    Tickers without an entry get null and the app hides the card.
    """
    path = Path(__file__).parent / 'gm_descriptions.json'
    return json.loads(path.read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=1)
def _gm_highlights() -> dict:
    """Curated discovery shelves (LatAm names, crypto trackers) and the
    warnings for products that behave unlike a normal stock (leveraged and
    inverse funds). Server-side so a new listing needs no app release."""
    path = Path(__file__).parent / 'gm_highlights.json'
    return json.loads(path.read_text(encoding='utf-8'))


def _gm_listing(item) -> tuple[str, str, str] | None:
    """(symbol, ticker, display name) for an asset the explorer may list, or
    None. Ondo can publish a product before its data (Intelligent Portfolios
    arrived with no name, underlying ticker or market cap): never list a
    blank row. A curated name from gm_highlights.json wins (it also fixes
    Ondo's casing, e.g. "Blackrock"); else Ondo's name, else its underlying
    ticker; else hide it until one exists."""
    pm = item.get('primaryMarket') or {}
    um = item.get('underlyingMarket') or {}
    if not pm.get('symbol') or pm.get('price') is None:
        return None
    ticker = um.get('ticker') or pm['symbol'].removesuffix('on')
    name = (_gm_highlights().get('names') or {}).get(ticker) \
        or _display_name(um.get('name') or um.get('ticker') or '')
    if not name:
        return None
    return pm['symbol'], ticker, name


def _sparkline(history: list, points: int = 24) -> list:
    if not history:
        return []
    step = max(1, len(history) // points)
    series = [float(h['price']) for h in history[::step]]
    last = float(history[-1]['price'])
    if not series or series[-1] != last:
        series.append(last)
    return series


class Query(graphene.ObjectType):
    cusd_plus_summary = graphene.Field(CusdPlusSummaryType)
    cusd_plus_convert_params = graphene.Field(CusdPlusConvertParamsType)
    fee_referral_friends = graphene.Field(
        FeeReferralFriendsPageType,
        group=graphene.String(description="earning | waiting | you | none; empty = all"),
        search=graphene.String(),
        limit=graphene.Int(default_value=30),
        offset=graphene.Int(default_value=0),
        description="This member's invitations, searchable and paginated (every one reachable)",
    )
    fee_referral_payouts = graphene.List(
        graphene.NonNull(FeeReferralPayoutType),
        limit=graphene.Int(default_value=30),
        offset=graphene.Int(default_value=0),
        month=graphene.String(description="YYYY-MM in the member's time zone; empty = all"),
        description="This member's own referral commissions, newest first",
    )
    fee_referral_summary = graphene.Field(
        FeeReferralSummaryType,
        description="This member's referral commissions and each invited friend's status",
    )
    fee_referral_arm = graphene.Field(
        FeeReferralArmType,
        description="Referrer arm for this member's personal sponsored batches, or null (keep the whole fee)",
    )
    stock_wallet_address = graphene.String(
        description="Active JWT account's BSC address for an explicit self-verification link",
    )
    cusd_plus_conversions_in_flight = graphene.List(
        graphene.NonNull(lambda: CusdPlusConversionType),
    )
    gm_market = graphene.Field(GmMarketType)
    # Isolated on purpose: queried alone by current builds so older servers
    # that lack it never fail a shared query.
    stock_fee_policy = graphene.Field(StockFeePolicyType)
    stock_exit_buffer_bps = graphene.Int(description='Extra cUSD+ a stock buy redeems; own query for older servers')
    public_fees = graphene.Field(
        PublicFeesType,
        description='Public, unauthenticated; cached 10 min. Queried alone by the website.',
    )
    gm_community = graphene.Field(
        GmCommunityType,
        description="Marked-to-market aggregate holdings for eligible users; never settlement volume",
    )
    gm_trading_stats = graphene.Field(
        GmTradingStatsType,
        description="Community stock trading (settled volume, buys/sales, most traded) for eligible users",
    )
    # Stocks + Bitcoin & gold (Home's Inversiones tile and its breakdown).
    # New top-level fields so store builds' gmHomeTile/gmTradingStats keep
    # their stock-only meaning; the app queries each alone.
    invest_traded_usd = graphene.Float(
        description="All-time settled volume of stocks, Bitcoin and gold traded in Confío; null when unreadable",
    )
    invest_trading_stats = graphene.Field(
        GmTradingStatsType,
        description="Community investment trading (stocks, Bitcoin, gold) for users who can see either",
    )
    gm_soft_quote = graphene.Field(
        GmTradeQuoteType,
        symbol=graphene.String(required=True),
        side=graphene.String(required=True),
        notional_value=graphene.String(required=True),
        duration=graphene.String(default_value='short'),
    )
    exit_held_tokens = graphene.List(
        graphene.NonNull(ExitHeldTokenType),
        description="Ondo and crypto tokens the JWT account holds, for the Emergency Exit (null: unknown)",
    )
    gm_holdings = graphene.List(
        graphene.NonNull(GmHoldingType),
        description="The JWT account's tokenized-stock positions (Multicall3 universe scan — chain is the registry)",
    )
    gm_home_tile = graphene.Field(
        GmHomeTileType,
        description="The Home stats tile for Acciones: invested total once it is meaningful, else assets on offer",
    )
    gm_complex_products = graphene.Field(
        GmComplexProductsType,
        description='Leveraged/inverse funds and the signed-in person\'s acknowledgement (own query: older servers lack it)',
    )
    gm_highlights = graphene.Field(
        GmHighlightsType,
        description="Curated discovery shelves and per-asset risk warnings for the stocks explorer",
    )
    gm_asset_description = graphene.String(
        ticker=graphene.String(required=True),
        description="Plain-language explanation of the underlying company or fund; null when not curated",
    )
    gm_ohlc = graphene.List(
        graphene.NonNull(GmCandleType),
        symbol=graphene.String(required=True),
        range=graphene.String(default_value='3M', description="1D | 1M | 3M | 6M | 1Y | MAX"),
    )
    bsc_rpc = graphene.Field(
        lambda: BscRpcResult,
        method=graphene.String(required=True),
        params=graphene.String(required=True, description="JSON-encoded params array"),
        description="Read-only BSC RPC proxy (allowlisted methods) — keeps user IPs off public nodes",
    )

    def resolve_fee_referral_friends(self, info, group='', search='', limit=30, offset=0):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from .fee_referral import friends_page
        total, page = friends_page(user, group=group or '', search=search or '', limit=limit, offset=offset)
        return FeeReferralFriendsPageType(total_count=total, friends=[FeeReferralFriendType(
            referral_id=f['referral_id'], display_name=f['display_name'], status=f['status'],
            ends_at=f['ends_at'], can_remind=f['can_remind'],
        ) for f in page])

    def resolve_fee_referral_payouts(self, info, limit=30, offset=0, month=''):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return []
        from .fee_referral import payouts_page
        return [FeeReferralPayoutType(id=p['id'], amount_usd=str(p['amount'].quantize(Decimal('0.000001'))),
                                      paid_at=p['paid_at'], local_date=p['local_date'],
                                      local_time=p['local_time'])
                for p in payouts_page(user, limit, offset, month=month or '')]

    def resolve_fee_referral_summary(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from security.identity_status import is_identity_verified

        from . import fee_referral as fr
        # Copy only (the screens explain "50% of the 0.9%"): the published
        # perimeter fee, not a per-load RPC read of CusdVault.feeBps().
        from django.conf import settings
        perimeter_bps = int(getattr(settings, 'CUSD_PERIMETER_FEE_BPS', 90))
        if fr.SHARE_STOPPED:
            # Decision 46: the share stopped for everyone. Released builds
            # (<= the stop) ignore `enabled` and always draw the program from
            # these numbers, and a null summary makes them fall back to 50%.
            # So answer with what is true now: a 0% share, no window, no
            # invitations to count and nothing to verify for. They then say
            # "0%" and drop the "verify to start earning" and "you already
            # have N invitees" nudges. History (totals, months) stays.
            statuses, counts = [], fr.group_counts([])
            share, window, viewer_verified = 0, 0, True
        else:
            statuses = fr.cached_friend_statuses(user)
            counts = fr.group_counts(statuses)
            share, window, viewer_verified = fr.share_bps(), fr.window_days(), is_identity_verified(user)
        return FeeReferralSummaryType(
            enabled=fr.enabled(),
            share_bps=share,
            fee_bps=perimeter_bps,
            window_days=window,
            viewer_verified=viewer_verified,
            month_total_usd=str(fr.month_total(user).quantize(Decimal('0.000001'))),
            total_earned_usd=str(fr.total_earned(user).quantize(Decimal('0.000001'))),
            friends=[FeeReferralFriendType(
                referral_id=f['referral_id'], display_name=f['display_name'], status=f['status'],
                ends_at=f['ends_at'], can_remind=f['can_remind'],
            ) for f in statuses[:fr.FRIENDS_LIST_MAX]],
            friend_count=len(statuses),
            waiting_count=counts['waiting'],
            earning_count=counts['earning'],
            no_commission_count=counts['none'],
            today=timezone.localtime(timezone.now(), fr.referrer_timezone(user)).strftime('%Y-%m-%d'),
            monthly=[FeeReferralMonthType(month=month, amount_usd=str(amount.quantize(Decimal('0.000001'))))
                     for month, amount in fr.monthly_totals(user)],
        )

    def resolve_fee_referral_arm(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from users.jwt_context import get_jwt_business_context_with_validation
        ctx = get_jwt_business_context_with_validation(info, required_permission=None)
        # Personal and business accounts alike: the invitee is the account's
        # owner, whichever employee is acting (fee_referral.eligible_arm).
        if not ctx:
            return None
        address = _active_bsc_address(info)
        if not address:
            return None
        from .fee_referral import arm_call, eligible_arm
        try:
            arm = eligible_arm(user, address)
        except Exception:  # noqa: BLE001 — no arm just keeps the whole fee
            logger.warning('fee referral arm lookup failed for user %s', user.pk, exc_info=True)
            return None
        from .fee_referral import onchain_ready
        if arm is None or not onchain_ready():
            return None
        call = arm_call(arm)
        return FeeReferralArmType(to=call['to'], data=call['data'], share_bps=arm.share_bps)

    def resolve_stock_wallet_address(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from users.jwt_context import get_jwt_business_context_with_validation
        ctx = get_jwt_business_context_with_validation(
            info, required_permission=None)
        if not ctx:
            return None
        if ctx.get('account_type') == 'business':
            # AccountDetailScreen enforces the same privacy boundary. Viewing
            # a balance does not automatically grant permission to reveal the
            # business's public address and its full on-chain history.
            if not get_jwt_business_context_with_validation(
                    info, required_permission='view_business_address'):
                return None
        return _active_bsc_address(info)

    def resolve_bsc_rpc(self, info, method, params):
        import json as _json
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return BscRpcResult(error='auth_required')
        if method not in BSC_READ_METHODS:
            return BscRpcResult(error='method_not_allowed')
        if _bsc_rate_limited(user.id, 'read', 120):
            return BscRpcResult(error='rate_limited')
        try:
            parsed = _json.loads(params)
            if not isinstance(parsed, list) or len(_json.dumps(parsed)) > 50_000:
                return BscRpcResult(error='bad_params')
        except Exception:
            return BscRpcResult(error='bad_params')
        from .tasks import _rpc
        try:
            return BscRpcResult(result=_json.dumps(_rpc(method, parsed)))
        except Exception as exc:  # noqa: BLE001
            return BscRpcResult(error=str(exc)[:200])

    def resolve_gm_trading_stats(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        from . import gm_trading_stats

        return _trading_stats_type(gm_trading_stats.trading_stats())

    def resolve_invest_trading_stats(self, info):
        # The Invertido tile's breakdown: as ungated as the tile (above).
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from users.paid_offers import _at_least

        from . import gm_trading_stats

        stats = gm_trading_stats.trading_stats('all')
        if stats is not None and not _at_least(getattr(info.context, 'META', {}), 'PERPS_SHARE_MIN_APP_VERSION'):
            # Builds without Futuros would open a Futuros row as a stock.
            from dataclasses import replace
            stats = replace(stats, top_assets=[a for a in stats.top_assets if a.kind != 'perps'])
        return _trading_stats_type(stats)

    def resolve_invest_traded_usd(self, info):
        # A network fact like Movido or Usuarios, shown whatever the viewer's
        # country: it also counts Bitcoin & gold and Futuros, each with its
        # own country policy. Opening a market stays gated where it opens.
        # Public like Movido (the website shows it): one cached, single-
        # builder snapshot, and null below the privacy floor.
        from . import gm_volume

        return gm_volume.traded_usd('all')

    def resolve_gm_community(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        from django.utils.dateparse import parse_datetime
        from . import gm_tvl

        snapshot = gm_tvl.snapshot()
        if snapshot is None:
            return None
        updated_at = parse_datetime(snapshot.get('updated_at', ''))
        if updated_at is None:
            # A malformed/legacy cache entry is unknown, not a fresh zero.
            return None
        # Do not turn an aggregate into a single-wallet position disclosure
        # while adoption is still small. Staff retain the full breakdown in
        # the admin dashboard; the public list begins at three holder wallets.
        public_assets = (
            asset for asset in snapshot.get('assets', [])
            if int(asset.get('holders', 0)) >= GM_COMMUNITY_MIN_ASSET_HOLDERS
        )
        assets = [
            {
                'symbol': asset['symbol'],
                'ticker': asset['ticker'],
                'name': _display_name(asset.get('name') or asset['ticker']),
                'value_usd': float(asset['value_usd']),
                'share_pct': float(asset['share_pct']),
            }
            for asset in list(public_assets)[:10]
        ]
        return GmCommunityType(
            value_usd=float(snapshot['value_usd']),
            holder_wallets=int(snapshot.get('holder_wallets', 0)),
            positions=int(snapshot.get('positions', 0)),
            as_of_block=snapshot.get('as_of_block'),
            updated_at=updated_at,
            assets=assets,
        )

    def resolve_stock_exit_buffer_bps(self, info):
        from .stock_fees import exit_buffer_bps

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        return exit_buffer_bps()

    def resolve_stock_fee_policy(self, info):
        from .stock_fees import client_fee_policy

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        policy = client_fee_policy()
        if policy is None:
            return None
        fee_bps, mode = policy
        return StockFeePolicyType(fee_bps=fee_bps, mode=mode)

    def resolve_public_fees(self, info):
        from django.conf import settings
        from django.core.cache import cache
        from payments.bsc_flow import FEE_BPS as pay_fee_bps

        if not getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False):
            return PublicFeesType(conversion_fee_bps=0, pay_fee_bps=pay_fee_bps)

        from .cusd_vault import current_fee_bps, vault_address

        # Anonymous endpoint: at most one chain read per 5 min per vault.
        # The lease is never released — it outlives the RPC retry cascade
        # and expires on its own, so refreshes can't overlap and no request
        # can drop another's lease. Unknown is null, never 0: the site hides
        # the figure rather than advertise a free conversion.
        key = f'public_conversion_fee_bps_v2:{vault_address()}'
        cached = cache.get(key)
        if cached is not None:
            return PublicFeesType(
                conversion_fee_bps=None if cached == 'unavailable' else cached,
                pay_fee_bps=pay_fee_bps,
            )
        if not cache.add(f'{key}:lease', 1, 300):
            return PublicFeesType(conversion_fee_bps=None, pay_fee_bps=pay_fee_bps)
        try:
            conversion_fee_bps = int(current_fee_bps())
        except Exception:  # noqa: BLE001
            logger.warning('publicFees: cUSD vault fee unreadable')
            cache.set(key, 'unavailable', 60)
            return PublicFeesType(conversion_fee_bps=None, pay_fee_bps=pay_fee_bps)
        cache.set(key, conversion_fee_bps, 600)
        return PublicFeesType(conversion_fee_bps=conversion_fee_bps, pay_fee_bps=pay_fee_bps)

    def resolve_gm_market(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        from . import gm_api
        try:
            market = gm_api.all_market()
            session = gm_api.session_from_status(gm_api.market_status())
        except Exception:
            import logging
            logging.getLogger(__name__).exception('gm_market upstream failed')
            return None  # client keeps its last cache; never a fake price
        from django.conf import settings
        from security.s3_utils import public_s3_url
        logos_bucket = getattr(settings, 'AWS_PUBLICATIONS_BUCKET', None)
        # v2 = card-safe set (Julian, 2026-07-08): white-glyph logos sit on a
        # single dark slate chip — the version that FIXED the invisible-logo
        # problem. (v3's per-ticker colored chips read as wrong-brand and
        # were rejected.) Prefix bumps double as cache-busts.
        logos_prefix = getattr(settings, 'GM_LOGOS_S3_PREFIX', 'stock-logos/v2/')

        ranked = []  # (market cap, asset) — famous names first
        for item in market:
            listing = _gm_listing(item)
            if listing is None:
                continue
            symbol, ticker, name = listing
            pm = item.get('primaryMarket') or {}
            um = item.get('underlyingMarket') or {}
            asset = GmAssetType(
                symbol=symbol,
                ticker=ticker,
                name=name,
                price_usd=float(pm['price']),
                day_change_pct=float(pm.get('priceChangePct24h') or 0),
                off_hours='offhours' in (pm.get('tradableSessions') or []),
                sparkline24h=_sparkline(pm.get('priceHistory24h') or []),
                logo_url=public_s3_url(f'{logos_prefix}{ticker}.png', bucket=logos_bucket)
                if logos_bucket else None,
            )
            ranked.append((float(um.get('marketCap') or 0), asset))
        # Discovery order = market cap descending: with 438 assets the list
        # must open on household names (AAPL, NVDA, SPY…), not alphabet soup.
        # The client pins SPY, QQQ, GLD and SLV before this ranking.
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return GmMarketType(session=session, assets=[a for _, a in ranked])

    def resolve_gm_soft_quote(self, info, symbol, side, notional_value, duration='short'):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return GmTradeQuoteType(success=False, error_code='AUTH_REQUIRED')
        if _bsc_rate_limited(user.id, 'gm_soft_quote', 30):
            return GmTradeQuoteType(success=False, error_code='RATE_LIMITED')
        try:
            request = _validated_gm_trade_request(symbol, side, notional_value, duration)
            meta = getattr(info.context, 'META', {})
            # Ondo's issuer eligibility applies to acquisition AND redemption.
            # Confío's optional overlay is entry-only, so eligible holders in
            # an overlay-blocked country can still sell.
            if not _stock_issuer_eligible(user, meta):
                return GmTradeQuoteType(success=False, error_code='TRADE_NOT_AVAILABLE')
            if request['side'] == 'buy' and not _stock_buy_enabled(user, meta):
                return GmTradeQuoteType(success=False, error_code='TRADE_NOT_AVAILABLE')
            from . import gm_api
            data = gm_api.soft_attestation(**request)
            return GmTradeQuoteType(**_normalize_gm_quote(data, request, binding=False))
        except Exception as exc:  # noqa: BLE001
            return _gm_quote_error(exc)

    def resolve_exit_held_tokens(self, info):
        # Not country-gated: a member who can no longer trade still holds
        # their tokens, and the exit must be able to move every one.
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        account = _active_account(info)
        if account is None or not account.bsc_address:
            return []
        from . import crypto_catalog
        from .crypto_holdings import holdings_units as crypto_units
        from .gm_holdings import holdings_units as gm_units, registry

        out = []
        ondo = gm_units(account.bsc_address)
        tokens = registry() or {}
        for symbol in sorted(ondo or {}):
            address = str((tokens.get(symbol) or {}).get('address') or '')
            if address:
                out.append(ExitHeldTokenType(symbol=symbol, address=address.lower(), kind='ondo'))
        crypto = crypto_units(account.bsc_address) or {}
        for token in crypto_catalog.tokens(include_unlisted=True):
            if crypto.get(token.symbol):
                out.append(ExitHeldTokenType(symbol=token.symbol, address=token.address.lower(), kind='crypto'))
        if ondo is None and not out:
            return None  # unknown, not empty: the app keeps what it has
        return out

    def resolve_gm_holdings(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return []
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return []
        account = _active_account(info)
        if account is None or not account.bsc_address:
            return []
        from . import gm_api
        from .gm_holdings import holdings_units
        units_by_symbol = holdings_units(account.bsc_address)
        if units_by_symbol is None:
            # Scan failed with no last-known — unknown is NOT an empty
            # portfolio; same contract as gmMarket: client keeps its cache.
            return None
        if not units_by_symbol:
            return []
        try:
            market = gm_api.all_market()
        except Exception:
            import logging
            logging.getLogger(__name__).exception('gm_holdings market fetch failed')
            return None
        by_symbol = {
            (item.get('primaryMarket') or {}).get('symbol'): item
            for item in market
        }
        holdings = []
        for symbol, units in units_by_symbol.items():
            item = by_symbol.get(symbol)
            pm = (item or {}).get('primaryMarket') or {}
            if pm.get('price') is None:
                # No live price (halt/delist edge) — surfacing a made-up value
                # is worse than a brief gap; ops sees the log.
                import logging
                logging.getLogger(__name__).warning('gm_holdings: no live price for %s', symbol)
                continue
            um = (item or {}).get('underlyingMarket') or {}
            ticker = um.get('ticker') or symbol.removesuffix('on')
            holdings.append(GmHoldingType(
                symbol=symbol,
                ticker=ticker,
                name=_display_name(um.get('name') or ticker),
                units=units,
                value_usd=units * float(pm['price']),
                day_change_pct=float(pm.get('priceChangePct24h') or 0),
            ))
        holdings.sort(key=lambda h: h.value_usd, reverse=True)
        return holdings

    def resolve_gm_home_tile(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        from django.conf import settings
        from . import gm_api, gm_tvl, gm_volume

        try:
            market = gm_api.all_market()
        except Exception:
            logging.getLogger(__name__).exception('gm_home_tile upstream failed')
            market = None
        # Same rule as the explorer, so the Home count never includes rows
        # the list itself hides.
        asset_count = None if market is None else sum(
            1 for item in market if _gm_listing(item) is not None
        )
        # An activity metric, not a reserve: shown only once it reads as
        # traction (a US$60 total in the proof strip argued against the
        # product). Reserves (Ahorros) are never gated like this.
        invested = gm_tvl.value_usd()
        threshold = float(getattr(settings, 'GM_HOME_INVESTED_MIN_USD', 10_000))
        return GmHomeTileType(
            asset_count=asset_count,
            invested_usd=invested if invested is not None and invested >= threshold else None,
            traded_usd=gm_volume.traded_usd(),
        )

    def resolve_gm_complex_products(self, info):
        from . import complex_products

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        return GmComplexProductsType(
            version=complex_products.ACK_VERSION,
            acknowledged=complex_products.acknowledged(user),
            title=complex_products.DISCLOSURE_TITLE,
            points=list(complex_products.DISCLOSURE_POINTS),
            products=[GmComplexProductType(ticker=ticker, factor=factor)
                      for ticker, factor in complex_products.factors().items()],
        )

    def resolve_gm_highlights(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        data = _gm_highlights()
        return GmHighlightsType(
            shelves=[
                GmShelfType(
                    key=shelf['key'],
                    title=shelf['title'],
                    subtitle=shelf.get('subtitle'),
                    items=[GmShelfItemType(**item) for item in shelf['items']],
                )
                for shelf in data.get('shelves', [])
            ],
            warnings=[
                GmAssetWarningType(ticker=ticker, **warning)
                for ticker, warning in data.get('warnings', {}).items()
            ],
        )

    def resolve_gm_asset_description(self, info, ticker):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return None
        from .gm_profiles import description_for
        return description_for(ticker)

    def resolve_gm_ohlc(self, info, symbol, range='3M'):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return []
        if not _stock_surfaces_enabled(user, getattr(info.context, 'META', {})):
            return []
        from . import gm_api
        if range not in gm_api.OHLC_RANGES:
            return []
        # symbol comes from our own gmMarket payload, but sanitize anyway
        symbol = ''.join(c for c in symbol if c.isalnum())[:24]
        try:
            candles = gm_api.ohlc(symbol, range)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('gm_ohlc upstream failed')
            # Null distinguishes an upstream failure from a valid asset with
            # no candles yet. The list field is nullable by design so clients
            # can keep cached data or show an honest retry state.
            return None
        return [
            GmCandleType(
                timestamp=float(c['timestamp']),
                open=float(c['open']),
                high=float(c['high']),
                low=float(c['low']),
                close=float(c['close']),
            )
            for c in candles
        ]

    def resolve_cusd_plus_summary(self, info):
        from django.conf import settings
        from .eligibility import ONDO_POLICY, check_stock_buy_eligibility
        from . import vault
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        # The FULL set (phone AND IP), because a request exists here. Checking
        # phone alone told users behind a blocked IP that they could save while
        # the relay refused them, so their deposits stranded. Same answer the
        # mint gate will give.
        request_meta = getattr(info.context, 'META', {})
        eligible = ONDO_POLICY.evaluate(user, request_meta).allowed
        # Stocks discovery ignores the minors layer (a minor may hold and sell
        # positions); stocks_buy_enabled below re-applies it.
        stocks_enabled = (
            _stock_issuer_eligible(user, request_meta)
            and getattr(settings, 'CUSD_PLUS_STOCKS_ENABLED', False)
        )
        # Real position: shares × pPlus, read live from the deployed vault
        # for the JWT account's bsc_address (0 until PP whitelisting + a
        # first mint; the ledger for earned_today/month lands with leg C).
        bsc_address = _active_bsc_address(info)
        balance_usd = vault.position_usd(bsc_address) if bsc_address else 0.0
        # Display balances from the stored rows (BscBalanceService: Postgres
        # + Redis, re-read from the chain when stale or older than 5 min).
        # Raw wallet USDT: transient settlement money that landed but has not
        # yet auto-converted (eligible holders receive cUSD+; ineligible,
        # cUSD). BEP-20 CONFIO is the token count for the send screen. An
        # unknown balance shows 0; money-moving paths always re-read
        # balanceOf live.
        from blockchain.bsc_balance_service import BscBalanceService
        stored = BscBalanceService.balances_raw(bsc_address) if bsc_address else {}
        usdt_wei_int = stored.get('USDT_BSC', 0)
        cusd_wei_int = stored.get('CUSD_BSC', 0)
        confio_wei_int = stored.get('CONFIO_BSC', 0)
        sweepable_wei_int = _sweepable_usdt_wei(user, bsc_address)
        # SERVER-DERIVED live: the oracle's on-chain daily rate compounded
        # over a year (gross) and at the vault's kept share (net) — floats
        # with US Treasuries, never hardcoded. Falls back to last-known,
        # then CUSD_PLUS_NET_APY_PCT (default 0.0) if the chain is out.
        gross_apy, net_apy = vault.apy_split()
        # "Hoy ≈": the ESTIMATED day's yield at the current balance — rate ×
        # balance, both already in hand. A rate statement, not an accounting
        # one (the app labels it ≈): it is exactly right as an estimate for
        # every flow pattern, including a mint from 5 minutes ago, which is
        # why it replaced the snapshot/cost-basis machinery (2026-07-31).
        # Inverting net APY recovers daily·kept exactly (apy_split builds
        # net = (1+daily·kept)^365−1). Honest-zero fallback: no rate or no
        # balance -> 0.0 -> the ticker line hides.
        daily_net = (1.0 + net_apy / 100.0) ** (1.0 / 365.0) - 1.0
        earned_today = balance_usd * daily_net
        conversion_fee_bps = 0
        if getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False):
            try:
                from .cusd_vault import current_fee_bps
                conversion_fee_bps = current_fee_bps()
            except Exception:  # noqa: BLE001
                # This field is disclosure-only and must never claim the
                # conversion is free merely because an RPC read failed. The
                # contract permanently caps the fee at 90 bps; binding flow
                # quotes still fail closed and use previewMint/previewRedeem.
                logger.warning('Live cUSD fee unavailable; disclosing 90-bps ceiling')
                conversion_fee_bps = 90
        return CusdPlusSummaryType(
            balance_usd=balance_usd,
            net_apy_pct=net_apy,
            gross_apy_pct=gross_apy,
            earned_today_usd=earned_today,
            # Monthly needs real history (ledger) — honest 0 until that
            # lands as a considered follow-up; the ticker renders Hoy alone.
            earned_month_usd=0.0,
            savings_enabled=eligible,
            conversion_fee_bps=conversion_fee_bps,
            sweepable_usdt_usd=sweepable_wei_int / (10 ** 18),
            sweepable_usdt_wei=str(sweepable_wei_int),
            # Discovery is visible only when the ops switch and issuer geo
            # policy both allow it.
            stocks_enabled=stocks_enabled,
            # UI capability only. Eligible holders can still reach the sell
            # execution endpoint if the discovery switch is later darkened;
            # Ondo-ineligible jurisdictions remain blocked from redemption.
            stocks_trading_enabled=(stocks_enabled and _stock_execution_ready()),
            stocks_buy_enabled=(
                stocks_enabled
                and check_stock_buy_eligibility(user, request_meta)
                and _stock_execution_ready()
            ),
            cusd_deposits_paused=getattr(settings, 'CUSD_DEPOSITS_PAUSED', True),
            usdt_balance_usd=usdt_wei_int / (10 ** 18),
            usdt_balance_wei=str(usdt_wei_int),
            cusd_balance_usd=cusd_wei_int / (10 ** 18),
            cusd_balance_wei=str(cusd_wei_int),
            confio_balance=confio_wei_int / (10 ** 18),
        )

    def resolve_cusd_plus_conversions_in_flight(self, info):
        from conversion.models import Conversion
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return []
        scope = _actor_filter(info)
        if scope is None:
            return []
        lookup = {'is_deleted': False, 'conversion_type__in': Conversion.SAVINGS_TYPES,
                  'status__in': Conversion.IN_FLIGHT_STATUSES}
        if scope['actor_type'] == 'business':
            lookup['actor_business_id'] = scope['actor_business_id']
        else:
            lookup['actor_user'] = user
        return [_serialize(c) for c in Conversion.objects.filter(**lookup)[:20]]

    def resolve_cusd_plus_convert_params(self, info):
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return None
        from django.conf import settings
        # Live gas reserve (gas-price aware, RPC-failure safe internally):
        # when 7702 is off, the auto-convert leaves this much BNB behind so
        # the user's next SELF-SIGNED leg has gas (user-funded; the dust
        # rail was removed 2026-07-30).
        from .tasks import _bnb_gas_reserve_wei as _live_gas_reserve_wei
        # paused=True until the conversion rails ship — the client treats the
        # kill switch as authoritative, so no build can convert prematurely.
        return CusdPlusConvertParamsType(
            # 100bps ceiling: guard stops catastrophes, not conversions —
            # within 1% the user sees the quoted cost and decides
            spread_threshold_bps=getattr(settings, 'CUSD_PLUS_SPREAD_THRESHOLD_BPS', 100),
            confio_fee_bps=getattr(settings, 'CUSD_PLUS_CONVERT_FEE_BPS', 0),
            min_amount_usd=getattr(settings, 'CUSD_PLUS_MIN_CONVERT_USD', 1.0),
            paused=getattr(settings, 'CUSD_PLUS_CONVERSIONS_PAUSED', True),
            # Pre-v2 builds only: they trade solely when this is exactly 30
            # (the transitional legacy router path). Current builds read
            # stockFeePolicy instead. See cusd_plus/stock_fees.py.
            gm_trade_fee_bps=_legacy_display_fee_bps(),
            stock_router_address=getattr(settings, 'CUSD_PLUS_STOCK_ROUTER_ADDRESS', None) or None,
            vault_address=getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', None),
            cusd_address=getattr(settings, 'CUSD_VAULT_ADDRESS', None) or None,
            bnb_auto_convert_enabled=getattr(settings, 'CUSD_PLUS_BNB_AUTOCONVERT_ENABLED', False),
            pancake_router=getattr(settings, 'CUSD_PLUS_PANCAKE_ROUTER', None),
            bnb_auto_convert_min_swap_wei=str(getattr(
                settings, 'CUSD_PLUS_BNB_AUTOCONVERT_MIN_SWAP_WEI', 3_000_000_000_000_000)),
            # Under 7702 sponsorship no BNB is needed at the user address —
            # the auto-convert can sweep everything.
            bnb_auto_convert_keep_wei=(
                '0' if getattr(settings, 'CUSD_PLUS_7702_ENABLED', False)
                else str(_live_gas_reserve_wei())),
            bnb_auto_convert_slippage_bps=getattr(
                settings, 'CUSD_PLUS_BNB_AUTOCONVERT_SLIPPAGE_BPS', 100),
            sponsored_7702_enabled=getattr(settings, 'CUSD_PLUS_7702_ENABLED', False),
            batch_delegate_address=getattr(settings, 'CUSD_PLUS_BATCH_DELEGATE_ADDRESS', None) or None,
            bsc_send_enabled=getattr(settings, 'BSC_SEND_ENABLED', False),
        )


# ── Conversion saga (server = observer; client signs every leg) ─────────

class CusdPlusConversionType(graphene.ObjectType):
    """One client-driven conversion saga row (ORCHESTRATION.md). The client
    uses inFlight rows to resume the next leg on foreground."""
    conversion_id = graphene.ID()
    direction = graphene.String()
    amount_usd = graphene.Float()
    quoted_receive_usd = graphene.Float()
    status = graphene.String()
    src_tx_id = graphene.String()
    dest_tx_hash = graphene.String()
    user_bsc_address = graphene.String()
    created_at = graphene.DateTime()
    mint_request_id = graphene.String()

    def resolve_mint_request_id(self, info):
        return _savings_mint_request_id(
            self.conversion_id, info.context.user, self.user_bsc_address,
        )


def _savings_mint_request_id(conversion_id, user, bsc_address, *, exclude_batch_id=None):
    """Keep uncertain attempts reserved; retry only proven non-execution."""
    from blockchain.models import SponsoredBatch

    base = f'savings-mint-{conversion_id}'
    batches = SponsoredBatch.objects.filter(
        user=user, user_bsc_address__iexact=bsc_address,
        client_request_id__startswith=base,
    ).exclude(pk=exclude_batch_id).values_list('client_request_id', 'status')
    states_by_retry = {}
    pattern = re.compile(re.escape(base) + r'(?:_r([1-9][0-9]*))?_a[01]')
    for request_id, status in batches:
        match = pattern.fullmatch(request_id)
        if match:
            states_by_retry.setdefault(int(match[1] or 0), []).append(status)
    # A gap or any unknown/live outcome retains that attempt. At most one
    # more iteration than recorded identities is needed to find a free slot.
    for retry in range(len(states_by_retry) + 1):
        states = states_by_retry.get(retry, [])
        if not states or any(s not in ('reverted', 'noop_failed') for s in states):
            return base + (f'_r{retry}' if retry else '')


def _persist_savings_mint(batch, raw):
    """Reserve one saga mint inside the batch insert, before any broadcast."""
    from conversion.models import Conversion
    from blockchain.models import SponsoredBatch
    from . import sponsor_7702

    match = re.fullmatch(
        r'(savings-mint-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
        r'[0-9a-f]{4}-[0-9a-f]{12})(?:_r[1-9][0-9]*)?)_a[01]',
        batch.client_request_id,
    )
    if not match:
        raise sponsor_7702.PolicyError('bad_savings_mint_identity')
    # send_sponsored_batch owns the atomic block. The row lock serializes
    # generations until the winning signed batch is durable.
    saga = Conversion.objects.select_for_update().filter(
        internal_id=match[2], user_bsc_address__iexact=batch.user_bsc_address,
        conversion_type='to_savings', status='DEST_ARRIVED', is_deleted=False,
    ).first()
    if saga is None:
        raise sponsor_7702.PolicyError('savings_mint_not_pending')
    current = _savings_mint_request_id(
        match[2], batch.user, batch.user_bsc_address, exclude_batch_id=batch.pk,
    )
    if match[1] != current:
        # The original client's built-in no-op retry may race the next
        # foreground generation. Either may win the lock, but never both.
        prior_noop_retry = (
            batch.client_request_id.endswith('_a1')
            and SponsoredBatch.objects.filter(
                user=batch.user, user_bsc_address__iexact=batch.user_bsc_address,
                client_request_id=match[1] + '_a0', status='noop_failed',
            ).exists()
            and not SponsoredBatch.objects.filter(
                user_bsc_address__iexact=batch.user_bsc_address,
                client_request_id__startswith=f'savings-mint-{match[2]}',
            ).exclude(pk=batch.pk).exclude(
                client_request_id__in=[match[1] + '_a0', match[1] + '_a1'],
            ).exists()
        )
        if not prior_noop_retry:
            raise sponsor_7702.PolicyError('savings_mint_superseded')
    siblings = SponsoredBatch.objects.filter(
        user_bsc_address__iexact=batch.user_bsc_address,
        client_request_id__startswith=f'savings-mint-{match[2]}',
    ).exclude(pk=batch.pk).exclude(status__in=('reverted', 'noop_failed'))
    if siblings.exists():
        raise sponsor_7702.PolicyError('savings_mint_already_reserved')
    calls = json.loads(batch.calls_json)
    mints = [c for c in calls if c['data'][2:10] in (
        sponsor_7702.SEL_SUBSCRIBE_AND_MINT, sponsor_7702.SEL_CUSD_MINT,
    )]
    if (len(mints) != 1 or
            Decimal(int(mints[0]['data'][10:74], 16)) / Decimal(10 ** 18) != saga.to_amount):
        raise sponsor_7702.PolicyError('savings_mint_amount_mismatch')


def _serialize(conv):
    # WIRE names are deliberately unchanged across the model merge so the
    # shipped app keeps working without a coordinated release.
    return CusdPlusConversionType(
        conversion_id=str(conv.internal_id),
        direction=conv.conversion_type,
        amount_usd=float(conv.from_amount),
        quoted_receive_usd=float(conv.to_amount),
        status=conv.status,
        src_tx_id=conv.from_transaction_hash or '',
        dest_tx_hash=conv.to_transaction_hash or '',
        user_bsc_address=conv.user_bsc_address,
        created_at=conv.created_at,
    )


def _actor_filter(info):
    """JWT-derived actor scoping (house rule: never client account ids)."""
    from users.jwt_context import get_jwt_business_context_with_validation
    jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
    if not jwt_context:
        return None
    if jwt_context['account_type'] == 'business' and jwt_context.get('business_id'):
        return {'actor_business_id': jwt_context['business_id'], 'actor_type': 'business'}
    return {'actor_user': info.context.user, 'actor_type': 'user'}


def _active_account(info):
    """Resolve the JWT account row (never a client-supplied id)."""
    from users.jwt_context import get_jwt_business_context_with_validation
    from users.models import Account
    ctx = get_jwt_business_context_with_validation(info, required_permission=None)
    if not ctx:
        return None
    idx = ctx.get('account_index', 0)
    if ctx['account_type'] == 'business' and ctx.get('business_id'):
        return Account.objects.filter(
            business_id=ctx['business_id'], account_type='business', account_index=idx,
        ).first()
    return Account.objects.filter(
        user=info.context.user, account_type='personal', account_index=idx,
    ).first()


def _active_bsc_address(info):
    """Resolve the JWT account's bsc_address (never a client-supplied id)."""
    acc = _active_account(info)
    return (acc.bsc_address or None) if acc else None


class StartCusdPlusConversion(graphene.Mutation):
    """Record an accepted quote. Nothing on chain yet — ABANDONED if the
    user never signs (24h sweep)."""
    class Arguments:
        direction = graphene.String(required=True)
        amount_usd = graphene.Float(required=True)
        quoted_receive_usd = graphene.Float(required=True)
        quoted_cost_pct = graphene.Float(required=True)
        user_bsc_address = graphene.String(default_value='')
        user_algo_address = graphene.String(default_value='')

    conversion = graphene.Field(CusdPlusConversionType)
    success = graphene.Boolean()
    errors = graphene.List(graphene.String)

    def mutate(self, info, direction, amount_usd, quoted_receive_usd,
               quoted_cost_pct, user_bsc_address='', user_algo_address=''):
        from conversion.models import Conversion
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return StartCusdPlusConversion(success=False, errors=['auth required'])
        if direction not in ('to_savings', 'from_savings'):
            return StartCusdPlusConversion(success=False, errors=['bad direction'])
        # Issuer geo-gate: entries only. from_savings must always work —
        # a user who becomes ineligible can still exit their position.
        if direction == 'to_savings':
            from .eligibility import is_ondo_eligible, INELIGIBLE_MESSAGE
            if not is_ondo_eligible(user):
                from security.minors import minor_refusal
                return StartCusdPlusConversion(
                    success=False, errors=[minor_refusal(user) or INELIGIBLE_MESSAGE])
        if amount_usd <= 0 or quoted_receive_usd <= 0:
            return StartCusdPlusConversion(success=False, errors=['bad amount'])
        scope = _actor_filter(info)
        if scope is None:
            return StartCusdPlusConversion(success=False, errors=['no access'])

        conv = Conversion.objects.create(
            actor_user=user if scope['actor_type'] == 'user' else None,
            actor_business_id=scope.get('actor_business_id'),
            actor_type=scope['actor_type'],
            actor_display_name=getattr(user, 'username', '') or '',
            conversion_type=direction,
            from_amount=amount_usd,
            to_amount=quoted_receive_usd,
            quoted_cost_pct=quoted_cost_pct,
            user_bsc_address=user_bsc_address,
            actor_address=user_algo_address,
            status='CREATED',
        )
        from .unified import sync_unified_from_cusd_plus_conversion
        sync_unified_from_cusd_plus_conversion(conv)
        return StartCusdPlusConversion(conversion=_serialize(conv), success=True, errors=None)


class AdvanceCusdPlusConversion(graphene.Mutation):
    """Client reports a signed source leg or acknowledges settled history.

    Only server-observed settlement may complete a conversion. A destination
    arrival proves raw stablecoins arrived, not that the final mint executed.
    """
    class Arguments:
        conversion_id = graphene.ID(required=True)
        new_status = graphene.String(required=True)
        tx_ref = graphene.String(default_value='')

    conversion = graphene.Field(CusdPlusConversionType)
    success = graphene.Boolean()
    errors = graphene.List(graphene.String)

    # Client may only claim these (poller/sweeper own the rest).
    CLIENT_STATUSES = {'SRC_COMMITTED', 'COMPLETED'}

    def mutate(self, info, conversion_id, new_status, tx_ref=''):
        from conversion.models import Conversion
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return AdvanceCusdPlusConversion(success=False, errors=['auth required'])
        scope = _actor_filter(info)
        if scope is None:
            return AdvanceCusdPlusConversion(success=False, errors=['no access'])
        if new_status not in AdvanceCusdPlusConversion.CLIENT_STATUSES:
            return AdvanceCusdPlusConversion(success=False, errors=['status not client-reportable'])

        lookup = {'internal_id': conversion_id, 'is_deleted': False}
        if scope['actor_type'] == 'business':
            lookup['actor_business_id'] = scope['actor_business_id']
        else:
            lookup['actor_user'] = user
        lookup['conversion_type__in'] = Conversion.SAVINGS_TYPES
        conv = Conversion.objects.filter(**lookup).first()
        if conv is None:
            return AdvanceCusdPlusConversion(success=False, errors=['not found'])
        if new_status == 'COMPLETED':
            # Released clients report their mint hash after broadcast. Do not
            # let that report promote quoted amounts into the public ledger or
            # release referral rewards before authoritative settlement. The
            # finalized receipt reconciler owns completion, including recovery
            # of an arrived saga whose foreground history write was lost.
            # Historical pre-fee sagas without this evidence need receipt-
            # backed support reconciliation; a client retry cannot repair them.
            if (conv.status == 'COMPLETED' and tx_ref
                    and conv.to_transaction_hash
                    and conv.to_transaction_hash.lower() == tx_ref.lower()):
                return AdvanceCusdPlusConversion(
                    conversion=_serialize(conv), success=True, errors=None,
                )
            return AdvanceCusdPlusConversion(
                conversion=_serialize(conv), success=False,
                errors=['awaiting verified conversion settlement'],
            )
        if not conv.can_transition(new_status):
            return AdvanceCusdPlusConversion(
                success=False, errors=[f'illegal transition {conv.status} -> {new_status}'],
            )

        conv.status = new_status
        now = timezone.now()
        update = ['status', 'updated_at']
        if new_status == 'SRC_COMMITTED':
            conv.from_transaction_hash = tx_ref or conv.from_transaction_hash
            conv.src_committed_at = now
            update += ['from_transaction_hash', 'src_committed_at']
        conv.save(update_fields=update)
        from .unified import sync_unified_from_cusd_plus_conversion
        sync_unified_from_cusd_plus_conversion(conv)
        return AdvanceCusdPlusConversion(conversion=_serialize(conv), success=True, errors=None)


# ── BSC relay: client signs, SERVER injects (cUSD parity) ───────────────
# The RN client never talks to a public BSC RPC: reads go through bscRpc
# (allowlisted methods) and signed transactions through SubmitBscTransaction
# (decoded + destination-allowlisted). User IPs stay off third-party nodes,
# the server sees submissions the moment they happen, and retry/gas-bump
# logic can live in one place. Custody unchanged: the server only relays
# bytes the user already signed.

BSC_READ_METHODS = {
    'eth_getTransactionCount', 'eth_gasPrice', 'eth_estimateGas',
    'eth_call', 'eth_getBalance', 'eth_getTransactionReceipt',
    'eth_blockNumber', 'eth_chainId',
    # 7702 delegation probe (is the EOA already designating our delegate?)
    'eth_getCode',
}


def _bsc_rate_limited(user_id, kind: str, per_minute: int) -> bool:
    from django.core.cache import cache
    key = f'bsc_relay_{kind}_{user_id}'
    # `get` followed by `set` loses increments when two Daphne workers race.
    # `add`/`incr` map to atomic operations in the production Redis backend,
    # so purchaser-attestation and sponsor limits remain real under retries.
    if cache.add(key, 1, 60):
        return False
    try:
        return cache.incr(key) > per_minute
    except ValueError:
        # The key may expire between add() and incr(). Re-create it as the
        # first request in a fresh window; failing closed here would turn a
        # harmless expiry race into a user-visible minute-long outage.
        cache.set(key, 1, 60)
        return False


class BscRpcResult(graphene.ObjectType):
    result = graphene.String(description="JSON-encoded RPC result")
    error = graphene.String()


# Shared with the 7702 batch policy — one implementation of the Guardarian
# lookup and the redeem-recipient rule for BOTH rails (parity is structural,
# not copied). Kept importable under the old name for existing tests.
from .sponsor_7702 import (  # noqa: E402
    SEL_SUBSCRIBE_AND_MINT as _SEL_SUBSCRIBE_AND_MINT,
    SEL_WRAP_CUSD as _SEL_WRAP_CUSD,
    _guardarian_savings_deposit_address,
    redeem_recipient_allowed as _redeem_recipient_allowed,
)


class SubmitBscTransaction(graphene.Mutation):
    """Relay a CLIENT-SIGNED BSC transaction to the node (the EVM analogue
    of submitSponsoredGroup). Decodes the raw tx and only relays legacy
    EIP-155 txns on our chain whose `to` is an allowlisted Confío-flow
    contract — the relay can't be used as an open broadcast proxy."""
    class Arguments:
        raw_tx = graphene.String(required=True)

    success = graphene.Boolean()
    tx_hash = graphene.String()
    error = graphene.String()

    def mutate(self, info, raw_tx):
        from django.conf import settings
        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return SubmitBscTransaction(success=False, error='auth_required')
        if _bsc_rate_limited(user.id, 'submit', 10):
            return SubmitBscTransaction(success=False, error='rate_limited')

        # Business accounts: this relay MOVES MONEY, so it clears the same
        # permission the sponsored rail requires. Without it the legacy path
        # was a hole straight through SponsorBscBatch's check — an employee
        # holding a business signing key could relay a USDT transfer that the
        # sponsored rail would have refused (audit 2026-08-03 [P1] #9).
        from users.jwt_context import get_jwt_business_context_with_validation
        _ctx = get_jwt_business_context_with_validation(info, required_permission=None)
        if _ctx and _ctx.get('account_type') == 'business':
            if not get_jwt_business_context_with_validation(
                    info, required_permission='send_funds'):
                return SubmitBscTransaction(success=False, error='permission_denied')

        raw = (raw_tx or '').strip()
        if not raw.startswith('0x') or len(raw) > 100_000:
            return SubmitBscTransaction(success=False, error='bad_raw_tx')

        # Decode: legacy tx = rlp[nonce, gasPrice, gas, to, value, data, v, r, s]
        try:
            import rlp
            fields = rlp.decode(bytes.fromhex(raw[2:]))
            if len(fields) != 9:
                return SubmitBscTransaction(success=False, error='not_legacy_tx')
            to_addr = '0x' + fields[3].hex().lower()
            v = int.from_bytes(fields[6], 'big')
            chain_id = (v - 35) // 2
        except Exception:
            return SubmitBscTransaction(success=False, error='undecodable_tx')

        if chain_id != int(getattr(settings, 'BSC_CHAIN_ID', 56)):
            return SubmitBscTransaction(success=False, error='wrong_chain')

        # JWT-bound signer, checked for EVERY relayed tx — not just redeems.
        # The destination allowlist alone says nothing about WHOSE money moves:
        # USDT.transfer is an allowlisted destination, so any key the caller
        # holds could spend any address's balance through here. Same rule the
        # sponsored rail enforces via the intent signature (audit [P1] #9).
        active_addr = (_active_bsc_address(info) or '').lower()
        if not active_addr:
            return SubmitBscTransaction(success=False, error='no_bsc_address')
        try:
            from eth_account import Account as _EthAccount
            tx_signer = _EthAccount.recover_transaction(raw).lower()
        except Exception:
            return SubmitBscTransaction(success=False, error='unrecoverable_signer')
        if tx_signer != active_addr:
            logger.warning(
                'BSC relay refused: signer %s is not the active account address %s (user %s)',
                tx_signer, active_addr, user.id,
            )
            return SubmitBscTransaction(success=False, error='signer_not_active_account')

        # Legacy builds could fall back from the sponsored send rail to this
        # client-signed relay and submit a raw USDT transfer. Once the cUSD
        # perimeter is live that would let pre-cUSD balances leave through a
        # normal app flow without ever paying the conversion fee. Keep USDT
        # approvals relayable (vault mint/redeem still need them), but refuse
        # the ERC-20 transfer selector. Emergency Exit does not use this
        # endpoint: it broadcasts directly to bundled public BSC RPCs.
        usdt_addr = '0x55d398326f99059ff775485246999027b3197955'
        data_hex = fields[5].hex()
        if to_addr == usdt_addr:
            selector = data_hex[:8]
            fee_enabled = getattr(
                settings, 'CUSD_CONVERSION_FEE_ENABLED', False
            )
            if fee_enabled and selector == 'a9059cbb':  # transfer(address,uint256)
                return SubmitBscTransaction(
                    success=False,
                    error='raw_usdt_transfer_not_allowed',
                )
            # USDT is present in the destination allowlist for the vault's
            # approval leg, not as a general-purpose token call relay. Retain
            # direct transfer only behind the conversion-fee kill switch.
            if selector != '095ea7b3' and not (
                not fee_enabled and selector == 'a9059cbb'
            ):
                return SubmitBscTransaction(
                    success=False,
                    error='selector_not_allowed',
                )
            if selector == '095ea7b3':  # approve(address,uint256)
                if len(data_hex) != 8 + 128:
                    return SubmitBscTransaction(
                        success=False,
                        error='bad_calldata',
                    )
                spender = '0x' + data_hex[8:72][-40:]
                allowed_spenders = {
                    (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower(),
                    (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower(),
                }
                allowed_spenders.discard('')
                if spender not in allowed_spenders:
                    return SubmitBscTransaction(
                        success=False,
                        error='approve_spender_not_allowed',
                    )

        allowed = {
            (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower(),
            usdt_addr,  # USDT (approve leg only while the fee is enabled)
        }
        allowed |= {a.lower() for a in getattr(settings, 'BSC_RELAY_EXTRA_ALLOWED', [])}

        # PancakeSwap router: relayable ONLY for the BNB→USDT auto-convert
        # (swapExactETHForTokens), never as a general swap venue — a selector
        # guard, unlike the destination-only checks above, because the router
        # exposes arbitrary token swaps we don't want this relay to carry.
        router = (getattr(settings, 'CUSD_PLUS_PANCAKE_ROUTER', '') or '').lower()
        SWAP_EXACT_ETH_FOR_TOKENS = '7ff36ab5'  # swapExactETHForTokens(uint256,address[],address,uint256)
        is_autoconvert = False
        # Set only when this tx IS a vault mint that passed the geo gate; the
        # post-broadcast history write keys off it.
        mint_amount_wei = None
        if router and to_addr == router:
            if not getattr(settings, 'CUSD_PLUS_BNB_AUTOCONVERT_ENABLED', False):
                return SubmitBscTransaction(success=False, error='destination_not_allowed')
            data_hex = fields[5].hex()
            if not data_hex.startswith(SWAP_EXACT_ETH_FOR_TOKENS):
                return SubmitBscTransaction(success=False, error='selector_not_allowed')
            is_autoconvert = True
        elif to_addr not in allowed:
            return SubmitBscTransaction(success=False, error='destination_not_allowed')

        # redeemToUsdt recipient guard: the vault pays out to whatever address
        # sits in calldata, so a tampered client could redirect a redeem the
        # user is biometrically approving. Relay it only when the recipient is
        # the signer's own address (self-redeem) or the user's LIVE Guardarian
        # sell deposit address, re-fetched server-side — mirror of the
        # Algorand rails where the destination never exists client-side.
        vault_addr = (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower()
        REDEEM_TO_USDT_SELECTOR = 'f4794519'  # redeemToUsdt(uint256,uint256,address)
        if vault_addr and to_addr == vault_addr:
            data_hex = fields[5].hex()
            if data_hex.startswith(_SEL_WRAP_CUSD) and len(data_hex) >= 72:
                from security.geo import review_cap_exceeded_wei
                if review_cap_exceeded_wei(user, int(data_hex[8:72], 16)):
                    return SubmitBscTransaction(success=False, error='review_amount_cap')
            if data_hex.startswith(REDEEM_TO_USDT_SELECTOR):
                if len(data_hex) < 8 + 192:
                    return SubmitBscTransaction(success=False, error='bad_redeem_calldata')
                recipient = '0x' + data_hex[8 + 128:8 + 192][-40:].lower()
                # tx_signer was recovered and bound to the active account above.
                if not _redeem_recipient_allowed(user, recipient, tx_signer):
                    logger.warning(
                        'redeemToUsdt recipient %s rejected for user %s (signer %s)',
                        recipient, user.id, tx_signer,
                    )
                    return SubmitBscTransaction(success=False, error='redeem_recipient_not_allowed')
            # Legacy cUSD+ mint geo-gate. Fee-capable clients choose cUSD for
            # an ineligible holder before reaching this legacy relay; an old
            # direct cUSD+ request is still refused without moving its USDT.
            # Exits remain outside the Ondo acquisition gate.
            if data_hex.startswith(_SEL_SUBSCRIBE_AND_MINT):
                if len(data_hex) != 8 + 192:
                    return SubmitBscTransaction(success=False, error='bad_calldata')
                from .eligibility import check_savings_mint_eligibility
                if not check_savings_mint_eligibility(user, getattr(info.context, 'META', {})):
                    # Close any saga waiting on this mint: it can never happen
                    # for this holder, and DEST_ARRIVED would retry forever.
                    from .tasks import mark_saga_delivered_as_usdt
                    mark_saga_delivered_as_usdt(_active_bsc_address(info) or '')
                    return SubmitBscTransaction(success=False, error='mint_not_available')
                # subscribeAndMint(uint256 usdtAmount, uint256 minUsdyOut,
                # address recipient) — first word, from calldata we validated,
                # never from the client. Recorded after broadcast.
                mint_amount_wei = int(data_hex[8:72], 16)
                from security.geo import review_cap_exceeded_wei
                if review_cap_exceeded_wei(user, mint_amount_wei):
                    from .tasks import mark_saga_delivered_as_usdt
                    mark_saga_delivered_as_usdt(
                        _active_bsc_address(info) or '', mint_amount_wei)
                    return SubmitBscTransaction(success=False, error='review_amount_cap')
                from .vault import incoming_local_arrival_in_flight, is_safe_mint_amount
                if incoming_local_arrival_in_flight(active_addr):
                    # A local pay-in is still bridging; retried next foreground.
                    return SubmitBscTransaction(success=False, error='local_arrival_in_flight')
                if not is_safe_mint_amount(mint_amount_wei):
                    # The money stays transient raw USDT and remains
                    # recoverable. Close a bridge saga if one owns this
                    # arrival so old clients do not retry the same unsafe
                    # cUSD+ mint on every foreground.
                    from .tasks import mark_saga_delivered_as_usdt
                    mark_saga_delivered_as_usdt(
                        _active_bsc_address(info) or '', mint_amount_wei)
                    return SubmitBscTransaction(
                        success=False, error='mint_below_redeemable_minimum')

        from .face_step_up import claim_external_outflow
        step_up = claim_external_outflow(
            user, _ctx,
            [{'to': to_addr, 'value': str(int.from_bytes(fields[4], 'big')),
              'data': '0x' + fields[5].hex()}],
            active_addr, namespace='bsc_relay', identifier=raw.lower(),
            payload={'chain': chain_id, 'source': active_addr}, legacy=True)
        if step_up:
            return SubmitBscTransaction(success=False, error=step_up)

        from .tasks import _rpc
        try:
            tx_hash = _rpc('eth_sendRawTransaction', [raw])
            if mint_amount_wei is not None:
                # The gate allowed it and it is on the wire: NOW the history
                # row exists. Opening it before the gate is what stranded
                # deposits at "pendiente" forever.
                from .tasks import record_savings_mint
                acct = _active_account(info)
                record_savings_mint(
                    user=user,
                    business=getattr(acct, 'business', None) if acct else None,
                    actor_type=('business' if acct is not None
                                and acct.account_type == 'business' else 'user'),
                    display_name=getattr(acct, 'display_name', '') if acct else '',
                    amount_wei=mint_amount_wei, tx_hash=tx_hash,
                    bsc_address=_active_bsc_address(info) or '',
                )
            if is_autoconvert:
                # Ledger row = this outbound BNB is a Confío-recorded convert.
                # Outbound native transfers absent from this table are dust
                # extraction and disqualify the user from further subsidies.
                from decimal import Decimal

                from blockchain.models import PendingAutoSwap
                try:
                    wei = int.from_bytes(fields[4], 'big')
                    acct = _active_account(info)
                    if acct is None:
                        # The row is the ALLOWLIST for outbound native BNB, so
                        # a missing one makes a legitimate convert look like
                        # dust extraction. Never let that pass silently.
                        raise RuntimeError('no JWT account to attribute the convert to')
                    PendingAutoSwap.objects.create(
                        account=acct,
                        actor_user=user,
                        actor_type='user',
                        actor_address=acct.bsc_address or '',
                        asset_type='BNB',
                        # micro-BNB and BNB: the same units convention the
                        # ALGO/USDC rows use. Exact wei is not needed — the
                        # allowlist is keyed by tx hash, the value is context.
                        amount_micro=wei // 10 ** 12,
                        amount_decimal=Decimal(wei) / Decimal(10 ** 18),
                        source_tx_hash=tx_hash or '',
                        status='SUBMITTED',
                    )
                except Exception:  # noqa: BLE001 — ledger write must not fail the relay
                    logger.error(
                        'BNB auto-convert ledger write FAILED for %s — this outbound '
                        'BNB will look unledgered to the farming check', tx_hash,
                        exc_info=True)
            # Balance caches (vault position + wallet USDT) just changed for
            # vault/USDT-touching relays — drop the fresh-read keys so the
            # next summary re-reads the chain instead of showing a 30s-stale
            # figure right after a send.
            try:
                from . import vault as _vault
                _addr = _active_bsc_address(info)
                if _addr:
                    _vault.invalidate_position(_addr)
                    # And again once mined: no sponsored batch marks it.
                    from .tasks import mark_relay_balances_stale
                    mark_relay_balances_stale.apply_async(args=[_addr, tx_hash], countdown=5, retry=False)
            except Exception:  # noqa: BLE001 — cache hygiene must not fail the relay
                pass
            return SubmitBscTransaction(success=True, tx_hash=tx_hash)
        except Exception as exc:  # noqa: BLE001 — surface node rejections honestly
            return SubmitBscTransaction(success=False, error=str(exc)[:200])


class BscCallInput(graphene.InputObjectType):
    """One call of a 7702 sponsored batch."""
    to = graphene.String(required=True)
    value_wei = graphene.String(required=True, description="Must be '0' under current policy")
    data = graphene.String(required=True, description="0x-prefixed calldata")


class BscAuthorizationInput(graphene.InputObjectType):
    """A signed EIP-7702 authorization tuple (client-signed, first use only)."""
    chain_id = graphene.Int(required=True)
    address = graphene.String(required=True, description="The delegate contract being designated")
    nonce = graphene.String(required=True, description="The EOA's account nonce at signing")
    y_parity = graphene.Int(required=True)
    r = graphene.String(required=True)
    s = graphene.String(required=True)


class SponsorBscBatch(graphene.Mutation):
    """Execute a user-signed call batch as a SPONSOR-PAID type-4 (EIP-7702)
    transaction — the successor to gas dusting. The client signs an EIP-712
    intent over the exact calls (and, on first use, a 7702 authorization
    designating ConfioBatchDelegate at its EOA); the server validates both
    against the vault-flow policy, simulates, and broadcasts from the KMS
    sponsor. The user's address never needs BNB. Custody unchanged: the
    delegate on-chain re-verifies the user's signature, so the sponsor can
    only execute what the user signed."""
    class Arguments:
        calls = graphene.List(graphene.NonNull(BscCallInput), required=True)
        nonce = graphene.String(required=True, description="Delegate intent nonce (nonces())")
        deadline = graphene.String(required=True, description="Unix seconds")
        intent_signature = graphene.String(required=True, description="65-byte r‖s‖v hex")
        authorization = BscAuthorizationInput(required=False)
        # Optional for wire compatibility with released clients. New clients
        # bind it into intentId and reuse it across transport/quote retries.
        request_id = graphene.String(required=False)

    success = graphene.Boolean()
    tx_hash = graphene.String()
    authorization_required = graphene.Boolean()
    error = graphene.String()
    # Tri-state (null ≠ false) — see SubmitBscSend.executed in send/schema.py.
    execution = graphene.String(
        description="Sponsor-observed execution: executed | reverted | noop; null=unknown")

    def mutate(self, info, calls, nonce, deadline, intent_signature,
               authorization=None, request_id=None):
        # Every refusal is logged (code, size, request kind): a refusal the app shows as "No pudimos completar la
        # operación" was otherwise invisible on the server (hands-off v2 canary, 2026-11-25).
        result = SponsorBscBatch._mutate(self, info, calls, nonce, deadline, intent_signature,
                                         authorization=authorization, request_id=request_id)
        if result is not None and getattr(result, 'success', None) is False:
            user = getattr(info.context, 'user', None)
            logger.info('[sponsor] refused %s user=%s calls=%s request=%s', getattr(result, 'error', ''),
                        getattr(user, 'pk', None), len(calls or []), str(request_id or '')[:3] or '-')
        return result

    def _mutate(self, info, calls, nonce, deadline, intent_signature,
                authorization=None, request_id=None):
        import time as _time

        from django.conf import settings

        from . import sponsor_7702

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return SponsorBscBatch(success=False, error='auth_required')

        # Business accounts: this batch MOVES MONEY, so it must clear the same
        # permission the send rail requires (send/schema.py asks for
        # 'send_funds'). Without this the generic batch was a hole straight
        # through both that check and the owner-only ramp rule: _active_bsc_address
        # resolves the BUSINESS address for any employee's JWT (via
        # _active_account, which validates with required_permission=None), and
        # the policy's USDT.transfer recipient is deliberately unrestricted
        # ("exits are never gated" — true of GEOGRAPHY, not of authority). An
        # employee could redeem business shares and transfer the USDT out in
        # one batch. Personal contexts are unaffected: the permission check in
        # get_jwt_business_context_with_validation only applies to business ones.
        from users.jwt_context import get_jwt_business_context_with_validation
        # allow_smart: a Cuenta inteligente context has no key of its own. Its
        # signer is the user's personal account, and in that context this
        # endpoint executes ONLY batches the server prepared (checked below).
        _ctx = get_jwt_business_context_with_validation(
            info, required_permission=None, allow_smart=True)
        smart_context = bool(_ctx and _ctx.get('account_type') == 'smart')
        # A batch the server prepared for this user's Cuenta inteligente is
        # signed with the PERSONAL key whatever the active context is (an
        # owner cancels a claim from a business or employee session too). It
        # is recognised by its request id here and fully validated below; it
        # never moves the business's money, so the business permission and
        # address do not apply to it.
        from smart_account import relay_policy as _smart_policy
        _smart_early = _smart_policy.early_action(user, request_id)
        if _ctx and _ctx.get('account_type') == 'business' and _smart_early is None:
            if not get_jwt_business_context_with_validation(
                    info, required_permission='send_funds'):
                return SponsorBscBatch(success=False, error='permission_denied')

        if not getattr(settings, 'CUSD_PLUS_7702_ENABLED', False):
            return SponsorBscBatch(success=False, error='disabled')
        if not sponsor_7702.delegate_address():
            return SponsorBscBatch(success=False, error='delegate_not_configured')
        # JWT-bound address: the intent must be signed by THIS account's
        # registered BSC key — never a client-supplied address.
        if smart_context or _smart_early is not None:
            from smart_account.context import personal_account as _smart_signer_account
            _signer_account = _smart_signer_account(user)
            user_addr = (_signer_account.bsc_address or None) if _signer_account else None
        else:
            user_addr = _active_bsc_address(info)
        if not user_addr:
            return SponsorBscBatch(success=False, error='no_bsc_address')
        user_addr = user_addr.lower()

        # Normalize + structural caps. One extra slot for the optional
        # leading fee-referral arm (cusd_plus/fee_referral.py) and one for
        # an optional trailing account.cancelClaim() (smart_account,
        # spec 6.4); every policy below still sees at most 4 calls.
        from smart_account.abi import SEL_CANCEL_CLAIM as _SEL_CANCEL_CLAIM
        _max_calls = 5 + (1 if calls and (calls[-1].data or '').lower()[2:10] == _SEL_CANCEL_CLAIM else 0)
        from smart_account import abi as _smart_abi
        _is_migration = bool(_smart_early is not None
                             and getattr(_smart_early, 'kind', '') == _smart_abi.MIGRATE_KIND)
        if _is_migration:
            # A migration the server prepared for this user (old account → v2): relay_policy._check_migration
            # matches every call against it, in order.
            _max_calls = _smart_abi.MIGRATION_MAX_CALLS
        if not calls or len(calls) > _max_calls:
            return SponsorBscBatch(success=False, error='bad_batch_size')
        try:
            norm_calls = [{
                'to': (c.to or '').lower(),
                'value': str(int(c.value_wei)),
                'data': (c.data or '').lower(),
            } for c in calls]
            nonce_i = int(nonce)
            deadline_i = int(deadline)
        except (TypeError, ValueError):
            return SponsorBscBatch(success=False, error='bad_params')
        request_id = (request_id or '').strip()
        if request_id and not _SPONSOR_REQUEST_ID_RE.fullmatch(request_id):
            return SponsorBscBatch(success=False, error='bad_request_id')

        now = int(_time.time())
        if not (now + 60 <= deadline_i <= now + 1800):
            # A Futuros batch already recorded under this request id is an
            # exact replay candidate: it continues to the replay lookup (calls,
            # wallet and intent signature still checked) and gets its
            # transaction back, never a deadline rejection.
            from blockchain.models import PERPS_BATCH_KINDS, SponsoredBatch
            if not (request_id and SponsoredBatch.objects.filter(
                    user=user, client_request_id=request_id, kind__in=PERPS_BATCH_KINDS).exists()):
                return SponsorBscBatch(success=False, error='bad_deadline')

        # cUSD+ acquisition gate. Fee-capable clients route ineligible users
        # to cUSD; this remains the server-side guard against a stale or
        # modified client requesting cUSD+ directly. It lives outside
        # validate_policy because the pure calldata policy has no request IP
        # context. cUSD issuance and exits are deliberately unaffected.
        vault_l = (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower()
        mint_calls = [
            c for c in norm_calls
            if c['to'] == vault_l
            and c['data'][2:10] in (_SEL_SUBSCRIBE_AND_MINT, _SEL_WRAP_CUSD)
        ]
        # One sponsored request represents one savings operation and creates
        # one history row. Allowing a second mint would both bypass an amount
        # check that inspected only the first call and under-report movement.
        if len(mint_calls) > 1:
            return SponsorBscBatch(success=False, error='multiple_mints_not_allowed')
        mint_call = mint_calls[0] if mint_calls else None
        mint_refusal_error = None
        mint_refusal_amount = None
        if mint_call is not None:
            if len(mint_call['data']) != 2 + 8 + 192:
                return SponsorBscBatch(success=False, error='bad_calldata')
            try:
                mint_amount_wei = int(mint_call['data'][10:74], 16)
            except ValueError:
                return SponsorBscBatch(success=False, error='bad_calldata')
            from .eligibility import check_savings_mint_eligibility
            if not check_savings_mint_eligibility(user, getattr(info.context, 'META', {})):
                mint_refusal_error = 'mint_not_available'
            # subscribeAndMint/wrapCusd(uint256,uint256,address), first arg.
            # Enforce this server-side so an older or modified client cannot
            # create a position that rounds below Ondo's exact $1 exit floor.
            from .vault import is_safe_mint_amount
            if (mint_refusal_error is None
                    and not is_safe_mint_amount(mint_amount_wei)):
                mint_refusal_error = 'mint_below_redeemable_minimum'
                mint_refusal_amount = mint_amount_wei

        chain_id = int(getattr(settings, 'BSC_CHAIN_ID', 56))
        # Set the instant a broadcast is attempted; nothing after that point
        # may be reported to the client as a definitive failure.
        broadcast_tx_hash = None
        try:
            from payment_accounts.infinia_fee_collection import mint_policy_calls, persist_local_fee
            # The optional fee-referral arm must be first and exactly what the
            # server would issue now; every policy below sees the batch
            # without it. Signature, execution and replay use ALL calls.
            from .fee_referral import strip_arm, strip_stored_arm
            from blockchain.models import SponsoredBatch as _SponsoredBatch
            # An exact replay of a batch already signed and recorded keeps
            # the arm it was broadcast with: today's eligibility must not turn
            # a lost answer into a rejection (the replay lookup below returns
            # its transaction). Only new broadcasts are re-decided.
            recorded_replay = bool(request_id) and any(
                sponsor_7702.without_leading_arm(json.loads(b or '[]'))
                == sponsor_7702.without_leading_arm(norm_calls)
                for b in _SponsoredBatch.objects.filter(
                    user=user, client_request_id=request_id,
                    user_bsc_address__iexact=user_addr,
                ).order_by('-id').values_list('calls_json', flat=True)[:5])
            base_calls = (strip_stored_arm(norm_calls) if recorded_replay
                          else strip_arm(norm_calls, user, user_addr,
                                         delegating=authorization is not None))
            # A personal-wallet batch may end with cancelClaim() on the
            # signer's own Cuenta inteligente (spec 6.4): set aside here so
            # every flow-specific check below (the local-mint fee transfer,
            # a Futuros return) sees exactly the calls it prepared. It is
            # re-attached for the generic policy, which validates it, and is
            # signed and broadcast with the rest.
            _personal_cancel = None
            if _smart_early is None and not smart_context:
                base_calls, _personal_cancel = _smart_policy.split_personal_cancel_claim(
                    base_calls, user, user_addr)
            if len(base_calls) > (_smart_abi.MIGRATION_MAX_CALLS if _is_migration else 4):
                raise sponsor_7702.PolicyError('bad_batch_size')
            policy_calls = mint_policy_calls(base_calls, user, user_addr, request_id)
            _checked_calls = policy_calls + ([_personal_cancel] if _personal_cancel else [])
            from . import perps_flow as _perps_flow
            # An exact replay (same request id, same calls) of a Futuros batch
            # already signed and recorded goes straight to the existing-batch
            # answer below (after the intent signature check): its transaction,
            # never a rejection by today's quote/state guards.
            perps_replay = _perps_flow.recorded_batch(user, norm_calls, request_id)
            # Cuenta inteligente: the prepared action this batch must match,
            # or None for a personal-wallet batch (smart_account/relay_policy).
            _generic_calls, _is_account_batch = _smart_policy.split_generic(
                _checked_calls, user, user_addr)
            smart_action = None
            if _smart_early is not None and not _is_account_batch:
                # The request id names a prepared account batch but the
                # calls are something else: never relay that as personal.
                raise sponsor_7702.PolicyError('smart_action_mismatch')
            if _is_account_batch:
                if perps_replay is not None:
                    raise sponsor_7702.PolicyError('bad_smart_batch')
                smart_action = _smart_policy.validate_batch(
                    policy_calls, user, user_addr, request_id)
            elif smart_context:
                # Dual enforcement: from an account context only account
                # batches are relayed, never a personal-wallet flow.
                raise sponsor_7702.PolicyError('smart_context_not_supported')
            elif perps_replay is None:
                sponsor_7702.validate_policy(
                    _checked_calls, user, user_addr, request_id=request_id)

            # The generic savings rail's kind (and thus the intentId the user
            # signed) is derived from the selectors; the client derives the
            # SAME value. source_id is omitted (no domain row here).
            kind = (smart_action.kind if smart_action is not None
                    else sponsor_7702.classify_calls_kind(norm_calls))
            # The kind the batch is STORED and settled as. It differs from
            # the signed intent kind only for a Futuros return, whose entry
            # calls are an ordinary mint (cusd_plus/perps_flow.return_kind).
            stored_kind = (smart_action.kind if smart_action is not None
                           else perps_replay.kind if perps_replay is not None
                           else _perps_flow.return_kind(kind, base_calls, request_id, user))
            # A Futuros return is an exit that happens to mint, so it is not
            # capped; that is why this waits for the stored kind.
            if mint_call is not None and mint_refusal_error is None and stored_kind != 'perps_return':
                from security.geo import review_cap_exceeded_wei
                if review_cap_exceeded_wei(user, mint_amount_wei):
                    mint_refusal_error = 'review_amount_cap'
                    mint_refusal_amount = mint_amount_wei
            if kind in _perps_flow.PERPS_KINDS and perps_replay is None:
                from . import perps_risk
                refusal = (perps_risk.open_gate(user, getattr(info.context, 'META', {}))
                           if kind == 'perps_open' else perps_risk.exit_gate())
                if refusal:
                    return SponsorBscBatch(success=False, error=refusal)
            if kind in ('crypto_buy', 'crypto_sell'):
                from . import crypto_risk
                from .crypto_policy import decode_crypto_call
                # validate_policy already decoded and accepted the one router
                # call; read its dollar for the destination gate.
                crypto_action = next(
                    (a for c in norm_calls
                     if (a := decode_crypto_call(c, historical=True)) is not None),
                    None)
                crypto_dollar = crypto_action['dollar'] if crypto_action else None
                refusal = crypto_risk.sponsor_gate(
                    kind, user, getattr(info.context, 'META', {}), dollar=crypto_dollar)
                if refusal:
                    return SponsorBscBatch(success=False, error=refusal)
                if kind == 'crypto_buy' and crypto_action:
                    from security.geo import review_cap_exceeded_wei, store_review_exempt
                    from .crypto_policy import expected_exit_usdt
                    if store_review_exempt(user):
                        gross_wei, _net = expected_exit_usdt(crypto_dollar, crypto_action['amount_in'])
                        if review_cap_exceeded_wei(user, gross_wei):
                            return SponsorBscBatch(success=False, error='review_amount_cap')
            if kind in ('stock_buy', 'stock_sell'):
                meta = getattr(info.context, 'META', {})
                if not _stock_issuer_eligible(user, meta):
                    return SponsorBscBatch(success=False, error='trade_not_available')
                if kind == 'stock_buy' and not _stock_buy_enabled(user, meta):
                    return SponsorBscBatch(success=False, error='trade_not_available')
                if kind == 'stock_buy':
                    # The quote gate alone is not enough: a quote is not bound
                    # to the person who requested it.
                    from . import complex_products
                    if (complex_products.buys_complex_product(norm_calls)
                            and not complex_products.acknowledged(user)):
                        return SponsorBscBatch(success=False, error='complex_product_ack_required')
                    from security.geo import review_cap_exceeded_wei
                    stock_debit = sum(
                        a['history_amount_wei'] for c in norm_calls
                        if (a := sponsor_7702._decode_stock_call(c, historical=True)) is not None)
                    if review_cap_exceeded_wei(user, stock_debit):
                        return SponsorBscBatch(success=False, error='review_amount_cap')
            if smart_action is not None and smart_action.kind == 'smart_trade':
                # A trade inside a Cuenta inteligente gets the SAME entry
                # gates as the personal stock/crypto rail above (complex
                # products, review cap, crypto buy gates), re-run at submit.
                smart_trade_refusal = _smart_policy.trade_refusal(
                    smart_action, policy_calls, user, getattr(info.context, 'META', {}))
                if smart_trade_refusal:
                    return SponsorBscBatch(success=False, error=smart_trade_refusal)
            intent_id = sponsor_7702.intent_id_for(
                kind, client_request_id=request_id or None)
            digest = sponsor_7702.intent_digest(
                norm_calls, nonce_i, deadline_i, user_addr, chain_id, intent_id)
            signer = sponsor_7702.recover_intent_signer(digest, intent_signature)
            # Compatibility for the first cUSD rail client. Its generic
            # intent classifier knew the older stock/redeem selectors only,
            # so the newly added cUSD mint/redeem/wrap selectors were signed
            # as `subscribe`. The exact calls, recipient, amount, nonce and
            # deadline are still bound by EIP-712; accepting that legacy kind
            # for ONLY these selectors restores installed builds without
            # weakening the calldata policy. New builds sign the canonical
            # server kind above.
            selectors = {c['data'][2:10] for c in norm_calls}
            legacy_subscribe_intent = (
                kind in ('wrap_cusd', 'unwrap_to_cusd', 'mint_cusd')
                or (kind == 'redeem'
                    and sponsor_7702.SEL_CUSD_REDEEM in selectors)
                # Cuenta inteligente: the app's generic intent classifier
                # (evmWallet.deriveIntentId) does not know the account
                # selectors and signs such a batch as `subscribe`. The exact
                # calls, nonce and deadline are bound by EIP-712 and the
                # batch already byte-matched its prepared action.
                or smart_action is not None
            )
            if signer != user_addr and legacy_subscribe_intent:
                legacy_intent_id = sponsor_7702.intent_id_for(
                    'subscribe', client_request_id=request_id or None)
                legacy_digest = sponsor_7702.intent_digest(
                    norm_calls, nonce_i, deadline_i, user_addr,
                    chain_id, legacy_intent_id)
                legacy_signer = sponsor_7702.recover_intent_signer(
                    legacy_digest, intent_signature)
                if legacy_signer == user_addr:
                    signer = legacy_signer
                    intent_id = legacy_intent_id
            if signer != user_addr:
                return SponsorBscBatch(success=False, error='bad_intent_signature')

            # A signed exact replay refers to a batch whose outcome is
            # already on record. Return it before re-evaluating today's entry
            # gate; otherwise a policy change could mutate a different live
            # saga even though this request already broadcast earlier.
            if request_id:
                from blockchain.models import SponsoredBatch
                existing = SponsoredBatch.objects.filter(
                    user=user, client_request_id=request_id,
                ).order_by('-id').first()
                if existing is not None:
                    exact_match = sponsor_7702.batch_matches_calls(
                        existing, stored_kind, norm_calls)
                    stock_match = (
                        kind in ('stock_buy', 'stock_sell')
                        and existing.kind == kind
                        and sponsor_7702.batch_matches_stock_intent(
                            existing, norm_calls)
                    )
                    if (existing.user_bsc_address.lower() != user_addr
                            or not (exact_match or stock_match)):
                        return SponsorBscBatch(
                            success=False, error='idempotency_conflict')
                    return SponsorBscBatch(
                        success=True,
                        tx_hash=existing.tx_hash,
                        execution=sponsor_7702.batch_execution_hint(existing),
                    )

            # Refusal changes saga history, so it must happen only after the
            # calldata policy and the wallet's intent signature prove this is
            # the holder's request. Nothing is broadcast on this path.
            if mint_refusal_error is not None:
                from payment_accounts.activity import local_mint_journey_id
                # Only subscribeAndMint consumes raw USDT belonging to an
                # arrived savings saga. wrapCusd is an internal cUSD→cUSD+
                # normalization; refusing it must never close an unrelated
                # raw-USDT arrival row for the same holder.
                if mint_call['data'][2:10] == _SEL_SUBSCRIBE_AND_MINT and not local_mint_journey_id(request_id):
                    from .tasks import mark_saga_delivered_as_usdt
                    mark_saga_delivered_as_usdt(
                        user_addr, mint_refusal_amount,
                        refusal_source='sponsored')
                return SponsorBscBatch(success=False, error=mint_refusal_error)

            # Delegation state decides whether an authorization must ride
            # along. The server's view is authoritative — the client's
            # eth_getCode probe is advisory only.
            auth_dict = None
            if not sponsor_7702.is_delegated(user_addr):
                if authorization is None:
                    return SponsorBscBatch(
                        success=False, authorization_required=True,
                        error='authorization_required')
                def _hex(x):
                    x = (x or '').lower()
                    return x if x.startswith('0x') else '0x' + x
                auth_dict = {
                    'chain_id': int(authorization.chain_id),
                    'address': (authorization.address or '').lower(),
                    'nonce': str(int(authorization.nonce)),
                    'y_parity': int(authorization.y_parity),
                    'r': _hex(authorization.r),
                    's': _hex(authorization.s),
                }
                # chainId 0 would be a wildcard valid on EVERY chain —
                # refuse it even though the tuple is user-signed.
                if auth_dict['chain_id'] != chain_id:
                    return SponsorBscBatch(success=False, error='bad_auth_chain')
                if auth_dict['address'] != sponsor_7702.delegate_address():
                    return SponsorBscBatch(success=False, error='bad_auth_delegate')
                authority = sponsor_7702.recover_authorization_authority(auth_dict)
                if authority != user_addr:
                    return SponsorBscBatch(success=False, error='bad_auth_signature')
                live_nonce = int(sponsor_7702._rpc(
                    'eth_getTransactionCount', [user_addr, 'pending']), 16)
                if int(auth_dict['nonce']) != live_nonce:
                    # Signed against a stale account nonce (a legacy tx or
                    # emergency exit landed since) — applying it would
                    # silently no-op. Client refetches and re-signs.
                    return SponsorBscBatch(
                        success=False, authorization_required=True,
                        error='stale_auth_nonce')

            from .face_step_up import claim_external_outflow
            # Durable request IDs have a unique SponsoredBatch slot. Older
            # clients have no slot: include nonce/deadline via the digest so
            # a fresh signed transfer cannot reuse this approval. The legacy
            # signature compatibility branch binds the same calls and nonce.
            # A prepared account batch never leaves the signer's own two
            # addresses unchecked (deposit recipients are pinned by the
            # policy). Face for a send rule, a bank payment rule or a
            # beneficiary designation is claimed when it is prepared, bound
            # to its terms, and re-checked here by that same action key
            # (relay_policy.face_refusal); no other account batch moves
            # money to anyone but the owner.
            step_up = (_smart_policy.face_refusal(smart_action, user) or '') if smart_action is not None else claim_external_outflow(
                user, _ctx, policy_calls, user_addr,
                namespace='bsc_sponsor', identifier=request_id or digest.hex(),
                # Keyed WITHOUT the fee-referral arm: a resend without it (the
                # app drops the arm after a pre-flight revert) is the same
                # outflow and must not ask for a new face check.
                payload={'chain': chain_id, 'source': user_addr,
                         'calls': sponsor_7702.without_leading_arm(norm_calls), 'kind': kind})
            if step_up:
                return SponsorBscBatch(success=False, error=step_up)

            tx_hash, batch = sponsor_7702.send_sponsored_batch(
                user, user_addr, norm_calls, nonce_i, deadline_i,
                intent_signature, auth_dict, stored_kind,
                client_request_id=request_id, intent_id=intent_id,
                # Futuros: the position and its batch commit together,
                # before broadcast (perps_flow.link_signed).
                persist_signed=(_smart_policy.persist_signed_for(smart_action)
                                if smart_action is not None
                                else _perps_flow.link_signed if stored_kind in _perps_flow.PERPS_KINDS
                                else persist_local_fee if request_id.startswith('local-mint-')
                                else _persist_savings_mint if request_id.startswith('savings-mint-')
                                else None))
            broadcast_tx_hash = tx_hash  # past the point of no return
            if smart_action is not None:
                # Past the broadcast: never raise. The account's holdings are
                # not storable while this batch is on the wire.
                try:
                    from smart_account import inflight as _smart_inflight
                    _smart_inflight.on_broadcast(smart_action)
                except Exception:  # noqa: BLE001
                    logger.warning('smart account post-broadcast invalidation failed for %s',
                                   user_addr, exc_info=True)
            if kind in ('stock_buy', 'stock_sell'):
                # Drop only fresh values (no scan is cached while this trade
                # is on the wire: gm_holdings asks the database). Not if it
                # already confirmed (receipt task at +3s, this request held by
                # the early-receipt wait): the warm post-trade scan stays.
                from . import vault as _vault
                from .gm_holdings import drop_fresh_holdings, stock_batches_in_flight
                _vault.invalidate_position(user_addr)
                try:
                    confirmed_already = not stock_batches_in_flight(user_addr).exists()
                except Exception:  # noqa: BLE001 — past the broadcast: never raise
                    confirmed_already = False
                if not confirmed_already:
                    drop_fresh_holdings(user_addr)
            if kind in ('crypto_buy', 'crypto_sell'):
                # Past the broadcast: never raise. No crypto scan is stored
                # while this swap is on the wire (crypto_holdings asks the DB).
                try:
                    from . import vault as _vault
                    from .crypto_holdings import invalidate_holdings as _invalidate_crypto
                    _vault.invalidate_position(user_addr)
                    _invalidate_crypto(user_addr)
                except Exception:  # noqa: BLE001
                    logger.warning('crypto post-broadcast invalidation failed for %s',
                                   user_addr, exc_info=True)
            if stored_kind == 'perps_return':
                pass  # its history row is the position's return (perps_flow.sync_history)
            elif mint_call is not None and mint_call['data'][2:10] == _SEL_SUBSCRIBE_AND_MINT:
                # Gate passed and the batch is on the wire: record the mint as
                # history. subscribeAndMint(uint256 usdtAmount, ...) — first
                # word of calldata we validated, never a client-supplied value.
                from .tasks import record_savings_mint
                acct = _active_account(info)
                record_savings_mint(
                    user=user,
                    business=getattr(acct, 'business', None) if acct else None,
                    actor_type=('business' if acct is not None
                                and acct.account_type == 'business' else 'user'),
                    display_name=getattr(acct, 'display_name', '') if acct else '',
                    amount_wei=int(mint_call['data'][10:74], 16),
                    tx_hash=tx_hash, bsc_address=user_addr,
                    request_id=request_id,
                )
            elif kind == 'mint_cusd':
                # Universal cUSD issuance is not part of the Ondo mint gate,
                # but remains sponsor-only on chain. Decode gross USDT from
                # the already policy-validated mintWithFee calldata.
                cusd_addr = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
                cusd_mint = next(
                    (c for c in norm_calls
                     if c['to'] == cusd_addr
                     and c['data'][2:10] == sponsor_7702.SEL_CUSD_MINT),
                    None,
                )
                if cusd_mint is not None:
                    from .tasks import record_cusd_mint
                    acct = _active_account(info)
                    record_cusd_mint(
                        user=user,
                        business=getattr(acct, 'business', None) if acct else None,
                        actor_type=('business' if acct is not None
                                    and acct.account_type == 'business' else 'user'),
                        display_name=getattr(acct, 'display_name', '') if acct else '',
                        amount_wei=int(cusd_mint['data'][10:74], 16),
                        tx_hash=tx_hash,
                        bsc_address=user_addr,
                        request_id=request_id,
                    )
        except sponsor_7702.ExistingSponsoredBatch as exc:
            existing = exc.batch
            same_address = existing.user_bsc_address.lower() == user_addr
            exact_match = (
                same_address
                and sponsor_7702.batch_matches_calls(existing, stored_kind, norm_calls)
            )
            stock_match = (
                same_address
                and kind in ('stock_buy', 'stock_sell')
                and existing.kind == kind
                and sponsor_7702.batch_matches_stock_intent(existing, norm_calls)
            )
            if (exc.reason == 'client_request_id'
                    and not (exact_match or stock_match)):
                return SponsorBscBatch(success=False, error='idempotency_conflict')
            if not exact_match and not stock_match:
                return SponsorBscBatch(success=False, error='delegate_nonce_in_flight')
            return SponsorBscBatch(
                success=True,
                tx_hash=existing.tx_hash,
                execution=sponsor_7702.batch_execution_hint(existing),
            )
        except sponsor_7702.PolicyError as exc:
            return SponsorBscBatch(success=False, error=exc.code)
        except Exception as exc:  # noqa: BLE001 — surface node rejections honestly
            logger.exception('7702 sponsored batch failed for user %s', user.id)
            if broadcast_tx_hash:
                # The transaction IS on the network and something AFTER the
                # broadcast blew up. Reporting failure here tells the client
                # nothing happened, and it may pay an already-funded provider
                # order a second time (round 3 [P1] #3). Hand back the hash
                # with an unknown execution instead: the client polls for the
                # receipt, exactly as it does when the sponsor didn't observe
                # one in time.
                logger.error('7702 post-broadcast failure for %s — returning unknown, not failure',
                             broadcast_tx_hash)
                return SponsorBscBatch(success=True, tx_hash=broadcast_tx_hash, execution=None)
            return SponsorBscBatch(success=False, error=str(exc)[:200])

        return SponsorBscBatch(success=True, tx_hash=tx_hash,
                               execution=getattr(batch, 'executed_early', None))


class RegisterBscUsdtArrival(graphene.Mutation):
    """Foreground fast-path for monitor_bridge_arrivals: record a specific
    tx's USDT arrival NOW instead of waiting for the next beat scan.

    The BNB auto-convert calls this right after its swap receipt so the
    whole BNB→USDT→cUSD+ chain finishes in ONE foreground session (the
    Algorand auto-swap's one-shot UX, minus EVM's missing atomicity):
    swap → this mutation → resumeSavingsMints picks up the fresh row.

    Grants no new capability: it parses the SAME chain truth with the SAME
    guards (registered addresses, deposit floor, in-flight protection) into
    the SAME idempotent recorder the beat scanner uses — only sooner. If it
    fails, the beat scan records the arrival minutes later as before.
    """
    class Arguments:
        tx_hash = graphene.String(required=True)

    success = graphene.Boolean()
    recorded = graphene.Boolean()
    error = graphene.String()

    def mutate(self, info, tx_hash):
        import re
        from decimal import Decimal, ROUND_DOWN

        from django.conf import settings

        from .tasks import (
            _rpc, _registered_bsc_addresses, _record_inbound_deposit,
            USDT_BSC, TRANSFER_TOPIC,
        )

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return RegisterBscUsdtArrival(success=False, error='auth_required')
        if _bsc_rate_limited(user.id, 'register_arrival', 6):
            return RegisterBscUsdtArrival(success=False, error='rate_limited')
        if not re.fullmatch(r'0x[0-9a-fA-F]{64}', (tx_hash or '').strip()):
            return RegisterBscUsdtArrival(success=False, error='bad_tx_hash')
        tx_hash = tx_hash.strip().lower()

        try:
            receipt = _rpc('eth_getTransactionReceipt', [tx_hash])
        except Exception as exc:  # noqa: BLE001
            return RegisterBscUsdtArrival(success=False, error=str(exc)[:200])
        if not receipt:
            return RegisterBscUsdtArrival(success=False, error='not_mined')
        if receipt.get('status') != '0x1':
            return RegisterBscUsdtArrival(success=False, error='tx_reverted')

        registered = _registered_bsc_addresses()
        # Mirror the beat scanner's in-flight protection: while a bridge
        # delivery is awaited at an address, foreground recording could
        # consume USDT a delayed delivery still needs — leave to the beat.
        from conversion.models import Conversion as _Conv
        awaited = set(_Conv.objects.filter(
            conversion_type='to_savings',
            status__in=('SRC_COMMITTED', 'STUCK'),
            is_deleted=False,
        ).exclude(user_bsc_address='').values_list('user_bsc_address', flat=True))
        awaited = {a.lower() for a in awaited}

        min_deposit = Decimal(str(getattr(settings, 'CUSD_PLUS_MIN_EXTERNAL_DEPOSIT_USD', 1)))
        now = timezone.now()
        recorded = False
        for log in receipt.get('logs', []):
            if (log.get('address') or '').lower() != USDT_BSC.lower():
                continue
            topics = log.get('topics') or []
            if len(topics) < 3 or topics[0] != TRANSFER_TOPIC:
                continue
            to_addr = ('0x' + topics[2][-40:]).lower()
            account_id = registered.get(to_addr)
            if account_id is None or to_addr in awaited:
                continue
            amount_usd = (Decimal(int(log['data'], 16)) / Decimal(10 ** 18)).quantize(
                Decimal('0.000001'), rounding=ROUND_DOWN)
            if amount_usd < min_deposit:
                continue
            _record_inbound_deposit(
                account_id=account_id,
                to_addr=to_addr,
                amount_usd=amount_usd,
                tx_ref=f"{tx_hash}:{int(log.get('logIndex', '0x0'), 16)}",
                tx_hash=tx_hash,
                source='external_deposit',
                now=now,
            )
            recorded = True
        return RegisterBscUsdtArrival(success=True, recorded=recorded)


class AcknowledgeGmComplexProducts(graphene.Mutation):
    """The signed-in person confirms they understand leveraged and inverse
    funds. `version` is the disclosure the app showed; an outdated one is
    refused so a changed text is always read before it counts."""

    class Arguments:
        version = graphene.Int(required=True)

    success = graphene.Boolean()
    error = graphene.String()

    def mutate(self, info, version):
        from . import complex_products

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return AcknowledgeGmComplexProducts(success=False, error='AUTH_REQUIRED')
        if version != complex_products.ACK_VERSION:
            return AcknowledgeGmComplexProducts(success=False, error='OUTDATED_DISCLOSURE')
        complex_products.acknowledge(user)
        return AcknowledgeGmComplexProducts(success=True)


class PrepareGmTrade(graphene.Mutation):
    """Create one binding Ondo attestation for the JWT account.

    The client supplies an idempotency key so a lost HTTP response reuses the
    still-live attestation instead of consuming another purchaser limit.
    Settlement remains non-custodial: this returns signed quote data; only the
    user's subsequent EIP-712 batch signature can execute the router call.
    """

    class Arguments:
        request_id = graphene.String(required=True)
        symbol = graphene.String(required=True)
        side = graphene.String(required=True)
        notional_value = graphene.String(required=True)
        duration = graphene.String(default_value='short')

    quote = graphene.Field(GmTradeQuoteType)

    def mutate(self, info, request_id, symbol, side, notional_value, duration='short'):
        from django.conf import settings
        from django.core.cache import cache

        user = getattr(info.context, 'user', None)
        if not user or not user.is_authenticated:
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='AUTH_REQUIRED'))
        request_id = (request_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', request_id):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='BAD_REQUEST_ID'))
        if not getattr(settings, 'CUSD_PLUS_STOCK_TRADING_ENABLED', False):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='TRADING_DISABLED'))
        if not getattr(settings, 'CUSD_PLUS_STOCK_ROUTER_ADDRESS', ''):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='ROUTER_NOT_CONFIGURED'))
        if (
            not getattr(settings, 'CUSD_PLUS_7702_ENABLED', False)
            or not getattr(settings, 'CUSD_PLUS_BATCH_DELEGATE_ADDRESS', '')
        ):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='SPONSOR_NOT_CONFIGURED'))
        if not _stock_fee_policy_ready():
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='FEE_CONFIG_MISMATCH'))
        account = _active_account(info)
        if account is None or not account.bsc_address:
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='NO_BSC_ADDRESS'))

        from users.jwt_context import get_jwt_business_context_with_validation
        ctx = get_jwt_business_context_with_validation(info, required_permission=None)
        if ctx and ctx.get('account_type') == 'business':
            if not get_jwt_business_context_with_validation(info, required_permission='send_funds'):
                return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='PERMISSION_DENIED'))

        try:
            request = _validated_gm_trade_request(symbol, side, notional_value, duration)
        except Exception as exc:  # noqa: BLE001
            return PrepareGmTrade(quote=_gm_quote_error(exc))
        meta = getattr(info.context, 'META', {})
        if not _stock_issuer_eligible(user, meta):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='TRADE_NOT_AVAILABLE'))
        if request['side'] == 'buy':
            if not _stock_buy_enabled(user, meta):
                return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='TRADE_NOT_AVAILABLE'))
            from . import complex_products
            if (complex_products.factor_for_symbol(request['symbol']) is not None
                    and not complex_products.acknowledged(user)):
                return PrepareGmTrade(quote=GmTradeQuoteType(
                    success=False, error_code=complex_products.ACK_REQUIRED_CODE,
                    error_message=complex_products.ACK_REQUIRED_MESSAGE))

        cache_key = f'gm_firm_attestation:{user.id}:{account.id}:{request_id}'
        cached = cache.get(cache_key)
        if cached is not None:
            # The key is bound to the complete request, not merely the user.
            if cached.get('_request') != request:
                return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='IDEMPOTENCY_CONFLICT'))
            return PrepareGmTrade(quote=GmTradeQuoteType(**cached['quote']))
        if _bsc_rate_limited(user.id, 'gm_firm_quote', 6):
            return PrepareGmTrade(quote=GmTradeQuoteType(success=False, error_code='RATE_LIMITED'))

        # A binding attestation consumes the shared Ondo purchaser quota.
        # Serialize identical request IDs across Daphne workers so an HTTP
        # retry cannot mint two live attestations before either response is
        # cached. The short lease prevents a crashed worker from wedging the
        # request; the result cache below remains the idempotency authority.
        lock_key = f'{cache_key}:lock'
        release_lock = _acquire_gm_quote_lock(cache, lock_key, 30)
        if release_lock is None:
            cached = cache.get(cache_key)
            if cached is not None:
                if cached.get('_request') != request:
                    return PrepareGmTrade(
                        quote=GmTradeQuoteType(success=False, error_code='IDEMPOTENCY_CONFLICT'))
                return PrepareGmTrade(quote=GmTradeQuoteType(**cached['quote']))
            return PrepareGmTrade(
                quote=GmTradeQuoteType(success=False, error_code='QUOTE_IN_PROGRESS'))

        try:
            from . import gm_api
            data = gm_api.binding_attestation(**request)
            normalized = _normalize_gm_quote(data, request, binding=True)
            ttl = max(1, min(1800, int(normalized['expiration'] - timezone.now().timestamp())))
            cache.set(cache_key, {'_request': request, 'quote': normalized}, ttl)
            return PrepareGmTrade(quote=GmTradeQuoteType(**normalized))
        except Exception as exc:  # noqa: BLE001
            return PrepareGmTrade(quote=_gm_quote_error(exc))
        finally:
            release_lock()


class Mutation(graphene.ObjectType):
    start_cusd_plus_conversion = StartCusdPlusConversion.Field()
    advance_cusd_plus_conversion = AdvanceCusdPlusConversion.Field()
    submit_bsc_transaction = SubmitBscTransaction.Field()
    register_bsc_usdt_arrival = RegisterBscUsdtArrival.Field()
    sponsor_bsc_batch = SponsorBscBatch.Field()
    remind_fee_referral_friend = RemindFeeReferralFriend.Field()
    prepare_gm_trade = PrepareGmTrade.Field()
    acknowledge_gm_complex_products = AcknowledgeGmComplexProducts.Field()
