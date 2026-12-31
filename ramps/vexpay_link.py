"""Reconcile missed direct BSC links for VEXPay and Koywe without invoking any money-moving code."""
import logging
import re
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from conversion.models import Conversion
from ramps.bsc_provider_hash import TRANSFER_TOPIC, USDT_BSC, _lock_hash
from ramps.currencies import RAW_USDT_BSC, bsc_final_currency
from ramps.models import RampTransaction
from users.models_unified import UnifiedTransactionTable

logger = logging.getLogger(__name__)
DUST = Decimal('0.000002')
WINDOW = timedelta(days=3)


def pending(*, historical=False):
    rows = RampTransaction.objects.filter(
        Q(provider='vexpay', final_amount__isnull=True)
        | Q(provider='koywe', final_currency=RAW_USDT_BSC),
        direction='on_ramp', destination='cusd_plus',
        status='COMPLETED', actor_type='user', actor_user__isnull=False,
        actor_business__isnull=True, conversion__isnull=True,
        metadata__has_key='bsc_arrival_tx_hash', metadata__bsc_arrival_source='provider_hash',
        completed_at__isnull=False,
    )
    # Only explicit single-record repairs may look beyond the live retry window.
    return rows if historical else rows.filter(completed_at__gte=timezone.now() - WINDOW)


def candidate(ramp):
    m = ramp.metadata
    wallet = ramp.actor_address.lower()
    arrival = Decimal(str(m['bsc_arrival_amount']))
    if (not re.fullmatch('0x[a-f0-9]{40}', wallet) or arrival <= DUST
            or m.get('conversion_allocation') or m.get('bsc_arrival_log_index') is None):
        return None
    if ramp.provider == 'koywe':
        from ramps.koywe_polygon import polygon

        # Koywe records the delivered gross before the separate savings mint.
        # Never replace an existing net, conflicting amount or bridged deposit.
        if (polygon(ramp) or ramp.final_currency != RAW_USDT_BSC
                or ramp.final_amount not in (None, arrival)
                or ramp.crypto_amount_actual not in (None, arrival)):
            return None
    matches = list(Conversion.objects.filter(
        status='COMPLETED', is_deleted=False, conversion_type='to_savings',
        actor_user_id=ramp.actor_user_id, actor_type='user', actor_business__isnull=True,
        actor_address__iexact=wallet, user_bsc_address__iexact=wallet,
        created_at__gte=ramp.created_at, created_at__lte=ramp.completed_at + WINDOW,
        gross_amount_exact__range=(arrival, arrival + DUST),
    )[:2])
    if len(matches) != 1:
        return None
    c = matches[0]
    if (c.source != 'external_deposit' or c.ramp_transactions.exists()
            or not c.to_amount or not 0 < c.to_amount <= c.gross_amount_exact
            or not c.net_amount_exact or not 0 <= c.net_amount_exact - c.to_amount < Decimal('0.000001')
            or not c.from_amount or not 0 <= c.gross_amount_exact - c.from_amount < Decimal('0.000001')
            or Conversion.objects.filter(to_transaction_hash__iexact=c.to_transaction_hash).exclude(pk=c.pk).exists()
            or RampTransaction.objects.filter(
                metadata__bsc_arrival_tx_hash__iexact=m['bsc_arrival_tx_hash'],
                metadata__bsc_arrival_log_index=m['bsc_arrival_log_index']).exclude(pk=ramp.pk).exists()):
        return None
    return c


def fingerprint(r, c):
    m = r.metadata
    return (r.pk, r.actor_user_id, r.actor_address.lower(), m['bsc_arrival_tx_hash'].lower(),
            m['bsc_arrival_log_index'], Decimal(str(m['bsc_arrival_amount'])),
            c.pk, c.to_transaction_hash.lower(), c.gross_amount_exact, c.to_amount, c.net_amount_exact,
            r.provider, r.final_currency, r.final_amount, r.crypto_amount_actual)


