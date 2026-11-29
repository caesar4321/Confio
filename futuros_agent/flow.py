"""Futuros for agents, the server side (docs/designs/futuros-agent-account.md §3, §8b, §9).

A round trip, one open per pull (the full 0.9% out and in, every time):

  pulling    Relay quote to the member's Hyper account, checked like the spender, and
             ConfioFuturosSpender.pullToHyper sent from BSC (cardPull: the 0.9% exit, the signed cap)
  bridging   pulled; Relay credits the Hyper account on HyperCore
  funded     credited: the bot's signed Open is relayed
  opening    open sent; CoreWriter runs it a few seconds later
  open       a position (or unfilled: the IOC did not fill; the bot may send another Open)
  closing    the bot's signed Close relayed (or the venue closed it: liquidation, a reduce-only fill)
  flat       no position: core HYPE funded if needed, sweep perp → spot → HyperEVM (allowed to anyone once a
             trade certainly happened)
  sweeping   USDC arriving on HyperEVM
  returning  sendHome for a Relay order checked like the contract; USDT lands on the Cuenta inteligente, where
             the existing convertUsdt sweep re-enters it (the 0.9% entry)
  done

Every step moves only on what the chains say (reconcile). Nothing here can trade: an Open or a Close is the
bot's signature; Confío carries it and pays gas. Nothing here can send money anywhere but home: the contract
allows nothing else.
"""
from __future__ import annotations

import logging
import secrets
import time
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import abi, core, hyperevm, relay
from .models import FuturosAgentAccount, FuturosAgentSignature, FuturosRound, HyperEvmTx

logger = logging.getLogger(__name__)

WAD = 10 ** 18
FIRST_MIN_MARGIN_USD = Decimal('12')   # as the personal path: Hyperliquid's US$1 activation on a first deposit
MIN_MARGIN_USD = Decimal('10')
MAX_MARGIN_USD = Decimal('25000')
OPEN_SETTLE_SECONDS = 300              # ConfioHyperAccount.OPEN_SETTLE
# A bot's Open must still be valid once the money is there (BSC pull + Relay: minutes).
MIN_OPEN_DEADLINE_SECONDS = 20 * 60
MAX_DEADLINE_SECONDS = 24 * 3600
MAX_PRICE_DEVIATION_BPS = 1_000        # the contract's
# What a Relay out quote may lose on the way, for the leverage pre-check (the contract checks the real credit).
CREDIT_ESTIMATE_BPS = 9_700
DUST_USD6 = 500_000
EVM_WEI_STEP = 100
GAS = {'futuros_open': 400_000, 'futuros_close': 400_000, 'futuros_sweep': 500_000, 'futuros_home': 900_000,
       'futuros_core_gas': 200_000, 'futuros_grant': 600_000, 'futuros_revoke': 200_000,
       'futuros_create': 7_000_000, 'futuros_end': 300_000}
# The owner's Grant must still be valid once the account is deployed (a large block: about a minute, more if busy).
SIGNATURE_TTL_SECONDS = 2 * 3600

MESSAGES = {
    'futuros_unavailable': 'Futuros para tu bot no está disponible por ahora.',
    'futuros_setup_required': 'Primero configura Futuros para tu bot en Perfil → Clave de API.',
    'key_not_granted': 'Tu clave de API no tiene permiso para operar este mercado en tu cuenta de Futuros.',
    'bad_instruction': 'Instrucción no válida. Revisa los campos en /api/agent/v1/.',
    'bad_instruction_signature': 'La instrucción no está firmada por tu clave de API.',
    'instruction_expires_too_soon': 'La instrucción debe valer al menos 20 minutos (deadline).',
    'instruction_deadline_too_far': 'La instrucción no puede valer más de 24 horas.',
    'below_minimum': 'El monto está por debajo del mínimo.',
    'above_maximum': 'Ese monto supera el máximo por operación.',
    'over_key_limit': 'Esa orden supera los límites que le diste a tu bot.',
    'price_off_market': 'El precio límite está a más del 10% del precio de mercado.',
    'round_in_progress': 'Ya hay una operación en curso en tu cuenta de Futuros. Ciérrala o espera a que vuelva el '
                         'dinero.',
    'no_open_round': 'No hay una operación abierta para cerrar.',
    'not_retryable': 'Esta operación ya no admite otra apertura: el dinero debe volver primero.',
    'cap_exceeded': 'Esa operación supera tu límite de Futuros del período. Súbelo en la app con Confío Face.',
    'futuros_rule_required': 'Primero firma tu límite de Futuros en la app, con Confío Face.',
    'insufficient_dollars': 'Tu Cuenta inteligente no tiene dólares suficientes para esta operación.',
    'client_order_id_reused': 'Ya usaste ese client_order_id para otra orden.',
    'product_not_available': 'Los futuros no están disponibles para tu cuenta.',
    'round_busy': 'Tu operación se está procesando en este momento. Intenta de nuevo en unos segundos.',
    'nonce_used': 'Ese nonce ya se usó. Firma la instrucción con un nonce nuevo.',
}


class FuturosRefused(Exception):
    def __init__(self, code: str, status: int = 400, message: str | None = None):
        self.code = code
        self.status = status
        self.message = message or MESSAGES.get(code, MESSAGES['bad_instruction'])
        super().__init__(code)


# ── configuration ───────────────────────────────────────────────────────

def factory_address() -> str:
    return (getattr(settings, 'HYPER_ACCOUNT_FACTORY_ADDRESS', '') or '').lower()


def spender_address() -> str:
    return (getattr(settings, 'FUTUROS_SPENDER_ADDRESS', '') or '').lower()


def enabled() -> bool:
    """Futuros for agents is live once its contracts and relayer are configured (deploy steps: futuros-canary.md
    then the member deployment); there is no other switch."""
    return bool(hyperevm.enabled() and spender_address() and factory_address())


def core_gas_wei() -> int:
    return int(getattr(settings, 'FUTUROS_CORE_GAS_WEI', 10 ** 16))


# ── the member's account ────────────────────────────────────────────────

def account_of(user):
    return FuturosAgentAccount.objects.filter(user=user, factory=factory_address()).order_by('-pk').first()


