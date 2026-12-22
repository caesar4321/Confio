"""
Celery side of the cUSD+ conversion ledger — everything that needs NO keys
(ORCHESTRATION.md §2): watching OUR chains for bridge arrivals, BNB gas
dusting, abandoning stale quotes. The client (user keys) drives the legs.

MONITORING PRINCIPLE (Julian, 2026-07-04): the chain is the truth. Bridge
completion is observed directly on the destination chain — a USDT Transfer
to user.bsc on BNB (Ahorrar) or the USDC arrival at user.algo that the
existing blockchain-app inbound scanner already detects (Retirar). The
Allbridge indexer API is NOT in the hot path: a vendor outage must never
fake a STUCK state while the money already landed. It remains available
as a support diagnostic for genuinely stuck rows only.
"""
import logging
import re
import threading
import time

from django.db import models
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import ROUND_DOWN, Decimal

import requests
from urllib.parse import urlencode
from celery import current_app, shared_task
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


def _usdt_amount_decimal(raw_units: int) -> Decimal:
    """Public six-decimal USDT amount for an exact 18-decimal chain value."""
    return (Decimal(int(raw_units)) / Decimal(10 ** 18)).quantize(
        Decimal('0.000001'), rounding=ROUND_DOWN)


def _mark_bridge_arrived(conv, log: dict, now) -> None:
    """Persist the exact BSC arrival that leg C will reserve and mint."""
    conv.to_amount = _usdt_amount_decimal(int(log['data'], 16))
    conv.status = 'DEST_ARRIVED'
    conv.dest_arrived_at = now
    conv.bridge_arrival_tx = log['transactionHash']
    conv.save(update_fields=[
        'to_amount', 'status', 'dest_arrived_at',
        'bridge_arrival_tx', 'updated_at',
    ])
    from .unified import sync_unified_from_cusd_plus_conversion
    sync_unified_from_cusd_plus_conversion(conv)


def _change_floor_refusal_marker(key: str, delta: int) -> bool:
    """Atomically add or consume one old-client fallback allowance.

    Django's cache API has atomic add but no portable compare-and-decrement,
    so a short cache lock protects the small counted value across workers.
    A consume that cannot acquire the lock fails closed (skip another saga).
    """
    from django.core.cache import cache

    lock_key = f'{key}:lock'
    token = f'{threading.get_ident()}:{time.time_ns()}'
    for _ in range(50):
        if cache.add(lock_key, token, 5):
            try:
                count = int(cache.get(key, 0) or 0)
                if delta > 0:
                    cache.set(key, count + 1, 300)
                    return True
                if count <= 0:
                    return False
                if count == 1:
                    cache.delete(key)
                else:
                    cache.set(key, count - 1, 300)
                return True
            finally:
                if cache.get(lock_key) == token:
                    cache.delete(lock_key)
        time.sleep(0.01)
    return delta < 0


@shared_task(name='cusd_plus.warm_gm_holdings', bind=True, ignore_result=True, max_retries=3)
def warm_gm_holdings(self, bsc_address: str, min_block: int | None = None):
    """Store the complete holdings scan right after a stock trade confirms.
    A scan served by a node still behind `min_block` (the trade's block; the
    RPC pool rotates) isn't cached (the confirm set that floor): ask again a
    moment later, when the node has caught up."""
    from .gm_holdings import complete_holdings, reads_before

    try:
        complete = complete_holdings(bsc_address)
    except Exception:  # noqa: BLE001 — a warm-up; the next read scans anyway
        logger.warning('holdings warm-up failed for %s', bsc_address, exc_info=True)
        return
    if complete is None or min_block is None:
        return
    if reads_before(complete[1], min_block):
        if self.request.retries < self.max_retries:
            raise self.retry(countdown=2)


def _dispatch_holdings_warmup(bsc_address: str, min_block: int | None = None) -> None:
    try:
        # retry=False: an unreachable broker must not stall the caller.
        warm_gm_holdings.apply_async(args=[bsc_address, min_block], retry=False)
    except Exception:  # noqa: BLE001 — optional warm-up
        logger.warning('could not queue holdings warm-up for %s', bsc_address, exc_info=True)


@shared_task(name='cusd_plus.refresh_gm_tvl')
def refresh_gm_tvl():
    """Keep the Home Ondo Stocks TVL metric warm outside request latency."""
    from .gm_tvl import refresh

    return refresh()


# RPC POOL, not a single URL (2026-07-31 incident): the public dataseed
# family stopped serving eth_getLogs entirely ('limit exceeded' on every
# range), which silently killed this scanner for weeks — cursor never set,
# zero deposit rows, zero notifications, while the beat retried twice a
# minute. No contracted provider exists, so resilience comes from breadth:
# every call rotates across public endpoints, preferring the last one that
# worked. Probed 2026-07-31: nodereal public (from the official BNB Chain
# docs) serves getLogs up to ~5k blocks; 1rpc serves it capped at 50-block
# ranges (the micro-chunk fallback); dataseed still fine for everything
# that is not getLogs.
# Public endpoints only: the keyed endpoint lives in CUSD_PLUS_BSC_RPC_URLS
# (.env.mainnet, encrypted). A key here would be public and shared.
_DEFAULT_RPC_POOL = (
    'https://bsc-dataseed.bnbchain.org',
    'https://1rpc.io/bnb',
)
# `or` NOT a getattr default: settings declares this key, so an unset env
# var makes it '' — present but empty, which a getattr default never sees.
# Falling through to an EMPTY pool would take every BSC RPC down at once.
BSC_RPC_URLS = [
    u.strip() for u in (
        getattr(settings, 'CUSD_PLUS_BSC_RPC_URLS', '') or ','.join(_DEFAULT_RPC_POOL)
    ).split(',') if u.strip()
] or list(_DEFAULT_RPC_POOL)
USDT_BSC = getattr(settings, 'CUSD_PLUS_USDT_BSC', '0x55d398326f99059fF775485246999027B3197955')
# keccak256("Transfer(address,address,uint256)")
TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'

# getLogs chunking: primary chunk fits every healthy endpoint; the micro
# chunk fits 1rpc's 50-block cap when the primaries are all down.
GETLOGS_CHUNK_BLOCKS = int(getattr(settings, 'CUSD_PLUS_BSC_GETLOGS_CHUNK', 2000))
GETLOGS_MICRO_CHUNK_BLOCKS = 50
SCAN_HEAD_MARGIN_BLOCKS = 5

# After this many consecutive fully-failed scans, log at ERROR (alerting
# picks ERROR up; WARNINGs every 30s proved invisible) and back off to
# attempting only every 10th beat so dead endpoints aren't hammered.
SCAN_FAILURE_ALERT_THRESHOLD = 10
_FAILURE_KEY = 'cusd_plus_bsc_scan_failures'


# CONNECTION REUSE (2026-08-01): a bare requests.post per call meant a fresh
# DNS + TCP + TLS handshake on EVERY rpc. One sponsored submit makes ~7 of
# them serially (getCode, getTransactionCount, eth_call, gasPrice, sponsor
# nonce, sponsor balance, sendRawTransaction), and each relayed client read
# adds another — all of it on the user's latency budget, dwarfing BSC's
# sub-second block time. Sessions are held per (thread, url): urllib3 keeps
# the keep-alive pool, and thread-local ownership sidesteps requests.Session's
# shared-mutable-state caveats under daphne's threadpool and celery alike.
_rpc_sessions = threading.local()


def _rpc_session(url):
    by_url = getattr(_rpc_sessions, 'by_url', None)
    if by_url is None:
        by_url = {}
        _rpc_sessions.by_url = by_url
    sess = by_url.get(url)
    if sess is None:
        sess = requests.Session()
        # One host per session, so the pool only ever holds that host's
        # connections. max_retries=0 ON PURPOSE: _rpc's endpoint rotation IS
        # the retry, and urllib3 retrying in here would delay the failover
        # that the 2026-07-31 incident exists to make fast.
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=4, pool_maxsize=8, max_retries=0,
        )
        sess.mount('https://', adapter)
        sess.mount('http://', adapter)
        by_url[url] = sess
    return sess


_API_KEY_IN_URL = re.compile(r'/[0-9a-fA-F]{32,}')


def _is_metered(url: str) -> bool:
    """An endpoint carrying an API key in its path (the paid one)."""
    return bool(_API_KEY_IN_URL.search(url or ''))


def _redact(text: str) -> str:
    """Logs never carry the key (an HTTP error message repeats the URL)."""
    return _API_KEY_IN_URL.sub('/KEY', text or '')


def _request_refusal(res):
    """The JSON-RPC error of a 4xx that refuses THIS request (-32602, invalid
    params), or None. publicnode answers 403 with it for more than 10
    addresses and for blocks it no longer keeps: the endpoint is healthy, so
    it must not be demoted as if it were down (12-2026: one such request a
    minute kept it benched and sent every other scan to the metered one)."""
    if not 400 <= res.status_code < 500 or res.status_code == 429:
        return None
    try:
        error = res.json().get('error')
    except Exception:  # noqa: BLE001 — not JSON-RPC: an ordinary HTTP failure
        return None
    return error if isinstance(error, dict) and error.get('code') == -32602 else None


def _rpc_single(url, method, params, timeout=15):
    res = _rpc_session(url).post(
        url,
        json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params},
        timeout=timeout,
    )
    refusal = _request_refusal(res)
    if refusal:
        raise RuntimeError(f'bsc rpc: {refusal}')
    res.raise_for_status()
    body = res.json()
    if 'error' in body:
        raise RuntimeError(f"bsc rpc: {body['error']}")
    return body['result']


# SLOW-ENDPOINT DEMOTION (2026-11-02): publicnode intermittently hangs for
# the whole read timeout or answers 403 while still leading the pool, and
# nothing pushed it down, so user requests on daphne sat 15 s per stalled
# call (a sponsored subscribe took 32 s: two of them). An endpoint that fails
# at the TRANSPORT level (timeout, connection error, HTTP 403/429/5xx) now
# goes to the back of the pool for a while. A JSON-RPC error does not (nor a
# 4xx that carries an invalid-params one, _request_refusal): the
# endpoint answered, and the error is usually about the request (a getLogs
# range past head).
_DOWN_KEY = 'cusd_plus_bsc_rpc_down:'
RPC_DEMOTE_SECONDS = 120
# While another endpoint is left to try, cheap reads give up after this long
# instead of the caller's full timeout: a healthy node answers them in well
# under a second. getLogs can be legitimately slow, and a rebroadcast of a
# raw tx that did land only turns into a confusing error, so both keep the
# caller's timeout on every attempt.
RPC_FAILOVER_TIMEOUT = 4
_FULL_TIMEOUT_METHODS = frozenset({'eth_getLogs', 'eth_sendRawTransaction'})


def _down_key(url):
    return _DOWN_KEY + _redact(url)


def _demoted_urls(urls):
    from django.core.cache import cache

    try:
        down = cache.get_many([_down_key(u) for u in urls])
    except Exception:  # noqa: BLE001 — no cache means no demotion, never no RPC
        return set()
    return {u for u in urls if down.get(_down_key(u))}


def _demote(url):
    from django.core.cache import cache

    try:
        cache.set(_down_key(url), 1, RPC_DEMOTE_SECONDS)
    except Exception:  # noqa: BLE001
        pass


def _rpc_preferred_only(method, params, timeout):
    """ONE shot at the endpoint most likely to answer — NO rotation.

    Worst case is `timeout`, not `timeout x len(BSC_RPC_URLS)`. That matters
    for latency-critical OPTIMISTIC reads (the post-broadcast peek in
    sponsor_7702): rotation exists to make a failing call eventually succeed,
    which is the opposite of what an optimistic read wants. Callers here
    always have a fallback — the client's own poll and the reconciler — so a
    slow endpoint must END the attempt, not start a 3x cascade that blocks an
    ASGI thread for 45s while claiming a 1.5s budget.

    Never use this for a call whose result is required; use _rpc.
    """
    from django.core.cache import cache

    preferred = cache.get('cusd_plus_bsc_rpc_preferred')
    demoted = _demoted_urls(BSC_RPC_URLS)
    if preferred in BSC_RPC_URLS and preferred not in demoted:
        url = preferred
    else:
        healthy = [u for u in BSC_RPC_URLS if u not in demoted]
        keyless = [u for u in healthy if not _is_metered(u)]
        url = (keyless or healthy or BSC_RPC_URLS)[0]
    try:
        return _rpc_single(url, method, params, timeout)
    except requests.RequestException:
        _demote(url)
        raise


def _rpc(method, params, timeout=15):
    """Try the pool in preference order; remember the last URL that worked
    so steady state is one request, not a failover cascade. Endpoints that
    recently failed at the transport level go last.

    Worst case for a cheap read is RPC_FAILOVER_TIMEOUT per endpoint plus
    `timeout` on the last one; for getLogs and sendRawTransaction it is
    timeout x len(pool). Use _rpc_preferred_only when a bounded wall clock
    matters more than eventually succeeding."""
    from django.core.cache import cache

    preferred = cache.get('cusd_plus_bsc_rpc_preferred')
    ordered = list(BSC_RPC_URLS)
    if preferred in ordered:
        ordered.remove(preferred)
        ordered.insert(0, preferred)
    demoted = _demoted_urls(ordered)
    if demoted:
        # While the lead is benched, a keyless endpoint takes its place; the
        # metered one still only catches what the keyless ones fail.
        healthy = [u for u in ordered if u not in demoted]
        ordered = ([u for u in healthy if not _is_metered(u)]
                   + [u for u in healthy if _is_metered(u)]
                   + [u for u in ordered if u in demoted])
    last_exc = None
    for i, url in enumerate(ordered):
        attempt_timeout = timeout
        if i < len(ordered) - 1 and method not in _FULL_TIMEOUT_METHODS:
            attempt_timeout = min(timeout, RPC_FAILOVER_TIMEOUT)
        try:
            result = _rpc_single(url, method, params, attempt_timeout)
            if url != preferred and not _is_metered(url):
                # A keyless endpoint that answered leads for a while. The
                # metered one never does: it answers the call that failed
                # over and nothing after it (NodeReal bills ~75 CU per
                # eth_getLogs, and the scans run every 30 s; sticking to it
                # for 5 minutes per publicnode hiccup spent 200k CU a day).
                cache.set('cusd_plus_bsc_rpc_preferred', url, 300)
            return result
        except Exception as exc:  # noqa: BLE001 — try the next endpoint
            last_exc = exc
            if isinstance(exc, requests.RequestException):
                _demote(url)
            logger.info('bsc rpc %s failed on %s: %s', method, _redact(url), _redact(str(exc)))
    raise RuntimeError(f'all {len(ordered)} BSC RPC endpoints failed: {_redact(str(last_exc))}')


def _get_logs_chunked(from_block: int, to_block: int, topics, address=USDT_BSC) -> list:
    """eth_getLogs over [from_block, to_block] in endpoint-friendly chunks.
    Each chunk rotates the pool; a chunk that fails everywhere is retried
    once more in 50-block micro-chunks (1rpc's cap). Raises only when a
    range is unservable by every endpoint at every granularity — the
    caller leaves the cursor untouched and rescans next beat."""
    logs: list = []
    b = from_block
    while b <= to_block:
        hi = min(b + GETLOGS_CHUNK_BLOCKS - 1, to_block)
        params = {'fromBlock': hex(b), 'toBlock': hex(hi),
                  'address': address, 'topics': topics}
        try:
            logs += _rpc('eth_getLogs', [params])
        except Exception:  # noqa: BLE001 — degrade to micro-chunks
            m = b
            while m <= hi:
                mhi = min(m + GETLOGS_MICRO_CHUNK_BLOCKS - 1, hi)
                params['fromBlock'], params['toBlock'] = hex(m), hex(mhi)
                logs += _rpc('eth_getLogs', [params])  # raises if truly dead
                m = mhi + 1
        b = hi + 1
    return logs


def _address_topic(address: str) -> str:
    return '0x' + address.lower().replace('0x', '').rjust(64, '0')


# The inbound scanners' rule: a cursor moves only past a window whose every
# log was handled or saved for retry, and only after that was written.
USDT_CURSOR_KEY = 'cusd_plus_bsc_scan_cursor'
USDT_RETRY_KEY = 'cusd_plus_bsc_scan_retry'
SCAN_LOCK_ID = 0x62736373  # pg advisory lock: one scan at a time ('bscs')
SHARE_CURSOR_KEY = 'cusd_plus_bsc_share_scan_cursor'
SHARE_RETRY_KEY = 'cusd_plus_bsc_share_scan_retry'
CUSD_RETRY_KEY = 'cusd_plus_cusd_scan_retry'
# A backlog is read this many new blocks per run: a range the public RPCs
# serve, and progress that survives a restart.
SCAN_MAX_BLOCKS_PER_RUN = 5_000
SCAN_RETRY_ALERT_EVERY = 120  # about hourly at one run per 30 s


def _log_id(log: dict) -> str:
    return f"{log.get('transactionHash')}:{log.get('logIndex')}".lower()


class _NotYet(Exception):
    """Not judgeable yet: saved for retry, and not an error."""


def _log_block(log: dict) -> int | None:
    try:
        return int(log.get('blockNumber'), 16)
    except (TypeError, ValueError):
        return None


def _log_recipient(log: dict) -> str:
    topics = log.get('topics') or []
    return ('0x' + str(topics[2])[-40:]).lower() if len(topics) > 2 else ''


def _retry_owners(retry_key: str, registered: dict) -> dict:
    """`registered`, plus whose each saved log was when it failed: a wallet
    re-enrolled since must not drop it."""
    from django.core.cache import cache

    saved = (cache.get(retry_key) or {}).values()
    return {**{_log_recipient(e['log']): e['account_id'] for e in saved if e.get('account_id')},
            **registered}


def _with_retries(retry_key: str, logs: list) -> list:
    """The window's logs after the ones saved for retry, each once."""
    from django.core.cache import cache

    pending = {i: entry['log'] for i, entry in (cache.get(retry_key) or {}).items()}
    pending.update((_log_id(log), log) for log in logs)
    return list(pending.values())


def _save_retries(retry_key: str, seen: list, failed: list, owners: dict,
                  scanned_to: int | None = None) -> None:
    """Save what this pass could not handle and drop what it did.

    Call before advancing the cursor: if this write raises, the cursor stays.
    A failing log is retried every run, however old, and holds back nothing.
    One at or below `scanned_to` was handled by an earlier run (`replay`)."""
    from django.core.cache import cache

    saved = cache.get(retry_key) or {}
    failed_ids = {_log_id(log) for log, _ in failed}
    handled = {_log_id(log) for log in seen} - failed_ids
    updated = {i: entry for i, entry in saved.items() if i not in handled}
    for log, exc in failed:
        log_id = _log_id(log)
        entry = saved.get(log_id)
        if entry is None:
            block = _log_block(log)
            entry = {'log': log, 'attempts': 0, 'account_id': owners.get(_log_recipient(log)),
                     'replay': None not in (block, scanned_to) and block <= scanned_to}
        attempts = entry['attempts'] + (exc is not None)  # waiting is no failure
        updated[log_id] = {**entry, 'attempts': attempts}
        if exc is not None and (attempts == 1 or attempts % SCAN_RETRY_ALERT_EVERY == 0):
            logger.error('%s: %s not processed (attempt %s), will retry',
                         retry_key, log_id, attempts, exc_info=exc)
    if updated != saved:
        cache.set(retry_key, updated, None)


