"""The ConfioHyperAccount / factory ABI and EIP-712 instructions (contracts/hyper_account), in Python.

Typed data is built here exactly as the contract hashes it (domain "ConfioHyperAccount" v1, chain 999, the
account), so the owner's app signs what the chain checks, and the server can tell a bot's instruction is signed
by the key it claims before relaying it."""
from __future__ import annotations

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

CHAIN_ID = 999
DOMAIN_NAME = 'ConfioHyperAccount'
DOMAIN_VERSION = '1'
DOMAIN_TYPES = [{'name': 'name', 'type': 'string'}, {'name': 'version', 'type': 'string'},
                {'name': 'chainId', 'type': 'uint256'}, {'name': 'verifyingContract', 'type': 'address'}]
TYPES = {
    'Open': [{'name': 'asset', 'type': 'uint32'}, {'name': 'isBuy', 'type': 'bool'},
             {'name': 'limitPx', 'type': 'uint64'}, {'name': 'sz', 'type': 'uint64'},
             {'name': 'cloid', 'type': 'uint128'}, {'name': 'nonce', 'type': 'uint256'},
             {'name': 'deadline', 'type': 'uint64'}],
    'Close': [{'name': 'asset', 'type': 'uint32'}, {'name': 'limitPx', 'type': 'uint64'},
              {'name': 'sz', 'type': 'uint64'}, {'name': 'tif', 'type': 'uint8'},
              {'name': 'cloid', 'type': 'uint128'}, {'name': 'nonce', 'type': 'uint256'},
              {'name': 'deadline', 'type': 'uint64'}],
    'Cancel': [{'name': 'asset', 'type': 'uint32'}, {'name': 'cloid', 'type': 'uint128'},
               {'name': 'nonce', 'type': 'uint256'}, {'name': 'deadline', 'type': 'uint64'}],
    'Grant': [{'name': 'key', 'type': 'address'}, {'name': 'maxLeverage', 'type': 'uint32'},
              {'name': 'maxMargin', 'type': 'uint64'}, {'name': 'assets', 'type': 'uint32[]'},
              {'name': 'nonce', 'type': 'uint256'}, {'name': 'deadline', 'type': 'uint64'}],
    'Revoke': [{'name': 'key', 'type': 'address'}, {'name': 'nonce', 'type': 'uint256'},
               {'name': 'deadline', 'type': 'uint64'}],
    'Sweep': [{'name': 'nonce', 'type': 'uint256'}, {'name': 'deadline', 'type': 'uint64'}],
}
TUPLES = {
    'Open': '(uint32,bool,uint64,uint64,uint128,uint256,uint64)',
    'Close': '(uint32,uint64,uint64,uint8,uint128,uint256,uint64)',
    'Cancel': '(uint32,uint128,uint256,uint64)',
    'Grant': '(address,uint32,uint64,uint32[],uint256,uint64)',
}
U64 = 2 ** 64 - 1
U32 = 2 ** 32 - 1
U128 = 2 ** 128 - 1


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def typed(kind: str, account: str, message: dict) -> dict:
    return {'types': {'EIP712Domain': DOMAIN_TYPES, kind: TYPES[kind]}, 'primaryType': kind,
            'domain': {'name': DOMAIN_NAME, 'version': DOMAIN_VERSION, 'chainId': CHAIN_ID,
                       'verifyingContract': to_checksum_address(account)},
            'message': message}


SECP256K1_HALF_N = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0


def recover(kind: str, account: str, message: dict, signature: str) -> str | None:
    """The signer of an instruction, lowercase, or None. Only the signatures the contract accepts (OpenZeppelin
    ECDSA: v 27/28, low s): a form it refuses must never cost a pull."""
    from eth_account import Account
    from eth_account.messages import encode_typed_data
    try:
        raw = bytes.fromhex(signature[2:] if signature.startswith('0x') else signature)
        if len(raw) != 65 or raw[64] not in (27, 28) or int.from_bytes(raw[32:64], 'big') > SECP256K1_HALF_N:
            return None
        return Account.recover_message(encode_typed_data(full_message=typed(kind, account, message)),
                                       signature=raw).lower()
    except Exception:  # noqa: BLE001 — a malformed message or signature recovers nobody
        return None