def proven(key):
    from cusd_plus.tasks import _get_logs_chunked, _rpc

    _, _, wallet, incoming, index, amount, _, sweep, gross, *_ = key
    if not all(re.fullmatch('0x[a-f0-9]{64}', h) for h in (incoming, sweep)):
        return False
    a, b = [_rpc('eth_getTransactionReceipt', [h]) for h in (incoming, sweep)]
    if any(not receipt or receipt['status'] != '0x1' or receipt['transactionHash'].lower() != h
           for receipt, h in ((a, incoming), (b, sweep))):
        return False
    lo, hi = (int(t['blockNumber'], 16) for t in (a, b))
    if not (0 < hi - lo <= 4096 and int(_rpc('eth_blockNumber', []), 16) >= hi + 64):
        return False

    owner = '0x' + wallet[2:].zfill(64)
    vault = settings.CUSD_PLUS_VAULT_ADDRESS.lower()
    vault_topic = '0x' + vault[2:].zfill(64)

    def transfers(receipt, token):
        return [log for log in receipt['logs'] if log['address'].lower() == token
                and len(log['topics']) == 3 and log['topics'][0].lower() == TRANSFER_TOPIC
                and not log.get('removed')]

    if not any(log['topics'][1:] == ['0x' + '0' * 64, owner] and int(log['data'], 16) > 0
               for log in transfers(b, vault)):
        return False

    # Both ranges include the boundary blocks. Missing history, interleaved
    # payments, split transfers or a different sweep must never be guessed.
    for receipt, topics, value, log_index in (
        (a, [TRANSFER_TOPIC, None, owner], amount, index),
        (b, [TRANSFER_TOPIC, owner], gross, None),
    ):
        logs = _get_logs_chunked(lo, hi, topics, address=USDT_BSC)
        if len(logs) != 1:
            return False
        event = logs[0]
        if (event['address'].lower() != USDT_BSC
                or not any(all(log[k] == event[k] for k in ('logIndex', 'data', 'topics', 'transactionHash'))
                    for log in transfers(receipt, USDT_BSC)) or event.get('removed')
                or event['blockHash'] != receipt['blockHash']
                or event['transactionHash'] != receipt['transactionHash']
                or int(event['data'], 16) != value * 10**18):
            return False
        if log_index is not None:
            if event['topics'][2] != owner or int(event['logIndex'], 16) != log_index:
                return False
        elif event['topics'][1:] != [owner, vault_topic]:
            return False
    return True


def reconcile(pk, *, apply=False, historical=False):
    from ramps.signals import sync_unified_transaction_from_ramp

    ramp = pending(historical=historical).filter(pk=pk).first()
    c = candidate(ramp) if ramp else None
    if not c:
        return 'unmatched'
    key = fingerprint(ramp, c)
    if not proven(key):
        return 'unproven'
    if not apply:
        return 'verified'
    # Never hold a database lock across RPC. Re-evaluate after locking.
    with transaction.atomic():
        _lock_hash(key[3])
        Conversion.objects.select_for_update().get(pk=c.pk)
        ramp = pending(historical=historical).select_for_update().filter(pk=pk).first()
        c = candidate(ramp) if ramp else None
        if not c or fingerprint(ramp, c) != key:
            return 'changed'
        previous = dict(currency=ramp.final_currency, amount=(
            format(ramp.final_amount, 'f') if ramp.final_amount is not None else None))
        ramp.conversion = c
        ramp.final_amount = c.to_amount
        ramp.final_currency = bsc_final_currency(c.conversion_type)
        ramp.metadata['conversion_allocation'] = dict(
            prior_display=previous, gross_amount=ramp.metadata['bsc_arrival_amount'],
            net_amount=format(c.to_amount, 'f'),
            conversion_id=str(c.internal_id), proof='isolated_wallet_sweep_v1',
            residual_usdt=format(c.gross_amount_exact - key[5], 'f'),
        )
        # No ramp/conversion save signals, settlement, referral or credit notifications.
        RampTransaction.objects.filter(pk=pk).update(
            conversion=c, final_amount=c.to_amount, final_currency=ramp.final_currency,
            metadata=ramp.metadata, updated_at=timezone.now())
        Conversion.objects.filter(pk=c.pk).update(source='ramp')
        mirror = sync_unified_transaction_from_ramp(ramp)
        if not mirror or mirror.deleted_at:
            raise ValueError('Cannot replace a missing or hidden history row')
        UnifiedTransactionTable.objects.filter(conversion=c, ramp_transaction__isnull=True).delete()
    return 'linked'


def retry_missed_links():
    from django.core.cache import cache

    for pk in pending().values_list('pk', flat=True):
        try:
            if cache.add(f'vex-link:{pk}', True, timeout=240):
                result = reconcile(pk, apply=True)
                if result != 'linked':
                    logger.info('BSC deposit linkage deferred: %s', result)
        except Exception as exc:
            logger.warning('BSC deposit linkage deferred (%s)', type(exc).__name__)