@shared_task(name='cusd_plus.monitor_bridge_arrivals')
def monitor_bridge_arrivals():
    """BSC USDT inbound scanner — the BNB sibling of blockchain.scan_inbound_deposits.

    ONE pipeline for every USDT arrival at a user address (the Algorand
    USDC scanner's shape), with attribution hooks — not separate routes:

      - Arrival matching an in-flight to_savings conversion (>= 90% of the
        quote) -> bridge arrival: advance the saga (leg B done), dust gas.
      - Any other arrival at a REGISTERED savings address (an Account with
        bsc_address set) -> a savings Conversion row born at DEST_ARRIVED
        (source='external_deposit', or 'ramp' when a pending Koywe order
        targets the address), gas-dusted, deposit notification. The client's
        foreground resume (savingsLegC) mints it exactly like a conversion:
        "send USDT (BEP-20) to your address, it becomes savings" — the
        crypto-native onramp, no USDC-ALG detour through the thin pool.
        Ramp rows skip the notification: order comms stay with koywe_sync.

    Guard rails:
      - Arrivals under $CUSD_PLUS_MIN_EXTERNAL_DEPOSIT_USD (default $1) are
        logged, never recorded — strangers can send dust to any address and
        must not be able to spam rows or notifications.
      - A below-floor arrival at an address with an in-flight conversion is
        logged only: minting it could consume USDT that a delayed bridge
        delivery still needs. Support resolves those by hand.

    Batched eth_getLogs per address chunk (topics accept an ADDRESS ARRAY,
    so cost grows with users/800, not users) over one cursor per pass with a
    rewind margin; idempotency comes from monotonic status transitions and
    the src_tx_id dedupe on deposit rows. A cursor is saved only after its
    window is processed, so a killed run is replayed whole, however old.
    STUCK is judged by chain silence only — never by a vendor API.
    """
    from django.db import connection

    # Overlapping runs would overwrite each other's retries and cursors. A
    # session lock, not a cache key: it dies with a killed worker.
    with connection.cursor() as db:
        db.execute('SELECT pg_try_advisory_lock(%s)', [SCAN_LOCK_ID])
        if not db.fetchone()[0]:
            logger.info('BSC deposit scan already running')
            return
    try:
        _scan_inbound()
    finally:
        with connection.cursor() as db:
            db.execute('SELECT pg_advisory_unlock(%s)', [SCAN_LOCK_ID])


def _scan_inbound() -> None:
    from django.core.cache import cache
    from conversion.models import Conversion

    timeout = timedelta(minutes=getattr(settings, 'CUSD_PLUS_BRIDGE_TIMEOUT_MIN', 30))
    conversions = list(Conversion.objects.filter(
        conversion_type='to_savings',
        status__in=('SRC_COMMITTED', 'STUCK'),
        is_deleted=False,
    ).exclude(user_bsc_address='')[:500])
    # One unreadable address would fail the getLogs of every wallet's scan.
    conversions = [c for c in conversions
                   if re.fullmatch(r'0x[0-9a-fA-F]{40}', c.user_bsc_address or '')]
    conv_watch = {c.user_bsc_address.lower(): c for c in conversions}

    ramp_addrs: set[str] = set()
    try:
        from ramps.models import RampTransaction
        ramp_addrs = {a.lower() for a in RampTransaction.objects.filter(
            destination='cusd_plus',
            direction='on_ramp',
            status__in=('PENDING', 'PROCESSING', 'COMPLETED'),
            conversion__isnull=True,
        ).exclude(actor_address='').values_list('actor_address', flat=True)[:300]}
    except Exception:  # noqa: BLE001
        logger.exception('ramp watch-set union failed')

    # Backoff: after SCAN_FAILURE_ALERT_THRESHOLD consecutive dead scans,
    # attempt only every 10th beat instead of hammering dead endpoints
    # twice a minute (which worsens per-IP rate limits).
    failures = int(cache.get(_FAILURE_KEY) or 0)
    if failures >= SCAN_FAILURE_ALERT_THRESHOLD and failures % 10 != 0:
        cache.set(_FAILURE_KEY, failures + 1, None)
        return

    def _scan_failed(stage, exc):
        n = failures + 1
        cache.set(_FAILURE_KEY, n, None)
        if n >= SCAN_FAILURE_ALERT_THRESHOLD:
            logger.error(
                'BSC deposit scanner DEAD for %s consecutive runs (%s: %s) — '
                'external USDT deposits are going undetected and unnotified',
                n, stage, exc,
            )
        else:
            logger.warning('bsc %s failed: %s', stage, exc)

    try:
        # A few blocks short of the head: the public endpoints are load-
        # balanced, and a node a block behind the one that answered refuses
        # the range ('block range extends beyond current head block'). Each
        # refusal failed over to the metered endpoint. Every scan rewinds
        # far more than this, so nothing is skipped.
        latest_block = int(_rpc('eth_blockNumber', []), 16) - SCAN_HEAD_MARGIN_BLOCKS
    except Exception as exc:  # noqa: BLE001 — watcher must not die
        _scan_failed('blockNumber', exc)
        return

    rewind = int(getattr(settings, 'CUSD_PLUS_BSC_SCAN_REWIND_BLOCKS', 100))
    cursor = cache.get(USDT_CURSOR_KEY)
    if latest_block <= 0 or (cursor is not None and latest_block < int(cursor)):
        # A node behind what was scanned: nothing new, and no cursor moves back.
        _scan_failed('blockNumber', RuntimeError(f'head {latest_block} is behind cursor {cursor}'))
        return
    # Read after the head, never before: every wallet stored by the time a
    # block existed is then in the map that moves the cursors past it.
    registered = _registered_bsc_addresses()  # addr -> account_id
    watch_all = set(conv_watch) | set(registered) | ramp_addrs
    if not watch_all:
        return  # nobody to watch: no log queries
    if cursor is None:
        cursor = max(latest_block - 1200, 0)
        # Saved now: a killed cold run must not restart from a later head.
        cache.set(USDT_CURSOR_KEY, cursor, None)
    cursor = int(cursor)
    # The cUSD+ pass starts where the USDT cursor is, then keeps its own.
    cache.add(SHARE_CURSOR_KEY, cursor, None)
    to_block = min(latest_block, cursor + SCAN_MAX_BLOCKS_PER_RUN)
    from_block = max(cursor - rewind, 0)

    logs: list[dict] = []
    addrs = sorted(watch_all)
    for i in range(0, len(addrs), 800):
        try:
            logs += _get_logs_chunked(
                from_block, to_block,
                [TRANSFER_TOPIC, None,
                 [_address_topic(a) for a in addrs[i:i + 800]]],
            )
        except Exception as exc:  # noqa: BLE001
            _scan_failed('getLogs', exc)
            return  # cursor untouched — next run rescans the window
    if failures:
        logger.info('BSC deposit scanner recovered after %s failed runs', failures)
    cache.set(_FAILURE_KEY, 0, None)

    now = timezone.now()
    min_deposit = Decimal(str(getattr(settings, 'CUSD_PLUS_MIN_EXTERNAL_DEPOSIT_USD', 1)))
    arrived: dict[int, list[dict]] = {}
    owners = _retry_owners(USDT_RETRY_KEY, registered)
    system_addrs = _system_addresses()

    def handle(log):
        key = ('0x' + log['topics'][2][-40:]).lower()
        sender = ('0x' + log['topics'][1][-40:]).lower()
        raw_units = int(log['data'], 16)
        # USDT landed at a watched wallet (a bridge or refund delivery, an
        # internal send, dust, a conversion leg, a deposit): its stored
        # balance is stale whatever happens next. Idempotent, so a rescan
        # replaying the log only forces one more chain read.
        # The log's block is the floor: the scanner reads to `latest`, and a
        # display read served by a node behind it must not store the
        # pre-arrival balance right as the deposit push brings the user in.
        _mark_receipt_balances_stale(key, {'blockNumber': log.get('blockNumber')})
        from payment_accounts.activity import arrival_owned
        if arrival_owned(log['transactionHash'], key):
            return
        # An arrival is a DEPOSIT only if it came from outside Confío. This
        # pass filters on the RECIPIENT topic alone, so it used to record our
        # own outflows as inbound money: redeemToUsdt pays the cUSD+ vault's
        # USDT straight to the holder, which is how a presale buy funded from
        # savings is assembled (presale/bsc_flow._build_calls) and how any
        # savings withdrawal lands. The user got a push and a +USDT card for
        # money they were SPENDING. Skipping these also stops a redeem from
        # being mistaken for a bridge delivery and falsely completing a
        # to_savings saga, which is why the check sits above conv_watch.
        # The cUSD+ pass below has always applied this rule to shares; the
        # USDT pass never did.
        #
        # A contract of ours is skipped outright — it only ever pays as the
        # settlement leg of a flow that wrote its own row. A registered USER
        # address is skipped only when something already recorded the
        # transfer, because money moved outside the app (recovery tooling, an
        # imported wallet) is a real deposit that still needs a receipt.
        # ONE rule for both: an internal sender is skipped only when a
        # feature already recorded this exact transfer. Giving our own
        # contracts an unconditional pass was wrong — not every outflow has
        # a feature row. payroll.withdraw returns escrowed cUSD+ to the
        # business's own address with no PayrollItem behind it, as do
        # collectFees and rescueSurplus, and skipping those made real money
        # arrive with no receipt and no notification.
        if sender and (sender in system_addrs or sender in registered) \
                and _source_row_covers(log['transactionHash'], key):
            logger.info('USDT to %s from internal %s (%s) — already recorded',
                        key, sender, log['transactionHash'])
            return
        # A replay can be older than the watch sets: a transfer a ramp already
        # claimed stays that ramp's, even once linked and out of ramp_addrs.
        from ramps.models import RampTransaction
        if RampTransaction.objects.filter(
                metadata__bsc_arrival_tx_hash=log['transactionHash'].lower(),
                metadata__bsc_arrival_log_index=int(log.get('logIndex', '0x0'), 16),
                actor_address__iexact=key).exists():
            return
        block = int(log.get('blockNumber') or hex(latest_block), 16)
        # Older than any on-time run reads (a beat plus its rewind): a replay,
        # a backlog or a retry, judged as of the block's own time.
        late = block < latest_block - 2 * rewind

        def mined_at() -> int:
            return int(_rpc('eth_getBlockByNumber', [hex(block), False])['timestamp'], 16)

        conv = conv_watch.get(key)
        if conv is not None:
            if Conversion.objects.filter(
                    user_bsc_address__iexact=key, bridge_arrival_tx=log['transactionHash'],
                    is_deleted=False).exclude(pk=conv.pk).exists():
                return  # an earlier saga's delivery, replayed
            # Late, judge as an on-time scan would have: money that landed
            # before this saga was committed is a deposit, not its delivery.
            if conv.src_committed_at and late:
                mined = mined_at()
                if mined < conv.src_committed_at.timestamp():
                    # Another saga at this address may already have been waiting.
                    conv = next((c for c in reversed(conversions)
                                 if c.user_bsc_address.lower() == key and c.src_committed_at
                                 and c.src_committed_at.timestamp() <= mined), None)
        if conv is not None:
            floor_units = int(float(conv.to_amount) * 0.9 * 1e18)
            if raw_units >= floor_units:
                arrived.setdefault(conv.pk, []).append(log)
            else:
                logger.info(
                    'below-floor USDT arrival at conversion address %s (%s) — left for support',
                    key, log['transactionHash'],
                )
            return
        account_id = owners.get(key)
        if account_id is None:
            logger.info(
                'USDT arrival at unregistered watched address %s (%s)',
                key, log['transactionHash'],
            )
            return
        amount_usd = (Decimal(raw_units) / Decimal(10 ** 18)).quantize(
            Decimal('0.000001'), rounding=ROUND_DOWN)
        if amount_usd < min_deposit:
            logger.info(
                'dust USDT arrival at %s (%s USDT, %s) — below deposit minimum',
                key, amount_usd, log['transactionHash'],
            )
            return
        source = 'external_deposit'
        if key in ramp_addrs:
            # A failure raises, and the log is retried: guessing "deposit"
            # here would file a ramp's delivery under a stranger's.
            from ramps.signals import attribute_bsc_ramp_arrival
            matched_ramp = attribute_bsc_ramp_arrival(
                actor_address=key,
                amount=amount_usd,
                tx_hash=log['transactionHash'],
                log_index=int(log.get('logIndex', '0x0'), 16),
                sender_address=sender,
                mined_at=datetime.fromtimestamp(mined_at(), tz=dt_timezone.utc) if late else None,
            )
            if matched_ramp is not None:
                source = 'ramp'
        recorded = _record_inbound_deposit(
            account_id=account_id,
            to_addr=key,
            amount_usd=amount_usd,
            tx_ref=f"{log['transactionHash']}:{int(log.get('logIndex', '0x0'), 16)}",
            tx_hash=log['transactionHash'],
            source=source,
            now=now,
            from_addr='0x' + log['topics'][1][-40:],
        )
        if recorded is False:
            raise RuntimeError('deposit receipt not written')

    logs = _with_retries(USDT_RETRY_KEY, logs)
    failed: list[tuple[dict, Exception | None]] = []
    for log in logs:
        try:
            handle(log)
        except Exception as exc:  # noqa: BLE001 — one log must not stall the rest
            failed.append((log, exc))

    caught_up = to_block == latest_block
    unresolved = {_log_recipient(log) for log, _ in failed}
    for conv in conversions:
        addr = conv.user_bsc_address.lower()
        candidates = arrived.get(conv.pk)
        if candidates and addr in unresolved:
            # One of its transfers is unreadable so far, maybe the delivery.
            failed.extend((each, None) for each in candidates)
            continue
        if candidates:
            # Nearest the quote, then earliest: position in the list says
            # nothing once retries and backlogs are read together.
            quote = int(Decimal(str(conv.to_amount)) * 10 ** 18)
            log = min(candidates, key=lambda each: (
                abs(int(each['data'], 16) - quote),
                int(each.get('blockNumber') or '0x0', 16), int(each.get('logIndex') or '0x0', 16)))
            others = [each for each in candidates if each is not log]
            # The quote was only a pre-bridge estimate. From this point on,
            # to_amount is the exact six-decimal USDT amount observed on BSC;
            # leg C and its reservation must never try to mint the larger
            # source-side amount or a stale quote.
            try:
                _mark_bridge_arrived(conv, log, now)
            except Exception as exc:  # noqa: BLE001
                failed.extend((each, exc) for each in candidates)
                continue
            # One transfer completes one saga. The next run reads the rest
            # against a fresh watch set: another saga's, or a deposit.
            failed.extend((each, None) for each in others)
            logger.info(
                'conversion %s: USDT arrived on BNB (%s)',
                conv.internal_id, log['transactionHash'],
            )
            # TODO(cusd+): websocket event + push nudge if the app is closed.
        elif (
            # Silence is proven only at the head, with no arrival left to retry.
            caught_up
            and conv_watch[addr] is conv
            and addr not in unresolved
            and conv.status == 'SRC_COMMITTED'
            and conv.src_committed_at
            and now - conv.src_committed_at > timeout
        ):
            conv.status = 'STUCK'
            try:
                conv.save(update_fields=['status', 'updated_at'])
            except Exception:  # noqa: BLE001 — judged again next run
                logger.exception('could not mark conversion %s STUCK', conv.internal_id)
                continue
            logger.error(
                'conversion %s STUCK: no USDT arrival on BNB after %s (src tx %s). '
                'Support diagnostic: allbridge_diagnose("%s")',
                conv.internal_id, timeout, conv.from_transaction_hash, conv.internal_id,
            )
    _save_retries(USDT_RETRY_KEY, logs, failed, owners)
    cache.set(USDT_CURSOR_KEY, to_block, None)

    # ── cUSD+ (vault share) inbound pass (Phase 2) ──────────────────────
    # External cUSD+ receives (another wallet sends shares directly) get a
    # ledger row + push. Internal sends are EXCLUDED here — the send
    # confirm task records both sides — by skipping logs whose sender is
    # also a registered address. Mints (from = 0x0) never match a
    # registered `from`, and redeems burn (to = 0x0) so they never match a
    # registered `to`. Failures here must never disturb the USDT pipeline.
    # cUSD first: a wrap's mint below is owned only once this pass is past it.
    try:
        _scan_cusd_arrivals(registered, latest_block, min_deposit, rewind)
    except Exception:  # noqa: BLE001
        logger.exception('cUSD inbound scan failed (USDT pipeline unaffected)')
    try:
        # Its own cursor: a failure here must not inherit the USDT pass's progress.
        share_cursor = int(cache.get(SHARE_CURSOR_KEY))
        share_to = min(latest_block, share_cursor + SCAN_MAX_BLOCKS_PER_RUN)
        wraps_upto = cache.get(CUSD_CURSOR_KEY) if getattr(settings, 'CUSD_VAULT_ADDRESS', '') else None
        if share_cursor <= latest_block and _scan_cusd_plus_arrivals(
                registered, max(share_cursor - rewind, 0), share_to, min_deposit, wraps_upto):
            cache.set(SHARE_CURSOR_KEY, share_to, None)
    except Exception:  # noqa: BLE001
        logger.exception('cUSD+ inbound scan failed (USDT pipeline unaffected)')


