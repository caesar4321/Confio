"""Month summary ("Tu mes") over the unified ledger.

Design: docs/designs/cashflow-home-tu-mes.md (eng R1/R2/R5/R6/R9/R11, C2/C9).

Reads exactly the rows the history list shows (account_unified_queryset), so
the month view and the history can never disagree about which movements
exist. Each row gets a rail-derived `kind`; kinds land in buckets:

  income  (Entró): income_person, sale, payroll_in, bonus, commission
  spending (Salió): merchant, p2p_send, payroll_out, donation
  own lines:        top_up, withdrawal              (never in Entró/Salió)
  net lines:        savings_in/out, investment_in/out
  hidden:           own_transfer, conversion

Only CONFIRMED rows in USD tokens count; FAILED (incl. refunded local
transfers) drop out exactly as they do in history (R11). Amounts are the
viewer's side (amount_for_direction: payer gross, recipient net).
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from marketplace.ledger import parse_reference as parse_market_reference

USD_TOKENS = {'CUSD', 'CUSD_BSC', 'CUSD_PLUS', 'USDT', 'USDC'}

INCOME_KINDS = {'income_person', 'sale', 'payroll_in', 'bonus', 'commission'}
SPENDING_KINDS = {'merchant', 'p2p_send', 'payroll_out', 'donation'}
COUNTERPARTY_KINDS = INCOME_KINDS | SPENDING_KINDS

# Device timezone is preferred (sent by the client); this is only the
# fallback when the client sends none or an invalid name.
TIMEZONE_BY_PHONE_COUNTRY = {
    'AR': 'America/Argentina/Buenos_Aires', 'BO': 'America/La_Paz',
    'BR': 'America/Sao_Paulo', 'CL': 'America/Santiago', 'CO': 'America/Bogota',
    'CR': 'America/Costa_Rica', 'DO': 'America/Santo_Domingo',
    'EC': 'America/Guayaquil', 'ES': 'Europe/Madrid', 'GT': 'America/Guatemala',
    'HN': 'America/Tegucigalpa', 'MX': 'America/Mexico_City',
    'NI': 'America/Managua', 'PA': 'America/Panama', 'PE': 'America/Lima',
    'PY': 'America/Asuncion', 'SV': 'America/El_Salvador',
    'US': 'America/New_York', 'UY': 'America/Montevideo', 'VE': 'America/Caracas',
}


def resolve_timezone(tz_name: str | None, phone_country: str | None) -> ZoneInfo:
    for candidate in (tz_name, TIMEZONE_BY_PHONE_COUNTRY.get((phone_country or '').upper())):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return ZoneInfo('UTC')


def month_window(year: int, month: int, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(date(year, month, 1), time.min, tzinfo=tz)
    last = calendar.monthrange(year, month)[1]
    end = datetime.combine(date(year, month, last), time.min, tzinfo=tz) + timedelta(days=1)
    return start, end


def previous_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def comparison_window(year: int, month: int, now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime, bool]:
    """Window to compare against: same period of the previous month while the
    viewed month is still running ("Mismo período de …"), else the full
    previous month ("vs … completo"). Returns (start, end, is_partial)."""
    py, pm = previous_month(year, month)
    p_start, p_end = month_window(py, pm, tz)
    local_now = now.astimezone(tz)
    if (local_now.year, local_now.month) != (year, month):
        return p_start, p_end, False
    # Same day number, clamped to the shorter month, up to the same time of day.
    day = min(local_now.day, calendar.monthrange(py, pm)[1])
    cutoff = datetime.combine(date(py, pm, day), local_now.timetz().replace(tzinfo=None), tzinfo=tz)
    return p_start, min(cutoff, p_end), True


CENT = Decimal('0.01')


def _viewer_amount(row, direction: str) -> Decimal | None:
    """Strict viewer-side amount: payer gross, recipient gross minus fee.
    Unlike the display helper, invalid monetary data raises instead of
    falling back to gross, so a bad row can't inflate the month."""
    gross = _decimal(row.amount)
    if gross is None or not gross.is_finite():
        raise SummaryUnavailable(f'unified {getattr(row, "pk", "?")}: invalid amount')
    if gross <= 0:
        return None
    if direction != 'received' or not row.fee_amount:
        return gross
    fee = _decimal(row.fee_amount)
    if fee is None or not fee.is_finite() or fee < 0 or fee > gross:
        raise SummaryUnavailable(f'unified {getattr(row, "pk", "?")}: invalid fee')
    return gross - fee


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _norm_id(value) -> str:
    return re.sub(r'[^0-9A-Z]', '', str(value or '').upper())


