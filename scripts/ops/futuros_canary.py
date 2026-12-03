"""Futuros-for-agents canary helper (docs/designs/futuros-canary.md).

Holds no key and signs nothing. It reads HyperEVM/HyperCore state, fetches
Relay quotes and checks them with the same rules as the contracts, and
prints the exact `cast` commands the founder runs with their own signer
(--ledger or --account). The only thing it sends anywhere is the large-block
switch, already signed by the founder (`big-blocks submit`).

    myvenv/bin/python scripts/ops/futuros_canary.py state <ACCOUNT> [--asset 0]
    myvenv/bin/python scripts/ops/futuros_canary.py big-blocks prepare [--off]   > typed.json
    myvenv/bin/python scripts/ops/futuros_canary.py big-blocks submit <NONCE> <SIGNATURE> [--off]
    myvenv/bin/python scripts/ops/futuros_canary.py quote-open <ACCOUNT> <USDT> --payer <OWNER>   (BSC USDT, e.g. 15)
    myvenv/bin/python scripts/ops/futuros_canary.py open <ACCOUNT> <OWNER> --asset 0 --usd 11 [--sell]
    myvenv/bin/python scripts/ops/futuros_canary.py close <ACCOUNT> <OWNER> --asset 0
    myvenv/bin/python scripts/ops/futuros_canary.py sweep <ACCOUNT> <OWNER>
    myvenv/bin/python scripts/ops/futuros_canary.py quote-return <ACCOUNT>

Relay quotes (quote-open, quote-return) need the Relay API key: read from
SSM /confio/secrets/prod/relay-api-key (with AWS_PROFILE set) unless RELAY_API_KEY is set.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.request

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

HYPEREVM_RPC = 'https://rpc.hyperliquid.xyz/evm'
BSC_RPC = 'https://bsc-dataseed.bnbchain.org'
HL_INFO = 'https://api.hyperliquid.xyz/info'
HL_EXCHANGE = 'https://api.hyperliquid.xyz/exchange'
RELAY_QUOTE = 'https://api.relay.link/quote/v3'

SOLVER = '0xf70da97812cb96acdf810712aa562db8dfa3dbef'
DEPOSITORY = '0x4cd00e387622c35bddb9b4c962c136462338bc31'  # same address on BSC and HyperEVM
HYPEREVM_USDC = '0xb88339cb7199b77e23db6e890353e22632ba630f'
BSC_USDT = '0x55d398326f99059ff775485246999027b3197955'
HL_USDC = '0x00000000000000000000000000000000'
MAX_SLIPPAGE_BPS = 300
MAX_QUOTE_SPREAD_BPS = 250
USER_AGENT = 'confio-futuros-canary'

# ── chain reads ─────────────────────────────────────────────────────────


def _post(url, body, headers=None):
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {'content-type': 'application/json', 'user-agent': USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def eth_call(to: str, data: bytes, rpc: str = HYPEREVM_RPC) -> bytes:
    out = _post(rpc, {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_call',
                      'params': [{'to': to, 'data': '0x' + data.hex()}, 'latest']})
    if 'error' in out:
        raise SystemExit(f'eth_call {to}: {out["error"]}')
    return bytes.fromhex(out['result'][2:])


def precompile(index: int, types_in, args, types_out):
    return decode(types_out, eth_call('0x' + format(0x800 + index, '040x'), encode(types_in, args)))


def view(account: str, signature: str, out_types):
    return decode(out_types, eth_call(account, keccak(text=signature)[:4]))


def erc20_balance(token: str, who: str, rpc: str = HYPEREVM_RPC) -> int:
    return decode(['uint256'], eth_call(token, keccak(text='balanceOf(address)')[:4] + encode(['address'], [who]),
                                        rpc))[0]


def mark_px_order_units(asset: int) -> int:
    """The mark in CoreWriter order units (1e8 × USD), as the contract computes it."""
    raw = precompile(6, ['uint32'], [asset], ['uint64'])[0]
    info = precompile(10, ['uint32'], [asset], ['(string,uint32,uint8,uint8,bool)'])[0]
    return raw * 10 ** info[2] * 100, info


def state(account: str, asset: int) -> dict:
    exists = precompile(16, ['address'], [account], ['bool'])[0]
    summary = precompile(15, ['uint32', 'address'], [0, account], ['int64', 'uint64', 'uint64', 'int64'])
    position = precompile(0, ['address', 'uint16'], [account, asset], ['int64', 'uint64', 'int64', 'uint32', 'bool'])
    withdrawable = precompile(3, ['address'], [account], ['uint64'])[0]
    spot_usdc = precompile(1, ['address', 'uint64'], [account, 0], ['uint64', 'uint64', 'uint64'])
    spot_hype = precompile(1, ['address', 'uint64'], [account, 150], ['uint64', 'uint64', 'uint64'])
    l1_block = precompile(9, [], [], ['uint64'])[0]
    out = {
        'core_user_exists': exists,
        'perp': {'account_value_usd': summary[0] / 1e6, 'margin_used_usd': summary[1] / 1e6,
                 'ntl_pos_usd': summary[2] / 1e6, 'raw_usd': summary[3] / 1e6,
                 'withdrawable_usd': withdrawable / 1e6},
        'position': {'asset': asset, 'szi': position[0] / 1e8, 'entry_ntl_usd': position[1] / 1e6,
                     'leverage': position[3], 'is_isolated': position[4]},
        'spot': {'usdc': spot_usdc[0] / 1e8, 'usdc_hold': spot_usdc[1] / 1e8, 'hype': spot_hype[0] / 1e8},
        'hyperevm_usdc': erc20_balance(HYPEREVM_USDC, account) / 1e6,
        'l1_block': l1_block,
        'time': int(time.time()),
    }
    try:
        out['account'] = {
            'owner': view(account, 'owner()', ['address'])[0], 'home': view(account, 'home()', ['address'])[0],
            'traded': view(account, 'traded()', ['bool'])[0], 'closing': view(account, 'closing()', ['bool'])[0],
            'opened_at': view(account, 'openedAt()', ['uint64'])[0],
            'value_at_open_usd': view(account, 'valueAtOpen()', ['int64'])[0] / 1e6,
        }
    except Exception:  # noqa: BLE001 — not a ConfioHyperAccount (or not deployed yet)
        out['account'] = None
    return out


# ── Relay orders (the same hash and rules as RelayOrder.sol and the contracts) ──

ORDER_TYPES = {
    'Order': [('version', 'string'), ('solverChainId', 'string'), ('solver', 'address'), ('salt', 'uint256'),
              ('inputs', 'Input[]'), ('output', 'Output'), ('fees', 'Fee[]')],
    'Input': [('payment', 'InputPayment'), ('refunds', 'InputRefund[]')],
    'InputPayment': [('chainId', 'string'), ('currency', 'bytes'), ('amount', 'uint256'), ('weight', 'uint256')],
    'InputRefund': [('chainId', 'string'), ('recipient', 'bytes'), ('currency', 'bytes'),
                    ('minimumAmount', 'uint256'), ('deadline', 'uint32'), ('extraData', 'bytes')],
    'Output': [('chainId', 'string'), ('payments', 'OutputPayment[]'), ('deadline', 'uint32'),
               ('calls', 'bytes[]'), ('extraData', 'bytes')],
    'OutputPayment': [('recipient', 'bytes'), ('currency', 'bytes'), ('minimumAmount', 'uint256'),
                      ('expectedAmount', 'uint256')],
    'Fee': [('recipientChainId', 'string'), ('recipient', 'bytes'), ('currencyChainId', 'string'),
            ('currency', 'bytes'), ('amount', 'uint256')],
}


def _type_string(name):
    deps = set()

    def walk(t):
        t = t.rstrip('[]')
        if t in ORDER_TYPES and t not in deps:
            deps.add(t)
            for _, ft in ORDER_TYPES[t]:
                walk(ft)
    walk(name)
    deps.discard(name)
    return ''.join(f"{n}({','.join(f'{ft} {fn}' for fn, ft in ORDER_TYPES[n])})" for n in [name] + sorted(deps))


def _uint(v):
    return int(v, 16) if isinstance(v, str) and v.startswith('0x') else int(v)


def _hex(v):
    return bytes.fromhex(v[2:])


def _field(ft, v):
    if ft.endswith('[]'):
        return keccak(b''.join(_field(ft[:-2], x) for x in v))
    if ft in ORDER_TYPES:
        return _struct(ft, v)
    if ft == 'string':
        return keccak(text=v)
    if ft == 'bytes':
        return keccak(_hex(v))
    if ft == 'address':
        return bytes(12) + _hex(v)
    return _uint(v).to_bytes(32, 'big')


def _struct(name, data):
    return keccak(keccak(text=_type_string(name)) + b''.join(_field(ft, data[fn]) for fn, ft in ORDER_TYPES[name]))


def order_id(order) -> str:
    return '0x' + _struct('Order', order).hex()


def solver_signed(order_hex_id: str, signature: str) -> bool:
    from eth_account import Account
    from eth_account.messages import encode_defunct
    signer = Account.recover_message(encode_defunct(primitive=_hex(order_hex_id)), signature=_hex(signature))
    return signer.lower() == SOLVER


def _is(raw, who):
    return raw.lower() == who.lower()


def check_open_order(v2, account_on_core: str, usdt_wei: int, payer: str):
    """The rules of ConfioFuturosSpender._checked, for an order paid by the founder's BSC wallet: everything to the
    account on HyperCore, refunds to that wallet or the account."""
    o = v2['orderData']
    assert order_id(o) == v2['orderId'].lower(), 'order id does not match its terms'
    assert o['solver'].lower() == SOLVER and solver_signed(v2['orderId'], v2['orderSignature']), 'solver'
    assert o['version'] == 'v1' and len(o['inputs']) == 1 and not o['fees'], 'shape'
    pay = o['inputs'][0]['payment']
    assert pay['chainId'] == 'bnb' and _is(pay['currency'], BSC_USDT) and _uint(pay['amount']) == usdt_wei, 'input'
    refunds = o['inputs'][0]['refunds']
    assert refunds, 'no refund'
    for r in refunds:
        to_payer = r['chainId'] == 'bnb' and _is(r['recipient'], payer) and _is(r['currency'], BSC_USDT)
        there = r['chainId'] == 'hyperliquid' and _is(r['recipient'], account_on_core) and _is(r['currency'], HL_USDC)
        assert to_payer or there, f'refund {r}'
    out = o['output']
    assert out['chainId'] == 'hyperliquid' and len(out['payments']) == 1 and not out['calls'], 'output'
    paid = out['payments'][0]
    assert _is(paid['recipient'], account_on_core) and _is(paid['currency'], HL_USDC), 'payee'
    floor = usdt_wei // 10 ** 10 * (10_000 - MAX_SLIPPAGE_BPS) // 10_000 - 120_000_000  # first deposit: activation
    assert _uint(paid['minimumAmount']) >= max(floor, 1), 'minimum'
    assert out['deadline'] > time.time() + 60, 'deadline'
    assert v2['paymentDetails']['depository'].lower() == DEPOSITORY, 'depository'


def check_return_order(v2, account: str, home: str, amount: int):
    """The rules of ConfioHyperAccount.sendHome."""
    o = v2['orderData']
    assert order_id(o) == v2['orderId'].lower(), 'order id does not match its terms'
    assert o['solver'].lower() == SOLVER and solver_signed(v2['orderId'], v2['orderSignature']), 'solver'
    assert o['version'] == 'v1' and len(o['inputs']) == 1 and not o['fees'], 'shape'
    pay = o['inputs'][0]['payment']
    assert pay['chainId'] == 'hyperevm' and _is(pay['currency'], HYPEREVM_USDC) and _uint(pay['amount']) == amount
    refunds = o['inputs'][0]['refunds']
    assert refunds, 'no refund'
    for r in refunds:
        here = r['chainId'] == 'hyperevm' and _is(r['recipient'], account) and _is(r['currency'], HYPEREVM_USDC)
        at_home = r['chainId'] == 'bnb' and _is(r['recipient'], home) and _is(r['currency'], BSC_USDT)
        assert here or at_home, f'refund {r}'
    out = o['output']
    assert out['chainId'] == 'bnb' and len(out['payments']) == 1 and not out['calls'], 'output'
    paid = out['payments'][0]
    assert _is(paid['recipient'], home) and _is(paid['currency'], BSC_USDT), 'payee'
    minimum, expected = _uint(paid['minimumAmount']), _uint(paid['expectedAmount'])
    assert minimum >= amount * 10 ** 12 * (10_000 - MAX_SLIPPAGE_BPS) // 10_000, 'floor'
    assert minimum * 10_000 >= expected * (10_000 - MAX_QUOTE_SPREAD_BPS), 'spread'
    assert out['deadline'] > time.time() + 60, 'deadline'
    # The contract deposits into its pinned depository: the order must be the one watched there.
    assert v2['paymentDetails']['depository'].lower() == DEPOSITORY, 'depository'


def relay_quote(body) -> dict:
    key = os.environ.get('RELAY_API_KEY', '').strip()
    if not key:
        try:  # the founder's AWS profile reads it; never typed, never in shell history
            import boto3
            key = boto3.client('ssm', region_name='eu-central-2').get_parameter(
                Name='/confio/secrets/prod/relay-api-key', WithDecryption=True)['Parameter']['Value'].strip()
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f'No Relay API key (/quote/v3 answers 401 without one): {exc}') from exc
        if not key:
            raise SystemExit('No Relay API key (/quote/v3 answers 401 without one): the SSM value is empty.')
    return _post(RELAY_QUOTE, {**body, 'tradeType': 'EXACT_INPUT', 'includeProtocolData': True},
                 {'x-api-key': key})['protocol']['v2']


ORDER_ABI = ('(string,string,address,uint256,((string,bytes,uint256,uint256),(string,bytes,bytes,uint256,uint32,'
             'bytes)[])[],(string,(bytes,bytes,uint256,uint256)[],uint32,bytes[],bytes),(string,bytes,string,bytes,'
             'uint256)[])')


def order_tuple(o):
    return (o['version'], o['solverChainId'], to_checksum_address(o['solver']), _uint(o['salt']),
            [((i['payment']['chainId'], _hex(i['payment']['currency']), _uint(i['payment']['amount']),
               _uint(i['payment']['weight'])),
              [(r['chainId'], _hex(r['recipient']), _hex(r['currency']), _uint(r['minimumAmount']),
                int(r['deadline']), _hex(r['extraData'])) for r in i['refunds']]) for i in o['inputs']],
            (o['output']['chainId'],
             [(_hex(p['recipient']), _hex(p['currency']), _uint(p['minimumAmount']), _uint(p['expectedAmount']))
              for p in o['output']['payments']],
             int(o['output']['deadline']), [_hex(c) for c in o['output']['calls']], _hex(o['output']['extraData'])),
            [(f['recipientChainId'], _hex(f['recipient']), f['currencyChainId'], _hex(f['currency']), _uint(f['amount']))
             for f in o['fees']])


# ── commands ────────────────────────────────────────────────────────────

SIGNER = '--ledger   # or --account <your keystore>'


def cmd_state(a):
    print(json.dumps(state(a.account, a.asset), indent=1, default=str))


def cmd_big_blocks(a):
    from cusd_plus.hl_signing import l1_typed_data
    action = {'type': 'evmUserModify', 'usingBigBlocks': not a.off}
    if a.step == 'prepare':
        nonce = int(time.time() * 1000)
        typed = l1_typed_data(action, nonce)
        typed['message']['connectionId'] = '0x' + typed['message']['connectionId'].hex()
        print(json.dumps(typed))
        print(f'# nonce {nonce}. Sign with: cast wallet sign --data --from-file typed.json {SIGNER}', file=sys.stderr)
        print(f"# then: futuros_canary.py big-blocks submit {nonce} <0x signature>{' --off' if a.off else ''}",
              file=sys.stderr)
        return
    sig = _hex(a.signature)
    body = {'action': action, 'nonce': int(a.nonce),
            'signature': {'r': '0x' + sig[:32].hex(), 's': '0x' + sig[32:64].hex(), 'v': sig[64]}}
    print(json.dumps(_post(HL_EXCHANGE, body)))


def _confirmed_account(account: str, owner: str) -> dict:
    """ACCOUNT is a ConfioHyperAccount whose owner is `owner`: money is never sent to a mistyped address."""
    s = state(account, 0)
    if s['account'] is None:
        raise SystemExit(f'{account} is not a ConfioHyperAccount (no code, or another contract): check step 2')
    if s['account']['owner'].lower() != owner.lower():
        raise SystemExit(f"{account}'s owner is {s['account']['owner']}, not {owner}")
    print(f"# ACCOUNT {account}: owner {s['account']['owner']}, home {s['account']['home']}. Check both.")
    return s


def cmd_quote_open(a):
    _confirmed_account(a.account, a.payer)
    usdt_wei = int(round(float(a.usdt) * 100)) * 10 ** 16
    v2 = relay_quote({'user': a.payer, 'recipient': a.account, 'refundTo': a.payer, 'originChainId': 56,
                      'destinationChainId': 1337, 'originCurrency': BSC_USDT, 'destinationCurrency': HL_USDC,
                      'amount': str(usdt_wei)})
    check_open_order(v2, a.account, usdt_wei, a.payer)
    paid = v2['orderData']['output']['payments'][0]
    print(f"# Relay pays {_uint(paid['expectedAmount']) / 1e8} USDC (at least {_uint(paid['minimumAmount']) / 1e8}) "
          f'to {a.account} on HyperCore; checked like ConfioFuturosSpender. From your BSC wallet {a.payer}:')
    print(f'cast send {BSC_USDT} "approve(address,uint256)" {DEPOSITORY} {usdt_wei} --rpc-url {BSC_RPC} {SIGNER}')
    print(f'cast send {DEPOSITORY} "depositErc20(address,address,uint256,bytes32)" {a.payer} {BSC_USDT} {usdt_wei} '
          f"{v2['orderId']} --rpc-url {BSC_RPC} {SIGNER}")


def _deadline():
    return int(time.time()) + 1800


def _nonce(offset: int = 0) -> int:
    """A fresh owner nonce: microseconds, so two commands printed in a row never collide."""
    return time.time_ns() // 1000 + offset


def _tick(px_units: int, sz_decimals: int) -> int:
    """A perp price Hyperliquid accepts: at most 5 significant figures and at most 6 - szDecimals decimals."""
    human = float(f'{px_units / 1e8:.5g}')
    human = round(human, max(0, 6 - sz_decimals))
    return int(round(human * 1e8))


def cmd_open(a):
    _confirmed_account(a.account, a.owner)
    mark, info = mark_px_order_units(a.asset)
    # A marketable IOC: 1% through the mark.
    px = _tick(mark * (99 if a.sell else 101) // 100, info[2])
    sz_units = 10 ** (8 - info[2])  # one size step (szDecimals)
    # Rounded UP to the step: never under Hyperliquid's US$10 minimum (CoreWriter drops it silently).
    sz = -(-int(a.usd * 1e16) // px) // sz_units * sz_units
    if sz * px < int(a.usd * 1e16):
        sz += sz_units
    if px * sz / 1e16 < 10.5:
        raise SystemExit(f'order of US${px * sz / 1e16:.2f} is under the US$10.5 this helper requires: raise --usd')
    nonce = _nonce()
    print(f"# {info[0]}: mark {mark / 1e8}, IOC {'sell' if a.sell else 'buy'} {sz / 1e8} at {px / 1e8} "
          f'(~US${px * sz / 1e16:.2f}). As the owner, on HyperEVM:')
    print(f'cast send {a.account} "open((uint32,bool,uint64,uint64,uint128,uint256,uint64),address,bytes)" '
          f'"({a.asset},{str(not a.sell).lower()},{px},{sz},0,{nonce},{_deadline()})" {a.owner} 0x '
          f'--rpc-url {HYPEREVM_RPC} {SIGNER}')


def cmd_close(a):
    s = state(a.account, a.asset)
    szi = int(round(s['position']['szi'] * 1e8))
    if szi == 0:
        raise SystemExit('no position on this asset')
    mark, info = mark_px_order_units(a.asset)
    px = _tick(mark * (101 if szi < 0 else 99) // 100, info[2])
    print(f'# reduce-only IOC for the whole position ({szi / 1e8}) at {px / 1e8}:')
    print(f'cast send {a.account} "close((uint32,uint64,uint64,uint8,uint128,uint256,uint64),address,bytes)" '
          f'"({a.asset},{px},{abs(szi)},3,0,{_nonce()},{_deadline()})" {a.owner} 0x '
          f'--rpc-url {HYPEREVM_RPC} {SIGNER}')


def cmd_sweep(a):
    s = _confirmed_account(a.account, a.owner)
    acct = s['account']
    print(f"# traded {acct['traded']}, closing {acct['closing']}, perp {s['perp']['withdrawable_usd']} USD, "
          f"spot {s['spot']['usdc']} USDC, spot HYPE {s['spot']['hype']}. As the owner (works in every case: before a "
          'trade, after an unfilled IOC, money on spot):')
    if s['spot']['hype'] == 0:
        print('# spot HYPE is 0: moving USDC to HyperEVM may need it first:')
        print(f'cast send {a.account} "fundCoreGas()" --value 0.01ether --rpc-url {HYPEREVM_RPC} {SIGNER}')
    first, second = _nonce(), _nonce(1)
    print('# 1) perp -> spot:')
    print(f'cast send {a.account} "sweep(address,uint256,uint64,bytes)" {a.owner} {first} {_deadline()} 0x '
          f'--rpc-url {HYPEREVM_RPC} {SIGNER}')
    print('# check state (spot.usdc), then 2) spot -> HyperEVM (its own nonce):')
    print(f'cast send {a.account} "sweep(address,uint256,uint64,bytes)" {a.owner} {second} {_deadline()} 0x '
          f'--rpc-url {HYPEREVM_RPC} {SIGNER}')
    print('# then quote-return. (Both within 30 minutes; else run this helper again.)')


def cmd_quote_return(a):
    s = state(a.account, 0)
    home = s['account']['home']
    amount = erc20_balance(HYPEREVM_USDC, a.account)
    if not amount:
        raise SystemExit('no USDC on HyperEVM yet: sweep first (perp → spot, then spot → HyperEVM)')
    v2 = relay_quote({'user': a.account, 'recipient': home, 'refundTo': a.account, 'originChainId': 999,
                      'destinationChainId': 56, 'originCurrency': HYPEREVM_USDC, 'destinationCurrency': BSC_USDT,
                      'amount': str(amount)})
    check_return_order(v2, a.account, home, amount)
    calldata = keccak(text='sendHome(' + ORDER_ABI + ',bytes)')[:4] + encode(
        [ORDER_ABI, 'bytes'], [order_tuple(v2['orderData']), _hex(v2['orderSignature'])])
    paid = v2['orderData']['output']['payments'][0]
    print(f"# {amount / 1e6} USDC → home {home} on BSC: at least {_uint(paid['minimumAmount']) / 1e18} USDT; "
          'checked like ConfioHyperAccount.sendHome. Anyone may send it:')
    print(f'cast send {a.account} 0x{calldata.hex()} --rpc-url {HYPEREVM_RPC} {SIGNER}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('state'); s.add_argument('account'); s.add_argument('--asset', type=int, default=0)
    s.set_defaults(fn=cmd_state)
    s = sub.add_parser('big-blocks'); s.add_argument('step', choices=['prepare', 'submit'])
    s.add_argument('nonce', nargs='?'); s.add_argument('signature', nargs='?')
    s.add_argument('--off', action='store_true', help='back to small blocks'); s.set_defaults(fn=cmd_big_blocks)
    s = sub.add_parser('quote-open'); s.add_argument('account'); s.add_argument('usdt')
    s.add_argument('--payer', required=True, help='your BSC wallet that pays the USDT'); s.set_defaults(fn=cmd_quote_open)
    s = sub.add_parser('open'); s.add_argument('account'); s.add_argument('owner')
    s.add_argument('--asset', type=int, default=0); s.add_argument('--usd', type=float, default=11)
    s.add_argument('--sell', action='store_true'); s.set_defaults(fn=cmd_open)
    s = sub.add_parser('close'); s.add_argument('account'); s.add_argument('owner')
    s.add_argument('--asset', type=int, default=0); s.set_defaults(fn=cmd_close)
    s = sub.add_parser('sweep'); s.add_argument('account'); s.add_argument('owner'); s.set_defaults(fn=cmd_sweep)
    s = sub.add_parser('quote-return'); s.add_argument('account'); s.set_defaults(fn=cmd_quote_return)
    a = p.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