def _scan_cusd_plus_arrivals(registered: dict, from_block: int, latest_block: int,
                             min_deposit, wraps_upto: int | None = None) -> bool:
    """True once every log in the window is handled or saved for retry.

    `wraps_upto`: how far the cUSD pass got. A wrap past it waits, since what
    it converted may be a deposit that pass is about to record."""
    from users.number_format import format_usd
    from decimal import ROUND_DOWN as _RD

    from . import vault as cp_vault

    vault_addr = (getattr(settings, 'CUSD_PLUS_VAULT_ADDRESS', '') or '').lower()
    if not vault_addr or not registered:
        return False

    logs: list[dict] = []
    addrs = sorted(registered)
    for i in range(0, len(addrs), 800):
        logs += _get_logs_chunked(
            from_block, latest_block,
            [TRANSFER_TOPIC, None,
             [_address_topic(a) for a in addrs[i:i + 800]]],
            address=vault_addr,
        )
    logs = _with_retries(SHARE_RETRY_KEY, logs)
    owners = _retry_owners(SHARE_RETRY_KEY, registered)
    if not logs:
        return True

    pps_wad = cp_vault.p_plus_wad()

    def _mint_already_recorded(tx_hash: str, holder: str) -> bool:
        """Does a durable conversion already own THIS mint?

        Hash-scoped and holder-scoped on purpose. record_savings_mint also
        falls back to "any in-flight to_savings saga for this address", which
        is right for ITS job (don't double-write; the saga row survives either
        way) and wrong for ours: CREATED lasts 24h and STUCK can sit
        indefinitely, while this scan only rewinds 100 blocks, so an unrelated
        saga would suppress a genuinely unowned mint long enough for the log to
        age out — erasing the only record that money ever arrived.

        The two failure modes are not symmetric. Guessing "not owned" costs a
        duplicate feed row for a bridge mint whose hash the client has not yet
        written. Guessing "owned" costs the history outright. Prefer the
        duplicate."""
        from conversion.models import Conversion
        try:
            return Conversion.objects.filter(
                conversion_type='to_savings', to_transaction_hash=tx_hash,
                user_bsc_address__iexact=holder, is_deleted=False,
            ).exists()
        except Exception:  # noqa: BLE001 — never drop a mint on a lookup error
            logger.exception('mint ownership check failed for %s', tx_hash)
            return False

    system_addrs = _system_addresses()

    def handle(log):
        sender = ('0x' + log['topics'][1][-40:]).lower()
        # Skip a transfer only when a feature already recorded it. This pass
        # used to exclude REGISTERED senders alone, and no contract of ours
        # is registered — so the payroll vault's share transfer to an
        # employee produced a second "Depósito recibido" row and push on top
        # of the payroll row, the dedupe keys never meeting
        # (cp:<hash>:<logIndex> here vs payroll_item there). Excluding our
        # contracts outright was the opposite error: payroll.withdraw returns
        # escrow to the business with no row behind it, and that money then
        # vanished from the ledger. Ownership, not the address, is the test.
        key = ('0x' + log['topics'][2][-40:]).lower()
        if (sender in system_addrs or sender in registered or sender == '0x' + '0' * 40) \
                and _source_row_covers(log['transactionHash'], key):
            return  # already recorded by whichever feature moved it
        account_id = owners.get(key)
        if account_id is None:
            return
        is_mint = sender == '0x' + '0' * 40
        if is_mint and _mint_already_recorded(log['transactionHash'], key):
            # A MINT, not a deposit. The topic filter wildcards the sender, so
            # every savings mint (Transfer 0x0 -> holder) lands here and the
            # zero address is never "registered" — opening a second, phantom
            # external-deposit row beside the to_savings conversion that
            # already records it.
            #
            # Only skip when that conversion actually EXISTS. record_savings_mint
            # is best-effort and swallows its own write failures, and
            # depositAndMint mints with no repo-side hook at all, so an
            # unowned mint has no other app-visible record — dropping it here
            # would erase the only history of that money. Keep the row for
            # those; it just isn't an external wallet deposit (below).
            return
        shares = int(log['data'], 16)
        amount_usd = (Decimal(shares) * Decimal(pps_wad) / Decimal(10 ** 36)).quantize(
            Decimal('0.000001'), rounding=_RD)
        if is_mint and _is_wrap(log['transactionHash'], key):
            wrap_block = int(log.get('blockNumber', '0x0'), 16)
            if _wrap_must_wait(key, wrap_block, wraps_upto):
                raise _NotYet
            owned = _wrap_owned(log['transactionHash'], key, wrap_block)
            _note_cusd_clean(key)
            if owned:
                return  # the member's own cUSD, already in history, wrapped
        if amount_usd < min_deposit:
            return  # dust — strangers must not spam rows/notifications
        # Externally-originated cUSD+ arriving at a registered address is a
        # RECEIVE with an external sender — that is exactly what a
        # SendTransaction models, and writing one gives this deposit the same
        # unified row, detail screen and comprobante every other receipt has.
        # Idempotency key carries the log identity so a rescan can't double it.
        from send.models import SendTransaction
        from users.models import Account
        # idempotency_key is a varchar(64), and the whole key must FIT — the
        # original 'scan_cusdp:' + full 66-char 0x-hash + ':' + index was 79,
        # so every insert here raised DataError and no external cUSD+ arrival
        # was ever recorded. Budget it explicitly: 3 ('cp:') + 48 hex + 1 +
        # index digits = 57 even for an absurd 5-digit log index. 48 hex is
        # 192 bits, still collision-impossible.
        _log_index = int(log.get('logIndex', '0x0'), 16)
        reference = f"cp:{log['transactionHash'][2:50]}:{_log_index}"
        account = Account.objects.filter(id=account_id).select_related(
            'user', 'business').first()
        if account is None:
            return
        # transaction_hash is unique (soft-deleted rows included): a transfer
        # sharing one can't have its own row, and retrying wouldn't change it.
        holders = list(SendTransaction.all_objects.filter(
            models.Q(idempotency_key=reference)
            | models.Q(transaction_hash=log['transactionHash'])
        ).values_list('idempotency_key', flat=True))
        if holders:
            if reference not in holders:
                logger.warning('cUSD+ arrival %s gets no row: its hash is held by another', reference)
            return
        arrival_row, created = SendTransaction.objects.get_or_create(
            idempotency_key=reference,
            defaults={
                'recipient_user': account.user,
                'recipient_business': account.business,
                'recipient_type': 'business' if account.business_id else 'user',
                'recipient_display_name': (
                    account.business.name if account.business_id
                    else (account.user.get_full_name() or account.user.username or '')
                ),
                'recipient_address': key,
                # No Confío row on the sending side: the money came from
                # outside, so the sender is the raw address and nothing else.
                # An unowned MINT is the exception — 0x000…000 is not a wallet
                # anyone sent from, so store no address rather than a fake one.
                'sender_type': 'external',
                'sender_display_name': 'Ahorro acreditado' if is_mint else '',
                'sender_address': '' if is_mint else sender,
                'amount': amount_usd,
                'token_type': 'CUSD_PLUS',
                'status': 'CONFIRMED',
                'transaction_hash': log['transactionHash'],
                'memo': '',
            },
        )
        if not created:
            return  # rescan window replay
        try:
            cp_vault.invalidate_position(key)
        except Exception:  # noqa: BLE001 — stale briefly; the push still goes
            logger.warning('could not invalidate position for %s', key, exc_info=True)
        try:
            from users.models import Account
            from notifications import utils as notif_utils
            from notifications.models import NotificationType as NotifType
            account = Account.objects.filter(id=account_id).select_related(
                'user', 'business').first()
            if account and account.user_id:
                notif_utils.create_notification(
                    user=account.user,
                    account=account,
                    business=account.business if account.account_type == 'business' else None,
                    notification_type=NotifType.SEND_RECEIVED,
                    title='Depósito recibido',
                    message=f'Recibiste {format_usd(amount_usd, account.user)} en tu Confío Dollar+.',
                    data={
                        'transaction_type': 'deposit',
                        'currency': 'CUSD_PLUS',
                        'network': 'BSC',
                        'amount': str(amount_usd),
                        'tx_hash': log['transactionHash'],
                        # The sending wallet has no Confío identity: without
                        # its address the detail screen has nothing to show
                        # for the counterparty. A mint has no sending wallet
                        # at all, so it is not an external deposit — name it
                        # instead, or the detail screen falls back to calling
                        # a credit to the user's own savings a wallet stranger.
                        'is_external_address': not is_mint,
                        **({'sender_name': 'Ahorro acreditado'} if is_mint
                           else {'sender_address': sender}),
                        'recipient_address': key,
                        # Without these the row is unreachable: tapping a bare
                        # SEND_RECEIVED navigates nowhere.
                        'internal_id': str(arrival_row.internal_id),
                        'transaction_id': str(arrival_row.internal_id),
                    },
                    related_object_type='SendTransaction',
                    related_object_id=str(arrival_row.internal_id),
                    action_url=f'confio://transaction/{arrival_row.internal_id}',
                )
        except Exception:  # noqa: BLE001 — comms failure must not lose the row
            logger.exception('cUSD+ receive notification failed for %s', reference)

    failed: list[tuple[dict, Exception | None]] = []
    for log in logs:
        try:
            handle(log)
        except _NotYet:
            failed.append((log, None))
        except Exception as exc:  # noqa: BLE001 — one log must not stall the rest
            failed.append((log, exc))
    _save_retries(SHARE_RETRY_KEY, logs, failed, owners)
    return True


CUSD_EPOCH_KEY = 'cusd_plus_cusd_epoch'
CUSD_CURSOR_KEY = 'cusd_plus_cusd_scan_cursor'
CUSD_CLEAN_KEY = 'cusd_plus_cusd_clean:{}'
CUSD_CLEAN_SPANS = 5


def _wrap_owned(tx_hash: str, holder: str, wrap_block: int) -> bool:
    """Is this mint the holder wrapping cUSD that is already in history?

    The app wraps an eligible holder's cUSD into cUSD+ (wrap_cusd). The cUSD
    pass records every cUSD that reaches a member from outside Confío; any
    other cUSD came from a Confío flow with its own record (a Comprar
    payout, a send, a conversion). So once a holder's cUSD balance was seen
    at zero, with the pass running without a gap since (one epoch) and past
    this wrap, everything the wrap converted is already in history: its mint
    is no deposit and no push. Otherwise (a member's first wrap since, a
    pass that fell behind) the mint stays the record it has always been."""
    from django.core.cache import cache

    from blockchain.models import SponsoredBatch

    try:
        holder = (holder or '').lower()
        epoch = cache.get(CUSD_EPOCH_KEY)
        clean = cache.get(CUSD_CLEAN_KEY.format(holder))
        cursor = cache.get(CUSD_CURSOR_KEY)
        if not epoch or not clean or cursor is None:
            return False
        if clean.get('epoch') != epoch.get('id') or wrap_block > int(cursor):
            return False
        # Inside a clean span: after a zero balance, before any arrival the
        # pass could not record. Spans are kept, so a rescan answers the same.
        if not any(start < wrap_block and (end is None or wrap_block < end)
                   for start, end in clean.get('spans') or []):
            return False
        return SponsoredBatch.objects.filter(
            kind='wrap_cusd', tx_hash__iexact=tx_hash, user_bsc_address__iexact=holder).exists()
    except Exception:  # noqa: BLE001 — never drop a mint on a lookup error
        logger.exception('wrap ownership check failed for %s', tx_hash)
        return False


def _wrap_must_wait(holder: str, wrap_block: int, wraps_upto: int | None) -> bool:
    """Could cUSD this wrap converted still get its own row?"""
    from django.core.cache import cache

    if wraps_upto is not None and wrap_block > int(wraps_upto):
        return True
    # An arrival up to the wrap waiting for its retry. (One that failed only
    # on a replay already has its row.)
    return any(not entry.get('replay') and _log_recipient(entry['log']) == holder
               and (_log_block(entry['log']) or 0) <= wrap_block
               for entry in (cache.get(CUSD_RETRY_KEY) or {}).values())


def _is_wrap(tx_hash: str, holder: str) -> bool:
    from blockchain.models import SponsoredBatch

    try:
        return SponsoredBatch.objects.filter(
            kind='wrap_cusd', tx_hash__iexact=tx_hash, user_bsc_address__iexact=holder).exists()
    except Exception:  # noqa: BLE001
        logger.exception('wrap lookup failed for %s', tx_hash)
        return False


def _close_cusd_clean(holder: str, block: int) -> None:
    """An arrival at `block` the pass could not record: the holder's open
    clean span ends there (earlier wraps stay owned)."""
    from django.core.cache import cache

    key = CUSD_CLEAN_KEY.format((holder or '').lower())
    mark = cache.get(key)
    if not mark or not mark.get('spans'):
        return
    start, end = mark['spans'][-1]
    if start < block and (end is None or block < end):
        mark['spans'][-1] = [start, block]
        cache.set(key, mark, None)


def _note_cusd_clean(holder: str) -> None:
    """After a wrap: if the holder's cUSD is now zero, every later cUSD of
    theirs is recorded (this epoch), so their next wrap is owned."""
    from django.core.cache import cache

    try:
        holder = (holder or '').lower()
        epoch = cache.get(CUSD_EPOCH_KEY)
        cusd = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
        if not epoch or not cusd:
            return
        block = int(_rpc('eth_blockNumber', []), 16)
        if block < int(epoch['from']):
            return
        data = '0x70a08231' + holder.replace('0x', '').rjust(64, '0')
        balance = int(_rpc('eth_call', [{'to': cusd, 'data': data}, hex(block)]) or '0x0', 16)
        if balance == 0:
            # A zero opens a clean span, unless one is already open: moving
            # its start would disown a wrap already skipped, and a rescan
            # would then record it twice.
            key = CUSD_CLEAN_KEY.format(holder)
            mark = cache.get(key)
            if not mark or mark.get('epoch') != epoch['id']:
                mark = {'epoch': epoch['id'], 'spans': []}
            spans = mark['spans']
            if not spans or spans[-1][1] is not None:
                spans.append([block, None])
                mark['spans'] = spans[-CUSD_CLEAN_SPANS:]
                cache.set(key, mark, None)
    except Exception:  # noqa: BLE001 — only means the next wrap keeps its row
        logger.exception('cUSD clean check failed for %s', holder)


def _scan_cusd_arrivals(registered: dict, latest_block: int, min_deposit, rewind: int) -> None:
    """Universal cUSD from outside Confío: a row and a push, like USDT.

    Nothing recorded these before, so cUSD a stranger sent had no history
    until a wrap's mint stood in for it (which made every wrap of a Comprar
    payout or a received send look like a second deposit). Skipped: mints
    and our own contracts (conversions, vault legs), Comprar's escrow (each
    payout and refund has its order row), and any transfer a feature already
    recorded."""
    import uuid

    from django.core.cache import cache

    from blockchain.models import SponsoredBatch
    from send.models import SendTransaction
    from users.models import Account
    from users.number_format import format_usd

    cusd = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
    if not cusd or not registered:
        return
    # Its own cursor, advanced only once a window is fully processed: a
    # failed pass rescans, and one far behind catches up without skipping.
    # A gap it can't know (first run, cache loss) starts a new epoch, which
    # voids every holder's clean mark.
    cursor = cache.get(CUSD_CURSOR_KEY)
    scanned_to = None if cursor is None else int(cursor)
    if scanned_to is not None and latest_block < scanned_to:
        return
    if cursor is None:
        from_block = max(latest_block - rewind, 0)
        cache.set(CUSD_EPOCH_KEY, {'id': uuid.uuid4().hex, 'from': from_block}, None)
        cache.set(CUSD_CURSOR_KEY, from_block, None)
        to_block = latest_block
    else:
        from_block = max(int(cursor) - rewind, 0)
        to_block = min(latest_block, int(cursor) + SCAN_MAX_BLOCKS_PER_RUN)
        if not cache.get(CUSD_EPOCH_KEY):
            cache.set(CUSD_EPOCH_KEY, {'id': uuid.uuid4().hex, 'from': from_block}, None)
    logs: list[dict] = []
    addrs = sorted(registered)
    for i in range(0, len(addrs), 800):
        logs += _get_logs_chunked(
            from_block, to_block,
            [TRANSFER_TOPIC, None, [_address_topic(a) for a in addrs[i:i + 800]]],
            address=cusd,
        )
    logs = _with_retries(CUSD_RETRY_KEY, logs)
    owners = _retry_owners(CUSD_RETRY_KEY, registered)
    internal = _system_addresses() | {'0x' + '0' * 40}
    escrow = (getattr(settings, 'MARKETPLACE_ESCROW_ADDRESS', '') or '').lower()
    if escrow:
        internal.add(escrow)
    # One row per transaction and holder (transaction_hash is unique): the
    # transfers a stranger's transaction sends one member are summed.
    arrivals: dict[tuple, dict] = {}
    failed: list[tuple[dict, Exception | None]] = []

    def collect(log):
        sender = ('0x' + log['topics'][1][-40:]).lower()
        key = ('0x' + log['topics'][2][-40:]).lower()
        # A Confío member's wallet sends only through the app's flows, each
        # writing its own row (whose hash may not be saved yet when the
        # transfer is mined), so it is never an outside deposit.
        if owners.get(key) is None or sender in internal or sender in registered:
            return
        units, block = int(log['data'], 16), int(log.get('blockNumber', '0x0'), 16)
        group = arrivals.setdefault((log['transactionHash'].lower(), key),
                                    {'sender': sender, 'units': 0, 'block': block, 'logs': []})
        group['units'] += units
        group['logs'].append(log)

    def record(tx_hash, key, group):
        sender, account_id = group['sender'], owners[key]
        if _source_row_covers(tx_hash, key):
            return  # recorded: by a feature, or by this pass on a rewound run
        if SponsoredBatch.objects.filter(tx_hash__iexact=tx_hash).exists():
            return  # a Confío flow's own batch: it records what it moves
        amount_usd = (Decimal(group['units']) / Decimal(10 ** 18)).quantize(
            Decimal('0.000001'), rounding=ROUND_DOWN)
        # No row for this one: dust (strangers must not spam rows), or a hash
        # another recipient's row already holds (it is unique). The holder's
        # cUSD is then no longer all in history, so their next wrap keeps its
        # mint row as the record.
        if amount_usd < min_deposit or SendTransaction.all_objects.filter(
                transaction_hash__iexact=tx_hash).exists():
            _close_cusd_clean(key, group['block'])
            return
        account = Account.objects.filter(id=account_id).select_related('user', 'business').first()
        if account is None:
            return
        reference = f"cu:{tx_hash[2:58]}"
        row, created = SendTransaction.objects.get_or_create(
            idempotency_key=reference,
            defaults={
                'recipient_user': account.user,
                'recipient_business': account.business,
                'recipient_type': 'business' if account.business_id else 'user',
                'recipient_display_name': (
                    account.business.name if account.business_id
                    else (account.user.get_full_name() or account.user.username or '')
                ),
                'recipient_address': key,
                'sender_type': 'external',
                'sender_display_name': '',
                'sender_address': sender,
                'amount': amount_usd,
                'token_type': 'CUSD_BSC',
                'status': 'CONFIRMED',
                'transaction_hash': tx_hash,
                'memo': '',
            },
        )
        if not created or not account.user_id:
            return
        try:
            from notifications import utils as notif_utils
            from notifications.models import NotificationType as NotifType

            notif_utils.create_notification(
                user=account.user,
                account=account,
                business=account.business if account.account_type == 'business' else None,
                notification_type=NotifType.SEND_RECEIVED,
                title='Depósito recibido',
                message=f'Recibiste {format_usd(amount_usd, account.user)} en tu Confío Dollar.',
                data={
                    'transaction_type': 'deposit',
                    'currency': 'CUSD_BSC',
                    'network': 'BSC',
                    'amount': str(amount_usd),
                    'tx_hash': tx_hash,
                    'is_external_address': True,
                    'sender_address': sender,
                    'recipient_address': key,
                    'internal_id': str(row.internal_id),
                    'transaction_id': str(row.internal_id),
                },
                related_object_type='SendTransaction',
                related_object_id=str(row.internal_id),
                action_url=f'confio://transaction/{row.internal_id}',
            )
        except Exception:  # noqa: BLE001 — comms failure must not lose the row
            logger.exception('cUSD receive notification failed for %s', reference)

    unread: dict[str, Exception] = {}
    for log in logs:
        try:
            collect(log)
        except Exception as exc:  # noqa: BLE001 — one log must not stall the rest
            failed.append((log, exc))
            unread[str(log.get('transactionHash')).lower()] = exc
    for (tx_hash, key), group in arrivals.items():
        try:
            if tx_hash in unread:
                raise unread[tx_hash]  # one row per group: never record part of one
            record(tx_hash, key, group)
        except Exception as exc:  # noqa: BLE001
            # The clean span stays: a later wrap waits for the retry instead.
            failed.extend((each, exc) for each in group['logs'])
    _save_retries(CUSD_RETRY_KEY, logs, failed, owners, scanned_to)
    cache.set(CUSD_CURSOR_KEY, to_block, None)


def _system_addresses() -> set:
    """Our own contracts — every address that pays users as part of a flow
    that already writes its own ledger row.

    A transfer OUT of one of these is never an inbound deposit: it is the
    settlement leg of something the user already did. The payroll vault pays
    an employee (payroll row + notification exist), the presale vault and the
    cUSD+ vault pay a buyer mid-batch, the invite escrow and reward vault
    release claimed funds. The scanners used to skip only REGISTERED senders,
    which no contract is, so each of these produced a duplicate "Depósito
    recibido" on top of the real record.
    """
    names = (
        'CUSD_VAULT_ADDRESS',
        'CUSD_PLUS_VAULT_ADDRESS',
        'BSC_PRESALE_VAULT_ADDRESS',
        'BSC_PAYROLL_VAULT_ADDRESS',
        'BSC_PAY_CONTRACT_ADDRESS',
        'BSC_REWARD_VAULT_ADDRESS',
        'BSC_VESTING_VAULT_ADDRESS',
        'BSC_INVITE_ESCROW_ADDRESS',
        'CUSD_PLUS_STOCK_ROUTER_ADDRESS',
    )
    out = set()
    for n in names:
        v = (getattr(settings, n, '') or '').strip().lower()
        if v.startswith('0x') and len(v) == 42:
            out.add(v)
    return out