# KYC stores a canonical type ('national_id'); payout destinations store
# whatever the user's bank form called it. Same document, many names.
_DOC_TYPE_FAMILY = {
    'NATIONALID': 'national_id', 'DNI': 'national_id', 'CI': 'national_id',
    'CC': 'national_id', 'CEDULA': 'national_id', 'CEDULADEIDENTIDAD': 'national_id',
    'CEDULADECIUDADANIA': 'national_id', 'IDCARD': 'national_id', 'CIV': 'national_id',
    'INE': 'national_id', 'CURP': 'national_id', 'RG': 'national_id', 'CPF': 'tax_id',
    'RUT': 'national_id', 'RUN': 'national_id', 'DUI': 'national_id',
    'PASSPORT': 'passport', 'PASAPORTE': 'passport', 'PASSAPORTE': 'passport',
}


def _doc_family(value) -> str:
    # Fold accents first ('Cédula' -> 'CEDULA'), then keep letters only.
    folded = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
    key = re.sub(r'[^A-Z]', '', folded.upper())
    return _DOC_TYPE_FAMILY.get(key, key)


def _norm_address(value) -> str:
    return str(value or '').strip().lower()


@dataclass
class ViewerContext:
    """Everything the kind mapping needs about the active account."""
    user: object
    account: object
    account_type: str
    business_id: int | None
    owner_id: int | None = None   # the account owner's user id (not the caller's)
    owned_business_ids: set = field(default_factory=set)
    kyc_document: tuple[str, str] | None = None   # (type, number), normalized
    ramp_arrival_hashes: set = field(default_factory=set)
    destination_ids: dict = field(default_factory=dict)  # internal_id -> (type, number), normalized
    category_rules: dict = field(default_factory=dict)   # counterparty_key -> category
    category_overrides: dict = field(default_factory=dict)  # unified row id -> category
    market_orders: dict = field(default_factory=dict)  # Comprar order pk -> (status, store_id, store_name)
    own_id_digits: frozenset = frozenset()  # the owner's verified document numbers, digits only


INVESTMENT_PRODUCTS = {
    'stock_buy': 'stocks', 'stock_sell': 'stocks',
    'crypto_buy': 'gold_bitcoin', 'crypto_sell': 'gold_bitcoin',
    'perps_open': 'futures', 'perps_return': 'futures',
}


@dataclass
class Movement:
    kind: str
    direction: str
    amount: Decimal
    counterparty_key: str | None = None
    counterparty_name: str = ''
    when: datetime | None = None
    row_id: int | None = None
    category: str | None = None   # spending only; None = uncategorized
    default_category: str | None = None   # used when no override/rule names one
    source: str | None = None   # 'comprar' for marketplace orders (own section, not "Con quién")
    # Investments only: which product moved ('stocks' | 'gold_bitcoin' |
    # 'futures' | 'presale') and the trade's batch, so a reader can name the
    # asset ("vendiste Oro", not "venta de inversión").
    product: str | None = None
    batch_id: int | None = None


class SummaryUnavailable(Exception):
    """Evidence needed to classify a movement is invalid. The summary must
    fail visibly rather than guess (a wrong total is worse than none)."""


def _related(obj, *path):
    """Follow a chain of optional one-to-one relations. A missing record means
    "no evidence"; any other error propagates (never a silent guess)."""
    from django.core.exceptions import ObjectDoesNotExist
    for name in path:
        if obj is None:
            return None
        try:
            obj = getattr(obj, name)
        except ObjectDoesNotExist:
            return None
    return obj


def _journey(row):
    return _related(row, 'local_money_flow', 'infinia_journey')


def _payin_reason(row) -> str | None:
    """PayinAdmission.reason for an incoming local transfer, if recorded."""
    return _related(_journey(row), 'funding_credit', 'payin_admission', 'reason')


def _payin_counterparty(row) -> str | None:
    credit = _related(_journey(row), 'funding_credit')
    third = ((credit.provider_data or {}) if credit is not None else {}).get('third_party') or {}
    code, account = str(third.get('bank_code') or ''), re.sub(r'\s', '', str(third.get('account_number') or ''))
    return f'bank:{code}:{account}' if account else None


def _destination_id(row) -> str | None:
    journey = _journey(row)
    snap = (journey.destination_snapshot or {}) if journey is not None else {}
    return snap.get('destination_internal_id') or None


def _payout_counterparty(row) -> tuple[str | None, str]:
    journey = _journey(row)
    snap = (journey.destination_snapshot or {}) if journey is not None else {}
    dest = snap.get('destination_internal_id')
    return (f'dest:{dest}' if dest else None), str(snap.get('display_label') or '')


def _pagomovil_to_someone_else(rt, ctx: ViewerContext) -> bool:
    """A Venezuelan Pago Móvil send (ramps.ve_send) pays the person in its beneficiary, not the owner: it read as
    «retiro a tu banco» and Pedro's «Tu día» took his paid send to family for his own withdrawal (2026-12-09).
    One to a cédula equal to the owner's verified document stays a withdrawal."""
    if rt is None or (getattr(rt, 'country_code', '') or '').upper() != 'VE':
        return False
    send = (getattr(rt, 'metadata', None) or {}).get('ve_send')
    if not isinstance(send, dict):
        return False
    digits = re.sub(r'\D', '', str((send.get('beneficiary') or {}).get('cedula') or ''))
    return not (digits and digits in ctx.own_id_digits)


