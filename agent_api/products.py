"""What an API key's owner may read and trade, per product, on every call.

Never one gate for the API (founder, 2026-11-27): each product runs the
same server check the app's flow for it runs, so the API never reaches more
than the app does:
- stocks: Ondo's issuer policy (ONDO_POLICY) plus Confío's buy-only overlay;
- crypto (Oro y Bitcoin): CRYPTO_POLICY;
- futuros: PERPS_POLICY (sanctioned countries + PERPS_BLOCKED_COUNTRIES).
The API has no platform rule: the app's platform headers are dropped from
the request before the checks, so neither an iOS owner nor a bot sending
app headers changes the outcome. The caller's IP still counts, as in the
app. Positions and history are the owner's own data and are never gated.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, localcontext

from django.utils import timezone

logger = logging.getLogger(__name__)

PRODUCTS = ('stocks', 'crypto', 'futuros')

# Neutral reasons: a switch is off, trading is paused, or the check could
# not run. The policy's own message (country, age) is used only when that
# policy is what refused.
UNAVAILABLE_MESSAGES = {
    'stocks': 'Las acciones no están disponibles por ahora.',
    'crypto': 'Oro y Bitcoin no está disponible por ahora.',
    'futuros': 'Los futuros no están disponibles por ahora.',
}
NO_OPEN_MESSAGES = {
    'stocks': 'Por ahora no se pueden comprar acciones. Puedes ver el mercado y vender lo que tienes.',
    'crypto': 'Por ahora no se puede comprar en Oro y Bitcoin. Puedes ver el mercado y vender lo que tienes.',
    'futuros': 'Por ahora no se pueden abrir futuros nuevos. Puedes cerrar tus posiciones cuando quieras.',
}


_CLIENT_IP_KEYS = ('HTTP_CF_CONNECTING_IP', 'HTTP_TRUE_CLIENT_IP', 'HTTP_X_REAL_IP', 'HTTP_X_FORWARDED_FOR',
                   'REMOTE_ADDR')


def api_meta(request) -> dict:
    """The request's META for the product checks: without the app's client
    headers (X-Confio-*), and with the caller's IP country resolved ONCE.

    One call runs many policy checks and each would resolve the IP country
    again (a live lookup when the edge gives none, e.g. Tor). The resolved
    country is written as the edge header, so every check takes the cheap
    path; an IP that resolves to nothing has its address left out, which
    every check reads as "no IP country", as it would have. A lookup that
    raises leaves the meta as it is: each policy then fails as it would in
    the app."""
    from security.geo import country_for_request

    meta = {k: v for k, v in (getattr(request, 'META', {}) or {}).items() if not k.startswith('HTTP_X_CONFIO_')}
    try:
        country = country_for_request(meta)
    except Exception:  # noqa: BLE001
        logger.warning('agent api: IP country lookup failed', exc_info=True)
        return meta
    if country:
        meta['HTTP_CF_IPCOUNTRY'] = country
    else:
        meta.pop('HTTP_CF_IPCOUNTRY', None)
        for name in _CLIENT_IP_KEYS:
            meta.pop(name, None)
    return meta


@dataclass
class ProductAccess:
    product: str
    available: bool      # markets and prices may be read
    can_open: bool       # a buy / an open would pass the country and switch checks today
    message: str | None  # Spanish, when not available or not openable

    def as_dict(self) -> dict:
        return {'available': self.available, 'can_open': self.can_open, 'message': self.message}


def _policy_message(policy, user, meta, *, include_age: bool) -> str | None:
    """The policy's own refusal message, or None when it allows (or the
    check itself failed: then the neutral message is the honest one)."""
    try:
        decision = policy.evaluate(user, meta, include_age=include_age)
    except Exception:  # noqa: BLE001
        return None
    return None if decision.allowed else decision.message


def _decide(product, user, meta, surfaces, opens, policy) -> ProductAccess:
    # Two checks, each failing closed on its own: a buy check that breaks
    # never takes reading the market away.
    try:
        available = bool(surfaces())
    except Exception:  # noqa: BLE001
        logger.warning('agent api: %s eligibility failed for %s', product, user.pk, exc_info=True)
        available = False
    try:
        can_open = available and bool(opens())
    except Exception:  # noqa: BLE001
        logger.warning('agent api: %s open check failed for %s', product, user.pk, exc_info=True)
        can_open = False
    message = None
    if not available:
        message = (_policy_message(policy, user, meta, include_age=False) if policy else None) \
            or UNAVAILABLE_MESSAGES[product]
    elif not can_open:
        message = (_policy_message(policy, user, meta, include_age=True) if policy else None) \
            or NO_OPEN_MESSAGES[product]
    return ProductAccess(product, available, can_open, message)


def _stocks(user, meta) -> ProductAccess:
    from cusd_plus.eligibility import CONFIO_STOCK_BUY_POLICY, ONDO_POLICY
    from cusd_plus.schema import _stock_buy_enabled, _stock_execution_ready, _stock_surfaces_enabled

    # A buy needs the execution rails too (the app's stocksBuyEnabled).
    access = _decide('stocks', user, meta, lambda: _stock_surfaces_enabled(user, meta),
                     lambda: _stock_buy_enabled(user, meta) and _stock_execution_ready(), ONDO_POLICY)
    if access.available and not access.can_open and access.message == NO_OPEN_MESSAGES['stocks']:
        # Issuer allows the buy: Confío's buy-only country overlay may be the reason.
        overlay = _policy_message(CONFIO_STOCK_BUY_POLICY, user, meta, include_age=True)
        access.message = overlay or access.message
    return access


def _crypto(user, meta) -> ProductAccess:
    from cusd_plus import crypto_risk
    from cusd_plus.eligibility import CRYPTO_POLICY

    return _decide('crypto', user, meta, lambda: crypto_risk.surfaces_enabled(user, meta),
                   lambda: crypto_risk.buy_enabled(user, meta), CRYPTO_POLICY)


def _futuros(user, meta) -> ProductAccess:
    from cusd_plus import perps_risk
    from cusd_plus.eligibility import PERPS_POLICY

    return _decide('futuros', user, meta, lambda: perps_risk.surfaces_enabled(user, meta),
                   lambda: perps_risk.open_enabled(user, meta), PERPS_POLICY)


_CHECKS = {'stocks': _stocks, 'crypto': _crypto, 'futuros': _futuros}


def access(user, meta, product: str) -> ProductAccess:
    return _CHECKS[product](user, meta)


def all_access(user, meta) -> dict:
    return {p: access(user, meta, p).as_dict() for p in PRODUCTS}


# ── Values ───────────────────────────────────────────────────────────────

def num(value) -> str | None:
    """Plain decimal string (never a float's binary noise), or None."""
    if value is None or value == '':
        return None
    with localcontext() as ctx:
        ctx.prec = 100
        try:
            d = Decimal(str(value))
        except ArithmeticError:
            return None
        if not d.is_finite():
            return None
        if d == 0:
            return '0'
        return format(d.normalize(), 'f')


# ── Markets ──────────────────────────────────────────────────────────────

class UpstreamUnavailable(RuntimeError):
    """The venue or the price source could not be read: never a made-up price."""


def stock_markets() -> dict:
    from cusd_plus import gm_api
    from cusd_plus.schema import _gm_listing

    try:
        market = gm_api.all_market()
        session = gm_api.session_from_status(gm_api.market_status())
    except Exception as exc:  # noqa: BLE001
        logger.warning('agent api: stock market upstream failed', exc_info=True)
        raise UpstreamUnavailable('stocks') from exc
    ranked = []
    for item in market:
        listing = _gm_listing(item)
        if listing is None:
            continue
        symbol, ticker, name = listing
        pm = item.get('primaryMarket') or {}
        um = item.get('underlyingMarket') or {}
        try:
            cap = float(um.get('marketCap') or 0)
        except (TypeError, ValueError):
            cap = 0.0
        ranked.append((cap, {
            'symbol': symbol, 'ticker': ticker, 'name': name,
            'price_usd': num(pm.get('price')),
            'day_change_pct': num(pm.get('priceChangePct24h')),
            'off_hours': 'offhours' in (pm.get('tradableSessions') or []),
        }))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return {'product': 'stocks', 'session': session, 'markets': [m for _, m in ranked]}


def crypto_markets() -> dict:
    from cusd_plus.crypto_prices import market_rows

    try:
        rows = market_rows()
    except Exception as exc:  # noqa: BLE001
        logger.warning('agent api: crypto prices failed', exc_info=True)
        raise UpstreamUnavailable('crypto') from exc
    out = []
    for r in rows:
        token = r['token']
        out.append({
            'symbol': token.symbol, 'ticker': token.ticker, 'name': token.name, 'category': token.category,
            'address': token.address, 'decimals': token.decimals,
            'max_order_usd': num(token.max_order_usd),
            'price_usd': num(r['price_usd']), 'day_change_pct': num(r['day_change_pct']),
            'priced_at': r['priced_at'].isoformat() if r.get('priced_at') else None,
        })
    return {'product': 'crypto', 'markets': out}


def futuros_markets(dexes: set | None = None) -> dict:
    """Every Futuros market; prices only for `dexes` (None: all), the rest
    null (a partial answer, kept briefly)."""
    from cusd_plus import perps_catalog, perps_market_data

    try:
        markets = perps_catalog.markets()
        ctx = perps_market_data.all_contexts(m.dex for m in markets if dexes is None or (m.dex or '') in dexes)
    except Exception as exc:  # noqa: BLE001 — Hyperliquid or the catalog: never a made-up market
        logger.warning('agent api: perps markets upstream failed', exc_info=True)
        raise UpstreamUnavailable('futuros') from exc
    # all_contexts skips a dex it cannot read: with none read, Hyperliquid is
    # down, and a market without prices is not an answer.
    if markets and not ctx:
        raise UpstreamUnavailable('futuros')
    # A dex is unread when it was left out (budget) or none of its markets
    # got contexts (that dex failed): the answer is then partial.
    read = {m.dex or '' for m in markets if m.coin in ctx}
    unread = {m.dex or '' for m in markets} - read
    out = []
    for m in markets:
        c = ctx.get(m.coin) or {}
        out.append({
            'coin': m.coin, 'ticker': m.ticker, 'name': m.name, 'asset_class': m.asset_class,
            'max_leverage': m.max_leverage, 'only_isolated': m.only_isolated, 'sz_decimals': m.sz_decimals,
            'taker_fee_rate': num(m.taker_fee_rate),
            'mark_px': num(c.get('mark_px')), 'day_change_pct': num(perps_market_data.day_change_pct(c or None)),
            'funding_rate': num(c.get('funding')), 'open_interest_usd': num(c.get('open_interest_usd')),
            'day_volume_usd': num(c.get('day_volume_usd')),
        })
    return {'product': 'futuros', 'markets': out, 'partial': bool(unread)}


_BUILDERS = {'stocks': stock_markets, 'crypto': crypto_markets, 'futuros': futuros_markets}
MARKETS_CACHE_SECONDS = 10
# An upstream that just failed is not asked again for this long (Hyperliquid
# is read from Confío's one server address, the app's budget too).
MARKETS_DOWN_CACHE_SECONDS = 5


# One rebuild at a time per product: concurrent misses (bots poll on the
# minute) get the last good copy (up to MARKETS_LAST_COPY_SECONDS old; 503
# only without one) instead of all reading upstream. The lease is sized to
# outlast the slowest rebuild (Ondo: two 15 s reads; Hyperliquid: up to 20 s
# per dex read, one after another), so it only ever lapses after a crash.
MARKETS_REBUILD_LEASE_SECONDS = 60
HYPERLIQUID_READ_SECONDS = 20


def _rebuild_lease_seconds(product) -> int:
    if product != 'futuros':
        return MARKETS_REBUILD_LEASE_SECONDS
    from cusd_plus import perps_catalog

    dexes = len({m.dex or '' for m in perps_catalog.markets()})
    return MARKETS_REBUILD_LEASE_SECONDS + HYPERLIQUID_READ_SECONDS * dexes
# Served to the others while one request rebuilds (never after a failure:
# then 'down' answers 503 for MARKETS_DOWN_CACHE_SECONDS).
MARKETS_LAST_COPY_SECONDS = 120


def _futuros_readable_dexes() -> set:
    """The dexes a Futuros market rebuild may read: those already in
    perps_market_data's cache (free), and each other one the positions'
    Hyperliquid budget still pays for, one at a time (so no single rebuild
    can need more than the whole minute's budget). A cached one lapsing in
    between is read uncharged, at most once per dex per 15 s."""
    from django.core.cache import cache

    from cusd_plus import perps_catalog

    from . import keys

    allowed = set()
    for dex in sorted({m.dex or '' for m in perps_catalog.markets()}):
        if (cache.get(f'perps_ctx:{dex or "core"}') is not None
                or keys.spend_budget('agent-api-futuros-weight', CONTEXTS_WEIGHT, FUTUROS_WEIGHT_PER_MINUTE)):
            allowed.add(dex)
    return allowed


def _cached_builder(product):
    def build() -> dict:
        from django.core.cache import cache

        name = f'agent-api-markets:{product}'
        cached = cache.get(name)
        if cached == 'down':
            raise UpstreamUnavailable(product)
        if cached is not None:
            return dict(cached)
        # Token-owned lease (django-redis: a Lua lock; elsewhere a token
        # compared before delete), the same helper the stock quotes use.
        from cusd_plus.schema import _acquire_gm_quote_lock

        release = _acquire_gm_quote_lock(cache, f'{name}:rebuilding', timeout=_rebuild_lease_seconds(product))
        if release is None:
            # Being rebuilt: the last good copy (its built_at says how old).
            last = cache.get(f'{name}:last')
            if last is not None:
                return dict(last)
            raise UpstreamUnavailable(product)
        # Another request may have filled it (or failed) while this one waited.
        try:
            again = cache.get(name)
        except Exception:
            release()
            raise
        if again is not None:
            release()
            if again == 'down':
                raise UpstreamUnavailable(product)  # not asked again inside the down window
            return dict(again)
        try:
            if product == 'futuros':
                from cusd_plus import perps_catalog

                every = {m.dex or '' for m in perps_catalog.markets()}
                dexes = _futuros_readable_dexes() if every else set()
                if every and not dexes:
                    raise UpstreamUnavailable(product)  # nothing readable within the budget
                data = dict(_BUILDERS[product]() if dexes >= every else _BUILDERS[product](dexes))
            else:
                data = dict(_BUILDERS[product]())
            data['built_at'] = timezone.now().isoformat()
            # Filled before the lease goes: no gap for a second rebuild.
            # A Futuros answer missing a dex (failed or left out by the
            # budget) is kept only briefly: it is retried soon, and charged
            # when it is. One unpriced market alone is not partial.
            partial = bool(data.get('partial'))
            cache.set(name, data, timeout=MARKETS_DOWN_CACHE_SECONDS if partial else MARKETS_CACHE_SECONDS)
            if not partial:  # only a full answer stands in for others during a rebuild
                cache.set(f'{name}:last', data, timeout=MARKETS_LAST_COPY_SECONDS)
        except UpstreamUnavailable:
            cache.set(name, 'down', timeout=MARKETS_DOWN_CACHE_SECONDS)
            raise
        except Exception as exc:  # noqa: BLE001 — never a made-up market
            logger.warning('agent api: %s markets build failed', product, exc_info=True)
            cache.set(name, 'down', timeout=MARKETS_DOWN_CACHE_SECONDS)
            raise UpstreamUnavailable(product) from exc
        finally:
            release()
        return dict(data)
    return build


# The same for every owner (eligibility is checked before, per owner).
MARKETS = {p: _cached_builder(p) for p in _BUILDERS}


def prices(product: str, symbols: set | None) -> dict:
    """{'prices': [{symbol, ticker, price_usd}], 'unknown': [...]} of
    `product`'s markets, optionally only `symbols` (matched without case on
    the symbol or the ticker)."""
    data = MARKETS[product]()
    key, price = ('coin', 'mark_px') if product == 'futuros' else ('symbol', 'price_usd')
    wanted = {s.upper() for s in symbols} if symbols else None
    rows, seen = [], set()
    for m in data['markets']:
        ids = {str(m[key]).upper()} | ({str(m['ticker']).upper()} if m.get('ticker') else set())
        if wanted is not None and not (ids & wanted):
            continue
        seen |= ids
        row = {'symbol': m[key], 'ticker': m.get('ticker'), 'price_usd': m[price]}
        # How fresh the price is, where the source says: crypto snapshots
        # (priced_at), stocks outside market hours (off_hours).
        row.update({k: m[k] for k in ('priced_at', 'off_hours') if k in m})
        rows.append(row)
    unknown = sorted(s for s in (symbols or ()) if s.upper() not in seen)
    out = {'prices': rows, 'unknown': unknown}
    if 'session' in data:
        out['session'] = data['session']
    return out


# ── Positions ────────────────────────────────────────────────────────────

def _assets(address: str) -> list | None:
    """What `address` holds (dollars, stocks, crypto), None when unknown."""
    from smart_account.assets import AssetsUnknown, assets_of

    try:
        assets = assets_of(address)
    except AssetsUnknown:
        return None
    except Exception:  # noqa: BLE001 — a failed read is unknown, never empty
        logger.warning('agent api: holdings read failed for %s', address, exc_info=True)
        return None
    return [{
        'kind': a.kind, 'symbol': a.symbol, 'name': a.name, 'token_address': a.address,
        'units': str(a.units), 'decimals': a.decimals, 'value_usd': num(a.value_usd),
    } for a in assets]


def _graphene_dict(obj) -> dict:
    out = {}
    for name in type(obj)._meta.fields:
        value = getattr(obj, name, None)
        if hasattr(type(value), '_meta') and hasattr(type(value)._meta, 'fields'):
            value = _graphene_dict(value)
        elif isinstance(value, float | Decimal):
            value = num(value)
        elif hasattr(value, 'isoformat'):
            value = value.isoformat()
        out[name] = value
    return out


def futuros_positions(user, wallet: str) -> list | None:
    """Live Futuros positions of the personal wallet; None when Hyperliquid
    can't be read. A pure read: nothing is reconciled from here."""
    from cusd_plus.perps_schema import position_rows

    try:
        rows = position_rows(user, wallet, include_done=False, reconcile=False)
    except Exception:  # noqa: BLE001
        logger.warning('agent api: perps positions failed for %s', user.pk, exc_info=True)
        return None
    if rows is None:
        return None
    return [_graphene_dict(r) for r in rows]


POSITIONS_CACHE_SECONDS = 15
# An answer with an unreadable part (null) is kept shorter, but kept: while
# Hyperliquid or the chain fails, retries must not pile onto them.
POSITIONS_UNKNOWN_CACHE_SECONDS = 5
# Hyperliquid weight the API may spend on positions per minute, all owners together
# (Hyperliquid allows 1200 per server address; the app's Futuros screens,
# reconcile and orders need the rest). Past it: futuros null (unknown).
FUTUROS_WEIGHT_PER_MINUTE = 300
# Each owner's share of it, so a few polling bots never use it all: four
# rebuilds a minute (the 15 s cache) of one open position, contexts cached.
FUTUROS_WEIGHT_PER_OWNER_PER_MINUTE = 100
CLEARINGHOUSE_WEIGHT = 2      # clearinghouseState, per dex read (core included)
OPEN_ORDERS_WEIGHT = 20       # frontendOpenOrders, per open position (its triggers)
CONTEXTS_WEIGHT = 20          # metaAndAssetCtxs, per dex not in perps_market_data's cache
# position_rows reads the account for positions in these states.
LIVE_STATES = ('open', 'funded', 'bridging', 'closed', 'liquidated')
# Chain addresses the API may read holdings for per minute, all owners
# together (each is several RPC balance reads). Past it: holdings null.
HOLDINGS_READS_PER_MINUTE = 240
# Four rebuilds a minute (the 15 s cache) of two addresses.
HOLDINGS_READS_PER_OWNER_PER_MINUTE = 8


def positions(user) -> dict:
    """Cached per person for POSITIONS_CACHE_SECONDS: behind it are
    Hyperliquid reads from Confío's one server address (a budget the app's
    Futuros screens share) and chain balance reads; an answer with an
    unknown (null) part for POSITIONS_UNKNOWN_CACHE_SECONDS."""
    from django.core.cache import cache

    name = f'agent-api-positions:{user.pk}'
    cached = cache.get(name)
    if cached is not None:
        return cached
    # One build at a time per person (parallel calls would each spend the
    # budgets and race to overwrite each other); the others get the last
    # copy (its as_of says how old) or a 503 without one.
    from cusd_plus.schema import _acquire_gm_quote_lock

    # Outlasts the slowest build: Hyperliquid reads (20 s each: clearinghouse
    # per dex plus core, open orders) and two addresses' chain reads.
    release = _acquire_gm_quote_lock(cache, f'{name}:building', timeout=180)
    if release is None:
        last = cache.get(f'{name}:last')
        if last is not None:
            return last
        raise PositionsBusy()
    try:
        cached = cache.get(name)
        if cached is not None:
            return cached
        data = _positions(user)
        data['as_of'] = timezone.now().isoformat()
        unknown = (data['futuros'] is None or data['personal']['holdings'] is None
                   or data['smart']['holdings'] is None)
        cache.set(name, data, timeout=POSITIONS_UNKNOWN_CACHE_SECONDS if unknown else POSITIONS_CACHE_SECONDS)
        cache.set(f'{name}:last', data, timeout=60)
        return data
    finally:
        release()


class PositionsBusy(RuntimeError):
    """Another call of the same owner is reading the positions now."""


def futuros_read_weight(user, wallet: str) -> int:
    """The Hyperliquid weight position_rows(reconcile=False) will spend for
    this wallet: one clearinghouseState per dex of its live positions plus
    core and one frontendOpenOrders per open position (the account reads),
    and one metaAndAssetCtxs per dex of its listed positions whose market
    contexts are not in perps_market_data's cache (a failed read is never
    cached there, so it is charged every time). 0 when nothing is read.
    Charged by what the shared cache holds now: an entry that lapses before
    the read is not charged, at most one read per dex per CTX_TTL_S (15 s),
    since that read refills the cache for everyone."""
    from django.core.cache import cache

    from blockchain.models import PerpPosition

    listed = list(PerpPosition.objects.filter(user=user, wallet=wallet)
                  .exclude(state__in=PerpPosition.TERMINAL_STATES + ('quoted',))
                  .values_list('market__dex', 'state'))
    weight = 0
    live = [(dex or '', state) for dex, state in listed if state in LIVE_STATES]
    if live:
        dexes = {dex for dex, _ in live} | {''}
        weight += CLEARINGHOUSE_WEIGHT * len(dexes) + OPEN_ORDERS_WEIGHT * sum(1 for _, s in live if s == 'open')
    for dex in {dex or '' for dex, _ in listed}:
        if cache.get(f'perps_ctx:{dex or "core"}') is None:
            weight += CONTEXTS_WEIGHT
    return weight


def _futuros_read_allowed(user, wallet: str) -> bool:
    from . import keys

    weight = futuros_read_weight(user, wallet)
    if weight == 0:
        return True
    return keys.spend_budgets((f'agent-api-futuros-weight:{user.pk}', FUTUROS_WEIGHT_PER_OWNER_PER_MINUTE),
                              ('agent-api-futuros-weight', FUTUROS_WEIGHT_PER_MINUTE), cost=weight)


def _holdings(user, address: str) -> list | None:
    from . import keys

    if not keys.spend_budgets((f'agent-api-holdings-reads:{user.pk}', HOLDINGS_READS_PER_OWNER_PER_MINUTE),
                              ('agent-api-holdings-reads', HOLDINGS_READS_PER_MINUTE), cost=1):
        return None
    return _assets(address)


def _positions(user) -> dict:
    from smart_account.context import own_account, personal_account

    personal = personal_account(user)
    smart = own_account(user)
    personal_address = (personal.bsc_address or '').lower() if personal else ''
    smart_address = (smart.contract_address or '').lower() if smart and not smart.is_inherited else ''
    return {
        'personal': {'address': personal_address or None,
                     'holdings': _holdings(user, personal_address) if personal_address else []},
        'smart': {'address': smart_address or None,
                  'holdings': _holdings(user, smart_address) if smart_address else []},
        'futuros': (futuros_positions(user, personal_address)
                    if _futuros_read_allowed(user, personal_address) else None)
        if personal_address else [],
    }