def _source_row_covers(tx_hash: str, recipient: str) -> bool:
    """Does a feature already own THIS transfer — same tx AND same recipient?

    Two things this must get right, both learned the hard way:

    The hash alone is not enough. One 7702 batch carries several transfers
    under a single hash, so matching on the hash lets a row written for
    recipient A suppress the record for recipient B — B receives real money
    and gets no ledger line. Scope by recipient.

    And the feature models must be asked directly, not just SendTransaction
    and the unified table. A presale purchase and a payroll item both record
    their hash at BROADCAST, while their unified row only receives it when
    the confirmer runs seconds later — so in that window the settlement leg
    looks unowned and would be recorded as an inbound deposit.
    """
    if not tx_hash:
        return False
    r = (recipient or '').lower()
    if not r:
        return False
    from send.models import SendTransaction
    from users.models_unified import UnifiedTransactionTable
    if SendTransaction.all_objects.filter(
            transaction_hash__iexact=tx_hash, recipient_address__iexact=r).exists():
        return True
    if UnifiedTransactionTable.objects.filter(
            transaction_hash__iexact=tx_hash, to_address__iexact=r).exists():
        return True
    try:
        # An invite claim: the escrow pays the claimer under the claim's own
        # hash, recorded on the invite (claimed_txid) from broadcast on. Its
        # ledger line is the inviter's send, which names the claimer once it
        # settles (send/invite_tasks.py), never an "external deposit".
        from send.models import PhoneInvite
        from users.models import Account
        claimer_ids = PhoneInvite.objects.filter(
            rail='bsc', claimed_txid__iexact=tx_hash, claimed_by__isnull=False,
        ).values_list('claimed_by_id', flat=True)
        if claimer_ids and Account.objects.filter(
                user_id__in=list(claimer_ids), bsc_address__iexact=r).exists():
            return True
    except Exception:  # noqa: BLE001
        logger.exception('invite claim ownership check failed for %s', tx_hash)
    try:
        from presale.models import PresalePurchase
        if PresalePurchase.objects.filter(
                transaction_hash__iexact=tx_hash, from_address__iexact=r).exists():
            return True
    except Exception:  # noqa: BLE001 — a scanner must not die on a lookup
        logger.exception('presale ownership check failed for %s', tx_hash)
    try:
        # A payment's own conversion leg pays the PAYER, and its unified row
        # names the MERCHANT as recipient — so nothing matched and the payer's
        # redeem was booked as an inbound deposit. Match either side of the
        # payment.
        from payments.models import PaymentTransaction
        if PaymentTransaction.objects.filter(
                transaction_hash__iexact=tx_hash).filter(
                models.Q(payer_address__iexact=r) | models.Q(merchant_address__iexact=r)
        ).exists():
            return True
    except Exception:  # noqa: BLE001
        logger.exception('payment ownership check failed for %s', tx_hash)
    try:
        from payroll.models import PayrollItem
        # recipient_address is the snapshot taken at broadcast. Resolving
        # through recipient_account.bsc_address would read the account's
        # CURRENT address, so changing it would break ownership for every
        # past payout and resurrect them as external deposits.
        if PayrollItem.objects.filter(
                transaction_hash__iexact=tx_hash,
                recipient_address__iexact=r).exists():
            return True
    except Exception:  # noqa: BLE001
        logger.exception('payroll ownership check failed for %s', tx_hash)
    try:
        # SponsoredBatch commits before broadcast. Bridge.source_tx_hash may
        # still be empty when the scanner sees the batch's cUSD redemption;
        # claim that internal leg before a misleading deposit push is sent.
        from blockchain.models import SponsoredBatch
        if SponsoredBatch.objects.filter(
                tx_hash__iexact=tx_hash,
                kind__in=('stock_buy', 'stock_sell', 'crypto_buy', 'crypto_sell', 'payment_bridge',
                          'perps_open', 'perps_return'),
                user_bsc_address__iexact=r,
                status__in=('signed', 'sent', 'confirmed')).exists():
            return True
    except Exception:  # noqa: BLE001
        logger.exception('sponsored settlement ownership check failed for %s', tx_hash)
    try:
        from payment_accounts.models import PaymentBridgeTransfer
        if PaymentBridgeTransfer.objects.filter(
                source_tx_hash__iexact=tx_hash,
                quote__source_address__iexact=r,
                quote__source_token_id='BSC:USDT',
                funding_mode='wallet').exists():
            return True
    except Exception:  # noqa: BLE001
        logger.exception('payment bridge ownership check failed for %s', tx_hash)
    return False


def repair_payment_bridge_deposit(transfer, receipt):
    """Correct a scanner receipt for an on-chain internal cUSD redemption.

    Called only after bridge funding is verified. Keep the source/mirror as
    soft-deleted audit records, and correct (never resend) the old notification.
    """
    from django.db import transaction
    from payment_accounts.bridge_chain import received_units
    from send.models import SendTransaction
    from users.models_unified import UnifiedTransactionTable
    from notifications.models import Notification, NotificationType

    q = transfer.quote
    vault = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
    if transfer.funding_mode != 'wallet' or q.source_token_id != 'BSC:USDT' or not vault:
        return
    units = received_units(receipt, 'BSC:USDT', q.source_address, sender=vault)
    if not 0 < units <= int(q.amount_units):
        return
    amount = (Decimal(units) / Decimal(10**18)).quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
    with transaction.atomic():
        rows = SendTransaction.all_objects.select_for_update().filter(
            transaction_hash__iexact=transfer.source_tx_hash,
            sender_type='external', sender_address__iexact=vault,
            recipient_address__iexact=q.source_address, token_type='USDT', amount=amount)
        ids = list(rows.values_list('pk', flat=True))
        if not ids:
            return
        now = timezone.now()
        UnifiedTransactionTable.objects.filter(send_transaction_id__in=ids,
            deleted_at__isnull=True).update(deleted_at=now)
        rows.filter(deleted_at__isnull=True).update(deleted_at=now)
        for notice in Notification.objects.select_for_update().filter(
                notification_type=NotificationType.SEND_FROM_EXTERNAL,
                data__tx_hash=transfer.source_tx_hash,
                data__recipient_address__iexact=q.source_address,
                data__sender_address__iexact=vault):
            notice.data = dict(notice.data, pending_auto_mint=False,
                transaction_type='conversion', is_external_address=False,
                payment_bridge_id=str(transfer.internal_id),
                corrected_deposit_notice={'title': notice.title, 'message': notice.message,
                    'related_object_type': notice.related_object_type,
                    'related_object_id': notice.related_object_id, 'action_url': notice.action_url})
            notice.notification_type = NotificationType.CONVERSION_COMPLETED
            notice.title = 'Conversión para tu envío'
            notice.message = 'Convertiste cUSD a USDT para financiar tu envío local. No es un depósito ni un reembolso.'
            notice.related_object_type = notice.related_object_id = notice.action_url = None
            notice.save(update_fields=['data', 'notification_type', 'title', 'message',
                'related_object_type', 'related_object_id', 'action_url', 'updated_at'])


def _registered_bsc_addresses() -> dict:
    """addr(lower) -> account_id for every savings-activated account.
    Having a bsc_address IS the registration — the address only exists once
    the user activates the savings rail.

    Never cached. A scan moves its cursor past every block it read with this
    map, so a wallet missing from it loses that deposit for good; and the
    address is written in several places, some by .update(), which no
    invalidation would see. One small query per scan."""
    from users.models import Account

    return {
        row['bsc_address'].lower(): row['id']
        # A Cuenta inteligente row's address is a contract the owner funds
        # from their own wallet: its inflows are not deposits to credit, and
        # ramps never deliver there (spec section 11).
        for row in Account.objects.filter(deleted_at__isnull=True).exclude(account_type='smart')
        .exclude(bsc_address__isnull=True).exclude(bsc_address='')
        .values('id', 'bsc_address')
    }


def _record_inbound_deposit(account_id, to_addr, amount_usd, tx_ref, tx_hash, source, now,
                            from_addr=''):
    """A chain-observed USDT inflow becomes a RECEIPT — nothing more.

    The arrival is USDT at the user's own address. Whether it may become
    cUSD+ is the mint gate's call, and that needs a request context this
    task does not have, so no conversion row is opened here (see below).
    amount_usd is the EXACT floored arrival.

    Two dedupes, because the two records have different keys:
      - the Conversion check below stops a BRIDGE delivery, re-seen after its
        saga row advanced out of the watch set, from being reborn as a
        deposit; those rows carry bridge_arrival_tx.
      - rescans of a plain deposit are deduped by the receipt itself, in
        _record_deposit_receipt — a cursor rewind makes rescans routine.

    Returns False when the receipt could not be written (retry it).

    (Known trade-off: SendTransaction.transaction_hash is UNIQUE, so a single
    tx carrying transfers to several registered addresses records only the
    first — wallet sends are one transfer per tx, and the rest stays visible
    on chain for support.)"""
    from users.models import Account
    from conversion.models import Conversion

    if Conversion.objects.filter(
        user_bsc_address__iexact=to_addr, bridge_arrival_tx=tx_hash, is_deleted=False,
    ).exists():
        return
    account = Account.objects.filter(id=account_id).select_related('user', 'business').first()
    if account is None:
        return
    is_business = account.account_type == 'business'
    # NO conversion row. A chain-observed arrival is just USDT at the user's
    # own address; whether it may become cUSD+ depends on the MINT gate, which
    # needs a request (phone country AND Cloudflare IP country) that this
    # Celery task will never have. Creating the row here meant guessing with
    # half the inputs: a phone-eligible holder connecting from a blocked
    # country got a DEST_ARRIVED row the relay then refused on every retry,
    # stranding it at "pendiente" forever — the same bug as the phone-
    # ineligible case, one gate down.
    #
    # The row is now written by the relay AFTER a mint it actually allowed
    # (record_savings_mint below), so a conversion row means "this happened",
    # never "this is promised". The bridge saga is unaffected: those rows are
    # born at CREATED by prepare_leg_ab and only ADVANCE through here.
    return _record_deposit_receipt(
        account=account, is_business=is_business, to_addr=to_addr,
        from_addr=from_addr, amount_usd=amount_usd, tx_ref=tx_ref,
        tx_hash=tx_hash, source=source, conv=None,
    )


def record_savings_mint(*, user, business, actor_type, display_name,
                        amount_wei, tx_hash, bsc_address, request_id=None):
    """History row for a mint the relay ALLOWED and broadcast.

    Written after the geo gate passed and the transaction went out, so the row
    records a completed fact. amount_wei is decoded from the validated
    calldata, never taken from the client.
    """
    from decimal import Decimal, ROUND_DOWN
    from conversion.models import Conversion
    from payment_accounts.activity import local_mint_journey_id

    try:
        if Conversion.objects.filter(
            conversion_type='to_savings', to_transaction_hash=tx_hash,
            is_deleted=False,
        ).exists():
            return None
        # A bridge saga already OWNS this mint: its row was born at CREATED by
        # prepare_leg_ab and is waiting at DEST_ARRIVED for exactly this leg,
        # which the client then advances. Recording here too would give every
        # bridge completion two conversions and two feed entries — the hash
        # check above cannot catch it because the client writes that hash
        # AFTER we run (audit 2026-08-01).
        if not local_mint_journey_id(request_id) and Conversion.objects.filter(
            conversion_type='to_savings',
            user_bsc_address__iexact=bsc_address or '',
            status__in=Conversion.IN_FLIGHT_STATUSES,
            is_deleted=False,
        ).exists():
            logger.info('savings mint %s belongs to an in-flight saga — not recording', tx_hash)
            return None
        gross_exact = Decimal(int(amount_wei)) / Decimal(10 ** 18)
        fee_exact = Decimal(0)
        net_exact = gross_exact
        fee_bps = 0
        if getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False):
            from .cusd_vault import preview_mint_wei
            preview = preview_mint_wei(int(amount_wei))
            gross_exact = preview.gross
            fee_exact = preview.fee
            net_exact = preview.net
            fee_bps = preview.fee_bps
        amount = gross_exact.quantize(
            Decimal('0.000001'), rounding=ROUND_DOWN)
        net_amount = net_exact.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
        fee_amount = fee_exact.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
        conv = Conversion.objects.create(
            actor_user=user if actor_type != 'business' else None,
            actor_business=business if actor_type == 'business' else None,
            actor_type=actor_type,
            actor_display_name=display_name or '',
            actor_address=bsc_address or '',
            conversion_type='to_savings',
            source='external_deposit',
            from_amount=amount,
            to_amount=net_amount,
            fee_amount=fee_amount,
            quoted_cost_pct=(Decimal(fee_bps) / Decimal(100)),
            gross_amount_exact=gross_exact,
            fee_amount_exact=fee_exact,
            net_amount_exact=net_exact,
            conversion_fee_bps=fee_bps,
            from_asset_id='USDT_BSC',
            to_asset_id='CUSD_PLUS_BSC',
            perimeter_direction='entry',
            user_bsc_address=bsc_address or '',
            to_transaction_hash=tx_hash or '',
            # SUBMITTED, not COMPLETED. Broadcast is not execution: the batch
            # receipt task can still classify this hash reverted / noop_failed
            # / reorged / dropped. Writing COMPLETED here also fired the
            # referral signal (a completed to_savings >= $19 pays a reward), so
            # a transaction that later failed could have paid one.
            # settle_savings_mint below promotes it once the receipt is final.
            status='SUBMITTED',
        )
        logger.info('savings mint recorded %s: gross=%s fee=%s net=%s (%s)',
                    conv.internal_id, gross_exact, fee_exact, net_exact, tx_hash)
        return conv
    except Exception:  # noqa: BLE001 — history must not fail the relay
        logger.exception('savings mint history write failed for %s', tx_hash)
        return None


def record_cusd_mint(*, user, business, actor_type, display_name,
                     amount_wei, tx_hash, bsc_address, request_id=None):
    """Record a sponsor-authorized USDT -> cUSD perimeter entry.

    The gross amount comes from policy-validated calldata and the fee triplet
    comes from the cUSD contract's read-only preview. Receipt reconciliation
    promotes SUBMITTED to COMPLETED; a reverted/no-op batch never becomes a
    completed money event.
    """
    from decimal import Decimal, ROUND_DOWN
    from conversion.models import Conversion
    from payment_accounts.activity import local_mint_journey_id

    try:
        if Conversion.objects.filter(
            conversion_type='usdt_to_cusd', to_transaction_hash=tx_hash,
            is_deleted=False,
        ).exists():
            return None
        # An arrived savings saga may settle into universal cUSD after an
        # eligibility change. Its finalized event must complete that same
        # operation, not create a second conversion and leave it retryable.
        if not local_mint_journey_id(request_id) and Conversion.objects.filter(
            conversion_type='to_savings', status='DEST_ARRIVED',
            user_bsc_address__iexact=bsc_address or '', is_deleted=False,
            to_amount=(Decimal(int(amount_wei)) / Decimal(10 ** 18)).quantize(
                Decimal('0.000001'), rounding=ROUND_DOWN),
        ).exists():
            return None
        from .cusd_vault import preview_mint_wei
        preview = preview_mint_wei(int(amount_wei))
        display_gross = preview.gross.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
        display_net = preview.net.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
        display_fee = preview.fee.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
        return Conversion.objects.create(
            actor_user=user if actor_type != 'business' else None,
            actor_business=business if actor_type == 'business' else None,
            actor_type=actor_type,
            actor_display_name=display_name or '',
            actor_address=bsc_address or '',
            conversion_type='usdt_to_cusd',
            source='external_deposit',
            from_amount=display_gross,
            to_amount=display_net,
            fee_amount=display_fee,
            quoted_cost_pct=Decimal(preview.fee_bps) / Decimal(100),
            gross_amount_exact=preview.gross,
            fee_amount_exact=preview.fee,
            net_amount_exact=preview.net,
            conversion_fee_bps=preview.fee_bps,
            from_asset_id='USDT_BSC',
            to_asset_id='CUSD_BSC',
            perimeter_direction='entry',
            user_bsc_address=bsc_address or '',
            to_transaction_hash=tx_hash or '',
            status='SUBMITTED',
        )
    except Exception:  # noqa: BLE001 — history cannot invalidate broadcast
        logger.exception('cUSD mint history write failed for %s', tx_hash)
        return None



@shared_task(bind=True, max_retries=120, queue='push')
def _push_deposit_after_bridge(self, notification_id, bridge_ids):
    """Do not announce a possible bridge return before reconciliation catches up."""
    from notifications.models import Notification
    from notifications.fcm_service import send_push_notification
    from payment_accounts.models import PaymentBridgeTransfer, InfiniaJourney
    from payment_accounts.activity import arrival_owned, sync_activity
    notice = Notification.objects.filter(pk=notification_id).first()
    if not notice or notice.notification_type != 'SEND_FROM_EXTERNAL' or notice.push_sent:
        return
    wallet = notice.data.get('recipient_address', '')
    from .perps_flow import return_arrival
    if return_arrival(notice.data.get('tx_hash', ''), wallet) is not False:
        return  # a Futuros return (or one Relay can't rule out): never pushed
    if arrival_owned(notice.data.get('tx_hash', ''), wallet):
        for pk in InfiniaJourney.objects.filter(bridge_id__in=bridge_ids).values_list('pk', flat=True):
            sync_activity(pk, notify=False)
        return
    # Missing JSON keys are SQL NULL, not "not refund". Inspect the bindings
    # explicitly so a not-yet-reconciled bridge cannot release the push early.
    unresolved = any(binding.get('settlement_evidence', {}).get('status') != 'refund'
        for binding in PaymentBridgeTransfer.objects.filter(pk__in=bridge_ids).exclude(
            status__in=['delivered', 'refunded', 'failed']).values_list('binding', flat=True))
    if unresolved:
        if self.request.retries >= self.max_retries:
            logger.warning('Deposit push %s withheld: bridge attribution still unresolved', notification_id)
            return
        raise self.retry(countdown=30)
    notice.refresh_from_db()
    if notice.notification_type == 'SEND_FROM_EXTERNAL' and not notice.push_sent:
        send_push_notification(notice)


def _record_deposit_receipt(*, account, is_business, to_addr, from_addr,
                            amount_usd, tx_ref, tx_hash, source, conv):
    """The raw USDT receipt + deposit notification for an observed inflow.

    Shared by both deposit paths. `conv` is the conversion row when one was
    created, None while the arrival is still transient or an older client has
    not converted it yet — in which case the RECEIPT makes the path idempotent
    because conversion-row dedupe cannot fire on a cursor rewind.
    Returns False when nothing durable was written (retry it).
    """
    from send.models import SendTransaction
    from payment_accounts.activity import arrival_owned
    if arrival_owned(tx_hash, to_addr):
        return
    from .perps_flow import return_arrival
    perps_return = return_arrival(tx_hash, to_addr)
    if perps_return:
        return
    if (from_addr or '').lower() in _system_addresses() and _source_row_covers(tx_hash, to_addr):
        return

    receipt = None
    receipt_existed = False
    if source != 'ramp':
        try:
            # idempotency_key is capped at 64 chars; 'BSC:' + full 0x-hash +
            # logIndex overflows it. 56 hex chars (224 bits) of the hash keep
            # collision-impossibility while fitting: 4 + 56 + 1 + idx <= 64.
            _h, _, _idx = tx_ref.partition(':')
            idempotency_key = f'BSC:{_h[2:58]}:{_idx or 0}'
            # transaction_hash is UNIQUE. An INTERNAL send already owns the row
            # for this hash — and already notified its recipient — so mirroring
            # it raised IntegrityError on every user-to-user transfer, logged at
            # ERROR. Matching the HASH as well as our own key both silences that
            # and gives the ineligible path (which has no conversion row) a
            # dedupe that actually holds across cursor rewinds.
            from django.db.models import Q
            receipt_existed = SendTransaction.all_objects.filter(
                Q(idempotency_key=idempotency_key) | Q(transaction_hash=tx_hash)
            ).exists()
            if not receipt_existed:
                receipt = SendTransaction.all_objects.create(
                    sender_user=None,
                    recipient_user=None if is_business else account.user,
                    sender_business=None,
                    recipient_business=account.business if is_business else None,
                    sender_type='external',
                    recipient_type='business' if is_business else 'user',
                    sender_display_name='Depósito externo',
                    recipient_display_name=account.display_name,
                    sender_phone='',
                    recipient_phone='',  # never the account's verified number
                    sender_address=from_addr or '',
                    recipient_address=to_addr,
                    amount=str(amount_usd),
                    token_type='USDT',
                    memo='Depósito USDT recibido',
                    status='CONFIRMED',
                    transaction_hash=tx_hash,
                    idempotency_key=idempotency_key,
                    error_message='',
                )
        except Exception:  # noqa: BLE001 — receipt mirror must not lose the deposit
            logger.exception('send receipt mirror failed for %s', tx_ref)

    if source == 'ramp':
        return  # order comms belong to the ramp flow (koywe_sync)
    if conv is None:
        # No conversion row: the RECEIPT is both the record and the dedupe
        # marker. Notify only when one durably exists — if the write failed we
        # must stay silent so the next scan can retry, instead of re-notifying
        # every rewind while the deposit is missing from history entirely
        # (audit 2026-08-01).
        if receipt_existed:
            return  # already recorded on an earlier pass
        if receipt is None:
            logger.error(
                'inbound USDT deposit at %s (%s) has NO durable record — '
                'receipt write failed and there is no conversion row; '
                'suppressing the notification so a rescan can retry',
                to_addr, tx_hash)
            return False
    try:
        from notifications import utils as notif_utils
        from notifications.models import NotificationType as NotifType
        # Copy branches on eligibility: an ineligible user's deposit becomes
        # universal cUSD ("Confío Dollar" in the app), not yield-bearing
        # cUSD+. Product name only; the observed USDT receipt remains in the
        # data payload because that is the actual inbound chain event.
        # Phone country only — this task has no request, so no IP. That is
        # exactly why it no longer opens a conversion row; for the COPY it is
        # still the best signal available and right for the large majority. A
        # phone-eligible holder behind a blocked IP gets a slightly optimistic
        # message rather than a stuck row, which is the milder failure.
        from users.number_format import format_usd

        from .eligibility import is_ondo_eligible
        eligible = (not is_business) and is_ondo_eligible(account.user)
        if eligible:
            message = f'Recibiste {format_usd(amount_usd, account.user)} (USDT). Se sumará automáticamente a tu ahorro.'
        else:
            message = f'Recibiste {format_usd(amount_usd, account.user)} (USDT). Se convertirá automáticamente a Confío Dollar.'
        from payment_accounts.models import PaymentBridgeTransfer
        pending_bridges = list(PaymentBridgeTransfer.objects.filter(
            quote__confio_account=account, quote__source_address__iexact=to_addr,
            quote__source_token_id='BSC:USDT', funding_mode='wallet',
        ).exclude(source_tx_hash='').exclude(status__in=['delivered', 'refunded', 'failed'])
            .values_list('pk', flat=True))
        notice = notif_utils.create_notification(
            # Possibly a Futuros return Relay can't confirm yet: no push (a
            # push can't be taken back); landing removes the notice if so.
            send_push=not pending_bridges and perps_return is not None,
            user=account.user,
            account=account,
            business=account.business if is_business else None,
            notification_type=NotifType.SEND_FROM_EXTERNAL,
            title='Depósito recibido',
            message=message,
            data={
                'transaction_type': 'deposit',
                'currency': 'USDT',
                'network': 'BSC',
                'amount': str(amount_usd),
                'tx_hash': tx_hash,
                # Same reason as the cUSD+ scan above: an external depositor
                # is identified by its address and nothing else.
                'is_external_address': True,
                'sender_address': from_addr or '',
                'recipient_address': to_addr or '',
                # Plain deposits have no saga row; foreground balance sweeping
                # converts them to cUSD+ or cUSD according to eligibility.
                'conversion_id': str(conv.internal_id) if conv else '',
                'pending_auto_mint': True,
            },
            **(
                {'related_object_type': 'Conversion',
                 'related_object_id': str(conv.internal_id)}
                if conv else
                {'related_object_type': 'SendTransaction',
                 'related_object_id': str(receipt.internal_id)} if receipt else {}
            ),
        )
        if pending_bridges:
            from django.db import transaction
            transaction.on_commit(lambda: _push_deposit_after_bridge.apply_async(
                args=[notice.pk, pending_bridges], countdown=30))
    except Exception:  # noqa: BLE001 — comms failure must not lose the deposit
        logger.exception('deposit notification failed for %s', tx_ref)
    if perps_return is None and return_arrival(tx_hash, to_addr):
        # The return landed (and cleaned up) while this was being written.
        from .perps_flow import hide_return_receipts
        hide_return_receipts(to_addr, [tx_hash])