def ensure_account(user) -> FuturosAgentAccount:
    """The member's account row (owner = personal wallet, home = Cuenta inteligente), its address the factory's own
    prediction. Deployed later (deploy)."""
    from smart_account.context import own_account, personal_account
    personal, own = personal_account(user), own_account(user)
    owner = (getattr(personal, 'bsc_address', '') or '').lower()
    home = (getattr(own, 'contract_address', '') or '').lower()
    if not owner or not home:
        raise FuturosRefused('futuros_setup_required', 409)
    factory = factory_address()
    found = FuturosAgentAccount.objects.filter(factory=factory, owner=owner, home=home).first()
    if found is not None:
        return found
    address = core.predicted(factory, owner, home)
    try:
        with transaction.atomic():
            return FuturosAgentAccount.objects.create(user=user, owner=owner, home=home, factory=factory,
                                                      address=address)
    except IntegrityError:
        return FuturosAgentAccount.objects.get(factory=factory, owner=owner, home=home)


def deploy(account: FuturosAgentAccount):
    """factory.create(owner, home) from the large-block deployer, once."""
    if account.deployed:
        return None
    if core.has_code(account.address):
        FuturosAgentAccount.objects.filter(pk=account.pk).update(deployed=True)
        account.deployed = True
        return None
    row, _ = hyperevm.send('futuros_create', account.address, account.factory,
                           abi.create_call(account.owner, account.home), gas=GAS['futuros_create'], role='deployer')
    FuturosAgentAccount.objects.filter(pk=account.pk, create_tx__isnull=True).update(create_tx=row)
    return row


# ── owner signatures (the app) ──────────────────────────────────────────

def prepare_grant(user, key_address: str, max_leverage: int, max_margin_usd: Decimal, assets: list[int]):
    account = ensure_account(user)
    if not 1 <= int(max_leverage) <= 50 or not assets or len(assets) > 64 or any(
            not isinstance(a, int) or a < 0 or a >= 10_000 for a in assets):
        raise FuturosRefused('bad_instruction')
    max_margin = int((Decimal(max_margin_usd) * 10 ** 6).to_integral_value(rounding=ROUND_DOWN))
    if max_margin <= 0:
        raise FuturosRefused('bad_instruction')
    row = FuturosAgentSignature.objects.create(
        account=account, user=user, kind='grant', key=key_address.lower(),
        terms={'maxLeverage': int(max_leverage), 'maxMargin': max_margin, 'assets': sorted(set(assets))},
        nonce=str(secrets.randbits(128)), deadline=int(time.time()) + SIGNATURE_TTL_SECONDS)
    return row, grant_typed(row)


def _message(row) -> dict:
    if row.kind == 'grant':
        from eth_utils import to_checksum_address
        return {'key': to_checksum_address(row.key), 'maxLeverage': row.terms['maxLeverage'],
                'maxMargin': row.terms['maxMargin'], 'assets': row.terms['assets'], 'nonce': int(row.nonce),
                'deadline': int(row.deadline)}
    from eth_utils import to_checksum_address
    return {'key': to_checksum_address(row.key), 'nonce': int(row.nonce), 'deadline': int(row.deadline)}


def grant_typed(row) -> dict:
    return abi.typed('Grant' if row.kind == 'grant' else 'Revoke', row.account.address, _message(row))


def prepare_revoke(user, key_address: str):
    account = account_of(user)
    if account is None:
        raise FuturosRefused('futuros_setup_required', 409)
    row = FuturosAgentSignature.objects.create(account=account, user=user, kind='revoke', key=key_address.lower(),
                                               nonce=str(secrets.randbits(128)),
                                               deadline=int(time.time()) + SIGNATURE_TTL_SECONDS)
    return row, grant_typed(row)


def submit_signature(row, signature: str) -> None:
    """The owner signed it: check it is the owner's, then carry it (after the account is deployed)."""
    kind = 'Grant' if row.kind == 'grant' else 'Revoke'
    if row.state != 'prepared' or row.deadline <= time.time() + 60:
        raise FuturosRefused('bad_instruction')
    signer = abi.recover(kind, row.account.address, _message(row), signature)
    if signer != row.account.owner:
        raise FuturosRefused('bad_instruction_signature')
    FuturosAgentSignature.objects.filter(pk=row.pk, state='prepared').update(signature=signature, state='sent')
    from .tasks import advance_signature
    transaction.on_commit(lambda: advance_signature.delay(row.pk))


def advance_signature_row(row) -> None:
    """Deploy the account if needed, then relay the Grant/Revoke once."""
    account = row.account
    if not account.deployed:
        tx = deploy(account)
        if tx is not None:
            state = hyperevm.resolve(tx)
            if state != 'confirmed':
                return
        if not core.has_code(account.address):
            return
        FuturosAgentAccount.objects.filter(pk=account.pk).update(deployed=True)
    kind = 'futuros_grant' if row.kind == 'grant' else 'futuros_revoke'
    calldata = abi.grant_call(_message(row), row.signature) if row.kind == 'grant' \
        else abi.revoke_call(_message(row), row.signature)
    tx = row.tx
    if tx is None:
        try:
            tx, _ = hyperevm.send(kind, str(row.internal_id), account.address, calldata, gas=GAS[kind])
        except hyperevm.HyperEvmError as exc:
            if exc.code == 'simulation_reverted':
                FuturosAgentSignature.objects.filter(pk=row.pk).update(state='failed', error_code='reverted')
            return
        FuturosAgentSignature.objects.filter(pk=row.pk).update(tx=tx)
    state = hyperevm.resolve(tx)
    if state == 'confirmed':
        FuturosAgentSignature.objects.filter(pk=row.pk).update(state='done')
    elif state in ('reverted', 'dropped'):
        FuturosAgentSignature.objects.filter(pk=row.pk).update(state='failed', error_code=state)


# ── placing an open (the API) ───────────────────────────────────────────

def _usd(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise FuturosRefused('bad_instruction')
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise FuturosRefused('bad_instruction') from exc
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal('0.01'), ROUND_DOWN):
        raise FuturosRefused('bad_instruction')
    return amount


def _checked_instruction(kind: str, key, account, raw, signature):
    try:
        message = abi.open_message(raw) if kind == 'Open' else abi.close_message(raw)
    except ValueError as exc:
        raise FuturosRefused('bad_instruction') from exc
    if not isinstance(signature, str) or abi.recover(kind, account.address, message, signature) != key.address:
        raise FuturosRefused('bad_instruction_signature', 401)
    now = time.time()
    if message['deadline'] > now + MAX_DEADLINE_SECONDS:
        raise FuturosRefused('instruction_deadline_too_far')
    return message


