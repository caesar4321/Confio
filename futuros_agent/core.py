"""What HyperEVM and HyperCore say about a Hyper account right now (read precompiles from 0x…0800 and the
contract's own views). Facts only: an unreadable read raises, never a guess."""
from __future__ import annotations

from dataclasses import dataclass

from eth_abi import decode, encode
from eth_utils import keccak

from . import hyperevm

USDC = '0xb88339cb7199b77e23db6e890353e22632ba630f'
USDC_TOKEN = 0
HYPE_TOKEN = 150


def _precompile(index: int, types_in, args, types_out):
    to = '0x' + format(0x800 + index, '040x')
    out = hyperevm.eth_call(to, '0x' + encode(types_in, args).hex())
    return decode(types_out, bytes.fromhex(out[2:]))


def _view(address: str, signature: str, types_out, types_in=(), args=()):
    data = keccak(text=signature)[:4] + (encode(list(types_in), list(args)) if types_in else b'')
    out = hyperevm.eth_call(address, '0x' + data.hex())
    return decode(types_out, bytes.fromhex(out[2:]))


@dataclass
class AccountState:
    exists: bool                 # a HyperCore account
    account_value_usd6: int      # perp, default dex
    ntl_pos_usd6: int
    withdrawable_usd6: int
    spot_usdc_wei8: int
    spot_hype_wei8: int
    evm_usdc6: int
    position_szi: int            # on the round's asset, in the market's szDecimals units (signed): NOT CoreWriter's 1e8
    traded: bool
    closing: bool
    opened_at: int
    value_at_open_usd6: int


def read(address: str, asset: int) -> AccountState:
    exists = _precompile(16, ['address'], [address], ['bool'])[0]
    value, _used, ntl, _raw = _precompile(15, ['uint32', 'address'], [0, address],
                                          ['int64', 'uint64', 'uint64', 'int64'])
    szi = _precompile(0, ['address', 'uint16'], [address, asset], ['int64', 'uint64', 'int64', 'uint32', 'bool'])[0]
    withdrawable = _precompile(3, ['address'], [address], ['uint64'])[0]
    spot_usdc = _precompile(1, ['address', 'uint64'], [address, USDC_TOKEN], ['uint64', 'uint64', 'uint64'])[0]
    spot_hype = _precompile(1, ['address', 'uint64'], [address, HYPE_TOKEN], ['uint64', 'uint64', 'uint64'])[0]
    evm = decode(['uint256'], bytes.fromhex(hyperevm.eth_call(
        USDC, '0x' + (keccak(text='balanceOf(address)')[:4] + encode(['address'], [address])).hex())[2:]))[0]
    traded = _view(address, 'traded()', ['bool'])[0]
    closing = _view(address, 'closing()', ['bool'])[0]
    opened_at = _view(address, 'openedAt()', ['uint64'])[0]
    value_at_open = _view(address, 'valueAtOpen()', ['int64'])[0]
    return AccountState(exists, value, ntl, withdrawable, spot_usdc, spot_hype, evm, szi, traded, closing,
                        opened_at, value_at_open)


def can_trade(address: str, key: str, asset: int) -> bool:
    return _view(address, 'canTrade(address,uint32)', ['bool'], ['address', 'uint32'], [key, asset])[0]


def has_code(address: str) -> bool:
    return (hyperevm.rpc('eth_getCode', [address, 'latest']) or '0x') not in ('0x', '0x0')


def predicted(factory: str, owner: str, home: str) -> str:
    from eth_utils import to_checksum_address
    out = _view(factory, 'predict(address,address)', ['address'], ['address', 'address'],
                [to_checksum_address(owner), to_checksum_address(home)])
    return out[0].lower()