def mark_saga_delivered_as_usdt(
        bsc_address: str, amount_wei: int | None = None,
        refusal_source: str = 'legacy') -> int:
    """Close in-flight sagas for a holder the mint gate has refused.

    A geo refusal closes every arrived saga because the holder cannot mint at
    all. An amount-floor refusal closes only the oldest saga for that exact
    six-decimal amount; closing every row would incorrectly consume unrelated
    arrivals that the client's resume loop has not processed yet.
    """
    from conversion.models import Conversion

    if not bsc_address:
        return 0
    try:
        refusal_key = None
        if amount_wei is not None:
            refusal_key = (
                f'cusd_plus:mint_floor_refusal:{bsc_address.lower()}:'
                f'{int(amount_wei)}'
            )
            if refusal_source == 'legacy':
                # Released clients fall back to legacy immediately after a
                # structured sponsored rejection. Consume the sponsored
                # marker so that one user attempt cannot close two identical
                # pending sagas through the two relay endpoints.
                if _change_floor_refusal_marker(refusal_key, -1):
                    return 0
            elif refusal_source == 'sponsored':
                # Reserve the matching legacy fallback BEFORE touching the
                # row. If cache coordination is unavailable, leave history
                # in-flight; that is recoverable, unlike closing two rows.
                if not _change_floor_refusal_marker(refusal_key, 1):
                    return 0

        from django.db import transaction

        with transaction.atomic():
            rows = Conversion.objects.select_for_update().filter(
                conversion_type='to_savings',
                user_bsc_address__iexact=bsc_address,
                status='DEST_ARRIVED', is_deleted=False,
            ).order_by('created_at')
            if amount_wei is not None:
                amount_usd = (
                    Decimal(int(amount_wei)) / Decimal(10 ** 18)
                ).quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
                rows = rows.filter(to_amount=amount_usd)[:1]
            locked = list(rows)
            now = timezone.now()
            for row in locked:
                row.status = 'DELIVERED_USDT'
                row.updated_at = now
                row.save(update_fields=['status', 'updated_at'])

        from .unified import sync_unified_from_cusd_plus_conversion
        for row in locked:
            sync_unified_from_cusd_plus_conversion(row)
        n = len(locked)
        if n:
            logger.info('%d savings saga(s) for %s closed as DELIVERED_USDT '
                        '(holder refused by the mint gate)', n, bsc_address)
        return n
    except Exception:  # noqa: BLE001 — must not break the refusal path
        logger.exception('delivered-as-usdt transition failed for %s', bsc_address)
        return 0


def _perps_kinds() -> tuple:
    from blockchain.models import PERPS_BATCH_KINDS

    return PERPS_BATCH_KINDS


def _investment_kinds() -> tuple:
    """Stock and crypto trade kinds (blockchain.models, imported lazily)."""
    from blockchain.models import INVESTMENT_BATCH_KINDS

    return INVESTMENT_BATCH_KINDS


def _cusd_fee_events(receipt):
    """Return every authoritative cUSD perimeter event in a receipt."""
    from eth_utils import keccak

    cusd = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
    if not cusd or not receipt:
        return []
    topics = {
        '0x' + keccak(text='MintedWithFee(address,address,uint256,uint256,uint256,uint256)').hex():
            ('entry', 'usdt_to_cusd'),
        '0x' + keccak(text='RedeemedWithFee(address,address,uint256,uint256,uint256,uint256)').hex():
            ('exit', 'cusd_to_usdt'),
        '0x' + keccak(text='SavingsEntrySettled(uint256,uint256,uint256,uint256)').hex():
            ('entry', 'to_savings'),
        '0x' + keccak(text='SavingsExitSettled(address,uint256,uint256,uint256,uint256)').hex():
            ('exit', 'from_savings'),
    }
    events = []
    for log in receipt.get('logs') or []:
        if (log.get('address') or '').lower() != cusd:
            continue
        log_topics = log.get('topics') or []
        kind = topics.get((log_topics[0] if log_topics else '').lower())
        if not kind:
            continue
        body = (log.get('data') or '').removeprefix('0x')
        if len(body) < 256:
            continue
        gross, fee, net, fee_bps = (
            int(body[i:i + 64], 16) for i in range(0, 256, 64)
        )
        if gross <= 0 or fee + net != gross or fee_bps > 90:
            continue
        try:
            index = int(log.get('logIndex', '0x0'), 16)
        except (TypeError, ValueError):
            index = 0
        events.append({
            'direction': kind[0], 'conversion_type': kind[1],
            'gross_wei': gross, 'fee_wei': fee, 'net_wei': net,
            'fee_bps': fee_bps,
            'log_index': index,
        })
    return events


def _cusd_fee_event(receipt):
    """Compatibility helper for callers that only need event presence."""
    events = _cusd_fee_events(receipt)
    return events[0] if events else None


def _reconcile_cusd_fee_event(*, batch, receipt):
    """Upsert exact entry/exit fee ledger data from finalized chain logs."""
    from conversion.models import Conversion
    from users.models import Account
    from payment_accounts.activity import local_mint_journey_id

    if getattr(batch, 'kind', None) in _investment_kinds():
        # Router v2 stock trades cross the cUSD perimeter (exit on buy, entry
        # on sell), but the fee is already part of the trade's own history
        # row (unified._stock_event_amount). Ingesting it here would add a
        # second deposit/withdrawal activity, and an equal-sized pending
        # deposit could be completed from a stock receipt (Codex 2026-10-19).
        return []
    events = _cusd_fee_events(receipt)
    if not events:
        return []
    fee_send_kinds = {
        'send_redeem', 'send_cusd_redeem', 'send_mixed_cusd_redeem',
    }
    send_tx = None
    SendTransaction = None
    batch_kind = getattr(batch, 'kind', '')
    if batch_kind in fee_send_kinds:
        # kind + source_id + hash is the same isolation boundary used by the
        # domain confirmer. A fee-bearing send emits exactly one perimeter
        # event; anything else is an accounting ambiguity and must fail loud.
        if batch.source_id is None or len(events) != 1:
            raise RuntimeError('fee_event_send_ambiguous')
        from send.models import SendTransaction
    account = Account.objects.filter(
        bsc_address__iexact=batch.user_bsc_address,
        deleted_at__isnull=True,
    ).select_related('user', 'business').first()
    rows = []
    scale = Decimal(10 ** 18)
    display = lambda v: v.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)

    from django.db import transaction
    with transaction.atomic():
        if SendTransaction is not None:
            send_tx = SendTransaction.objects.select_for_update().get(pk=batch.source_id)
            recovered_send = False
            if send_tx.status == 'PENDING' and not send_tx.transaction_hash:
                send_tx.transaction_hash = batch.tx_hash
                send_tx.status = 'SUBMITTED'
                recovered_send = True
            if (not send_tx.transaction_hash
                    or send_tx.transaction_hash.lower() != batch.tx_hash.lower()):
                raise RuntimeError('fee_event_send_hash_mismatch')
        for event in events:
            gross = Decimal(event['gross_wei']) / scale
            fee = Decimal(event['fee_wei']) / scale
            net = Decimal(event['net_wei']) / scale
            candidates = Conversion.objects.select_for_update().filter(
                to_transaction_hash__iexact=batch.tx_hash,
                conversion_type=event['conversion_type'],
                is_deleted=False,
            )
            # Replays must prefer the already bound event over a newer
            # unbound foreground row for the same transaction.
            row = candidates.filter(contract_event_index=event['log_index']).first()
            if row is None:
                row = candidates.filter(contract_event_index__isnull=True).first()
            if row is None and event['direction'] == 'entry' and account is not None:
                # Recover a foreground mint whose best-effort history write
                # was lost after broadcast. New clients identify the saga;
                # only legacy batches need the oldest matching arrival.
                request_id = getattr(batch, 'client_request_id', None) or ''
                if not local_mint_journey_id(request_id):
                    actor_filter = (
                        {'actor_business': account.business}
                        if account.account_type == 'business'
                        else {'actor_user': account.user}
                    )
                    sagas = Conversion.objects.select_for_update().filter(
                        conversion_type='to_savings', status='DEST_ARRIVED',
                        user_bsc_address__iexact=batch.user_bsc_address,
                        to_amount=display(gross), is_deleted=False,
                        **actor_filter,
                    )
                    if request_id.startswith('savings-mint-'):
                        import re
                        match = re.fullmatch(
                            r'savings-mint-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                            r'[0-9a-f]{4}-[0-9a-f]{12})(?:_r[1-9][0-9]*)?_a[01]',
                            request_id,
                        )
                        # Never let a named mint consume another equal-sized
                        # arrival. Its stable replay ID belongs to this saga.
                        sagas = sagas.filter(internal_id=match[1]) if match else sagas.none()
                    row = sagas.order_by('created_at').first()
                    if row is not None:
                        row.to_transaction_hash = batch.tx_hash.lower()
                        row.conversion_type = event['conversion_type']
                        row.from_asset_id = 'USDT_BSC'
                        row.to_asset_id = ('CUSD_PLUS_BSC' if event['conversion_type'] == 'to_savings'
                                           else 'CUSD_BSC')
                if row is None:
                    is_business = account.account_type == 'business'
                    row = Conversion(
                        actor_user=None if is_business else account.user,
                        actor_business=account.business if is_business else None,
                        actor_type='business' if is_business else 'user',
                        actor_display_name=account.display_name or '',
                        actor_address=batch.user_bsc_address,
                        conversion_type=event['conversion_type'],
                        source='convert' if batch_kind == 'payment_bridge' else 'external_deposit',
                        from_asset_id='USDT_BSC',
                        to_asset_id=(
                            'CUSD_PLUS_BSC' if event['conversion_type'] == 'to_savings'
                            else 'CUSD_BSC'),
                        perimeter_direction='entry',
                        user_bsc_address=batch.user_bsc_address,
                        to_transaction_hash=batch.tx_hash.lower(),
                        status='SUBMITTED',
                    )
            if row is None:
                if account is None:
                    raise RuntimeError('fee_event_conversion_not_found')
                is_business = account.account_type == 'business'
                row = Conversion(
                    actor_user=None if is_business else account.user,
                    actor_business=account.business if is_business else None,
                    actor_type='business' if is_business else 'user',
                    actor_display_name=account.display_name or '',
                    actor_address=batch.user_bsc_address,
                    conversion_type=event['conversion_type'], source='convert',
                    from_asset_id=(
                        'CUSD_PLUS_BSC' if event['conversion_type'] == 'from_savings'
                        else 'CUSD_BSC'),
                    to_asset_id='USDT_BSC', perimeter_direction='exit',
                    user_bsc_address=batch.user_bsc_address,
                    from_transaction_hash=batch.tx_hash.lower(),
                    to_transaction_hash=batch.tx_hash.lower(),
                    status='SUBMITTED',
                )
            row.gross_amount_exact = gross
            row.fee_amount_exact = fee
            row.net_amount_exact = net
            row.conversion_fee_bps = event['fee_bps']
            row.quoted_cost_pct = Decimal(event['fee_bps']) / Decimal(100)
            row.from_amount = display(gross)
            row.fee_amount = display(fee)
            row.to_amount = display(net)
            row.contract_event_index = event['log_index']
            # Both callers supply finalized chain evidence. The scanner may
            # be the only recovery path after a lost foreground write, so it
            # must settle entries too, without waiting for a client callback
            # or another batch poll. Replays preserve the original completion.
            row.perimeter_direction = event['direction']
            row.status = 'COMPLETED'
            row.completed_at = row.completed_at or timezone.now()
            row.error_message = ''
            row.save()
            if send_tx is not None:
                import json
                metadata = json.loads(send_tx.bsc_calls_json or '{}')
                metadata['receipt'] = {
                    'gross': format(gross, 'f'),
                    'fee': format(fee, 'f'),
                    'net': format(net, 'f'),
                    'fee_bps': event['fee_bps'],
                    'finalized': True,
                }
                send_tx.bsc_calls_json = json.dumps(metadata)
                send_tx.fee_amount = fee
                send_tx.net_amount = net
                send_fields = [
                    'bsc_calls_json', 'fee_amount', 'net_amount', 'updated_at',
                ]
                if recovered_send:
                    send_fields.extend(['transaction_hash', 'status'])
                send_tx.save(update_fields=send_fields)
                # Keep Conversion as the immutable exact fee ledger, but the
                # Send is the single user-visible economic action.
                from users.models_unified import UnifiedTransactionTable
                UnifiedTransactionTable.objects.filter(conversion=row).delete()
            rows.append(row)
    return rows


@shared_task(name='cusd_plus.monitor_cusd_fee_events', bind=True, max_retries=20)
def monitor_cusd_fee_events(self):
    """Ingest finalized cUSD perimeter logs, including permissionless exits."""
    from collections import defaultdict
    from types import SimpleNamespace
    from blockchain.models import SponsoredBatch
    from conversion.models import CusdFeeScanState
    from users.models import Account

    cusd = (getattr(settings, 'CUSD_VAULT_ADDRESS', '') or '').lower()
    if not cusd:
        return 0
    finalized = _finalized_block_number()
    if finalized is None:
        latest = int(_rpc('eth_blockNumber', []), 16)
        finalized = max(0, latest - _finality_depth())
    chain_id = int(getattr(settings, 'BSC_CHAIN_ID', 56))
    from django.core.cache import cache
    if not cache.add(f'cusd_fee_scan_lock:{chain_id}', '1', timeout=20):
        return 0
    state, _ = CusdFeeScanState.objects.get_or_create(chain_id=chain_id)
    if state.last_finalized_block and state.last_finalized_hash:
        prior = _rpc(
            'eth_getBlockByNumber', [hex(state.last_finalized_block), False]) or {}
        if (prior.get('hash') or '').lower() != state.last_finalized_hash.lower():
            # A finalized-hash mismatch usually means the RPC endpoint is on
            # a different chain. Never advance or silently duplicate ledger
            # events; operations must investigate the endpoint/cursor.
            logger.error('cUSD fee cursor finalized hash mismatch at block %s',
                         state.last_finalized_block)
            raise self.retry(
                exc=RuntimeError('cusd_fee_cursor_finalized_hash_mismatch'),
                countdown=300,
            )
    if state.last_finalized_block:
        start = state.last_finalized_block + 1
    else:
        start = int(getattr(settings, 'CUSD_VAULT_FEE_EVENTS_START_BLOCK', 0) or 0)
        if start <= 0:
            logger.error(
                'cUSD fee watcher has no start block; set '
                'CUSD_VAULT_FEE_EVENTS_START_BLOCK to the deployment/upgrade block'
            )
            return 0
    if start > finalized:
        return 0

    topic0 = [
        '0x' + _keccak(text=sig).hex() for sig in (
            'MintedWithFee(address,address,uint256,uint256,uint256,uint256)',
            'RedeemedWithFee(address,address,uint256,uint256,uint256,uint256)',
            'SavingsEntrySettled(uint256,uint256,uint256,uint256)',
            'SavingsExitSettled(address,uint256,uint256,uint256,uint256)',
            # Fee referral payouts are emitted in the same transactions.
            'ReferralPaid(address,address,uint256,uint256,uint256)',
        )
    ]
    ingested = 0
    try:
        for lo in range(start, finalized + 1, 2_000):
            hi = min(finalized, lo + 1_999)
            # Share the deposit scanner's endpoint-range fallback. Public
            # BSC nodes may cap logs at 50 blocks; retrying the same 2,000
            # block request forever otherwise strands the ledger cursor.
            logs = _get_logs_chunked(lo, hi, [topic0], address=cusd)
            by_tx = defaultdict(list)
            for log in logs:
                tx_hash = log.get('transactionHash')
                if tx_hash:
                    by_tx[tx_hash].append(log)
            block_times: dict = {}
            for tx_hash, tx_logs in by_tx.items():
                # The fee ledger records EVERY perimeter fee, including a
                # permissionless exit by an address that isn't a Confío
                # account (skipped below for the activity ledger).
                from .fee_ledger import block_time, record_fee_events
                for fee_log in tx_logs:
                    try:
                        block_time(_rpc, int(fee_log.get('blockNumber', '0x0'), 16), block_times)
                    except (TypeError, ValueError):
                        pass
                record_fee_events(tx_hash, tx_logs, block_times)
                from .fee_referral import record_referral_payouts
                record_referral_payouts(tx_hash, tx_logs, block_times)
                # Preserve domain identity for sponsored sends. Falling back
                # to tx.from would see the sponsor, lose kind/source_id, and
                # recreate the Conversion activity row that send settlement
                # deliberately suppresses.
                batch = SponsoredBatch.objects.filter(
                    tx_hash__iexact=tx_hash,
                ).first()
                if batch is None:
                    tx = _rpc('eth_getTransactionByHash', [tx_hash]) or {}
                    actor = (tx.get('from') or '').lower()
                    if not actor or not Account.objects.filter(
                            bsc_address__iexact=actor,
                            deleted_at__isnull=True).exists():
                        continue
                    batch = SimpleNamespace(
                        tx_hash=tx_hash, user_bsc_address=actor,
                    )
                ingested += len(_reconcile_cusd_fee_event(
                    batch=batch, receipt={'logs': tx_logs}))
                # A permissionless mint or exit moved cUSD with no sponsored
                # receipt of ours to mark it: the sender's and every indexed
                # address's (a mint's recipient) stored balance is stale.
                _mark_receipt_balances_stale(batch.user_bsc_address, {})
                for fee_log in tx_logs:
                    for topic in (fee_log.get('topics') or [])[1:]:
                        word = str(topic).lower()
                        if len(word) == 66 and word[2:26] == '0' * 24:
                            _mark_receipt_balances_stale('0x' + word[-40:], {})
        final_block = _rpc('eth_getBlockByNumber', [hex(finalized), False]) or {}
        state.last_finalized_block = finalized
        state.last_finalized_hash = final_block.get('hash') or ''
        state.save(update_fields=[
            'last_finalized_block', 'last_finalized_hash', 'updated_at',
        ])
        return ingested
    except Exception as exc:  # noqa: BLE001 — cursor advances only on success
        logger.warning('cUSD fee-event scan failed at %s..%s: %s', start, finalized, exc)
        raise self.retry(countdown=30)