def _grant_of(account, key_address: str):
    """(live, maxLeverage, maxMargin usd6) the chain holds for this key."""
    from eth_abi import decode, encode
    from eth_utils import keccak
    data = keccak(text='keys(address)')[:4] + encode(['address'], [key_address])
    live, lev, margin, _epoch = decode(['bool', 'uint32', 'uint64', 'uint64'],
                                       bytes.fromhex(hyperevm.eth_call(account.address, '0x' + data.hex())[2:]))
    return live, lev, margin


def _preflight(account, key, message, credit: int, margin_usd6: int) -> None:
    """What the contract would refuse at open, checked before any money moves (the real check is the chain's):
    `credit` is what will be (or is) on HyperCore, `margin_usd6` what the key's money limit is held to."""
    if not core.can_trade(account.address, key.address, message['asset']):
        raise FuturosRefused('key_not_granted', 403)
    live, max_lev, max_margin = _grant_of(account, key.address)
    if not live:
        raise FuturosRefused('key_not_granted', 403)
    if margin_usd6 > max_margin:
        raise FuturosRefused('over_key_limit')
    from eth_abi import decode, encode
    raw_mark = decode(['uint64'], bytes.fromhex(hyperevm.eth_call(
        '0x' + format(0x806, '040x'), '0x' + encode(['uint32'], [message['asset']]).hex())[2:]))[0]
    info = decode(['(string,uint32,uint8,uint8,bool)'], bytes.fromhex(hyperevm.eth_call(
        '0x' + format(0x80a, '040x'), '0x' + encode(['uint32'], [message['asset']]).hex())[2:]))[0]
    mark = raw_mark * 10 ** info[2] * 100
    if mark <= 0:
        raise FuturosRefused('price_off_market')
    lo, hi = mark * (10_000 - MAX_PRICE_DEVIATION_BPS) // 10_000, mark * (10_000 + MAX_PRICE_DEVIATION_BPS) // 10_000
    if not lo <= message['limitPx'] <= hi:
        raise FuturosRefused('price_off_market')
    px = max(message['limitPx'], mark)
    if px * message['sz'] > credit * max_lev * 10 ** 10:
        raise FuturosRefused('over_key_limit')




# ── one actor per round at a time ───────────────────────────────────────
# The API (place_*) and the Celery steps both move a round; each takes this lock first, so a quote, a send and
# the row update that records them are one actor's, never two.

ROUND_LOCK_SECONDS = 120


class _Busy(Exception):
    pass


def _lock_round(row_id: int):
    from contextlib import contextmanager

    from django.core.cache import cache

    @contextmanager
    def held():
        name, token = f'futuros_round_lock:{row_id}', secrets.token_hex(8)
        if not cache.add(name, token, timeout=ROUND_LOCK_SECONDS):
            raise _Busy()
        try:
            yield
        finally:
            if cache.get(name) == token:
                cache.delete(name)
    return held()


def _locked_api(row, fn):
    try:
        with _lock_round(row.pk):
            row.refresh_from_db()
            return fn(row)
    except _Busy as exc:
        raise FuturosRefused('round_busy', 409) from exc


def _read(address, asset):
    """core.read for the API: an unreadable chain is a 503, never a 500."""
    try:
        return core.read(address, asset)
    except Exception as exc:  # noqa: BLE001
        logger.warning('futuros: chain unreadable', exc_info=True)
        raise FuturosRefused('futuros_unavailable', 503) from exc


def _nonce_used(account, signer: str, nonce: int) -> bool:
    from eth_abi import decode, encode
    from eth_utils import keccak
    data = keccak(text='nonceUsed(address,uint256)')[:4] + encode(['address', 'uint256'], [signer, nonce])
    return decode(['bool'], bytes.fromhex(hyperevm.eth_call(account.address, '0x' + data.hex())[2:]))[0]


def _sid(row, tag: str, *parts) -> str:
    """A HyperEvmTx source id for one step of one round (80 characters at most, whatever the nonce)."""
    import hashlib
    digest = hashlib.sha256(':'.join(str(p) for p in parts).encode()).hexdigest()[:16] if parts else ''
    return f'{row.internal_id}:{tag}' + (f':{digest}' if digest else '')


def left_usd6(state) -> int:
    """Everything the account still holds, in USD (6 decimals): perp, spot USDC, HyperEVM USDC."""
    return max(state.account_value_usd6, 0) + state.spot_usdc_wei8 // 100 + state.evm_usdc6


# ── placing (the API) ───────────────────────────────────────────────────

def place_open(key, body: dict, meta: dict, request_id: str):
    """(round, created) for a bot's open. Raises FuturosRefused before anything moves."""
    from agent_api import products
    from smart_account import purchases
    if not enabled():
        raise FuturosRefused('futuros_unavailable', 503)
    user = key.user
    client_id = body.get('client_order_id')
    found = FuturosRound.objects.filter(user=user, client_order_id=client_id).first() if client_id else None
    if found is None and client_id:
        found = FuturosRound.objects.filter(user=user, facts__retry_ids__has_key=client_id).first()
        if found is not None:
            if found.facts['retry_ids'][client_id] != body.get('instruction'):
                raise FuturosRefused('client_order_id_reused', 409)
            return found, False
    if found is not None:
        if found.open_instruction != body.get('instruction'):
            raise FuturosRefused('client_order_id_reused', 409)
        return found, False
    account = account_of(user)
    if account is None or not account.deployed:
        raise FuturosRefused('futuros_setup_required', 409)
    message = _checked_instruction('Open', key, account, body.get('instruction'), body.get('signature'))
    if message['asset'] >= 10_000:
        raise FuturosRefused('bad_instruction')
    if message['deadline'] < time.time() + MIN_OPEN_DEADLINE_SECONDS:
        raise FuturosRefused('instruction_expires_too_soon')
    access = products.access(user, meta, 'futuros')
    if not access.available or not access.can_open:
        raise FuturosRefused('product_not_available', 403, access.message)
    try:
        if _nonce_used(account, key.address, message['nonce']):
            raise FuturosRefused('nonce_used')
    except FuturosRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FuturosRefused('futuros_unavailable', 503) from exc
    live = FuturosRound.objects.filter(account=account, state__in=FuturosRound.LIVE).first()
    if live is not None:
        # A retry: a new signed Open on money already there whose IOC did not fill.
        return _locked_api(live, lambda row: _retry_open(row, key, message, body, client_id)), False
    margin_usd = _usd(body.get('margin_usd'))
    chain = _read(account.address, message['asset'])
    if chain.traded and left_usd6(chain) > DUST_USD6:
        # An earlier round trip's money is still there: it goes home first.
        raise FuturosRefused('round_in_progress', 409)
    first = not chain.exists
    if margin_usd < (FIRST_MIN_MARGIN_USD if first else MIN_MARGIN_USD):
        raise FuturosRefused('below_minimum')
    if margin_usd > MAX_MARGIN_USD:
        raise FuturosRefused('above_maximum')
    try:
        _preflight(account, key, message, int(margin_usd * 10 ** 6) * CREDIT_ESTIMATE_BPS // 10_000,
                   int(margin_usd * 10 ** 6))
    except FuturosRefused:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FuturosRefused('futuros_unavailable', 503) from exc
    usdt_wei = int(margin_usd * WAD)
    standing = purchases.standing(user, usdt_wei, spender=spender_address())
    if standing.code != 'pay':
        raise FuturosRefused({'cap': 'cap_exceeded', 'no_rule': 'futuros_rule_required', 'move': 'insufficient_dollars',
                              'topup': 'insufficient_dollars'}.get(standing.code, 'futuros_unavailable'), 409)
    try:
        with transaction.atomic():
            row = FuturosRound.objects.create(
                user=user, account=account, agent_key=key, client_order_id=client_id or secrets.token_hex(8),
                request_id=request_id, margin_usdt_wei=str(usdt_wei), asset=message['asset'],
                open_instruction=body.get('instruction'), open_signature=body.get('signature'),
                facts={'rule_id': int(standing.rule.onchain_id), 'first_deposit': first})
    except IntegrityError as exc:
        raise FuturosRefused('round_in_progress', 409) from exc
    _schedule(row.pk)
    return row, True