def _payout_is_own(row, ctx: ViewerContext) -> bool:
    """R2 (kept as ID match by founder decision 2026-10-04): a payout is the
    user's own account only when the destination's ID type+number exactly
    equal the verified KYC document. Missing data means "not proven" → spending."""
    if not ctx.kyc_document:
        return False
    holder = ctx.destination_ids.get(str(_destination_id(row) or ''))
    if not holder or not holder[1]:
        return False
    return holder == ctx.kyc_document


TIP_COUNTERPARTY_KEY = 'tip'
# Every Comprar buyer reads as one "Ventas en Comprar" line for the seller.
MARKET_SALES_KEY = 'comprar:sales'


def _is_tip_row(row) -> bool:
    send = getattr(row, 'send_transaction', None) if getattr(row, 'send_transaction_id', None) else None
    return send is not None and str(send.idempotency_key or '').startswith('tip-')


def _counterparty(row, direction: str) -> tuple[str | None, str]:
    """R5 key precedence: business > Confío user > address; the viewer's side
    is excluded so the key names the OTHER party."""
    if direction == 'sent':
        business_id, user_id = row.counterparty_business_id, row.counterparty_user_id
        address, name = row.counterparty_address or row.to_address, row.counterparty_display_name
    else:
        business_id, user_id = row.sender_business_id, row.sender_user_id
        address, name = row.sender_address or row.from_address, row.sender_display_name
    if business_id:
        return f'business:{business_id}', name or ''
    if user_id:
        return f'user:{user_id}', name or ''
    if address:
        return f'addr:{_norm_address(address)}', name or ''
    return None, name or ''


def _is_own_transfer(row, ctx: ViewerContext, direction: str) -> bool:
    """Money between the owner's personal account and a business they own.

    Ownership comes from the ACCOUNT's owner, never the caller: an employee
    viewing or labeling a business account must classify exactly as the
    owner would."""
    user_id = ctx.owner_id
    if ctx.account_type == 'business':
        other_user = row.counterparty_user_id if direction == 'sent' else row.sender_user_id
        other_biz = row.counterparty_business_id if direction == 'sent' else row.sender_business_id
        return bool(other_user == user_id and not other_biz)
    other_biz = row.counterparty_business_id if direction == 'sent' else row.sender_business_id
    return bool(other_biz and other_biz in ctx.owned_business_ids)