def settle_savings_mint(tx_hash: str, outcome: str, receipt=None, batch=None) -> None:
    """Promote or fail the mint row once its receipt is final.

    record_savings_mint writes SUBMITTED at broadcast; only here does a row
    become COMPLETED, which is also what releases the referral signal. Called
    from the batch receipt task for every terminal batch status.
    """
    from conversion.models import Conversion
    from django.utils import timezone as _tz

    if not tx_hash:
        return
    try:
        row = Conversion.objects.filter(
            conversion_type__in=('to_savings', 'usdt_to_cusd'),
            to_transaction_hash__iexact=tx_hash,
            status__in=('SUBMITTED', 'COMPLETED') if outcome == 'reorged' else ('SUBMITTED',),
            is_deleted=False,
        ).first()
        if outcome == 'confirmed':
            if batch is not None and receipt is not None:
                reconciled = _reconcile_cusd_fee_event(batch=batch, receipt=receipt)
                row = next((r for r in reconciled if r.conversion_type in (
                    'to_savings', 'usdt_to_cusd')),
                    row)
        if row is None:
            return
        if outcome == 'confirmed':
            row.status = 'COMPLETED'
            row.completed_at = _tz.now()
            row.error_message = ''
            row.save(update_fields=['status', 'completed_at', 'error_message', 'updated_at'])
        else:
            # A reorg removes confirmation, not the signed transaction. Keep
            # the original mint pending and its arrival reserved until that
            # hash is confirmed again or proven not to have executed.
            row.status = 'SUBMITTED' if outcome == 'reorged' else 'FAILED'
            row.completed_at = None
            row.error_message = f'batch_{outcome}'
            row.save(update_fields=['status', 'completed_at', 'error_message', 'updated_at'])
        logger.info('savings mint %s settled %s -> %s', tx_hash, outcome, row.status)
    except Exception:  # noqa: BLE001 — settlement must not break the receipt task
        logger.exception('savings mint settlement failed for %s', tx_hash)


def mark_retirar_arrival(algo_address: str, txid: str) -> bool:
    """Hook for the existing inbound USDC scanner (blockchain app): when a
    USDC credit lands at an address with a from_savings conversion in
    flight, record the arrival. Returns True if a row advanced."""
    from conversion.models import Conversion

    conv = Conversion.objects.filter(
        conversion_type='from_savings',
        status__in=('SRC_COMMITTED', 'STUCK'),
        actor_address=algo_address,
        is_deleted=False,
    ).first()
    if conv is None:
        return False
    conv.status = 'DEST_ARRIVED'
    conv.dest_arrived_at = timezone.now()
    conv.bridge_arrival_tx = txid
    conv.save(update_fields=['status', 'dest_arrived_at', 'bridge_arrival_tx', 'updated_at'])
    logger.info('conversion %s: USDC arrived on Algorand (%s)', conv.internal_id, txid)
    return True


def allbridge_diagnose(conversion_internal_id: str) -> dict:
    """SUPPORT TOOL ONLY (not scheduled, not in the hot path): ask the
    Allbridge indexer what it thinks about a stuck transfer. The chain
    remains the source of truth."""
    from conversion.models import Conversion

    conv = Conversion.objects.get(internal_id=conversion_internal_id)
    chain = 'ALG' if conv.conversion_type == 'to_savings' else 'BSC'
    res = requests.get(
        f'https://core.api.allbridgecoreapi.net/chain/{chain}/{conv.from_transaction_hash}',
        timeout=15,
    )
    return {'status_code': res.status_code, 'body': res.json() if res.ok else res.text}


def _bnb_gas_reserve_wei() -> int:
    """BNB the auto-convert leaves at a user address for a SELF-SIGNED leg
    when 7702 sponsorship is off (legacy fallback; the user funds their own
    gas — Confío never sends BNB to user addresses. The dust rail was
    removed 2026-07-30: every savings/transfer leg rides sponsored batches).

    Gas-price aware with a spike buffer so a rising market still clears the
    action; capped so a gas spike can't demand an absurd reserve.
    """
    action_gas = int(getattr(settings, 'CUSD_PLUS_GAS_ACTION_BUDGET', 700_000))  # ~645k measured + margin
    spike_mult = int(getattr(settings, 'CUSD_PLUS_GAS_RESERVE_SPIKE_MULT', 3))
    try:
        gas_price = int(_rpc('eth_gasPrice', []), 16)
    except Exception:  # noqa: BLE001
        gas_price = 1_000_000_000  # 1 gwei fallback
    # Deliberately NOT CUSD_PLUS_GAS_PRICE_FLOOR_WEI. That floor governs what
    # the sponsor PAYS, where lower is cheaper and a stall costs us a retry.
    # This one governs what we LEAVE with a user, where too low means their
    # self-signed leg strands — so it keeps the conservative 0.1 gwei.
    gas_price = max(gas_price, int(getattr(settings, 'CUSD_PLUS_USER_GAS_RESERVE_FLOOR_WEI', 100_000_000)))
    target = action_gas * gas_price * spike_mult
    cap = int(getattr(settings, 'CUSD_PLUS_GAS_RESERVE_MAX_WEI', 5_000_000_000_000_000))  # 0.005 BNB hard cap
    return min(target, cap)


from eth_utils import keccak as _keccak
# BatchExecuted(uint256 nonce, uint256 numCalls) — the proof a 7702
# execute() actually ran (emitted by the user EOA running the delegate).
_BATCH_EXECUTED_TOPIC = '0x' + _keccak(text='BatchExecuted(uint256,uint256)').hex()


def _finality_depth() -> int:
    return int(getattr(settings, 'CUSD_PLUS_FINALITY_DEPTH', 15))


def _finalized_block_number():
    """BSC's DETERMINISTIC finality head, or None if the node won't serve it.

    BSC has fast finality (BEP-126): a block is final once 2/3+ of the
    validator set has voted on it — measured 2026-08-02 as 2 blocks behind
    head, ~0.9s at the observed 0.45s block time. Reversing a finalized
    block requires >1/3 of stake to equivocate and be slashed.

    That is a COMMITMENT, not a probability, which is why counting N
    confirmations is the wrong instrument here: the depth heuristic we
    inherited is both slower (15 blocks ≈ 6.8s) and a weaker guarantee than
    simply asking the chain what it has finalized. (Algorand needed neither
    — its first block is final — which is why this never came up before.)

    Cached briefly. A STALE value can only make us wait longer, never settle
    early, so the cache's error direction is the safe one.
    """
    from django.core.cache import cache

    cached = cache.get('cusd_plus_bsc_finalized')
    if cached is not None:
        return cached
    try:
        blk = _rpc('eth_getBlockByNumber', ['finalized', False])
    except Exception as exc:  # noqa: BLE001 — pre-BEP-126 or a partial node
        logger.info('finalized tag unavailable, using depth fallback: %s', exc)
        return None
    if not blk or not blk.get('number'):
        return None
    num = int(blk['number'], 16)
    cache.set('cusd_plus_bsc_finalized', num, 2)
    return num


def _retry_countdown(retries: int) -> int:
    """Fast while finality is plausibly imminent, slow for the long tail.

    Finality lands ~1s after mining, so the first few checks should be
    seconds apart — a flat 15s meant a user watched 'Confirmando…' for up to
    ~20s waiting on a guarantee the chain had already given. The tail stays
    slow so a degraded RPC isn't hammered, and the total retry WINDOW is
    preserved (see max_retries on each task) rather than traded away."""
    return 3 if retries < 5 else 15


def _after_signed_chat_trade(batch):
    """Best effort, after the batch is final: never fails the receipt task."""
    try:
        from assistant.trades import after_signed_trade
        after_signed_trade(batch)
    except Exception:  # noqa: BLE001
        logger.warning('chat trade nudge skipped', exc_info=True)


@shared_task(name='cusd_plus.check_sponsored_batch_receipt', bind=True, max_retries=40)
def check_sponsored_batch_receipt(self, batch_id: int):
    """Resolve a SponsoredBatch to a FINAL outcome (audit 2026-07-31 P1-3).

    Three failure modes this guards, that "status==1 + has logs" did not:
      1. the 7702 silent no-op — a stale authorization nonce leaves a
         codeless EOA, the tx mines status 0x1 executing NOTHING. A real
         execute() emits BatchExecuted(nonce); its ABSENCE (or a wrong
         nonce, e.g. a different delegate mined) => noop_failed.
      2. no finality — settling on the first receipt lets a reorg orphan a
         'confirmed' money row. We wait CUSD_PLUS_FINALITY_DEPTH blocks and
         re-check the block is canonical before AND the receipt still
         resolves.
      3. non-durable broadcast — a 'signed' row (broadcast may have failed)
         is resolved the same way: if it never mined, reconciliation will
         re-broadcast; here we just read the chain by the deterministic hash.
    """
    from blockchain.models import SponsoredBatch

    try:
        batch = SponsoredBatch.objects.get(id=batch_id)
    except SponsoredBatch.DoesNotExist:
        return
    if batch.status not in ('sent', 'signed'):
        return  # already resolved

    try:
        receipt = _rpc('eth_getTransactionReceipt', [batch.tx_hash])
    except Exception as exc:  # noqa: BLE001
        logger.warning('7702 receipt check failed for %s: %s', batch.tx_hash, exc)
        receipt = None
    if not receipt:
        # Not mined yet (or broadcast never landed) — back off and retry,
        # then leave for the reconciler. Never guess an outcome.
        raise self.retry(countdown=_retry_countdown(self.request.retries))

    if receipt.get('status') != '0x1':
        batch.status = 'reverted'
        update_fields = ['status', 'updated_at']
        try:
            batch.block_number = int(receipt.get('blockNumber'), 16)
            batch.block_hash = (receipt.get('blockHash') or '').lower()
            update_fields.extend(['block_number', 'block_hash'])
        except (TypeError, ValueError):
            # A malformed provider response must not hide the known terminal
            # outcome. Reconciliation can enrich the block metadata later.
            logger.warning('7702 reverted receipt missing block metadata for %s', batch.tx_hash)
        settle_savings_mint(batch.tx_hash, 'reverted')
        batch.save(update_fields=update_fields)
        logger.info('7702 batch %s reverted', batch.tx_hash)
        if batch.kind in _perps_kinds():
            from .perps_flow import on_receipt as perps_on_receipt
            perps_on_receipt(batch, receipt)
        return

    logs = receipt.get('logs') or []
    is_7702 = batch.delegate_nonce is not None
    if is_7702:
        # ONE rule for "did our batch execute", shared with the submit-path
        # peek. This settles MONEY, so it is the path that most needs the
        # distinction it previously lacked (Codex re-audit 2026-08-02 [P1]):
        # it used to fold a MISSING logs field into [] and compare topic 0
        # case-sensitively, so a receipt that merely failed to show us the
        # evidence was settled as noop_failed — failing a batch that had
        # executed, and inviting the retry that sends the money twice.
        from .sponsor_7702 import classify_receipt_execution

        verdict = classify_receipt_execution(
            receipt, batch.user_bsc_address, batch.delegate_nonce)
        if verdict is None:
            # Can't see the proof (logs absent, or present-but-truncated —
            # BatchExecuted is emitted last, so it is the first thing a
            # clipped response loses). Ask again rather than guess; an
            # exhausted retry budget leaves the row 'sent' for the
            # reconciler, which is recoverable. noop_failed is not.
            logger.warning('7702 batch %s: receipt shows no usable proof, retrying', batch.tx_hash)
            raise self.retry(countdown=_retry_countdown(self.request.retries))
        if verdict != 'executed':
            batch.status = 'noop_failed'
            settle_savings_mint(batch.tx_hash, 'noop_failed')
            batch.save(update_fields=['status', 'updated_at'])
            logger.warning('7702 batch %s mined but did NOT execute (no BatchExecuted[nonce=%s]) for %s',
                           batch.tx_hash, batch.delegate_nonce, batch.user_bsc_address)
            if batch.kind in _perps_kinds():
                from .perps_flow import on_receipt as perps_on_receipt
                perps_on_receipt(batch, None)
            return
    else:
        # Plain KMS contract call (payroll payout / reward / invite claim):
        # the contract reverts on failure, so status 0x1 with any log means
        # it executed. A zero-log success would be anomalous.
        if not logs:
            batch.status = 'noop_failed'
            batch.save(update_fields=['status', 'updated_at'])
            logger.warning('plain batch %s mined with no logs', batch.tx_hash)
            return

    # Finality: ask the chain what it has FINALIZED (BSC fast finality), and
    # only fall back to counting confirmations on a node that won't answer.
    # Then verify the block is still canonical either way.
    try:
        blk_num = int(receipt.get('blockNumber'), 16)
        blk_hash = (receipt.get('blockHash') or '').lower()
    except Exception as exc:  # noqa: BLE001
        logger.warning('7702 finality read failed for %s: %s', batch.tx_hash, exc)
        raise self.retry(countdown=_retry_countdown(self.request.retries))

    finalized = _finalized_block_number()
    if finalized is not None:
        if blk_num > finalized:
            raise self.retry(countdown=_retry_countdown(self.request.retries))
    else:
        # No finalized tag from this endpoint — the old depth heuristic, kept
        # so a partial or pre-BEP-126 node degrades to the previous behavior
        # instead of stranding settlement entirely.
        try:
            head = int(_rpc('eth_blockNumber', []), 16)
        except Exception as exc:  # noqa: BLE001
            logger.warning('7702 head read failed for %s: %s', batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))
        if head - blk_num < _finality_depth():
            raise self.retry(countdown=_retry_countdown(self.request.retries))
    # The block that held the receipt must still be canonical at this height.
    canonical = _rpc('eth_getBlockByNumber', [hex(blk_num), False])
    if not canonical or (canonical.get('hash') or '').lower() != blk_hash:
        # The tx was reorged out of that block. Re-check by hash: if it has
        # no receipt now, it's orphaned; otherwise re-run to settle the new
        # block.
        recheck = None
        try:
            recheck = _rpc('eth_getTransactionReceipt', [batch.tx_hash])
        except Exception:  # noqa: BLE001
            pass
        if not recheck:
            if batch.kind in ('stock_buy', 'stock_sell'):
                # A scan cached while the trade was mined holds units the
                # ledger will never get: drop it with the trade.
                from .gm_holdings import invalidate_holdings
                invalidate_holdings(batch.user_bsc_address)
            if batch.kind in ('crypto_buy', 'crypto_sell'):
                from .crypto_holdings import invalidate_holdings as invalidate_crypto
                invalidate_crypto(batch.user_bsc_address)
            if batch.kind.startswith('smart_'):
                # Its effect landed at the account contract, not the signer.
                from smart_account.inflight import on_batch_reorged
                on_batch_reorged(batch)
            # A read between inclusion and the reorg stored the post-
            # transaction balances: stale again.
            _mark_receipt_balances_stale(batch.user_bsc_address, receipt)
            batch.status = 'reorged'
            settle_savings_mint(batch.tx_hash, 'reorged')
            batch.save(update_fields=['status', 'updated_at'])
            logger.warning('7702 batch %s reorged out (block %s no longer canonical)',
                           batch.tx_hash, blk_num)
            return
        raise self.retry(countdown=_retry_countdown(self.request.retries))

    if batch.kind in ('crypto_buy', 'crypto_sell'):
        # Same rule as stocks: the exact event-backed history row is written
        # before the batch turns terminal, so a DB failure stays retryable.
        from .unified import sync_unified_from_crypto_batch
        try:
            sync_unified_from_crypto_batch(batch, receipt, require_event=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning('crypto history sync failed for %s: %s', batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))

    if batch.kind in ('perps_open', 'perps_return'):
        # Same rule: the exact fee-event-backed history row before terminal.
        from .perps_flow import sync_history as sync_perps_history
        try:
            sync_perps_history(batch, receipt)
        except Exception as exc:  # noqa: BLE001
            logger.warning('perps history sync failed for %s: %s', batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))

    if batch.kind in ('stock_buy', 'stock_sell'):
        # A confirmed trade without its account-history row is not a complete
        # settlement. Write the exact event-backed row before making the batch
        # terminal, so a transient DB failure leaves it retryable/reconcilable.
        from .unified import sync_unified_from_stock_batch
        try:
            sync_unified_from_stock_batch(
                batch, receipt, require_event=True, strict=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning('stock history sync failed for %s: %s', batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))

    # Conversion history is part of settlement, not best-effort telemetry.
    # Write the finalized event-backed amounts before making the sponsor row
    # terminal so a transient DB failure remains retryable.
    if _cusd_fee_event(receipt) is not None:
        try:
            _reconcile_cusd_fee_event(batch=batch, receipt=receipt)
        except Exception as exc:  # noqa: BLE001
            logger.warning('cUSD fee-event reconciliation failed for %s: %s',
                           batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))

    # Billing-linked payments require the exact finalized PaymentMade event
    # before the sponsor row can become terminal. This keeps missing,
    # ambiguous, or contradictory settlement evidence retryable instead of
    # allowing a commercial invoice to be marked paid from a status bit.
    from blockchain.models import PAYMENT_BATCH_KINDS
    if batch.kind in PAYMENT_BATCH_KINDS:
        from billing.settlement import persist_finalized_payment_settlement
        try:
            persist_finalized_payment_settlement(
                batch_id=batch.id, receipt=receipt)
        except Exception as exc:  # noqa: BLE001 - evidence/DB failures retry
            logger.warning('payment settlement evidence failed for %s: %s',
                           batch.tx_hash, exc)
            raise self.retry(countdown=_retry_countdown(self.request.retries))

    if batch.kind in ('stock_buy', 'stock_sell'):
        # BEFORE the row turns 'confirmed': a Tu mes read between the two
        # would otherwise pair the confirmed ledger with a fresh scan cached
        # pre-trade ('value_only' after the user's own trade). Invalidated
        # first, any scan cached from here on read the final chain.
        from .gm_holdings import invalidate_holdings
        invalidate_holdings(batch.user_bsc_address, min_block=blk_num)
    if batch.kind in ('crypto_buy', 'crypto_sell'):
        from .crypto_holdings import invalidate_holdings as invalidate_crypto
        invalidate_crypto(batch.user_bsc_address, min_block=blk_num)
    if batch.kind.startswith('smart_'):
        # Cuenta inteligente: the batch was signed at the owner's address but
        # its effect is at the account contract. Invalidate THAT address's
        # holdings before the row turns 'confirmed' (same rule as above).
        from smart_account.inflight import on_batch_confirmed
        on_batch_confirmed(batch, blk_num)
    batch.block_number = blk_num
    batch.block_hash = blk_hash
    batch.status = 'confirmed'
    batch.save(update_fields=['status', 'block_number', 'block_hash', 'updated_at'])
    settle_savings_mint(batch.tx_hash, 'confirmed', receipt=receipt, batch=batch)
    if batch.kind in _perps_kinds():
        from .perps_flow import on_receipt as perps_on_receipt
        try:
            perps_on_receipt(batch, receipt)
        except Exception:  # noqa: BLE001 — the reconciler re-derives position state
            logger.exception('perps receipt hook failed for %s', batch.tx_hash)
    # Every kind, at finality: the stored BSC balances of the signer and of
    # every wallet a token Transfer in this receipt touched (a send's or
    # payment's recipient, a payout, a claim) are stale now. Broadcast-time
    # invalidation alone isn't enough: a read between broadcast and finality
    # re-stores the pre-transaction balance for 5 minutes.
    _mark_receipt_balances_stale(batch.user_bsc_address, receipt)
    if batch.kind in ('stock_buy', 'stock_sell'):
        from django.db import transaction
        # Holdings were invalidated before the status write above. Store the
        # complete post-trade scan in its own task (never delays finality):
        # Tu mes, often opened from the success screen, then reads the row
        # instead of waiting on a cold Multicall.
        address, block = batch.user_bsc_address, batch.block_number
        transaction.on_commit(lambda: _dispatch_holdings_warmup(address, block))
        if str(batch.client_request_id or '').startswith('chat-trade-'):
            # A chat trade card signed by hand: the Cuenta inteligente nudge (assistant.trades, best effort).
            transaction.on_commit(lambda: _after_signed_chat_trade(batch))
    logger.info('7702 batch %s CONFIRMED final at block %s', batch.tx_hash, blk_num)