def _retry_open(row, key, message, body, client_id):
    if row.state != 'unfilled':
        raise FuturosRefused('round_in_progress', 409)
    if row.open_instruction and abi.open_message(row.open_instruction)['nonce'] == message['nonce']:
        raise FuturosRefused('nonce_used')
    credit = int(row.credited_usd6 or 0)
    if credit <= DUST_USD6:
        raise FuturosRefused('not_retryable', 409)
    _preflight(row.account, key, message, credit, credit)
    retry_ids = dict((row.facts or {}).get('retry_ids') or {})
    if client_id:
        if client_id in retry_ids or client_id == row.client_order_id:
            raise FuturosRefused('client_order_id_reused', 409)
        retry_ids[client_id] = body.get('instruction')
    won = FuturosRound.objects.filter(pk=row.pk, state='unfilled').update(
        open_instruction=body.get('instruction'), open_signature=body.get('signature'), open_signer=key.address,
        open_tx=None, state='funded', error_code='', facts={**(row.facts or {}), 'retry_ids': retry_ids},
        updated_at=timezone.now())
    if not won:
        raise FuturosRefused('round_busy', 409)
    _schedule(row.pk)
    row.refresh_from_db()
    return row


def _round_for_actions(user):
    account = account_of(user)
    if account is None:
        raise FuturosRefused('no_open_round', 409)
    row = FuturosRound.objects.filter(account=account, state__in=FuturosRound.LIVE).first()
    if row is None:
        raise FuturosRefused('no_open_round', 409)
    return account, row


def place_close(key, body: dict):
    """A signed Close for the live round by the member's API key (the chain decides whether that key may trade
    this market). The owner's own Close comes from the app (owner_close)."""
    account, row = _round_for_actions(key.user)
    return _close(account, row, key.address, body)


def owner_close(user, body: dict):
    account, row = _round_for_actions(user)
    return _close(account, row, account.owner, body)


def owner_sweep(user, body: dict):
    account, row = _round_for_actions(user)
    return _sweep_signed(account, row, account.owner, body)


def _close(account, row, signer, body):
    message_raw, signature = body.get('instruction'), body.get('signature')
    try:
        message = abi.close_message(message_raw)
    except ValueError as exc:
        raise FuturosRefused('bad_instruction') from exc
    if not isinstance(signature, str) or abi.recover('Close', account.address, message, signature) != signer:
        raise FuturosRefused('bad_instruction_signature', 401)
    if message['asset'] != row.asset:
        raise FuturosRefused('bad_instruction')

    def write(row):
        if row.state not in ('open', 'closing'):
            raise FuturosRefused('no_open_round', 409)
        won = FuturosRound.objects.filter(pk=row.pk, state=row.state).update(
            close_instruction=message_raw, close_signature=signature, close_signer=signer, close_tx=None,
            state='closing', updated_at=timezone.now())
        if not won:
            raise FuturosRefused('round_busy', 409)
        _schedule(row.pk)
        row.refresh_from_db()
        return row
    return _locked_api(row, write)


def owner_action_typed(account, row, action: str) -> dict | list:
    """Typed data for the owner's Close (the whole position, IOC 1% through the mark) or two Sweeps."""
    deadline = int(time.time()) + 3600
    if action == 'sweep':
        return [abi.typed('Sweep', account.address, {'nonce': secrets.randbits(128), 'deadline': deadline})
                for _ in range(2)]
    state = _read(account.address, row.asset)
    if state.position_szi == 0:
        raise FuturosRefused('no_open_round', 409)
    from eth_abi import decode, encode
    raw = decode(['uint64'], bytes.fromhex(hyperevm.eth_call(
        '0x' + format(0x806, '040x'), '0x' + encode(['uint32'], [row.asset]).hex())[2:]))[0]
    info = decode(['(string,uint32,uint8,uint8,bool)'], bytes.fromhex(hyperevm.eth_call(
        '0x' + format(0x80a, '040x'), '0x' + encode(['uint32'], [row.asset]).hex())[2:]))[0]
    mark = raw * 10 ** info[2] * 100
    px = mark * (101 if state.position_szi < 0 else 99) // 100
    human = round(float(f'{px / 1e8:.5g}'), max(0, 6 - info[2]))
    # The precompile's szi is in szDecimals units; CoreWriter's sz is 1e8 × the size.
    sz = abs(state.position_szi) * 10 ** (8 - info[2])
    return abi.typed('Close', account.address, {
        'asset': row.asset, 'limitPx': int(round(human * 1e8)), 'sz': sz, 'tif': 3, 'cloid': 0,
        'nonce': secrets.randbits(128), 'deadline': deadline})