def classify(row, ctx: ViewerContext, require_confirmed: bool = True) -> Movement | None:
    """Kind + viewer-side USD amount for one ledger row, or None when the row
    is not a counted movement (non-USD, unconfirmed, ramp landing, …).

    require_confirmed=False classifies a still-pending payment (the success
    screen asks for a category before the ledger confirms it); totals always
    use the default."""
    from users.graphql_views import row_direction

    if row.status == 'FAILED' or (require_confirmed and row.status != 'CONFIRMED'):
        return None
    if getattr(row, 'transaction_type', '') == 'presale':
        return _presale_movement(row, ctx)
    if (row.token_type or '').upper() not in USD_TOKENS:
        return None
    if (row.token_type or '').upper() == 'CUSD_PLUS' and getattr(row, 'amount_denomination', '') == 'SHARES':
        return None  # share counts are not dollars; never denominate in cUSD+ shares
    ttype = row.transaction_type
    direction = row_direction(row, ctx.user)
    if ttype == 'payroll' and ctx.account_type == 'business' and ctx.business_id:
        # A business viewing payroll: the business side decides, never the
        # (possibly owner) recipient's identity.
        if row.sender_business_id == ctx.business_id:
            direction = 'sent'
        elif row.counterparty_business_id == ctx.business_id:
            direction = 'received'
    amount = _viewer_amount(row, direction)
    if amount is None:
        return None
    kind = None
    market_key = None
    product = None
    market_ref = parse_market_reference(getattr(row, 'payment_reference_id', None))

    if ttype == 'ramp':
        rt = getattr(row, 'ramp_transaction', None)
        kind = 'top_up' if rt is not None and rt.direction == 'on_ramp' else 'withdrawal'
        if kind == 'withdrawal' and _pagomovil_to_someone_else(rt, ctx):
            kind = 'p2p_send'
    elif ttype == 'local_transfer':
        if direction == 'received':
            from payment_accounts.payin_admission import OWN_MONEY_REASONS
            kind = 'top_up' if _payin_reason(row) in OWN_MONEY_REASONS else 'income_person'
        else:
            kind = 'withdrawal' if _payout_is_own(row, ctx) else 'p2p_send'
    elif ttype == 'conversion':
        conv = getattr(row, 'conversion', None)
        ctype = getattr(conv, 'conversion_type', '')
        # DELIVERED_USDT is mirrored as CONFIRMED but the user got raw USDT,
        # not savings: only a COMPLETED conversion moved money into savings.
        if ctype in ('to_savings', 'from_savings') and getattr(conv, 'status', '') == 'COMPLETED':
            kind = 'savings_in' if ctype == 'to_savings' else 'savings_out'
        else:
            kind = 'conversion'
    elif ttype == 'payment':
        kind = 'merchant' if direction == 'sent' else 'sale'
    elif ttype == 'payroll':
        kind = 'payroll_in' if direction == 'received' else 'payroll_out'
    elif ttype == 'reward':
        kind = 'bonus' if direction == 'received' else None
    elif ttype == 'commission':
        # Fee-referral commissions: their own "Entró" line, not a bonus.
        kind = 'commission' if direction == 'received' else None
    elif ttype == 'humanitarian':
        kind = 'donation' if direction == 'sent' else 'income_person'
    elif ttype == 'send' and market_ref:
        # Comprar: a purchase is spending at the store, a release is the
        # seller's sale. A refunded order nets to nothing, so neither its
        # purchase nor its refund counts (as refunded transfers drop out, R11).
        order_pk, leg = market_ref
        status, store_id, store_name = ctx.market_orders.get(order_pk, ('', None, ''))
        if status == 'refunded' or leg == 'refund':
            return None
        if leg == 'buy' and direction == 'sent':
            kind = 'merchant'
            market_key = (f'store:{store_id}' if store_id else None, store_name or row.counterparty_display_name or '')
        elif leg == 'sale' and direction == 'received':
            kind = 'sale'
            market_key = (MARKET_SALES_KEY, 'Ventas en Comprar')
    elif ttype in ('send', 'exchange'):
        batch_kind = getattr(getattr(row, 'sponsored_batch', None), 'kind', '') or ''
        if _is_tip_row(row):
            # A Propina: one "Propinas" line, never a person's name or wallet.
            kind = 'p2p_send' if direction == 'sent' else 'income_person'
        elif batch_kind in ('stock_buy', 'crypto_buy', 'perps_open'):
            kind = 'investment_in'
            product = INVESTMENT_PRODUCTS[batch_kind]
        elif batch_kind in ('stock_sell', 'crypto_sell', 'perps_return'):
            kind = 'investment_out'
            product = INVESTMENT_PRODUCTS[batch_kind]
        elif direction == 'received' and _norm_address(row.transaction_hash) in ctx.ramp_arrival_hashes:
            return None  # the USDT landing of an on-ramp already counted as top_up
        elif _is_own_transfer(row, ctx, direction):
            kind = 'own_transfer'
        elif direction == 'sent':
            kind = 'merchant' if row.counterparty_business_id else 'p2p_send'
        elif direction == 'received':
            kind = 'income_person'  # incl. unknown external wallets (R6, D9)
    if kind is None or direction not in ('sent', 'received', 'conversion'):
        return None

    key, name = (None, '')
    if market_key is not None:
        key, name = market_key
    elif kind in COUNTERPARTY_KINDS and _is_tip_row(row):
        key, name = TIP_COUNTERPARTY_KEY, 'Propinas'
    elif kind in COUNTERPARTY_KINDS:
        if ttype == 'local_transfer' and direction == 'received':
            key, name = _payin_counterparty(row), row.sender_display_name or ''
        elif ttype == 'local_transfer':
            key, name = _payout_counterparty(row)
        else:
            key, name = _counterparty(row, direction)
    # Cents once, here: every total, group and list then adds the same
    # numbers, so a drill-down always sums to the figure it was opened from.
    movement = Movement(kind=kind, direction=direction, amount=amount.quantize(CENT, rounding=ROUND_HALF_UP),
                        counterparty_key=key, counterparty_name=name,
                        when=row.transaction_date, row_id=getattr(row, 'pk', None),
                        default_category='shopping' if market_key is not None and kind == 'merchant' else None,
                        source='comprar' if market_key is not None else None,
                        product=product,
                        batch_id=getattr(row, 'sponsored_batch_id', None) if product not in (None, 'presale') else None)
    movement.category = category_for(movement, ctx)
    return movement


def _presale_movement(row, ctx: ViewerContext) -> Movement | None:
    """A $CONFIO presale purchase. Its ledger row is the CONFIO the vault delivered (token CONFIO, received), so
    it never counted as dollars: the dollars that left are the purchase's own debit. Without it, Confío IA told a
    buyer the purchase "no figura" and «Tu día» could repeat it (2026-12-08)."""
    purchase = getattr(row, 'presale_purchase', None)
    if purchase is None or getattr(purchase, 'status', '') != 'completed':
        return None
    usd = _decimal(getattr(purchase, 'cusd_amount_exact', None)) or _decimal(getattr(purchase, 'cusd_amount', None))
    if usd is None or not usd.is_finite() or usd <= 0:
        return None
    return Movement(kind='investment_in', direction='sent', amount=usd.quantize(CENT, rounding=ROUND_HALF_UP),
                    when=row.transaction_date, row_id=getattr(row, 'pk', None), product='presale')