@shared_task(name='cusd_plus.mark_relay_balances_stale', bind=True, ignore_result=True, max_retries=8)
def mark_relay_balances_stale(self, bsc_address: str, tx_hash: str):
    """A user-signed relay (submitBscTransaction) has no sponsored batch, so
    the receipt hook never marks it: once it is mined, mark the signer and
    every token party stale (a read between broadcast and inclusion stored
    the pre-transaction balance)."""
    try:
        receipt = _rpc('eth_getTransactionReceipt', [tx_hash])
    except Exception:  # noqa: BLE001
        receipt = None
    if not receipt:
        if self.request.retries < self.max_retries:
            raise self.retry(countdown=10)
        receipt = {}
    _mark_receipt_balances_stale(bsc_address, receipt)


def _mark_receipt_balances_stale(user_bsc_address: str, receipt: dict) -> None:
    from . import vault
    try:
        block = int(str((receipt or {}).get('blockNumber')), 16)
    except (TypeError, ValueError):
        block = None                     # a scanner's mark: no receipt, no floor
    try:
        from blockchain.bsc_balance_service import parties_from_receipt
        parties = parties_from_receipt(receipt)
    except Exception:  # noqa: BLE001 — never blocks finality; the signer still goes stale
        logger.warning('receipt balance parties unreadable', exc_info=True)
        parties = set()
    for address in {(user_bsc_address or '').lower(), *parties} - {''}:
        try:
            vault.invalidate_position(address, min_block=block)
        except Exception:  # noqa: BLE001 — stale for up to 5 min at worst
            logger.warning('could not mark balances stale for %s', address, exc_info=True)
    # Stock tokens moved by anything other than a Confío trade (a relayed
    # transfer, a claim): Tu mes reads the stored scan at any age, so it
    # must be invalidated here too, after inclusion, like a trade: the
    # generation moves (a scan already running is not stored) and the block
    # floor rises (a lagging node's pre-transfer read is not stored).
    try:
        from blockchain.bsc_balance_service import parties_from_receipt
        from .gm_holdings import invalidate_holdings, registry
        stock_tokens = {str(m.get('address') or '').lower() for m in (registry() or {}).values()} - {''}
        holders = parties_from_receipt(receipt, watched=stock_tokens) if stock_tokens else set()
    except Exception:  # noqa: BLE001
        logger.warning('receipt stock parties unreadable', exc_info=True)
        holders = set()
    for address in holders:
        try:
            invalidate_holdings(address, min_block=block)
        except Exception:  # noqa: BLE001
            logger.warning('could not mark holdings stale for %s', address, exc_info=True)


# Kinds that own a SEPARATE domain confirm task keyed (source_id, batch_id).
# Everything else (subscribe/redeem/payroll_fund) settles via the batch-level
# receipt task alone, so promoting the batch is enough.
from send.kinds import BSC_SEND_KINDS

_DOMAIN_CONFIRM_TASKS = {
    **{kind: 'send.confirm_bsc_send' for kind in BSC_SEND_KINDS},
    'pay_cusd_plus': 'payments.confirm_bsc_payment',
    'pay_cusd': 'payments.confirm_bsc_payment',
    'pay_usdt': 'payments.confirm_bsc_payment',
    'pay_confio': 'payments.confirm_bsc_payment',
    'payroll_payout': 'payroll.confirm_bsc_payroll_payout',
    'presale_buy': 'presale.confirm_bsc_purchase',
    'invite_create': 'send.confirm_bsc_invite_create',
    'invite_reclaim': 'send.confirm_bsc_invite_reclaim',
    **{kind: 'marketplace.confirm_market_action' for kind in (
        'market_deposit', 'market_ship', 'market_confirm', 'market_dispute',
        'market_refund', 'market_reclaim')},
}


@shared_task(name='cusd_plus.reconcile_signed_batches')
def reconcile_signed_batches():
    """Resolve orphaned 'signed' SponsoredBatch rows (audit 2026-07-31 P1-2
    completion). A row stays 'signed' only if the process died between the
    durable pre-broadcast write and the 'sent' update — so its domain confirm
    task may never have been enqueued. After a grace window we read the chain
    by the deterministic hash:

      • any node knows the hash (mempool or mined) → the broadcast DID land;
        promote to 'sent', re-enqueue the batch receipt check AND the domain
        confirm task (which the crash may have skipped), and let the normal
        finality path settle it.
      • no node knows it after the grace window → it never broadcast and the
        KMS-signed raw is not reproducible; mark 'dropped' so the domain flow
        fails and the user retries. A retry is safe: the 7702 delegate's
        monotonic nonce rejects a replay of the same intent, and pay() is
        additionally guarded by the global invoiceDone.
    """
    from datetime import timedelta

    from django.utils import timezone

    from blockchain.models import SponsoredBatch

    grace_min = int(getattr(settings, 'CUSD_PLUS_SIGNED_GRACE_MIN', 3))
    cutoff = timezone.now() - timedelta(minutes=grace_min)
    stuck = list(SponsoredBatch.objects.filter(
        status='signed', updated_at__lt=cutoff).order_by('id')[:100])

    out = {'promoted': 0, 'dropped': 0}
    for batch in stuck:
        try:
            tx = _rpc('eth_getTransactionByHash', [batch.tx_hash])
        except Exception as exc:  # noqa: BLE001 — never guess; try next tick
            logger.warning('reconcile: getTransactionByHash failed for %s: %s',
                           batch.tx_hash, exc)
            continue

        # COMPARE-AND-SET, not save(). `batch` was read before the RPC above;
        # a receipt worker can have terminalised it meanwhile, and an
        # unconditional save would resurrect a stale 'signed' verdict over the
        # newer one. For presale that is not cosmetic: writing 'dropped' over
        # an already-advanced row frees the uniqueness slot and lets a retry
        # execute a second buy. Only the worker whose UPDATE matches
        # status='signed' owns the transition and does the follow-up work.
        if tx is not None:
            won = SponsoredBatch.objects.filter(
                pk=batch.pk, status='signed').update(
                    status='sent', updated_at=timezone.now())
            if not won:
                logger.info('reconcile: batch %s advanced by another worker — skipping',
                            batch.id)
                continue
            # Keep the in-memory row in step with the write we just won —
            # everything below (and the caller's assertions) reads this object.
            batch.status = 'sent'
            check_sponsored_batch_receipt.apply_async(args=[batch.id], countdown=3)
            task_name = _DOMAIN_CONFIRM_TASKS.get(batch.kind)
            if task_name and batch.source_id is not None:
                # Re-enqueue the domain confirm the crash may have skipped —
                # the confirm tasks are idempotent (they no-op once the domain
                # row is resolved and verify kind/source_id/tx_hash first).
                current_app.send_task(task_name, args=[batch.source_id, batch.id],
                                      countdown=10)
            logger.info('reconcile: promoted orphaned batch %s (%s) to sent',
                        batch.id, batch.tx_hash)
            out['promoted'] += 1
        else:
            won = SponsoredBatch.objects.filter(
                pk=batch.pk, status='signed').update(
                    status='dropped', updated_at=timezone.now())
            if not won:
                logger.info('reconcile: batch %s advanced by another worker — skipping',
                            batch.id)
                continue
            batch.status = 'dropped'
            settle_savings_mint(batch.tx_hash, 'dropped')
            task_name = _DOMAIN_CONFIRM_TASKS.get(batch.kind)
            if task_name and batch.source_id is not None:
                # Let the domain flow observe the terminal 'dropped' and fail
                # its row so the user can retry.
                current_app.send_task(task_name, args=[batch.source_id, batch.id],
                                      countdown=10)
            logger.warning('reconcile: batch %s (%s) never reached the chain — dropped',
                           batch.id, batch.tx_hash)
            out['dropped'] += 1

    out.update(_converge_presale_buys(grace_min))

    # A process can die after a durable batch advances to sent/terminal but
    # before the domain confirmer is enqueued. Re-drive unresolved sends for
    # every canonical kind; the confirmer is isolated and idempotent.
    from send.kinds import BSC_SEND_KINDS
    from send.models import SendTransaction
    unresolved_send = SendTransaction.objects.filter(
        pk=models.OuterRef('source_id'),
        status__in=('PENDING', 'SUBMITTED'),
    )
    orphaned_sends = SponsoredBatch.objects.annotate(
        unresolved_send=models.Exists(unresolved_send),
    ).filter(
        unresolved_send=True,
        kind__in=BSC_SEND_KINDS,
        status__in=('sent', 'confirmed', 'reverted', 'noop_failed', 'reorged', 'dropped'),
    ).order_by('id')[:100]
    domain_requeued = 0
    for batch in orphaned_sends:
        current_app.send_task(
            'send.confirm_bsc_send', args=[batch.source_id, batch.id],
            countdown=3,
        )
        domain_requeued += 1
    out['send_domain_requeued'] = domain_requeued
    return out


@shared_task(name='cusd_plus.reconcile_stock_batches')
def reconcile_stock_batches():
    """Re-drive stock receipts lost after broadcast or after retry exhaustion.

    Stock trades have no separate domain confirmer, so their SponsoredBatch
    receipt task is the only component that finalizes history. Bound recovery
    to the normal operational window; very old rows need a human chain check
    instead of an unbounded task storm.
    """
    from datetime import timedelta

    from django.utils import timezone
    from blockchain.models import SponsoredBatch

    now = timezone.now()
    grace_min = int(getattr(settings, 'CUSD_PLUS_SIGNED_GRACE_MIN', 3))
    give_up_h = int(getattr(settings, 'CUSD_PLUS_RECOVERY_GIVE_UP_HOURS', 6))
    stuck = list(SponsoredBatch.objects.filter(
        kind__in=_investment_kinds(),
        status='sent',
        updated_at__lt=now - timedelta(minutes=grace_min),
        created_at__gte=now - timedelta(hours=give_up_h),
    ).order_by('id')[:100])
    requeued = 0
    for batch in stuck:
        won = SponsoredBatch.objects.filter(pk=batch.pk, status='sent').update(
            updated_at=now)
        if not won:
            continue
        check_sponsored_batch_receipt.apply_async(args=[batch.id], countdown=3)
        requeued += 1
    return {'requeued': requeued}


def _converge_presale_buys(grace_min: int) -> dict:
    """Make every purchase agree with its LIVE batch, and keep that batch moving.

    This is where the invariant is repaired after a crash. submit_purchase
    commits the batch, broadcasts, and only THEN takes the purchase lock to
    record the hash and undo any stale failure — so a crash (or an ambiguous
    RPC error) anywhere in that gap leaves the forbidden state: a purchase
    that is 'failed', or carries a previous attempt's hash, while a live and
    possibly already-confirmed batch exists and its buy has executed. Matching
    only on "processing with a null hash" could not see either case.

    So the rule here is the invariant itself, not one symptom of breaking it:
    a live batch means the purchase is processing and carries THAT batch's
    hash. Convergence is a durable write, so a converged row stops matching —
    no loop, no starvation.

    A 'sent' batch also needs its RECEIPT task, not just the domain confirm:
    the domain task only retries while the batch is 'sent', so if the receipt
    enqueue was lost (crash, broker failure, retries exhausted) nothing would
    ever advance it. Re-enqueueing bumps updated_at, which spaces the retries
    by grace_min through this pass's own cutoff instead of every cycle.
    """
    from datetime import timedelta

    from django.conf import settings
    from django.db import transaction
    from django.db.models import Exists, OuterRef
    from django.utils import timezone

    from blockchain.models import SponsoredBatch

    out = {'converged': 0, 'confirm_requeued': 0, 'receipt_requeued': 0, 'abandoned': 0}
    try:
        from presale.models import PresalePurchase
    except Exception:  # noqa: BLE001 — never let this break the reconciler
        logger.exception('reconcile: presale models unavailable')
        return out

    # Interval, not the signed grace. The receipt task retries for ~9 minutes
    # (5 tries at 3s then 35 at 15s), so re-driving on the 3-minute grace would
    # stack overlapping chains on the same batch during a long RPC outage.
    interval = max(int(getattr(settings, 'CUSD_PLUS_RECOVERY_INTERVAL_MIN', 15)),
                   grace_min)
    give_up_h = int(getattr(settings, 'CUSD_PLUS_RECOVERY_GIVE_UP_HOURS', 6))
    cutoff = timezone.now() - timedelta(minutes=interval)

    # Selection is driven by UNRESOLVED, not by age alone. A settled purchase
    # never changes its batch, so age-ordered paging let 100 historical
    # confirmed rows occupy the window forever and silently starve every newer
    # one. Filtering in SQL before the slice — and bumping updated_at on each
    # row we touch — makes the page rotate instead.
    unresolved = PresalePurchase.objects.filter(
        id=OuterRef('source_id')).exclude(status='completed')
    live = list(
        SponsoredBatch.objects.filter(
            kind='presale_buy',
            status__in=('sent', 'confirmed'),
            updated_at__lt=cutoff,
            source_id__isnull=False,
        ).exclude(tx_hash='')
        .annotate(_open=Exists(unresolved)).filter(_open=True)
        .order_by('updated_at')[:100]
    )
    if not live:
        return out

    # Purchases that DISAGREE with THEIR OWN live batch: failed despite it, or
    # holding a different (older) attempt's hash, or holding none.
    #
    # Compared per row, not with transaction_hash__in=<every hash on the page>.
    # That set form asks "does this purchase hold ANY live hash", so a row
    # carrying a DIFFERENT batch's hash reads as agreeing and its convergence
    # is skipped — exactly the mismatched-hash case this exists to repair. The
    # page is bounded at 100, so pairing each purchase with its own batch in
    # Python costs nothing. The unique constraint guarantees one live batch per
    # source_id, so this mapping is unambiguous.
    by_id = {b.source_id: b for b in live}
    disagreeing = [
        p.id for p in PresalePurchase.objects.filter(id__in=list(by_id)).only(
            'id', 'status', 'transaction_hash')
        if not (p.status == 'processing'
                and p.transaction_hash == by_id[p.id].tx_hash)
    ]

    disagreeing = set(disagreeing)
    terminal_handoff: list[int] = []
    for batch in live:
        purchase_id = batch.source_id
        was = None
        try:
            with transaction.atomic():
                purchase = PresalePurchase.objects.select_for_update().get(id=purchase_id)
                # REVALIDATE the batch under the lock. It was read before this
                # lock, and a receipt worker can have terminalised it since —
                # in which case its own confirmer owns the outcome, and
                # restoring 'processing' here would overwrite a settled verdict
                # with a stale one.
                fresh = SponsoredBatch.objects.filter(
                    pk=batch.pk, status__in=('sent', 'confirmed')).first()
                if fresh is None:
                    # Terminal now — not ours to converge, but not ours to
                    # abandon either. The receipt task writes reverted /
                    # noop_failed / reorged and returns WITHOUT enqueueing the
                    # domain confirmer, so if the previous chain was lost or
                    # exhausted while the batch was still 'sent', nothing else
                    # will ever settle this purchase and it sits 'processing'
                    # forever. Terminal rows never match this pass again, so
                    # this is the last chance to hand it off.
                    terminal_handoff.append(purchase_id)
                    continue
                batch.status = fresh.status
                if purchase.status == 'completed':
                    continue  # settled; nothing to do
                if purchase_id in disagreeing and not (
                        purchase.status == 'processing'
                        and purchase.transaction_hash == batch.tx_hash):
                    was = purchase.status
                    purchase.status = 'processing'
                    purchase.transaction_hash = batch.tx_hash
                    purchase.save(update_fields=['status', 'transaction_hash'])
        except PresalePurchase.DoesNotExist:
            continue
        except Exception:  # noqa: BLE001 — one bad row must not stop the rest
            logger.exception('reconcile: could not converge purchase %s', purchase_id)
            continue

        if was is not None:
            logger.warning(
                'reconcile: purchase %s was %s while batch %s (%s) is live — '
                'converged to processing on %s', purchase_id, was, batch.id,
                batch.status, batch.tx_hash)
            out['converged'] += 1

        # GIVE UP FIRST, before either enqueue. Both the confirmer and the
        # receipt task retry up to 40 times, so a row that can never resolve
        # amplifies from BOTH — bounding only the receipt still left the
        # confirmer chain unbounded (Codex audit 2026-08-02). A hundred such
        # rows is hundreds of executions a minute, forever, achieving nothing.
        #
        # Only a 'sent' row can be dead this way: 'confirmed' has a real
        # outcome and always deserves its confirmer, however old it is.
        # created_at is the clock, not updated_at — updated_at is rotated by
        # this very pass, so it would never age.
        if (batch.status == 'sent'
                and timezone.now() - batch.created_at > timedelta(hours=give_up_h)):
            logger.error(
                'reconcile: batch %s has been sent and unresolved for over %sh '
                '(purchase %s, tx %s) — NOT re-driving further. This needs a '
                'human: check whether the transaction mined. The purchase stays '
                'processing with a live batch, which is the safe state, and the '
                'reaper will not fail it.',
                batch.id, give_up_h, purchase_id, batch.tx_hash)
            out['abandoned'] += 1
            SponsoredBatch.objects.filter(pk=batch.pk).update(updated_at=timezone.now())
            continue

        # Re-drive the domain confirmer for EVERY unresolved live batch, not
        # only rows we changed. submit_purchase saves the hash and THEN
        # enqueues; a crash in that gap leaves a purchase that already agrees
        # with its batch, so a convergence-only re-drive would never look at it
        # again and a confirmed buy would stay unbooked forever. These tasks
        # are idempotent and now verify kind/source_id before acting.
        current_app.send_task('presale.confirm_bsc_purchase',
                              args=[purchase_id, batch.id])
        out['confirm_requeued'] += 1

        # A 'sent' batch also needs its RECEIPT task: the domain confirmer only
        # retries while the batch stays 'sent', so nothing else advances it.
        if batch.status == 'sent':
            check_sponsored_batch_receipt.apply_async(args=[batch.id])
            out['receipt_requeued'] += 1

        # Bump last. This both spaces the next attempt by `interval` and
        # rotates the page, so a permanently unresolved row cannot re-occupy
        # the window ahead of newer work.
        SponsoredBatch.objects.filter(pk=batch.pk).update(updated_at=timezone.now())

    for purchase_id in terminal_handoff:
        batch = by_id[purchase_id]
        logger.warning(
            'reconcile: batch %s terminalised with purchase %s still open — '
            'handing it to the domain confirmer', batch.id, purchase_id)
        current_app.send_task('presale.confirm_bsc_purchase',
                              args=[purchase_id, batch.id])
        out['confirm_requeued'] += 1
    return out


@shared_task(name='cusd_plus.abandon_stale_quotes')
def abandon_stale_quotes():
    """CREATED rows the user never signed expire after a day — keeps the
    resume list honest."""
    from conversion.models import Conversion

    cutoff = timezone.now() - timedelta(hours=24)
    # Scoped to the savings sagas: 'CREATED' is a saga-only status, but an
    # explicit filter keeps a future Algorand status rename from sweeping
    # rows this task was never meant to touch.
    stale = Conversion.objects.filter(
        conversion_type__in=Conversion.SAVINGS_TYPES,
        status='CREATED', created_at__lt=cutoff, is_deleted=False,
    )
    updated = stale.update(status='ABANDONED', updated_at=timezone.now())
    if updated:
        logger.info('abandoned %d stale cusd+ conversion quotes', updated)