def place_sweep(key, body: dict):
    """Signed Sweeps (the bot's, or the owner's from the app): the money goes home without another trade (an IOC
    that did not fill, an Open that expired or was refused on the way, money that rose without a close). One to
    three: the first moves perp to spot, the next spot to HyperEVM (CoreWriter runs each a few seconds late)."""
    account, row = _round_for_actions(key.user)
    return _sweep_signed(account, row, key.address, body)


def _sweep_signed(account, row, signer, body):
    sweeps = body.get('sweeps')
    if not isinstance(sweeps, list) or not 1 <= len(sweeps) <= 3:
        raise FuturosRefused('bad_instruction')
    checked = []
    for item in sweeps:
        if not isinstance(item, dict) or set(item) != {'instruction', 'signature'}:
            raise FuturosRefused('bad_instruction')
        try:
            message = abi.sweep_message(item['instruction'])
        except ValueError as exc:
            raise FuturosRefused('bad_instruction') from exc
        if not isinstance(item['signature'], str) or \
                abi.recover('Sweep', account.address, message, item['signature']) != signer:
            raise FuturosRefused('bad_instruction_signature', 401)
        if message['deadline'] < time.time() + 600:
            raise FuturosRefused('instruction_expires_too_soon')
        checked.append({'signer': signer, 'instruction': item['instruction'], 'signature': item['signature']})

    def write(row):
        sweepable_attention = row.state == 'attention' and row.error_code in SWEEP_ATTENTION_CODES
        if row.state != 'unfilled' and not sweepable_attention \
                and not (row.state == 'funded' and row.open_tx_id is None):
            raise FuturosRefused('round_in_progress', 409)
        # A fresh sweep budget for the signed ones (the counter itself keeps counting: it names the transactions).
        won = FuturosRound.objects.filter(pk=row.pk, state=row.state).update(
            state='flat', error_code='', facts={**(row.facts or {}), 'signed_sweeps': checked, 'sweep_base': row.sweeps},
            updated_at=timezone.now())
        if not won:
            raise FuturosRefused('round_busy', 409)
        _schedule(row.pk)
        row.refresh_from_db()
        return row
    return _locked_api(row, write)


def on_key_revoked(key) -> None:
    """agent_api.keys.revoke/replace: a key that stops stops its Futuros rounds where nothing has moved yet (a pull
    not sent; an Open not relayed). Money already on HyperCore waits for a Close/Sweep by the owner or a key the
    chain still allows."""
    from django.db.models import Q
    rows = FuturosRound.objects.filter(Q(agent_key=key) | Q(open_signer=key.address),
                                       state__in=('pulling', 'funded'))
    for row in rows:
        try:
            with _lock_round(row.pk):
                FuturosRound.objects.filter(pk=row.pk, state='pulling', pull_tx__isnull=True, agent_key=key).update(
                    state='failed', error_code='key_revoked', updated_at=timezone.now())
                FuturosRound.objects.filter(pk=row.pk, state='funded', open_tx__isnull=True).update(
                    state='unfilled', error_code='key_revoked', updated_at=timezone.now())
        except _Busy:
            # A step holds it: the step checks the key again right before it sends (_key_live).
            logger.info('futuros round %s busy at key revoke: the step re-checks the key', row.pk)


def _key_live(row, address: str) -> bool:
    """Fresh from the database: the owner, or a live API key of this member with that address."""
    from agent_api.models import AgentApiKey
    if address == row.account.owner:
        return True
    return AgentApiKey.objects.filter(user_id=row.user_id, address=address, revoked_at__isnull=True).exists()


def _schedule(row_id: int, countdown: int = 2) -> None:
    def go():
        try:
            from .tasks import advance_round
            advance_round.apply_async(args=[row_id], countdown=countdown)
        except Exception:  # noqa: BLE001 — the beat reconciler picks it up
            logger.exception('futuros round %s not scheduled', row_id)
    transaction.on_commit(go)


# ── the reconciler (one step per call, under the round's lock) ──────────

STUCK_SECONDS = 2 * 3600
SWEEP_SPACING_SECONDS = 30
EMPTY_CONFIRM_SECONDS = 60
CORE_GAS_CREDIT_SECONDS = 600
# The attention codes a signed Sweep resolves (money on HyperCore the unsigned sweep may not move).
SWEEP_ATTENTION_CODES = ('sweep_needs_signature', 'sweep_stuck')
REFUND_WAIT_SECONDS = 600
MAX_SWEEPS = 6
MAX_HOME_QUOTE_REFUSALS = 20


def _move(row, to: str, **fields) -> bool:
    won = FuturosRound.objects.filter(pk=row.pk, state=row.state).update(state=to, updated_at=timezone.now(),
                                                                          **fields)
    if won:
        row.state = to
        for k, v in fields.items():
            setattr(row, k, v)
    return bool(won)


def _fact(row, **facts) -> None:
    merged = {**(row.facts or {}), **facts, 'read_at': int(time.time())}
    FuturosRound.objects.filter(pk=row.pk).update(facts=merged)
    row.facts = merged


def _attention(row, code: str) -> None:
    """Needs a person (or a signature): ops hears of it at once."""
    _move(row, 'attention', error_code=code[:60])
    try:
        from config.ops_alerts import send_ops_alert
        send_ops_alert(f'Futuros para tu bot: la operación {row.internal_id} (usuario {row.user_id}) necesita '
                       f'atención: {code}.', dedupe_key=f'futuros_attention_{row.pk}_{code}', dedupe_seconds=86400)
    except Exception:  # noqa: BLE001
        logger.exception('futuros round %s: attention alert not sent', row.pk)


def _age(row) -> float:
    return time.time() - row.updated_at.timestamp() if row.updated_at else 0


def advance(row) -> str:
    """One step for one round; returns its state. Raises on an unreadable chain (tried again later). A round
    another actor holds is left to it."""
    handler = STEPS.get(row.state)
    if handler is None:
        return row.state
    try:
        with _lock_round(row.pk):
            row.refresh_from_db()
            handler = STEPS.get(row.state)
            if handler is not None:
                handler(row)
    except _Busy:
        pass
    return row.state