def category_for(movement: Movement, ctx: ViewerContext) -> str | None:
    """Read-time category (R20): this row's override > its counterparty's
    rule > uncategorized. Only spending movements carry a category."""
    if movement.kind not in SPENDING_KINDS:
        return None
    if movement.row_id is not None and movement.row_id in ctx.category_overrides:
        return ctx.category_overrides[movement.row_id]
    if movement.counterparty_key and movement.counterparty_key in ctx.category_rules:
        return ctx.category_rules[movement.counterparty_key]
    return movement.default_category


@dataclass
class Totals:
    income: Decimal = Decimal('0')
    spending: Decimal = Decimal('0')
    top_ups: Decimal = Decimal('0')
    withdrawals: Decimal = Decimal('0')
    savings_net: Decimal = Decimal('0')      # + = moved into savings
    investment_net: Decimal = Decimal('0')   # + = bought
    movement_count: int = 0                  # Entró + Salió movements only
    spending_by_category: dict = field(default_factory=dict)  # category | 'uncategorized' -> Decimal

    def add(self, m: Movement) -> None:
        if m.kind in INCOME_KINDS:
            self.income += m.amount
            self.movement_count += 1
        elif m.kind in SPENDING_KINDS:
            self.spending += m.amount
            self.movement_count += 1
            bucket = m.category or 'uncategorized'
            self.spending_by_category[bucket] = self.spending_by_category.get(bucket, Decimal('0')) + m.amount
        elif m.kind == 'top_up':
            self.top_ups += m.amount
        elif m.kind == 'withdrawal':
            self.withdrawals += m.amount
        elif m.kind == 'savings_in':
            self.savings_net += m.amount
        elif m.kind == 'savings_out':
            self.savings_net -= m.amount
        elif m.kind == 'investment_in':
            self.investment_net += m.amount
        elif m.kind == 'investment_out':
            self.investment_net -= m.amount


@dataclass
class CounterpartyTotal:
    key: str
    name: str
    received: Decimal = Decimal('0')
    sent: Decimal = Decimal('0')


EXTERNAL_KEY = 'external'
UNKNOWN_WALLET_NAME = 'Depósito externo'


def _is_unknown_wallet(key: str | None, name: str) -> bool:
    """An outside wallet with no known identity (each address has its own key,
    so rules stay per address, but "Con quién" reads them as one line)."""
    return bool(key and key.startswith('addr:') and (not name or name == UNKNOWN_WALLET_NAME))


def _merge_unknown_wallets(people: dict) -> dict:
    """Two or more unknown wallets become one 'external' entry, merged BEFORE
    the top-N cut so its total and count cover the whole month."""
    unknown = [c for c in people.values() if _is_unknown_wallet(c.key, c.name)]
    if len(unknown) < 2:
        return people
    received = sum((c.received for c in unknown), Decimal('0'))
    sent = sum((c.sent for c in unknown), Decimal('0'))
    # "Depósitos" only when every movement came IN; sends to outside wallets
    # (unnamed recipients) read neutrally, never as deposits.
    label = 'Depósitos externos' if sent == 0 else 'Billeteras externas'
    merged = CounterpartyTotal(key=EXTERNAL_KEY, name=f'{label} ({len(unknown)})', received=received, sent=sent)
    kept = {k: c for k, c in people.items() if not _is_unknown_wallet(c.key, c.name)}
    kept[EXTERNAL_KEY] = merged
    return kept


@dataclass
class MonthSummary:
    year: int
    month: int
    current: Totals
    previous: Totals
    previous_is_partial: bool
    counterparties: list


def build_context(user, account, account_type, business_id) -> ViewerContext:
    from users.models import Account
    owner_id = getattr(account, 'user_id', None) or getattr(user, 'id', None)
    owned = set(Account.objects.filter(
        user_id=owner_id, account_type='business', deleted_at__isnull=True,
        business_id__isnull=False).values_list('business_id', flat=True))
    from payment_accounts.models import ProviderProfile
    kyc = None
    profile = ProviderProfile.objects.filter(confio_account=account).exclude(
        identity_snapshot={}).order_by('-id').first()
    snap = getattr(profile, 'identity_snapshot', None) or {}
    number = _norm_id(snap.get('document_number'))
    if number:
        kyc = (_doc_family(snap.get('document_type')), number)
    from django.db.models import Q
    from security.models import IdentityVerification
    own_ids = frozenset(
        digits for digits in (re.sub(r'\D', '', str(number or '')) for number in IdentityVerification.all_documents.filter(
            Q(status='verified') | Q(verified_at__isnull=False), user_id=owner_id,  # expired after passing: still theirs
        ).values_list('document_number', flat=True)) if digits)
    return ViewerContext(user=user, account=account, account_type=account_type,
                         business_id=business_id, owner_id=owner_id, owned_business_ids=owned,
                         kyc_document=kyc, own_id_digits=own_ids)


