"""Confío's relayer on HyperEVM (chain 999) for Futuros for agents
(docs/designs/futuros-agent-account.md §3, §8b).

It only carries what someone else signed (the owner's Grant/Revoke, the
bot's Open/Close/Cancel) and calls the permissionless steps (factory create,
sweep after a trade, sendHome, fundCoreGas); it holds no key that can trade.
Same durability rule as smart_account/relayer.py: the HyperEvmTx row is
written with the DETERMINISTIC signed hash before eth_sendRawTransaction, so
a crash between sign and broadcast leaves a row the reconciler resolves by
hash, and a second run on the same (kind, source_id) finds it.

Two KMS addresses (both settings): HYPEREVM_RELAYER_* on HyperEVM's small
blocks (3M gas, seconds) for every call, and HYPEREVM_DEPLOYER_* switched to
large blocks (30M, about a minute) for `factory.create` alone (about 6M gas,
measured 2026-11-28). Each has its own nonce lock.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import urllib.request

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import HyperEvmTx

logger = logging.getLogger(__name__)

CHAIN_ID = 999
SMALL_BLOCK_GAS = 2_800_000
LARGE_BLOCK_GAS = 25_000_000
LOCK_SECONDS = 20
REVERTED = re.compile(r'revert|out of gas|gas required exceeds|invalid opcode|invalid jump', re.IGNORECASE)
# HyperEVM blocks are final once included (single-slot finality); a few blocks of margin before trusting one.
CONFIRMATIONS = 2


class HyperEvmError(Exception):
    """A call that was NOT broadcast. `code` is stable."""

    def __init__(self, code: str, detail: str = ''):
        self.code = code
        self.detail = detail
        super().__init__(f'{code}: {detail}' if detail else code)


def rpc_urls() -> list[str]:
    raw = getattr(settings, 'HYPEREVM_RPC_URLS', '') or 'https://rpc.hyperliquid.xyz/evm'
    return [u.strip() for u in str(raw).split(',') if u.strip()]


def rpc(method: str, params: list):
    """One JSON-RPC call, trying each endpoint; raises the last error (a node error is never a result)."""
    last = None
    for url in rpc_urls():
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
        req = urllib.request.Request(url, body, {'content-type': 'application/json', 'user-agent': 'confio-server'})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                out = json.load(resp)
        except Exception as exc:  # noqa: BLE001 — the next endpoint
            last = exc
            continue
        if 'error' in out:
            raise RuntimeError(str(out['error'])[:500])
        return out.get('result')
    raise RuntimeError(f'hyperevm rpc unreachable: {last}')


def eth_call(to: str, data: str, sender: str | None = None, gas: int | None = None, value: int = 0) -> str:
    call = {'to': to, 'data': data}
    if sender:
        call['from'] = sender
    if gas:
        call['gas'] = hex(int(gas))
    if value:
        call['value'] = hex(int(value))
    return rpc('eth_call', [call, 'latest'])


def enabled() -> bool:
    return bool(getattr(settings, 'HYPEREVM_RELAYER_KMS_KEY_ALIAS', '')
                and getattr(settings, 'HYPER_ACCOUNT_FACTORY_ADDRESS', ''))


ROLES = {
    'relayer': ('HYPEREVM_RELAYER_KMS_KEY_ALIAS', 'HYPEREVM_RELAYER_ADDRESS', SMALL_BLOCK_GAS),
    'deployer': ('HYPEREVM_DEPLOYER_KMS_KEY_ALIAS', 'HYPEREVM_DEPLOYER_ADDRESS', LARGE_BLOCK_GAS),
}


def signer(role: str):
    from blockchain.evm_kms_signer import EVMKMSSigner
    alias_setting, address_setting, _gas = ROLES[role]
    alias = getattr(settings, alias_setting, '') or ''
    if not alias:
        raise HyperEvmError('disabled', alias_setting)
    signer_ = EVMKMSSigner(alias, region_name=getattr(settings, 'BSC_KMS_REGION', None) or 'eu-central-2')
    signer_.assert_matches_address(getattr(settings, address_setting, None))
    return signer_


def _lock(role: str):
    token = secrets.token_hex(12)
    name = f'hyperevm_nonce_lock:{role}'
    return (name, token) if cache.add(name, token, timeout=LOCK_SECONDS) else (None, None)


def _hold(name: str, token: str) -> None:
    if cache.get(name) != token or not cache.touch(name, LOCK_SECONDS) or cache.get(name) != token:
        raise HyperEvmError('relayer_lock_lost')


def _release(name: str, token: str) -> None:
    if name and cache.get(name) == token:
        cache.delete(name)


def live_tx(kind: str, source_id: str):
    return HyperEvmTx.objects.filter(kind=kind, source_id=str(source_id),
                                     status__in=HyperEvmTx.LIVE_STATUSES).order_by('-id').first()


def send(kind: str, source_id, to: str, calldata: str, *, gas: int, role: str = 'relayer', value: int = 0,
         claim=None):
    """Sign and broadcast one call. Returns (row, created); idempotent on (kind, source_id) while a transaction
    for it is signed, sent or confirmed. Raises HyperEvmError when nothing was broadcast. `claim(tx_hash)` runs
    in the transaction that writes the durable row (a refusal there broadcasts nothing)."""
    from eth_utils import to_checksum_address

    if not enabled():
        raise HyperEvmError('disabled')
    if role not in ROLES:
        raise HyperEvmError('bad_role', role)
    calldata, to, source_id = (calldata or '').lower(), (to or '').lower(), str(source_id)
    existing = live_tx(kind, source_id)
    if existing is not None:
        return existing, False
    if gas <= 0 or gas > ROLES[role][2]:
        raise HyperEvmError('bad_gas', str(gas))
    signer_ = signer(role)
    sender = signer_.address
    try:
        eth_call(to, calldata, sender, gas, value=int(value))
    except Exception as exc:  # noqa: BLE001 — a revert or an unreadable node: never sent
        detail = str(exc)
        raise HyperEvmError('simulation_reverted' if REVERTED.search(detail) else 'simulation_unreadable',
                            detail[:300]) from exc
    # Large blocks have their own base fee (HyperEVM's dual blocks).
    gas_price = int(rpc('eth_bigBlockGasPrice' if role == 'deployer' else 'eth_gasPrice', []), 16)
    cap = int(getattr(settings, 'HYPEREVM_MAX_GAS_PRICE_WEI', 20_000_000_000))
    if gas_price > cap:
        raise HyperEvmError('gas_price_too_high')
    fee = min(gas_price * 12 // 10, cap)
    name, token = _lock(role)
    if not name:
        raise HyperEvmError('relayer_busy')
    try:
        nonce = int(rpc('eth_getTransactionCount', [sender, 'pending']), 16)
        balance = int(rpc('eth_getBalance', [sender, 'latest']), 16)
        if balance < gas * fee * 11 // 10 + int(value):
            logger.error('hyperevm %s HYPE too low (have %s)', role, balance)
            raise HyperEvmError('relayer_balance_low')
        tx = {'type': 2, 'chainId': CHAIN_ID, 'nonce': nonce, 'maxPriorityFeePerGas': fee, 'maxFeePerGas': fee,
              'gas': int(gas), 'to': to_checksum_address(to), 'value': int(value), 'data': calldata,
              'accessList': []}
        _hold(name, token)
        raw, tx_hash = signer_.sign_typed_transaction(tx)
        _hold(name, token)
        try:
            with transaction.atomic():
                if claim is not None:
                    claim(tx_hash)
                row = HyperEvmTx.objects.create(kind=kind, source_id=source_id, role=role, to_address=to,
                                                calldata=calldata, value_wei=str(int(value)), signed_tx_hash=tx_hash,
                                                sender=sender.lower(), nonce=nonce, gas_limit=int(gas),
                                                max_fee_wei=str(fee), status='signed')
                _hold(name, token)
        except IntegrityError:
            existing = live_tx(kind, source_id)
            if existing is not None:
                return existing, False
            raise
        _hold(name, token)
        try:
            rpc('eth_sendRawTransaction', [raw])
        except Exception:  # noqa: BLE001 — kept 'signed' with the real hash: the reconciler decides
            logger.exception('hyperevm broadcast failed (row %s kept as signed): %s', row.id, tx_hash)
            raise
        try:
            HyperEvmTx.objects.filter(pk=row.pk, status='signed').update(status='sent', updated_at=timezone.now())
            row.status = 'sent'
        except Exception:  # noqa: BLE001 — past the point of no return
            logger.exception('hyperevm post-broadcast write failed for %s', tx_hash)
    finally:
        _release(name, token)
    logger.info('hyperevm %s sent to %s: %s', kind, to, tx_hash)
    return row, True


STUCK_SECONDS = 15 * 60


def alert_if_stuck(row) -> None:
    """A transaction not mined for STUCK_SECONDS blocks every later one of its role (nonces): ops hears of it."""
    if row.status not in ('signed', 'sent') or not row.created_at:
        return
    if (timezone.now() - row.created_at).total_seconds() < STUCK_SECONDS:
        return
    try:
        from config.ops_alerts import send_ops_alert
        send_ops_alert(f'HyperEVM: la transacción {row.kind} {row.signed_tx_hash} ({row.role}, nonce {row.nonce}) '
                       'lleva más de 15 minutos sin minarse; las siguientes de esa clave esperan.',
                       dedupe_key=f'hyperevm_stuck_{row.pk}', dedupe_seconds=86400)
    except Exception:  # noqa: BLE001
        logger.exception('hyperevm stuck alert not sent for %s', row.pk)


def receipt(tx_hash: str):
    return rpc('eth_getTransactionReceipt', [tx_hash])


def resolve(row) -> str:
    """Move one signed/sent row toward confirmed/reverted/dropped. Never guesses: an unreadable node raises."""
    if row.status not in ('signed', 'sent'):
        return row.status
    got = receipt(row.signed_tx_hash)
    if got:
        head = int(rpc('eth_blockNumber', []), 16)
        number = int(got['blockNumber'], 16)
        if head - number < CONFIRMATIONS:
            return row.status
        status = 'confirmed' if got.get('status') == '0x1' else 'reverted'
        HyperEvmTx.objects.filter(pk=row.pk, status__in=('signed', 'sent')).update(
            status=status, block_number=number, logs=got.get('logs') or [], updated_at=timezone.now())
        row.status = status
        return status
    mined = int(rpc('eth_getTransactionCount', [row.sender, 'latest']), 16)
    if row.nonce is not None and mined > int(row.nonce) and not receipt(row.signed_tx_hash):
        HyperEvmTx.objects.filter(pk=row.pk, status__in=('signed', 'sent')).update(
            status='dropped', updated_at=timezone.now())
        row.status = 'dropped'
    return row.status
