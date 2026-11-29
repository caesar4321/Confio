"""Spot orders by API (stocks, Oro y Bitcoin), executed by the owner's
Cuenta inteligente (founder, 2026-11-28).

An order is the exact JSON body of a request the bot signed with its own key
(keys.authenticate): no key Confío holds can make one. It runs the same path
as a hands-off chat trade (smart_account/relay_trades.py, `source='api'`):
the account's own Trade rule bounds it on-chain (weekly cap, buys and sells
counted, assets, the 60 s gap between trades, swaps within the feed band),
and the server checks the route, the product's country rules and the exact
calldata before relayTrade is sent.

Fees: every order pays cUSD's full 0.9% conversion fee, each way: a buy as
the dollars leave (exit), a sell as they come back (entry).
relay_trades.full_fee_refusal refuses to send an order whose call or cUSD's
live rate is anything else. No other fee, none per call.

`client_order_id` makes an order idempotent: the same id with the same
order returns the first one; with a different order it is refused.
"""
from __future__ import annotations

import json
import logging
import re
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction

logger = logging.getLogger(__name__)

PRODUCT_KIND = {'stocks': 'stock', 'crypto': 'crypto'}
FIELDS = {'client_order_id', 'product', 'side', 'symbol', 'amount_usd', 'sell_all'}
_CLIENT_ID = re.compile(r'^[A-Za-z0-9_-]{1,36}$')
# Orders of one person not yet finished: past this, a new one waits.
MAX_OPEN_ORDERS = 5
LIST_LIMIT = 50

MESSAGES = {
    'bad_order': 'Orden no válida. Revisa los campos en /api/agent/v1/.',
    'bad_client_order_id': 'client_order_id: de 1 a 36 letras, números, - o _.',
    'futuros_orders_not_available': 'Las órdenes de futuros van a /api/agent/v1/futuros/orders (instrucciones '
                                    'firmadas para tu cuenta de Futuros).',
    'bad_symbol': 'Ese activo no se puede operar por API.',
    'bad_amount': 'Monto no válido.',
    'below_minimum': 'El monto está por debajo del mínimo.',
    'above_maximum': 'Ese monto supera el máximo por operación.',
    'client_order_id_reused': 'Ya usaste ese client_order_id para otra orden.',
    'too_many_open_orders': 'Tienes demasiadas órdenes en curso. Espera a que terminen.',
    'over_weekly_limit': 'Esa orden supera tu límite semanal de operaciones (compras y ventas cuentan). Súbelo '
                         'en la app con Confío Face.',
    'trade_rule_required': 'Primero elige tu límite semanal de operaciones en la app, con Confío Face '
                           '(pídele a Confío IA una compra y te lo ofrece).',
    'insufficient_dollars': 'Tu Cuenta inteligente no tiene dólares suficientes para esta orden.',
    'account_upgrade_required': 'Actualiza tu Cuenta inteligente en la app para operar por API.',
    'subscription_required': 'Las órdenes por API son un beneficio de la Cuenta inteligente.',
    'not_held': 'Tu Cuenta inteligente no tiene ese activo. Por API se vende solo desde tu Cuenta inteligente.',
    'orders_unavailable': 'Las órdenes por API no están disponibles por ahora.',
    'order_not_found': 'No encontramos esa orden.',
    'order_in_progress': 'Esta misma solicitud firmada ya se está procesando. Consulta la orden por su '
                         'client_order_id.',
    'key_revoked': 'La clave de API que hizo esta orden se revocó antes de enviarla. No se movió nada.',
    'account_restricted': 'Tu cuenta no puede usar la API por ahora. No se movió nada.',
}


class OrderRefused(Exception):
    def __init__(self, code: str, status: int = 400, message: str | None = None):
        self.code = code
        self.status = status
        self.message = message or MESSAGES.get(code, MESSAGES['bad_order'])
        super().__init__(code)


def _stock_ticker(symbol: str) -> str | None:
    """The registry's ticker (TSLA for TSLAon), matched without case."""
    from smart_account.assets import stock_registry

    wanted = symbol.strip().lower()
    if not wanted or len(wanted) > 24:
        return None
    for key, meta in stock_registry().items():
        if not (meta or {}).get('address'):
            continue
        if key.lower() in (wanted, wanted + 'on'):
            # The chat's ticker (TSLA), whichever form the bot sent.
            return key.removesuffix('on')
    return None


def _crypto_symbol(symbol: str) -> str | None:
    """BTCB or XAUT: what the hands-off path trades (the chat's own list)."""
    from assistant.trades import CRYPTO_CALLED

    wanted = symbol.strip().upper()
    return wanted if wanted in CRYPTO_CALLED else None


def _amount(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise OrderRefused('bad_amount')
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise OrderRefused('bad_amount') from exc
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal('0.01'), ROUND_DOWN):
        raise OrderRefused('bad_amount')
    return amount