def _step_pulling(row):
    from smart_account import abi as bsc_abi
    from smart_account import relayer
    from smart_account.context import own_account
    if row.pull_tx_id is None:
        own = own_account(row.user)
        if own is None:
            return _move(row, 'failed', error_code='no_account')
        if not _key_live(row, row.agent_key.address):
            return _move(row, 'failed', error_code='key_revoked')
        usdt_wei = int(row.margin_usdt_wei)
        first = bool((row.facts or {}).get('first_deposit'))
        try:
            quote = relay.quote_out(own.contract_address, row.account.address, usdt_wei, first)
        except relay.QuoteRefused as exc:
            return _move(row, 'failed', error_code=exc.code)
        v2 = quote['v2']
        calldata = abi.pull_to_hyper_call(own.contract_address, row.facts['rule_id'], usdt_wei, v2['orderData'],
                                          v2['orderSignature'], first)
        out = {'order_id': v2['orderId'], 'request_id': quote['request_id'],
               'minimum': v2['orderData']['output']['payments'][0]['minimumAmount']}

        def claim(tx_hash):
            # The quote this transaction carries, recorded with it (never another request's); only while the round
            # is still pulling (a revoke in between refuses the pull: nothing is broadcast).
            if not _key_live(row, row.agent_key.address):
                raise relayer.RelayError('claim_busy', 'key revoked')
            won = FuturosRound.objects.filter(pk=row.pk, state='pulling', pull_tx__isnull=True).update(
                relay_out={**out, 'tx_hash': tx_hash})
            if not won:
                raise relayer.RelayError('claim_busy', 'round moved on')
        try:
            tx, created = relayer.send_relayer_call(own, calldata, bsc_abi.FUTUROS_PULL_KIND, str(row.internal_id),
                                                    claim=claim)
        except relayer.RelayError as exc:
            if exc.code == 'simulation_reverted':
                return _move(row, 'failed', error_code='pull_refused')
            raise
        FuturosRound.objects.filter(pk=row.pk).update(pull_tx=tx)
        row.refresh_from_db()
    status = relayer.resolve_receipt(row.pull_tx)
    if status == 'confirmed':
        _move(row, 'bridging')
    elif status in ('reverted', 'dropped', 'reorged'):
        _move(row, 'failed', error_code=f'pull_{status}')


def _step_bridging(row):
    state = core.read(row.account.address, row.asset)
    body = relay.status((row.relay_out or {}).get('request_id', ''))
    minimum6 = int((row.relay_out or {}).get('minimum') or 0) // 100
    credited = state.account_value_usd6 > DUST_USD6 and (
        body.get('status') == 'success' or state.account_value_usd6 >= minimum6 - DUST_USD6)
    if credited:
        _fact(row, credited_usd6=state.account_value_usd6)
        return _move(row, 'funded', credited_usd6=state.account_value_usd6)
    if body.get('status') in ('refund', 'refunded', 'failure'):
        # Relay gave the money back to the Cuenta inteligente (convertUsdt re-enters it): nothing traded.
        return _move(row, 'failed', error_code='relay_refunded')
    if _age(row) > STUCK_SECONDS:
        _attention(row, 'bridge_stuck')


def _open_signer(row) -> str:
    return row.open_signer or row.agent_key.address


def _step_funded(row):
    if row.open_tx_id is None:
        if not _key_live(row, _open_signer(row)):
            return _move(row, 'unfilled', error_code='key_revoked')
        message = abi.open_message(row.open_instruction)
        if message['deadline'] <= time.time() + 60:
            # The Open expired while the money travelled: the money waits for a new Open (retry) or a Sweep.
            return _move(row, 'unfilled', error_code='open_expired')
        try:
            tx, _ = hyperevm.send('futuros_open', _sid(row, 'open', _open_signer(row), message['nonce']),
                                  row.account.address,
                                  abi.open_call(message, _open_signer(row), row.open_signature),
                                  gas=GAS['futuros_open'])
        except hyperevm.HyperEvmError as exc:
            if exc.code == 'simulation_reverted':
                return _move(row, 'unfilled', error_code='open_refused')
            raise
        FuturosRound.objects.filter(pk=row.pk).update(open_tx=tx)
        row.refresh_from_db()
    status = hyperevm.resolve(row.open_tx)
    if status == 'confirmed':
        _move(row, 'opening')
    elif status in ('reverted', 'dropped'):
        _move(row, 'unfilled', error_code=f'open_{status}', open_tx=None)


def _step_opening(row):
    state = core.read(row.account.address, row.asset)
    if state.position_szi != 0:
        return _move(row, 'open')
    if time.time() < state.opened_at + OPEN_SETTLE_SECONDS:
        return None
    if state.account_value_usd6 < state.value_at_open_usd6 - DUST_USD6:
        return _move(row, 'flat')  # filled, then gone (liquidated): the money goes home
    return _move(row, 'unfilled', error_code='ioc_not_filled')


def _step_open(row):
    state = core.read(row.account.address, row.asset)
    if state.position_szi == 0 and state.ntl_pos_usd6 == 0:
        _move(row, 'flat')  # the venue closed it (a resting reduce-only fill, a liquidation)


def _step_closing(row):
    state = core.read(row.account.address, row.asset)
    if state.position_szi == 0 and state.ntl_pos_usd6 == 0:
        return _move(row, 'flat')
    if row.close_tx_id is None:
        message = abi.close_message(row.close_instruction)
        signer = row.close_signer or row.agent_key.address
        try:
            tx, _ = hyperevm.send('futuros_close', _sid(row, 'close', signer, message['nonce']),
                                  row.account.address, abi.close_call(message, signer, row.close_signature),
                                  gas=GAS['futuros_close'])
        except hyperevm.HyperEvmError as exc:
            if exc.code == 'simulation_reverted':
                return _move(row, 'open', error_code='close_refused')
            raise
        FuturosRound.objects.filter(pk=row.pk, close_tx__isnull=True).update(close_tx=tx)
        return None
    status = hyperevm.resolve(row.close_tx)
    if status in ('reverted', 'dropped'):
        _move(row, 'open', error_code=f'close_{status}', close_tx=None)
    elif status == 'confirmed' and _age(row) > 600:
        # The close was sent but the position is still there (not filled): the bot sends another Close.
        _move(row, 'open', error_code='close_not_filled')