def _card_safe_logo(png_bytes: bytes) -> bytes:
    """FMP serves SOME logos as white glyphs on transparency (dark-UI
    variants) — invisible silhouettes on Confío's white cards (53 of the
    first 420, incl. AMZN/NKE/V/MELI). Detect them (transparent canvas +
    mostly-light opaque pixels) and bake a dark slate rounded chip behind
    the glyph — the locked v2 look (per-ticker colored chips were rejected:
    they read as wrong-brand). Everything else passes through untouched."""
    import io

    from PIL import Image, ImageDraw

    im = Image.open(io.BytesIO(png_bytes)).convert('RGBA')
    px = im.getdata()
    opaque = [(r, g, b) for r, g, b, a in px if a > 128]
    opaque_ratio = len(opaque) / len(px) if len(px) else 0
    light_ratio = (
        sum(1 for r, g, b in opaque if 0.299 * r + 0.587 * g + 0.114 * b > 210)
        / len(opaque) if opaque else 0
    )
    if not (opaque_ratio < 0.95 and light_ratio > 0.45):
        return png_bytes

    side = max(im.size)
    canvas = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).rounded_rectangle(
        [0, 0, side - 1, side - 1], radius=int(side * 0.22), fill=(17, 24, 39, 255),
    )
    glyph = im.copy()
    glyph.thumbnail((int(side * 0.76), int(side * 0.76)), Image.LANCZOS)
    canvas.alpha_composite(glyph, ((side - glyph.width) // 2, (side - glyph.height) // 2))
    out = io.BytesIO()
    canvas.save(out, format='PNG')
    return out.getvalue()


LOGO_MIN_SIDE = 64  # below this a site icon is a blurry favicon, not a logo


def _png_side(content: bytes) -> int:
    import io

    from PIL import Image
    try:
        with Image.open(io.BytesIO(content)) as im:
            return min(im.size)
    except Exception:  # noqa: BLE001 — not an image
        return 0


def _fetch_logo(ticker: str, website: str | None) -> tuple[bytes | None, bool]:
    """The ticker's logo from financialmodelingprep, else (listings it
    doesn't know: Innovator and Franklin ETFs, Take-Two...) the icon of the
    asset's own website, recorded in its GmAssetProfile. Only real images
    of a usable size count; Google answers an unknown site with a 16px
    globe and HTTP 404. Returns (image, came_from_website)."""
    sources = [(f'https://financialmodelingprep.com/image-stock/{ticker}.png', False)]
    if website:
        sources.append(('https://www.google.com/s2/favicons?' + urlencode({'domain': website, 'sz': 256}), True))
    for url, via_website in sources:
        try:
            resp = requests.get(url, timeout=10)
        except requests.RequestException:
            continue                     # a dead first source must not skip the fallback
        if (resp.status_code == 200 and resp.content
                and 'image' in resp.headers.get('Content-Type', '')
                and _png_side(resp.content) >= LOGO_MIN_SIDE):
            return resp.content, via_website
    return None, False


@shared_task(name='cusd_plus.describe_gm_assets')
def describe_gm_assets(limit: int = 40):
    """Describe newly listed Ondo assets (cusd_plus/gm_profiles.py). Runs
    before the logo mirror so a new listing's website is known in time."""
    from .gm_profiles import describe_new_assets
    return describe_new_assets(limit=limit)


@shared_task(name='cusd_plus.mirror_gm_logos')
def mirror_gm_logos():
    """Mirror stock logos into OUR S3 so the app never hotlinks a third
    party (privacy: user IPs stay off financialmodelingprep.com; and no
    dependency on an SLA-less CDN). Idempotent — only fetches tickers whose
    key is missing — so the daily run costs a handful of requests once the
    universe is backfilled. TickerLogo's initial-circle fallback makes any
    residual gap cosmetic."""
    import boto3

    bucket = getattr(settings, 'AWS_PUBLICATIONS_BUCKET', None)
    if not bucket:
        return {'error': 'AWS_PUBLICATIONS_BUCKET not configured'}
    prefix = getattr(settings, 'GM_LOGOS_S3_PREFIX', 'stock-logos/v2/')

    from . import gm_api
    tickers = sorted({
        (item.get('underlyingMarket') or {}).get('ticker')
        for item in gm_api.all_market()
    } - {None, ''})

    s3 = boto3.client('s3', region_name=getattr(settings, 'AWS_S3_REGION', 'eu-central-2'))
    existing: set[str] = set()
    try:
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=prefix):
            existing.update(o['Key'] for o in page.get('Contents', []))
    except Exception:  # noqa: BLE001 — no ListBucket perm → treat all as missing
        logger.warning('gm logo mirror: list failed, falling back to blind puts')

    from blockchain.models import GmAssetProfile
    from .gm_profiles import websites

    # A logo taken from a profile's website is only as right as that
    # profile: once staff hide it or change the website, drop the logo so
    # this run re-fetches it from the corrected source (or shows initials).
    stale = [row for row in GmAssetProfile.objects.exclude(logo_website='')
             if row.is_hidden or row.website != row.logo_website]
    for row in stale:
        key = f'{prefix}{row.ticker}.png'
        try:
            s3.delete_object(Bucket=bucket, Key=key)
        except Exception:  # noqa: BLE001 — retried next run
            logger.warning('gm logo mirror: could not drop %s', key, exc_info=True)
            continue
        existing.discard(key)
        GmAssetProfile.objects.filter(pk=row.pk).update(logo_website='')

    sites = websites()
    mirrored = skipped = 0
    failed = []
    for ticker in tickers:
        key = f'{prefix}{ticker}.png'
        if key in existing:
            skipped += 1
            continue
        try:
            website = sites.get(ticker.upper())
            logo, via_website = _fetch_logo(ticker, website)
            if logo:
                s3.put_object(
                    Bucket=bucket, Key=key, Body=_card_safe_logo(logo),
                    ContentType='image/png',
                    # A website-derived logo can be corrected by staff (see
                    # the drop above): keep caches short so a fix shows in a day.
                    CacheControl=f'public, max-age={86400 if via_website else 604800}',
                )
                if via_website:
                    GmAssetProfile.objects.filter(ticker=ticker.upper()).update(logo_website=website)
                mirrored += 1
            else:
                failed.append(ticker)
        except Exception:  # noqa: BLE001 — one bad logo never stops the sweep
            failed.append(ticker)
    result = {'tickers': len(tickers), 'mirrored': mirrored, 'skipped': skipped, 'dropped': len(stale),
              'failed': len(failed), 'missing': failed[:50]}
    logger.info('gm logo mirror: %s', result)
    return result


# ── Accrual keeper ──────────────────────────────────────────────────────
# The vault accrues lazily (accrue() runs inside every mint/redeem), which
# is enough while there's traffic — but a long-idle vault accumulates
# oracle growth, and once the gap exceeds MAX_ACCRUAL_JUMP_BPS the next
# interaction trips the jump guard: accrual freezes until the Safe calls
# resetOracleBaseline(), and the frozen-window yield becomes surplus
# instead of holder yield. A periodic keeper poke makes that impossible.

# Mirrors the contract's MAX_ACCRUAL_JUMP_BPS (a compile-time constant,
# CusdPlusVault.sol) — sending accrue() past this bound would trip the
# guard on-chain, so the keeper alerts and holds instead.
MAX_ACCRUAL_JUMP_BPS = 200
# Ondo's oracle moves every second, so any read shows growth. Value paths
# accrue on their own; the keeper only sends once a day's yield is pending.
MIN_KEEPER_ACCRUAL_BPS = 1

SEL_ACCRUE = '0xf8ba4cff'            # accrue()
SEL_LAST_ORACLE_PRICE = '0x349f7173' # lastOraclePrice()
SEL_GUARD_TRIPPED = '0x49e7362a'     # oracleGuardTripped()
SEL_GET_PRICE = '0x98d5fdca'         # getPrice() — Ondo USDYOracleWrapper


def _call_uint(to: str, data: str) -> int:
    res = _rpc('eth_call', [{'to': to, 'data': data}, 'latest'])
    return int(res, 16) if res and res != '0x' else 0


@shared_task(name='cusd_plus.accrue_vault')
def accrue_vault():
    """Keeper poke for CusdPlusVault.accrue() (permissionless), signed by
    the BSC sponsor via KMS. Reads first, sends only when about a day of
    yield is pending, so this lands at most ~1 cheap tx/day and is a pure
    no-op otherwise.

    Never sends into a fault: a tripped guard or a jump past the contract
    bound is logged loudly and left for the Safe (resetOracleBaseline),
    since the keeper tripping the guard itself would just convert the
    pending yield into surplus with no human in the loop."""
    from .vault import oracle_address, vault_address

    vault = vault_address()
    oracle = oracle_address()
    if not vault or not oracle:
        return {'skipped': 'unconfigured'}
    if not getattr(settings, 'CUSD_PLUS_ACCRUE_ENABLED', True):
        return {'skipped': 'disabled'}

    try:
        if _call_uint(vault, SEL_GUARD_TRIPPED):
            logger.error('cUSD+ accrue keeper: oracle guard is TRIPPED — '
                         'accrual frozen until the Safe calls resetOracleBaseline()')
            return {'skipped': 'guard_tripped'}
        last = _call_uint(vault, SEL_LAST_ORACLE_PRICE)
        p = _call_uint(oracle, SEL_GET_PRICE)
    except Exception as exc:  # noqa: BLE001 — read failure: retry next run
        logger.warning('cUSD+ accrue keeper: chain read failed: %s', exc)
        return {'skipped': 'read_failed'}

    if not last or not p:
        logger.warning('cUSD+ accrue keeper: zero read (last=%s p=%s)', last, p)
        return {'skipped': 'zero_read'}
    if p == last:
        return {'skipped': 'no_step'}  # oracle hasn't moved — free no-op
    if p < last or ((p - last) * 10_000) // last > MAX_ACCRUAL_JUMP_BPS:
        logger.error('cUSD+ accrue keeper: oracle move would trip the jump '
                     'guard (last=%s new=%s) — holding for investigation', last, p)
        return {'skipped': 'would_trip_guard', 'last': last, 'price': p}
    if ((p - last) * 10_000) // last < MIN_KEEPER_ACCRUAL_BPS:
        return {'skipped': 'below_keeper_step'}

    try:
        from blockchain.evm_kms_signer import get_bsc_sponsor_signer_from_settings
        signer = get_bsc_sponsor_signer_from_settings()
    except Exception as exc:  # noqa: BLE001 — signing dark ≠ task failure
        logger.info('cUSD+ accrue keeper: signer unavailable (%s)', exc)
        return {'skipped': 'signer_unavailable'}

    try:
        sender = signer.address
        nonce = int(_rpc('eth_getTransactionCount', [sender, 'pending']), 16)
        gas_price = max(int(_rpc('eth_gasPrice', []), 16),
                        int(getattr(settings, 'CUSD_PLUS_GAS_PRICE_FLOOR_WEI', 50_000_000)))
        # accrue() is a couple of sstores plus the oracle's range walk;
        # generous limit, unused gas is not charged.
        gas_limit = int(getattr(settings, 'CUSD_PLUS_ACCRUE_GAS_LIMIT', 300_000))
        if int(_rpc('eth_getBalance', [sender, 'latest']), 16) < gas_limit * gas_price:
            logger.error('cUSD+ accrue keeper: sponsor BNB too low — refill needed')
            return {'skipped': 'sponsor_low'}
        raw, txh = signer.sign_transaction({
            'chainId': settings.BSC_CHAIN_ID, 'nonce': nonce, 'gasPrice': gas_price,
            'gas': gas_limit, 'to': vault, 'value': 0, 'data': SEL_ACCRUE,
        })
        sent = _rpc('eth_sendRawTransaction', [raw])
        logger.info('cUSD+ accrue sent (oracle %s → %s): %s', last, p, sent)
        return {'sent': sent, 'last': last, 'price': p}
    except Exception as exc:  # noqa: BLE001 — next scheduled run retries
        logger.exception('cUSD+ accrue keeper send failed: %s', exc)
        return {'skipped': 'send_failed'}


# Rough gas for one median sponsored batch, used only to turn the sponsor's
# remaining balance into a legible "≈N ops left". Measured 2026-08-03 across
# the 39 batches the sponsor had broadcast: send_cusd_plus 92k at the low end,
# subscribe/send_redeem ~443k at the high end. Deliberately the pessimistic
# end — a runway estimate that flatters itself is worse than none.
SPONSOR_OPS_GAS_ESTIMATE = 450_000


@shared_task(name='cusd_plus.check_sponsor_balance')
def check_sponsor_balance():
    """Warn before the BSC sponsor hot key runs dry.

    One key broadcasts every user-facing BSC operation — sends, payments,
    payroll payouts, invite claims, presale buys — so when it empties they
    all fail simultaneously, and the only symptom is a wall of 'insufficient
    funds' in the worker logs long after users started seeing errors. The
    accrue keeper already refuses to send on a low balance, but it only
    notices on the ~1 run/day where the oracle actually stepped.

    Read-only: never moves funds. Topping the sponsor up is a human decision
    (see the key-custody rules in the BSC/EVM KMS runbook)."""
    if not getattr(settings, 'BSC_SPONSOR_BALANCE_ALERTS_ENABLED', True):
        return {'skipped': 'disabled'}

    address = getattr(settings, 'BSC_SPONSOR_ADDRESS', None)
    if not address:
        return {'skipped': 'unconfigured'}

    try:
        balance = int(_rpc('eth_getBalance', [address, 'latest']), 16)
        gas_price = max(int(_rpc('eth_gasPrice', []), 16),
                        int(getattr(settings, 'CUSD_PLUS_GAS_PRICE_FLOOR_WEI', 50_000_000)))
    except Exception as exc:  # noqa: BLE001 — RPC blip: next run retries
        logger.warning('BSC sponsor balance check: chain read failed: %s', exc)
        return {'skipped': 'read_failed'}

    warn = int(getattr(settings, 'BSC_SPONSOR_BALANCE_WARN_WEI', 50_000_000_000_000_000))
    crit = int(getattr(settings, 'BSC_SPONSOR_BALANCE_CRITICAL_WEI', 20_000_000_000_000_000))
    # The 1.2x buffer the sponsored paths add on top of the floor.
    ops_left = balance // (SPONSOR_OPS_GAS_ESTIMATE * ((gas_price * 12) // 10) or 1)
    bnb = balance / 1e18

    if balance < crit:
        logger.error(
            'BSC sponsor CRITICALLY low: %s holds %.6f BNB (~%s sponsored ops left '
            'at %.3f gwei). Every BSC send/pay/payroll/invite fails when this hits '
            'zero — refill now.', address, bnb, ops_left, gas_price / 1e9)
        return {'level': 'critical', 'balance_wei': balance, 'ops_left': ops_left}
    if balance < warn:
        logger.warning(
            'BSC sponsor low: %s holds %.6f BNB (~%s sponsored ops left at '
            '%.3f gwei) — schedule a refill.', address, bnb, ops_left, gas_price / 1e9)
        return {'level': 'warning', 'balance_wei': balance, 'ops_left': ops_left}

    logger.info('BSC sponsor balance OK: %.6f BNB (~%s ops)', bnb, ops_left)
    return {'level': 'ok', 'balance_wei': balance, 'ops_left': ops_left}


@shared_task(name='cusd_plus.snapshot_savings_daily')
def snapshot_savings_daily():
    """Daily cUSD+ price + holdings snapshot for "Tu ahorro ganó" (Tu mes).
    Logic and failure rules: cusd_plus/savings_snapshots.py."""
    from .savings_snapshots import snapshot_day
    try:
        status = snapshot_day()
    except Exception:  # noqa: BLE001 — no row = that day stays unknown (fail closed)
        logger.exception('savings snapshot failed; the day stays unknown')
        return 'error'
    logger.info('savings snapshot: %s', status)
    return status


@shared_task(name='cusd_plus.snapshot_crypto_prices', ignore_result=True)
def snapshot_crypto_prices():
    """PancakeSwap prices for the crypto catalog (no-op while disabled)."""
    if not getattr(settings, 'CRYPTO_ENABLED', False):
        return 0
    from .crypto_prices import snapshot_prices

    return snapshot_prices()


@shared_task(name='cusd_plus.sync_perps_markets', ignore_result=True)
def sync_perps_markets():
    """Hyperliquid market list for Futuros (no-op while disabled)."""
    if not getattr(settings, 'PERPS_ENABLED', False):
        return None
    from .perps_catalog import sync_markets

    return sync_markets()


@shared_task(name='cusd_plus.reconcile_perps_positions', ignore_result=True)
def reconcile_perps_positions():
    """Advance in-flight Futuros positions from observed facts (Relay status,
    Hyperliquid fills and balances). Never signs anything."""
    if not getattr(settings, 'PERPS_TRADING_ENABLED', False):
        return 0
    from django.core.cache import cache

    # One sweep at a time: a slow run (Hyperliquid or Relay lagging) must not
    # overlap the next beat and repeat its reads and signed re-posts. The
    # sweep stops itself before the lock can lapse, and releases only its own.
    import time
    import uuid

    token = uuid.uuid4().hex
    if not cache.add(PERPS_RECONCILE_LOCK, token, PERPS_RECONCILE_LOCK_S):
        return 0
    try:
        from .hyperliquid import reads_until

        deadline = time.monotonic() + PERPS_RECONCILE_BUDGET_S
        with reads_until(deadline):
            return _reconcile_perps_positions(deadline=deadline)
    finally:
        if cache.get(PERPS_RECONCILE_LOCK) == token:
            cache.delete(PERPS_RECONCILE_LOCK)


PERPS_RECONCILE_LOCK = 'perps_reconcile_lock'
# No Hyperliquid read starts past the budget (hyperliquid.reads_until), so a
# sweep ends within the budget plus one read (≤20s) and a few single Relay
# or /exchange calls: far inside the lock. A crashed worker's lock lapses
# within 15 minutes.
PERPS_RECONCILE_LOCK_S = 900
PERPS_RECONCILE_BUDGET_S = 180


def _reconcile_perps_positions(deadline: float):
    import time

    from blockchain.models import PerpPosition

    from .hyperliquid import SweepDeadline
    from .perps_flow import reconcile_position

    moved = 0
    # Money in motion: every row, every run. Open positions: the 300 checked
    # longest ago (each check touches updated_at, so the window rotates).
    in_motion = list(PerpPosition.objects.filter(
        state__in=('bridging', 'funded', 'returning', 'refunded', 'landed'),
    ).select_related('market'))
    open_ = list(PerpPosition.objects.filter(state='open').select_related('market').order_by('updated_at')[:300])
    with_changes = list(PerpPosition.objects.filter(margin_changes__state='bridging')
                        .exclude(state__in=PerpPosition.TERMINAL_STATES)
                        .select_related('market').distinct())
    seen = set()
    for position in in_motion + with_changes + open_:
        if time.monotonic() > deadline:
            break  # the rest next beat (money in motion comes first)
        if position.pk in seen:
            continue
        seen.add(position.pk)
        before = position.state
        try:
            if reconcile_position(position) != before:
                moved += 1
        except SweepDeadline:
            break  # this row unwound untouched past its last committed step; next beat resumes
        except Exception:  # noqa: BLE001 — one bad row never stops the sweep
            logger.exception('perps reconcile failed for position %s', position.id)
    return moved


@shared_task(name='cusd_plus.relay_cache_heartbeat', ignore_result=True)
def relay_cache_heartbeat():
    """Prove to sponsor-signing ops commands that they share this Redis
    (sponsor_7702.require_shared_nonce_lock). Expires after 3 missed beats."""
    import socket
    from django.core.cache import cache
    from django.utils import timezone

    from .sponsor_7702 import RELAY_CACHE_HEARTBEAT_KEY

    cache.set(RELAY_CACHE_HEARTBEAT_KEY,
              {'host': socket.gethostname(), 'at': timezone.now().isoformat()}, 180)


@shared_task(name='cusd_plus.refresh_fee_ledger_summary', ignore_result=True)
def refresh_fee_ledger_summary_task():
    """Admin fee-by-source summary, off the request path."""
    from django.core.cache import cache

    from .metrics import refresh_fee_ledger_summary

    try:
        refresh_fee_ledger_summary()
    finally:
        cache.delete('confio_fee_ledger_summary:refreshing')