def _int(value, bound: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError('not an integer')
    number = int(value, 0) if isinstance(value, str) else value
    if number < 0 or number > bound:
        raise ValueError('out of range')
    return number


def open_message(raw: dict) -> dict:
    """A bot's Open, checked field by field (types and ranges); raises ValueError."""
    if not isinstance(raw, dict) or set(raw) != {f['name'] for f in TYPES['Open']}:
        raise ValueError('fields')
    if not isinstance(raw['isBuy'], bool):
        raise ValueError('isBuy')
    return {'asset': _int(raw['asset'], U32), 'isBuy': raw['isBuy'], 'limitPx': _int(raw['limitPx'], U64),
            'sz': _int(raw['sz'], U64), 'cloid': _int(raw['cloid'], U128), 'nonce': _int(raw['nonce'], 2 ** 256 - 1),
            'deadline': _int(raw['deadline'], U64)}


def close_message(raw: dict) -> dict:
    if not isinstance(raw, dict) or set(raw) != {f['name'] for f in TYPES['Close']}:
        raise ValueError('fields')
    tif = _int(raw['tif'], 255)
    if tif not in (1, 2, 3):
        raise ValueError('tif')
    return {'asset': _int(raw['asset'], U32), 'limitPx': _int(raw['limitPx'], U64), 'sz': _int(raw['sz'], U64),
            'tif': tif, 'cloid': _int(raw['cloid'], U128), 'nonce': _int(raw['nonce'], 2 ** 256 - 1),
            'deadline': _int(raw['deadline'], U64)}


def sweep_message(raw: dict) -> dict:
    if not isinstance(raw, dict) or set(raw) != {'nonce', 'deadline'}:
        raise ValueError('fields')
    return {'nonce': _int(raw['nonce'], 2 ** 256 - 1), 'deadline': _int(raw['deadline'], U64)}


def _sig(signature: str) -> bytes:
    raw = bytes.fromhex(signature[2:] if signature.startswith('0x') else signature)
    if len(raw) not in (0, 65):
        raise ValueError('signature')
    return raw


def open_call(message: dict, signer: str, signature: str) -> str:
    args = (message['asset'], message['isBuy'], message['limitPx'], message['sz'], message['cloid'],
            message['nonce'], message['deadline'])
    return '0x' + (selector(f"open({TUPLES['Open']},address,bytes)")
                   + encode([TUPLES['Open'], 'address', 'bytes'], [args, signer, _sig(signature)])).hex()


def close_call(message: dict, signer: str, signature: str) -> str:
    args = (message['asset'], message['limitPx'], message['sz'], message['tif'], message['cloid'],
            message['nonce'], message['deadline'])
    return '0x' + (selector(f"close({TUPLES['Close']},address,bytes)")
                   + encode([TUPLES['Close'], 'address', 'bytes'], [args, signer, _sig(signature)])).hex()


def grant_call(message: dict, signature: str) -> str:
    args = (to_checksum_address(message['key']), message['maxLeverage'], message['maxMargin'],
            list(message['assets']), message['nonce'], message['deadline'])
    return '0x' + (selector(f"grantKey({TUPLES['Grant']},bytes)")
                   + encode([TUPLES['Grant'], 'bytes'], [args, _sig(signature)])).hex()


def revoke_call(message: dict, signature: str) -> str:
    return '0x' + (selector('revokeKey(address,uint256,uint64,bytes)')
                   + encode(['address', 'uint256', 'uint64', 'bytes'],
                            [to_checksum_address(message['key']), message['nonce'], message['deadline'],
                             _sig(signature)])).hex()


def sweep_call() -> str:
    """The unsigned sweep (allowed once a trade certainly happened)."""
    return '0x' + (selector('sweep(address,uint256,uint64,bytes)')
                   + encode(['address', 'uint256', 'uint64', 'bytes'], ['0x' + '00' * 20, 0, 0, b''])).hex()


def sweep_signed_call(signer: str, message: dict, signature: str) -> str:
    return '0x' + (selector('sweep(address,uint256,uint64,bytes)')
                   + encode(['address', 'uint256', 'uint64', 'bytes'],
                            [to_checksum_address(signer), message['nonce'], message['deadline'],
                             _sig(signature)])).hex()


def end_round_trip_call() -> str:
    return '0x' + selector('endRoundTrip()').hex()


def fund_core_gas_call() -> str:
    return '0x' + selector('fundCoreGas()').hex()


def create_call(owner: str, home: str) -> str:
    return '0x' + (selector('create(address,address)')
                   + encode(['address', 'address'], [to_checksum_address(owner), to_checksum_address(home)])).hex()


ORDER_ABI = ('(string,string,address,uint256,((string,bytes,uint256,uint256),(string,bytes,bytes,uint256,uint32,'
             'bytes)[])[],(string,(bytes,bytes,uint256,uint256)[],uint32,bytes[],bytes),(string,bytes,string,bytes,'
             'uint256)[])')


def order_tuple(o: dict):
    """Relay's orderData as the contracts' RelayOrder.Order."""
    def h(v):
        return bytes.fromhex(v[2:])

    def u(v):
        return int(v, 16) if isinstance(v, str) and v.startswith('0x') else int(v)
    return (o['version'], o['solverChainId'], to_checksum_address(o['solver']), u(o['salt']),
            [((i['payment']['chainId'], h(i['payment']['currency']), u(i['payment']['amount']),
               u(i['payment']['weight'])),
              [(r['chainId'], h(r['recipient']), h(r['currency']), u(r['minimumAmount']), int(r['deadline']),
                h(r['extraData'])) for r in i['refunds']]) for i in o['inputs']],
            (o['output']['chainId'],
             [(h(p['recipient']), h(p['currency']), u(p['minimumAmount']), u(p['expectedAmount']))
              for p in o['output']['payments']],
             int(o['output']['deadline']), [h(c) for c in o['output']['calls']], h(o['output']['extraData'])),
            [(f['recipientChainId'], h(f['recipient']), f['currencyChainId'], h(f['currency']), u(f['amount']))
             for f in o['fees']])


def send_home_call(order: dict, solver_signature: str) -> str:
    return '0x' + (selector(f'sendHome({ORDER_ABI},bytes)')
                   + encode([ORDER_ABI, 'bytes'], [order_tuple(order), _sig(solver_signature)])).hex()


def pull_to_hyper_call(account: str, rule_id: int, usdt_out: int, order: dict, solver_signature: str,
                       first_deposit: bool) -> str:
    """ConfioFuturosSpender.pullToHyper (BSC)."""
    return '0x' + (selector(f'pullToHyper(address,uint256,uint256,{ORDER_ABI},bytes,bool)')
                   + encode(['address', 'uint256', 'uint256', ORDER_ABI, 'bytes', 'bool'],
                            [to_checksum_address(account), int(rule_id), int(usdt_out), order_tuple(order),
                             _sig(solver_signature), bool(first_deposit)])).hex()


def decode_pull_to_hyper(calldata: str):
    """(account, rule id, usdt out, order tuple, signature, first) of a pullToHyper call; strict re-encoding."""
    data = bytes.fromhex(calldata[2:])
    if data[:4] != selector(f'pullToHyper(address,uint256,uint256,{ORDER_ABI},bytes,bool)'):
        raise ValueError('not pullToHyper')
    types = ['address', 'uint256', 'uint256', ORDER_ABI, 'bytes', 'bool']
    args = decode(types, data[4:])
    if encode(types, list(args)) != data[4:]:
        raise ValueError('non-canonical')
    return (args[0].lower(),) + tuple(args[1:])


# ── views ──

def view_bool(name: str) -> bytes:
    return selector(f'{name}()')


def can_trade_call(key: str, asset: int) -> str:
    return '0x' + (selector('canTrade(address,uint32)') + encode(['address', 'uint32'], [key, asset])).hex()


EVENT_TOPICS = {name: '0x' + keccak(text=sig).hex() for name, sig in {
    'AccountCreated': 'AccountCreated(address,address,address)',
    'Opened': 'Opened(address,uint256,uint32,bool,uint64,uint64,uint128,int64)',
    'CloseSent': 'CloseSent(address,uint256,uint32,bool,uint64,uint64,uint8,uint128)',
    'SentHome': 'SentHome(bytes32,uint256,uint256)',
    'RoundTripEnded': 'RoundTripEnded()',
    'KeyGranted': 'KeyGranted(address,uint32,uint64,uint32[],uint64)',
    'KeyRevoked': 'KeyRevoked(address)',
}.items()}