def _finish_empty(row) -> None:
    """Nothing but dust left anywhere (a total loss, or a remainder too small for Relay): seen empty twice a minute
    apart (a HyperCore → HyperEVM credit can trail its debit), then the round trip ends on chain (endRoundTrip,
    anyone may call it), and here once that is confirmed. Never after a sendHome (that money is on its way home)."""
    if row.relay_home or row.home_tx_id:
        return _attention(row, 'empty_after_send_home')
    seen = int((row.facts or {}).get('empty_seen_at') or 0)
    if not seen:
        return _fact(row, empty_seen_at=int(time.time()))
    if time.time() - seen < EMPTY_CONFIRM_SECONDS:
        return None
    end = HyperEvmTx.objects.filter(kind='futuros_end', source_id=_sid(row, 'end'),
                                    status__in=HyperEvmTx.LIVE_STATUSES).first()
    if end is None:
        try:
            hyperevm.send('futuros_end', _sid(row, 'end'), row.account.address, abi.end_round_trip_call(),
                          gas=GAS['futuros_end'])
        except hyperevm.HyperEvmError as exc:
            if exc.code == 'simulation_reverted':
                return _attention(row, 'end_refused')
            raise
        return None
    if hyperevm.resolve(end) != 'confirmed':
        return None
    _fact(row, ended_empty=True)
    _move(row, 'done', returned_usdc6=0, done_at=timezone.now())
    _notify_done(row)


def _core_gas_ready(row, state) -> bool:
    """HYPE on HyperCore for the HyperCore → HyperEVM step: sent once per attempt, and waited for."""
    if state.spot_hype_wei8 > 0:
        return True
    attempt = int((row.facts or {}).get('core_gas_attempt', 0))
    last = HyperEvmTx.objects.filter(kind='futuros_core_gas', source_id=f'{row.internal_id}:{attempt}').first()
    if last is not None:
        status = hyperevm.resolve(last)
        if status in ('signed', 'sent'):
            return False
        if status == 'confirmed':
            # Landed on HyperEVM; HyperCore credits it a block later. Not credited (or used up) for long: again.
            if (timezone.now() - last.updated_at).total_seconds() < CORE_GAS_CREDIT_SECONDS:
                return False
        attempt += 1
        if attempt > 3:
            _attention(row, 'core_gas_failed' if status != 'confirmed' else 'core_gas_not_credited')
            return False
    hyperevm.send('futuros_core_gas', f'{row.internal_id}:{attempt}', row.account.address, abi.fund_core_gas_call(),
                  gas=GAS['futuros_core_gas'], value=core_gas_wei())
    _fact(row, core_gas_attempt=attempt)
    return False


def _sweep(row, state) -> str:
    """'sent' | 'nothing' | 'needs_signature'. The unsigned sweep works once a trade certainly happened; otherwise
    the next stored signed Sweep (the bot's or the owner's) is used."""
    if state.withdrawable_usd6 == 0 and state.spot_usdc_wei8 < EVM_WEI_STEP:
        return 'nothing'
    last = (row.facts or {}).get('last_sweep_at', 0)
    if time.time() - last < SWEEP_SPACING_SECONDS:
        return 'sent'
    attempt = row.sweeps + 1
    calldata, signed = abi.sweep_call(), None
    try:
        hyperevm.eth_call(row.account.address, calldata, hyperevm.signer('relayer').address)
    except hyperevm.HyperEvmError:
        raise
    except Exception as exc:  # noqa: BLE001
        if not hyperevm.REVERTED.search(str(exc)):
            raise  # the node did not answer: tried again next pass, never read as "refused"
        # The unsigned sweep is refused: a signed one, if the bot or the owner gave it.
        stored = list((row.facts or {}).get('signed_sweeps') or [])
        if not stored:
            return 'needs_signature'
        signed = stored[0]
        calldata = abi.sweep_signed_call(signed['signer'], abi.sweep_message(signed['instruction']),
                                         signed['signature'])
    hyperevm.send('futuros_sweep', f'{row.internal_id}:{attempt}', row.account.address, calldata,
                  gas=GAS['futuros_sweep'])
    if signed is not None:  # spent only once it was sent
        _fact(row, signed_sweeps=list((row.facts or {}).get('signed_sweeps') or [])[1:])
    FuturosRound.objects.filter(pk=row.pk).update(sweeps=attempt)
    row.sweeps = attempt
    _fact(row, last_sweep_at=int(time.time()))
    return 'sent'


def _not_empty(row, state) -> None:
    """Two empty reads must be in a row: a non-empty one in between starts over."""
    if left_usd6(state) > DUST_USD6 and (row.facts or {}).get('empty_seen_at'):
        _fact(row, empty_seen_at=0)


def _step_flat(row):
    state = core.read(row.account.address, row.asset)
    _not_empty(row, state)
    if state.ntl_pos_usd6 != 0:
        return _move(row, 'open')
    if _age(row) > STUCK_SECONDS:
        return _attention(row, 'sweep_stuck')
    if left_usd6(state) <= DUST_USD6:
        return _finish_empty(row)
    if not _core_gas_ready(row, state) or row.state != 'flat':
        return None
    outcome = _sweep(row, state)
    if outcome == 'needs_signature':
        # The money rose without a close (an ADL gain), or nothing traded: the owner or the bot signs a Sweep.
        return _attention(row, 'sweep_needs_signature')
    _move(row, 'sweeping')


def _step_sweeping(row):
    state = core.read(row.account.address, row.asset)
    _not_empty(row, state)
    on_core = state.withdrawable_usd6 + state.spot_usdc_wei8 // 100
    if left_usd6(state) <= DUST_USD6:
        return _finish_empty(row)
    if state.evm_usdc6 > 0 and on_core <= DUST_USD6:
        return _move(row, 'returning')
    if row.sweeps - int((row.facts or {}).get('sweep_base') or 0) >= MAX_SWEEPS or _age(row) > STUCK_SECONDS:
        return _attention(row, 'sweep_stuck')
    if not _core_gas_ready(row, state):
        return None
    if _sweep(row, state) == 'needs_signature':
        _attention(row, 'sweep_needs_signature')