def parse(body: bytes) -> dict:
    """The order the bot signed, checked field by field. Raises OrderRefused."""
    try:
        data = json.loads(body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise OrderRefused('bad_order') from exc
    if not isinstance(data, dict) or set(data) - FIELDS:
        raise OrderRefused('bad_order')
    client_id = data.get('client_order_id')
    if not isinstance(client_id, str) or not _CLIENT_ID.match(client_id):
        raise OrderRefused('bad_client_order_id')
    product = data.get('product')
    if product == 'futuros':
        raise OrderRefused('futuros_orders_not_available')
    if product not in PRODUCT_KIND:
        raise OrderRefused('bad_order')
    side = data.get('side')
    if side not in ('buy', 'sell'):
        raise OrderRefused('bad_order')
    symbol = data.get('symbol')
    if not isinstance(symbol, str):
        raise OrderRefused('bad_symbol')
    ticker = _stock_ticker(symbol) if product == 'stocks' else _crypto_symbol(symbol)
    if not ticker:
        raise OrderRefused('bad_symbol')
    sell_all = data.get('sell_all', False)
    if not isinstance(sell_all, bool) or (sell_all and side != 'sell'):
        raise OrderRefused('bad_order')
    if sell_all:
        if data.get('amount_usd') is not None:
            raise OrderRefused('bad_order')
        amount = None
    else:
        amount = _amount(data.get('amount_usd'))
        if side == 'buy':
            from assistant.trades import MIN_BUY_USD, buy_floor
            floor = buy_floor() if product == 'stocks' else MIN_BUY_USD
        else:
            from assistant.trades import MIN_SELL_USD
            floor = MIN_SELL_USD
        if amount < floor:
            raise OrderRefused('below_minimum', message=f'El mínimo es US${floor}.')
        if amount > Decimal(str(getattr(settings, 'CUSD_PLUS_GM_MAX_TRADE_USD', 100_000))):
            raise OrderRefused('above_maximum')
    return {'client_order_id': client_id, 'product': product, 'kind': PRODUCT_KIND[product], 'side': side,
            'ticker': ticker, 'amount': amount, 'sell_all': sell_all}


def _same(order, trade) -> bool:
    return (trade.side == order['side'] and trade.asset_kind == order['kind'] and trade.ticker == order['ticker']
            and bool(trade.sell_all) == order['sell_all']
            and (trade.amount_usd is None if order['amount'] is None
                 else trade.amount_usd is not None and Decimal(trade.amount_usd) == order['amount']))


REFUSED_COPY_SECONDS = 70  # past the signature's own window either side


def place(key, order: dict, meta: dict, request_id: str):
    """(AgentApiOrder, created). Raises OrderRefused. A refused order's exact
    signed request, sent again (a copy, within its window), is refused the
    same way even if the reason has cleared: only the bot, signing anew,
    places it."""
    from django.core.cache import cache

    digest = getattr(key, 'request_digest', '') or ''
    name = f'agent-api-refused-order:{digest}'
    # Claimed before anything is decided: a copy in flight at the same time
    # finds the claim and is refused (fails closed if the cache keeps nothing).
    if digest and not cache.add(name, ('in_progress',), timeout=REFUSED_COPY_SECONDS):
        earlier = cache.get(name)
        if earlier and earlier[0] != 'in_progress':
            raise OrderRefused(*earlier)
        found = _existing(key.user, order)
        if found is not None:
            return found, False
        raise OrderRefused('order_in_progress', 409)
    try:
        placed = _place(key, order, meta, request_id)
    except OrderRefused as exc:
        if digest:
            cache.set(name, (exc.code, exc.status, exc.message), timeout=REFUSED_COPY_SECONDS)
        raise
    except Exception:
        if digest:
            cache.delete(name)
        raise
    return placed


def _existing(user, order):
    from .models import AgentApiOrder

    found = AgentApiOrder.objects.select_related('trade').filter(
        user=user, client_order_id=order['client_order_id']).first()
    if found is not None and not _same(order, found.trade):
        raise OrderRefused('client_order_id_reused', 409)
    return found


def _too_many(user) -> bool:
    from smart_account.models import SmartRelayTrade

    live = SmartRelayTrade.objects.filter(user=user, source='api', status__in=SmartRelayTrade.LIVE).count()
    return live >= MAX_OPEN_ORDERS


def _place(key, order: dict, meta: dict, request_id: str):
    from smart_account import hands_off, relay_trades

    from . import products
    from .models import AgentApiOrder

    user = key.user
    found = AgentApiOrder.objects.select_related('trade').filter(user=user,
                                                                client_order_id=order['client_order_id']).first()
    if found is not None:
        if not _same(order, found.trade):
            raise OrderRefused('client_order_id_reused', 409)
        return found, False
    # The product's own rules, as the app runs them, on every order.
    access = products.access(user, meta, order['product'])
    if not access.available or (order['side'] == 'buy' and not access.can_open):
        raise OrderRefused('product_not_available', 403, access.message)
    if not hands_off.enabled():
        raise OrderRefused('orders_unavailable', 503)
    if _too_many(user):
        raise OrderRefused('too_many_open_orders', 429)
    token = relay_trades.asset_token(order['kind'], order['ticker'])
    if not token:
        raise OrderRefused('bad_symbol')
    route = hands_off.route(user, side=order['side'], asset_kind=order['kind'], token=token,
                            amount=order['amount'], sell_all=order['sell_all'])
    if route.code == 'cap':
        raise OrderRefused('over_weekly_limit', 409)
    if route.code != 'go':
        code = relay_trades.API_ROUTE_CODES.get(route.code, 'orders_unavailable')
        raise OrderRefused(code, 503 if code == 'orders_unavailable' else 409)
    try:
        with transaction.atomic():
            # Counted again under the person's lock: parallel orders never pass the bound together.
            from .keys import _lock_user
            from .models import AgentApiKey
            _lock_user(user.pk)
            # A key revoked while this request was being checked places nothing (revoke takes the same lock).
            if not AgentApiKey.objects.filter(pk=key.pk, revoked_at__isnull=True).exists():
                raise OrderRefused('invalid_api_key', 401, 'La firma o la clave de API no es válida.')
            existing = AgentApiOrder.objects.select_related('trade').filter(
                user=user, client_order_id=order['client_order_id']).first()
            if existing is not None:
                if not _same(order, existing.trade):
                    raise OrderRefused('client_order_id_reused', 409)
                return existing, False
            if _too_many(user):
                raise OrderRefused('too_many_open_orders', 429)
            trade, created = relay_trades.create(
                user, nonce=f"api:{order['client_order_id']}", side=order['side'], asset_kind=order['kind'],
                ticker=order['ticker'], amount=order['amount'], sell_all=order['sell_all'], meta=meta, lang='es',
                source='api')
            if not created:
                # The same id placed a moment ago by another request (its row and its order are one commit).
                existing = AgentApiOrder.objects.select_related('trade').filter(trade=trade).first()
                if existing is None or not _same(order, trade):
                    raise OrderRefused('client_order_id_reused', 409)
                return existing, False
            placed = AgentApiOrder.objects.create(key=key, user=user, client_order_id=order['client_order_id'],
                                                  request_id=request_id, trade=trade)
    except IntegrityError as exc:
        existing = AgentApiOrder.objects.select_related('trade').filter(
            user=user, client_order_id=order['client_order_id']).first()
        if existing is None or not _same(order, existing.trade):
            raise OrderRefused('client_order_id_reused', 409) from exc
        return existing, False
    return placed, True


STATUS = {'pending': 'pending', 'sent': 'pending', 'unknown': 'pending', 'waiting_rule': 'pending',
          'waiting_move': 'pending', 'done': 'filled', 'failed': 'failed', 'cancelled': 'cancelled'}
FAILURE_MESSAGES = {
    'cap': MESSAGES['over_weekly_limit'],
    'market_closed': 'El mercado de acciones está cerrado. No se movió nada.',
    'below_feed': 'El precio se movió mientras se preparaba. No se movió nada.',
    'price_moved': 'El precio se movió mientras se preparaba. No se movió nada.',
    'fee_not_full': 'La comisión de esta orden no era la de siempre (0,9%). No se envió nada.',
    'fee_unreadable': 'No pudimos confirmar la comisión. No se envió nada.',
}


def _usd(token: str, units: str):
    from smart_account import hands_off

    try:
        return format(hands_off.dollar_usd(token, int(units)).quantize(Decimal('0.01'), ROUND_DOWN), 'f')
    except Exception:  # noqa: BLE001 — the raw units are still there
        return None


def as_dict(placed) -> dict:
    """What the API answers about one order."""
    from smart_account import chain
    from smart_account.relay_trades import FULL_FEE_BPS

    trade = placed.trade
    status = STATUS.get(trade.status, 'pending')
    out = {
        'id': str(trade.internal_id),
        'client_order_id': placed.client_order_id,
        'product': 'stocks' if trade.asset_kind == 'stock' else 'crypto',
        'side': trade.side,
        'symbol': trade.ticker,
        'amount_usd': format(trade.amount_usd, 'f') if trade.amount_usd is not None else None,
        'sell_all': bool(trade.sell_all),
        'status': status,
        'error_code': (trade.error_code or None) if status in ('failed', 'cancelled') else None,
        'message': None,
        # cUSD's conversion fee this order pays (a buy on the way out of the
        # dollar, a sell on the way back in): refused to send at any other.
        'fee_bps': FULL_FEE_BPS,
        'tx_hash': trade.tx_hash or None,
        'amount_in': trade.amount_in or None,
        'amount_out': trade.amount_out or None,
        'dollars_usd': None,
        'created_at': trade.created_at.isoformat() if trade.created_at else None,
        'updated_at': trade.updated_at.isoformat() if trade.updated_at else None,
    }
    if status in ('failed', 'cancelled'):
        code = trade.error_code or ''
        out['message'] = FAILURE_MESSAGES.get(code) or MESSAGES.get(code) or 'No se hizo y no se movió nada.'
    if status == 'filled':
        try:
            dollar = chain.cusd_plus_address()
        except Exception:  # noqa: BLE001
            dollar = ''
        units = trade.amount_in if trade.side == 'buy' else trade.amount_out
        if dollar and units:
            out['dollars_usd'] = _usd(dollar, units)
    return out