def _ramp_arrival_hashes(scope) -> set:
    """USDT landing hashes of ALL the account's on-ramps — not just the
    reporting window, because a landing can trail its ramp by up to two
    weeks, and the same landing must be excluded from every window alike."""
    hashes = set()
    for metadata in scope.filter(transaction_type='ramp', ramp_transaction__direction='on_ramp') \
            .values_list('ramp_transaction__metadata', flat=True):
        h = (metadata or {}).get('bsc_arrival_tx_hash')
        if h:
            hashes.add(_norm_address(h))
    return hashes


ROW_RELATIONS = ('ramp_transaction', 'conversion', 'sponsored_batch', 'send_transaction', 'presale_purchase',
                 'sender_user', 'counterparty_user', 'sender_business', 'counterparty_business',
                 'local_money_flow__infinia_journey__funding_credit__payin_admission')


def prepare_context(user, account, account_type, business_id, scope, rows) -> ViewerContext:
    """Everything classify() needs for these rows, loaded in bulk."""
    from users.models_cashflow import CounterpartyRule, MovementOverride
    ctx = build_context(user, account, account_type, business_id)
    ctx.ramp_arrival_hashes = _ramp_arrival_hashes(scope)
    dest_ids = {d for d in (_destination_id(r) for r in rows if r.transaction_type == 'local_transfer') if d}
    if dest_ids:
        from payment_accounts.models import PayoutDestination
        ctx.destination_ids = {
            str(internal_id): (_doc_family(id_type), _norm_id(id_number))
            for internal_id, id_type, id_number in PayoutDestination.objects.filter(
                internal_id__in=dest_ids).values_list('internal_id', 'holder_id_type', 'holder_id_number')
        }
    market_pks = {ref[0] for ref in (parse_market_reference(getattr(r, 'payment_reference_id', None)) for r in rows) if ref}
    if market_pks:
        from marketplace.models import Order
        ctx.market_orders = {
            pk: (status, store_id, store_name) for pk, status, store_id, store_name in
            Order.objects.filter(pk__in=market_pks).values_list('pk', 'status', 'store_id', 'store__name')
        }
    ctx.category_rules = dict(CounterpartyRule.objects.filter(account=account).values_list('counterparty_key', 'category'))
    ctx.category_overrides = dict(MovementOverride.objects.filter(
        account=account, movement_id__in=[r.pk for r in rows]).values_list('movement_id', 'category'))
    return ctx


def _stamp_viewer(row, account, account_type, business_id):
    from users.graphql_views import _viewer_address_for
    row._user_address = _viewer_address_for(row, account)
    row._account_type = account_type
    row._account_business_id = business_id if account_type == 'business' else None


def resolve_movement(user, account, account_type, business_id, movement_id=None, internal_id=None):
    """(row, movement) for one ledger row INSIDE the active account's scope,
    found by unified id or by the send/payment internal_id the success screens
    hold; (None, None) when it isn't this account's or isn't a movement."""
    from django.db.models import Q
    from users.graphql_views import account_unified_queryset
    scope = account_unified_queryset(user, account, account_type, business_id)
    if movement_id:
        lookup = Q(pk=movement_id)
    elif internal_id:
        lookup = Q(send_transaction__internal_id=internal_id) | Q(payment_transaction__internal_id=internal_id)
    else:
        return None, None
    row = scope.filter(lookup).select_related(*ROW_RELATIONS).first()
    if row is None:
        return None, None
    _stamp_viewer(row, account, account_type, business_id)
    ctx = prepare_context(user, account, account_type, business_id, scope, [row])
    return row, classify(row, ctx, require_confirmed=False)


def summarize(user, account, account_type, business_id, year, month, tz, now=None) -> MonthSummary:
    from django.utils import timezone as dj_tz
    from users.graphql_views import account_unified_queryset

    now = now or dj_tz.now()
    start, end = month_window(year, month, tz)
    p_start, p_end, partial = comparison_window(year, month, now, tz)
    scope = account_unified_queryset(user, account, account_type, business_id)
    rows = list(scope.filter(transaction_date__gte=p_start, transaction_date__lt=end).select_related(*ROW_RELATIONS))
    ctx = prepare_context(user, account, account_type, business_id, scope, rows)

    current, previous = Totals(), Totals()
    people: dict[str, CounterpartyTotal] = {}
    for row in rows:
        when = row.transaction_date
        in_current = start <= when < end
        in_previous = p_start <= when < p_end
        if not (in_current or in_previous):
            continue
        _stamp_viewer(row, account, account_type, business_id)
        movement = classify(row, ctx)
        if movement is None:
            continue
        if in_current:
            current.add(movement)
            # Comprar has its own section; "Con quién" stays about people.
            if movement.kind in COUNTERPARTY_KINDS and movement.counterparty_key and movement.source != 'comprar':
                entry = people.setdefault(movement.counterparty_key, CounterpartyTotal(
                    key=movement.counterparty_key, name=movement.counterparty_name))
                if movement.kind in INCOME_KINDS:
                    entry.received += movement.amount
                else:
                    entry.sent += movement.amount
                if not entry.name and movement.counterparty_name:
                    entry.name = movement.counterparty_name
        if in_previous:
            previous.add(movement)

    people = _merge_unknown_wallets(people)
    top = sorted(people.values(), key=lambda c: c.received + c.sent, reverse=True)[:5]
    return MonthSummary(year=year, month=month, current=current, previous=previous,
                        previous_is_partial=partial, counterparties=top)


OWN_MONEY_KINDS = {'top_up', 'withdrawal', 'savings_in', 'savings_out', 'investment_in', 'investment_out'}
MOVEMENT_FILTERS = {'income', 'spending', 'category', 'uncategorized', 'counterparty', 'counterparties',
                    'own_money', 'comprar'}
# The Comprar section's rows: purchases (Salió at stores) and sales (Entró).
COMPRAR_KINDS = {'buy': {'merchant'}, 'sale': {'sale'}}
# "Entre tus cuentas" rows: each opens only the movements behind its own line
# (savings/investment are nets, so both directions are listed).
OWN_MONEY_BUCKETS = {
    'top_up': {'top_up'},
    'withdrawal': {'withdrawal'},
    'savings': {'savings_in', 'savings_out'},
    'investment': {'investment_in', 'investment_out'},
}


def month_movements(user, account, account_type, business_id, year, month, tz,
                    filter_by: str, value: str | None = None) -> list:
    """The movements behind one number on the month screen, newest first.

    Same rows and the same classify() as summarize(), so a list always adds
    up to the total it was opened from (Salió, a category, "Sin categoría",
    a person in "Con quién", or "Entre tus cuentas")."""
    from users.graphql_views import account_unified_queryset
    if filter_by not in MOVEMENT_FILTERS:
        return []
    start, end = month_window(year, month, tz)
    scope = account_unified_queryset(user, account, account_type, business_id)
    rows = list(scope.filter(transaction_date__gte=start, transaction_date__lt=end).select_related(*ROW_RELATIONS))
    ctx = prepare_context(user, account, account_type, business_id, scope, rows)
    out = []
    for row in rows:
        _stamp_viewer(row, account, account_type, business_id)
        m = classify(row, ctx)
        if m is None:
            continue
        keep = (
            (filter_by == 'income' and m.kind in INCOME_KINDS)
            or (filter_by == 'spending' and m.kind in SPENDING_KINDS)
            or (filter_by == 'category' and m.kind in SPENDING_KINDS and m.category == value)
            or (filter_by == 'uncategorized' and m.kind in SPENDING_KINDS and m.category is None)
            or (filter_by == 'counterparty' and m.kind in COUNTERPARTY_KINDS and (
                m.counterparty_key == value
                or (value == EXTERNAL_KEY and _is_unknown_wallet(m.counterparty_key, m.counterparty_name))))
            or (filter_by == 'counterparties' and m.kind in COUNTERPARTY_KINDS and m.counterparty_key
                and m.source != 'comprar')
            or (filter_by == 'comprar' and m.source == 'comprar'
                and m.kind in COMPRAR_KINDS.get(value, {'merchant', 'sale'} if value is None else ()))
            or (filter_by == 'own_money' and m.kind in OWN_MONEY_BUCKETS.get(value, OWN_MONEY_KINDS if value is None else ()))
        )
        if keep:
            out.append(m)
    out.sort(key=lambda m: m.when, reverse=True)
    return out


@dataclass
class ComprarMonth:
    purchases: Decimal
    purchase_count: int
    sales: Decimal
    sale_count: int


def comprar_month(user, account, account_type, business_id, year, month, tz) -> ComprarMonth:
    """The Comprar section: what the account bought (gross, refunds netted
    out) and sold (net of the fee) this month. The same movements as the
    'comprar' list, so each row adds up to what it opens."""
    movements = month_movements(user, account, account_type, business_id, year, month, tz, 'comprar')
    buys = [m.amount for m in movements if m.kind == 'merchant']
    sales = [m.amount for m in movements if m.kind == 'sale']
    return ComprarMonth(purchases=sum(buys, Decimal('0')), purchase_count=len(buys),
                        sales=sum(sales, Decimal('0')), sale_count=len(sales))


# ── Tu mes insights (docs/designs/tu-mes-insights.md §5, §6) ──────────────
RECURRING_LOOKBACK_MONTHS = 3      # detect from the 3 calendar months before the viewed one
RECURRING_MIN_MONTHS = 2           # seen in at least 2 of them
RECURRING_AMOUNT_TOLERANCE = Decimal('0.25')   # each month's sum within ±25% of the median
RECURRING_MAX_DAY_SPREAD = 6       # first-payment days within 6 days (on the month circle)
RECURRING_MIN_USD = Decimal('1')   # ignore payments under US$1
DAY_CIRCLE = 31


@dataclass
class RecurringPayment:
    counterparty_key: str
    name: str
    expected_day: int              # clamped to the viewed month's length
    expected_amount: Decimal       # median monthly sum
    category: str | None = None    # the counterparty rule, when the user set one
    observations: tuple = ()  # first day and monthly sum, scoped to this account


@dataclass
class MonthInsights:
    recurring: list
    previous_month_spending: Decimal   # the FULL previous month's Salió (Card A pace caption)


def _circular_distance(a: int, b: int) -> int:
    d = abs(a - b) % DAY_CIRCLE
    return min(d, DAY_CIRCLE - d)


def _circular_spread(days: list[int]) -> int:
    """Smallest arc (in days) covering every day on the 31-day circle, so the
    28th and the 2nd are 5 days apart, not 26."""
    ordered = sorted(set(days))
    if len(ordered) < 2:
        return 0
    gaps = [(ordered[(i + 1) % len(ordered)] - ordered[i]) % DAY_CIRCLE for i in range(len(ordered))]
    return DAY_CIRCLE - max(gaps)


def _circular_median(days: list[int]) -> int:
    """The day (1..31) with the smallest total distance to every observed day
    on the month circle. Ties form an arc; take its middle, so 28 and 2 give
    the 30th, never the 15th (a linear median) nor an arbitrary end."""
    cost = {c: sum(_circular_distance(c, d) for d in days) for c in range(1, DAY_CIRCLE + 1)}
    best = min(cost.values())
    winners = [c for c in range(1, DAY_CIRCLE + 1) if cost[c] == best]
    if len(winners) == 1:
        return winners[0]
    # Order the tied days along the circle, starting after the widest gap.
    gaps = [((winners[(i + 1) % len(winners)] - winners[i]) % DAY_CIRCLE, i) for i in range(len(winners))]
    _, widest = max(gaps)
    arc = winners[widest + 1:] + winners[:widest + 1]
    return arc[(len(arc) - 1) // 2]


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def month_insights(user, account, account_type, business_id, year, month, tz) -> MonthInsights:
    """Habitual payments for the viewed month and the full previous month's
    Salió. Same rows and classify() as summarize(); detection runs on RAW
    counterparty keys (before any unknown-wallet merge), and bad monetary
    evidence raises SummaryUnavailable instead of returning "nothing found"."""
    from users.graphql_views import account_unified_queryset

    months = []
    y, m = year, month
    for _ in range(RECURRING_LOOKBACK_MONTHS):
        y, m = previous_month(y, m)
        months.append((y, m))
    months.reverse()                                  # oldest first
    windows = [month_window(y, m, tz) for y, m in months]
    start, end = windows[0][0], windows[-1][1]        # end = the viewed month's start

    scope = account_unified_queryset(user, account, account_type, business_id)
    rows = list(scope.filter(transaction_date__gte=start, transaction_date__lt=end).select_related(*ROW_RELATIONS))
    ctx = prepare_context(user, account, account_type, business_id, scope, rows)

    # counterparty -> month index -> [first local day, summed amount]
    seen: dict[str, dict[int, list]] = {}
    names: dict[str, str] = {}
    previous_full = Totals()
    for row in rows:
        _stamp_viewer(row, account, account_type, business_id)
        movement = classify(row, ctx)
        if movement is None:
            continue
        idx = next(i for i, (w_start, w_end) in enumerate(windows) if w_start <= row.transaction_date < w_end)
        if idx == len(windows) - 1:
            previous_full.add(movement)
        if movement.kind not in SPENDING_KINDS or not movement.counterparty_key:
            continue
        if movement.amount < RECURRING_MIN_USD:
            continue
        day = row.transaction_date.astimezone(tz).day
        per_month = seen.setdefault(movement.counterparty_key, {})
        slot = per_month.setdefault(idx, [day, Decimal('0')])
        slot[0] = min(slot[0], day)
        slot[1] += movement.amount
        if movement.counterparty_name:
            names[movement.counterparty_key] = movement.counterparty_name

    month_length = calendar.monthrange(year, month)[1]
    recurring = []
    for key, per_month in seen.items():
        if len(per_month) < RECURRING_MIN_MONTHS:
            continue
        days = [v[0] for v in per_month.values()]
        sums = [v[1] for v in per_month.values()]
        median_sum = _median(sums)
        if median_sum <= 0 or any(abs(s - median_sum) > median_sum * RECURRING_AMOUNT_TOLERANCE for s in sums):
            continue
        if _circular_spread(days) > RECURRING_MAX_DAY_SPREAD:
            continue
        recurring.append(RecurringPayment(
            counterparty_key=key, name=names.get(key, ''),
            expected_day=min(_circular_median(days), month_length),
            expected_amount=median_sum, category=ctx.category_rules.get(key),
            observations=tuple((f'{months[i][0]}-{months[i][1]:02}-{day:02}', amount)
                               for i, (day, amount) in sorted(per_month.items()))))
    recurring.sort(key=lambda r: (r.expected_day, r.name))
    return MonthInsights(recurring=recurring, previous_month_spending=previous_full.spending)