def _step_returning(row):
    if row.home_tx_id is None and (row.relay_home or {}).get('tx_hash'):
        # The sendHome was signed and recorded, and its broadcast raised: that very transaction decides.
        signed = HyperEvmTx.objects.filter(signed_tx_hash=row.relay_home['tx_hash']).first()
        if signed is not None and signed.status in HyperEvmTx.LIVE_STATUSES:
            FuturosRound.objects.filter(pk=row.pk, home_tx__isnull=True).update(home_tx=signed)
            row.refresh_from_db()
    if row.home_tx_id is None:
        state = core.read(row.account.address, row.asset)
        _not_empty(row, state)
        amount = state.evm_usdc6
        if amount <= DUST_USD6:
            if left_usd6(state) <= DUST_USD6:
                return _finish_empty(row)
            return _move(row, 'sweeping')  # still on HyperCore: back to sweeping
        try:
            quote = relay.quote_home(row.account.address, row.account.home, amount)
        except relay.QuoteRefused as exc:
            refusals = int((row.facts or {}).get('home_quote_refusals', 0)) + 1
            _fact(row, home_quote_refused=exc.code, home_quote_refusals=refusals)
            if refusals >= MAX_HOME_QUOTE_REFUSALS:
                _attention(row, f'home_{exc.code}')
            return None
        v2 = quote['v2']
        attempt = int((row.relay_home or {}).get('attempt', 0)) + 1
        home = {'order_id': v2['orderId'], 'request_id': quote['request_id'], 'amount': amount, 'attempt': attempt}

        def claim(tx_hash):
            # The quote this transaction carries, recorded with it, only while no other home tx is recorded.
            won = FuturosRound.objects.filter(pk=row.pk, home_tx__isnull=True).update(
                relay_home={**home, 'tx_hash': tx_hash})
            if not won:
                raise hyperevm.HyperEvmError('claim_busy')
        try:
            tx, created = hyperevm.send('futuros_home', f'{row.internal_id}:{attempt}', row.account.address,
                                        abi.send_home_call(v2['orderData'], v2['orderSignature']),
                                        gas=GAS['futuros_home'], claim=claim)
        except hyperevm.HyperEvmError as exc:
            if exc.code == 'simulation_reverted':
                _fact(row, home_refused=exc.detail[:200])
                return None
            raise
        FuturosRound.objects.filter(pk=row.pk).update(home_tx=tx)
        return None
    status = hyperevm.resolve(row.home_tx)
    if status in ('reverted', 'dropped'):
        FuturosRound.objects.filter(pk=row.pk).update(
            home_tx=None, relay_home={**(row.relay_home or {}), 'tx_hash': ''})
        return None
    if status != 'confirmed':
        return None
    body = relay.status((row.relay_home or {}).get('request_id', ''))
    if body.get('status') == 'success':
        _move(row, 'done', returned_usdc6=int((row.relay_home or {}).get('amount') or 0), done_at=timezone.now())
        return _notify_done(row)
    if body.get('status') in ('refund', 'refunded'):
        state = core.read(row.account.address, row.asset)
        if state.evm_usdc6 > DUST_USD6:
            # Back here: quoted again (the refunded transaction is never adopted again).
            FuturosRound.objects.filter(pk=row.pk).update(
                home_tx=None, relay_home={**(row.relay_home or {}), 'tx_hash': '', 'refund_seen_at': 0})
            return None
        seen = int((row.relay_home or {}).get('refund_seen_at') or 0)
        if not seen:
            FuturosRound.objects.filter(pk=row.pk).update(
                relay_home={**(row.relay_home or {}), 'refund_seen_at': int(time.time())})
            return None
        if time.time() - seen > REFUND_WAIT_SECONDS:
            return _attention(row, 'home_refunded_elsewhere')  # a refund paid home on BSC: checked by ops
        return None
    if body.get('status') == 'failure' or _age(row) > STUCK_SECONDS:
        _attention(row, 'home_stuck')


def _notify_done(row) -> None:
    try:
        from smart_account.context import own_account
        from smart_account.notifications import _send, safe
        title = 'Tu operación de futuros volvió a tu Cuenta inteligente'
        body = ('Tu bot cerró la operación y el dinero volvió a tu Cuenta inteligente (con la comisión de 0,9% al '
                'salir y al volver).') if row.returned_usdc6 else (
            'Tu operación de futuros terminó sin dinero para devolver (una pérdida total o un resto menor a '
            'US$0,50).')
        safe(_send, row.user, title, body, kind='futuros_agent_done', account=own_account(row.user),
             security=False, data={'round': str(row.internal_id)})
    except Exception:  # noqa: BLE001 — the round is done either way
        logger.exception('futuros round %s: owner not notified', row.pk)


STEPS = {'pulling': _step_pulling, 'bridging': _step_bridging, 'funded': _step_funded, 'opening': _step_opening,
         'open': _step_open, 'closing': _step_closing, 'flat': _step_flat, 'sweeping': _step_sweeping,
         'returning': _step_returning}


def reconcile(limit: int = 50) -> dict:
    """Beat: every live round one step; signatures waiting for their account or their receipt; transactions."""
    out = {'rounds': 0, 'signatures': 0, 'errors': 0}
    if not enabled():
        return out
    for row in FuturosRound.objects.select_related('account', 'agent_key', 'user').filter(
            state__in=list(STEPS)).order_by('updated_at')[:limit]:
        try:
            advance(row)
            out['rounds'] += 1
        except Exception:  # noqa: BLE001 — the next pass reads again
            out['errors'] += 1
            logger.warning('futuros round %s not advanced', row.pk, exc_info=True)
    for sig in FuturosAgentSignature.objects.select_related('account').filter(state='sent')[:limit]:
        try:
            advance_signature_row(sig)
            out['signatures'] += 1
        except Exception:  # noqa: BLE001
            out['errors'] += 1
            logger.warning('futuros signature %s not advanced', sig.pk, exc_info=True)
    for tx in HyperEvmTx.objects.filter(status__in=('signed', 'sent')).order_by('updated_at')[:limit]:
        try:
            hyperevm.resolve(tx)
            hyperevm.alert_if_stuck(tx)
        except Exception:  # noqa: BLE001
            out['errors'] += 1
    return out


def as_dict(row) -> dict:
    return {
        'id': str(row.internal_id), 'client_order_id': row.client_order_id, 'product': 'futuros',
        'state': row.state, 'error_code': row.error_code or None, 'asset': row.asset,
        'margin_usd': format(Decimal(int(row.margin_usdt_wei)) / WAD, 'f'),
        'credited_usd': format(Decimal(row.credited_usd6) / 10 ** 6, 'f') if row.credited_usd6 is not None else None,
        'returned_usd': format(Decimal(row.returned_usdc6) / 10 ** 6, 'f') if row.returned_usdc6 is not None else None,
        'fee_bps_each_way': 90, 'hyper_account': row.account.address,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }
