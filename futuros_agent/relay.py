"""Relay quotes for Futuros for agents, checked with the very rules the contracts enforce on chain, so a quote the
chain would refuse is never sent (ConfioFuturosSpender._checked, ConfioHyperAccount.sendHome).

Out: BSC USDT from the Cuenta inteligente (depositor) to the Hyper account on HyperCore; refunds to the Cuenta
or the Hyper account. Home: HyperEVM USDC from the Hyper account to the Cuenta on BSC; refunds to the Hyper
account or the Cuenta."""
from __future__ import annotations

import re
import time

from cusd_plus import perps_relay

BSC = 56
HYPERCORE = 1337
HYPEREVM = 999
BSC_USDT = perps_relay.BSC_USDT
HL_USDC = perps_relay.HL_USDC
HYPEREVM_USDC = '0xb88339cb7199b77e23db6e890353e22632ba630f'
DEPOSITORY = '0x4cd00e387622c35bddb9b4c962c136462338bc31'
SPENDER_MAX_SLIPPAGE_BPS = 300
ACTIVATION_ALLOWANCE = 120_000_000  # 8 decimals
HOME_MAX_SLIPPAGE_BPS = 300
HOME_MAX_SPREAD_BPS = 250
MIN_DEADLINE_SECONDS = 120


class QuoteRefused(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _u(v) -> int:
    return int(v, 16) if isinstance(v, str) and v.startswith('0x') else int(v)


def _is(raw: str, who: str) -> bool:
    return isinstance(raw, str) and raw.lower() == who.lower()


def _quote(origin, destination, origin_currency, destination_currency, amount, user, recipient, refund_to,
           client=None) -> dict:
    body = {'user': user, 'recipient': recipient, 'refundTo': refund_to, 'originChainId': origin,
            'destinationChainId': destination, 'originCurrency': origin_currency,
            'destinationCurrency': destination_currency, 'amount': str(amount), 'tradeType': 'EXACT_INPUT',
            'includeProtocolData': True}
    from payment_accounts.relay import QUOTE_PATH, RelayClient
    # Only protocol.v2 and requestId are read here, so the steps are not regrouped.
    result = (client or RelayClient())._request('POST', QUOTE_PATH, body=body)
    protocol = result.get('protocol') if isinstance(result, dict) else None
    if not (isinstance(protocol, dict) and isinstance(protocol.get('v2'), dict)):
        from payment_accounts.relay import ops_alert
        ops_alert(f'{QUOTE_PATH} respondió sin protocol.v2 (la orden firmada) para Futuros.', 'protocol_v2_futuros')
        raise QuoteRefused('relay_quote_shape')
    request_id = result.get('requestId')
    if not isinstance(request_id, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', request_id):
        # Never stored: status() could not follow it. Every Futuros quote would meet it.
        from payment_accounts.relay import ops_alert
        ops_alert(f'{QUOTE_PATH} respondió sin requestId válido para Futuros.', 'shape_futuros')
        raise QuoteRefused('relay_quote_shape')
    return {'v2': protocol['v2'], 'request_id': request_id.lower()}


def _authenticated(v2: dict) -> dict:
    try:
        perps_relay.authenticate_order(v2)
    except perps_relay.RelayError as exc:
        raise QuoteRefused('relay_order_unauthenticated') from exc
    order = v2['orderData']
    if order.get('version') != 'v1' or len(order.get('inputs') or []) != 1 or order.get('fees'):
        raise QuoteRefused('relay_order_shape')
    if str(v2.get('paymentDetails', {}).get('depository', '')).lower() != DEPOSITORY:
        raise QuoteRefused('relay_depository')
    out = order['output']
    if len(out.get('payments') or []) != 1 or out.get('calls') or int(out['deadline']) <= time.time() + MIN_DEADLINE_SECONDS:
        raise QuoteRefused('relay_order_shape')
    if not order['inputs'][0].get('refunds'):
        raise QuoteRefused('relay_no_refund')
    return order


def check_out(v2: dict, account: str, hyper: str, usdt_wei: int, first_deposit: bool) -> dict:
    """ConfioFuturosSpender._checked, in Python."""
    order = _authenticated(v2)
    pay = order['inputs'][0]['payment']
    if pay['chainId'] != 'bnb' or not _is(pay['currency'], BSC_USDT) or _u(pay['amount']) != usdt_wei:
        raise QuoteRefused('relay_input')
    for r in order['inputs'][0]['refunds']:
        at_home = r['chainId'] == 'bnb' and _is(r['recipient'], account) and _is(r['currency'], BSC_USDT)
        there = r['chainId'] == 'hyperliquid' and _is(r['recipient'], hyper) and _is(r['currency'], HL_USDC)
        if not (at_home or there):
            raise QuoteRefused('relay_refund')
    out = order['output']
    paid = out['payments'][0]
    if out['chainId'] != 'hyperliquid' or not _is(paid['recipient'], hyper) or not _is(paid['currency'], HL_USDC):
        raise QuoteRefused('relay_payee')
    floor = usdt_wei // 10 ** 10 * (10_000 - SPENDER_MAX_SLIPPAGE_BPS) // 10_000
    if first_deposit:
        floor = max(0, floor - ACTIVATION_ALLOWANCE)
    if _u(paid['minimumAmount']) < max(floor, 1):
        raise QuoteRefused('relay_minimum')
    return order


def check_home(v2: dict, hyper: str, home: str, amount: int) -> dict:
    """ConfioHyperAccount.sendHome, in Python."""
    order = _authenticated(v2)
    pay = order['inputs'][0]['payment']
    if pay['chainId'] != 'hyperevm' or not _is(pay['currency'], HYPEREVM_USDC) or _u(pay['amount']) != amount:
        raise QuoteRefused('relay_input')
    for r in order['inputs'][0]['refunds']:
        here = r['chainId'] == 'hyperevm' and _is(r['recipient'], hyper) and _is(r['currency'], HYPEREVM_USDC)
        at_home = r['chainId'] == 'bnb' and _is(r['recipient'], home) and _is(r['currency'], BSC_USDT)
        if not (here or at_home):
            raise QuoteRefused('relay_refund')
    out = order['output']
    paid = out['payments'][0]
    if out['chainId'] != 'bnb' or not _is(paid['recipient'], home) or not _is(paid['currency'], BSC_USDT):
        raise QuoteRefused('relay_payee')
    minimum, expected = _u(paid['minimumAmount']), _u(paid['expectedAmount'])
    if minimum < amount * 10 ** 12 * (10_000 - HOME_MAX_SLIPPAGE_BPS) // 10_000:
        raise QuoteRefused('relay_minimum')
    if minimum * 10_000 < expected * (10_000 - HOME_MAX_SPREAD_BPS):
        raise QuoteRefused('relay_spread')
    return order


def quote_out(account: str, hyper: str, usdt_wei: int, first_deposit: bool, client=None) -> dict:
    got = _quote(BSC, HYPERCORE, BSC_USDT, HL_USDC, usdt_wei, account, hyper, account, client)
    check_out(got['v2'], account, hyper, usdt_wei, first_deposit)
    return got


def quote_home(hyper: str, home: str, amount: int, client=None) -> dict:
    got = _quote(HYPEREVM, BSC, HYPEREVM_USDC, BSC_USDT, amount, hyper, home, hyper, client)
    check_home(got['v2'], hyper, home, amount)
    return got


def status(request_id: str) -> dict:
    try:
        body = perps_relay.status(request_id)
    except perps_relay.RelayError:
        return {}
    return body if isinstance(body, dict) else {}
