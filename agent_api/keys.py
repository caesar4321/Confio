"""Register, replace, revoke and check agent API keys.

A key is the PUBLIC half of a key pair the member's bot generated and keeps
(founder, 2026-11-28): an Ethereum-style address. Confío never generates,
stores or shows anything that can sign. Every API request carries an
EIP-712 signature by that key over the method, path, query, a timestamp and
the body (verify_request), so a leaked log, database or URL lets nobody in,
and every order is an instruction signed by a key the owner controls
(docs/designs/futuros-agent-account.md §1).

Founder decisions (2026-11-27, §9):
- Cuenta inteligente subscribers only, registered by a person who passed
  KYC, in the Android app only (never iOS, no website login).
- Registering and replacing a key ask for Confío Face. Revoking asks for
  nothing: it only takes access away.
- Replacing kills the old key at once (same transaction).
- Calls are recorded, floods bounded (views.py::_worth_recording).

Identity always comes from the app's JWT (the person) or from the key (its
owner): never from an id or account a client sends.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import AgentApiKey, AgentApiKeyEvent

logger = logging.getLogger(__name__)


def _lock_user(user_id):
    """Lock the user row (the lock security.face_step_up takes too) and
    return it fresh. Through all_objects: a user deleted a moment ago is
    still locked, never silently skipped."""
    from django.contrib.auth import get_user_model

    return get_user_model().all_objects.select_for_update().filter(pk=user_id).first()


def _recheck(user_id) -> None:
    """Under the user lock: the person may still hold a key (a ban, a
    deletion or a lapse that landed after the first check counts)."""
    locked = _lock_user(user_id)
    code = holder_refusal(locked) if locked is not None else 'account_restricted'
    if code:
        raise KeyRefused(code)


FACE_NAMESPACE = 'agent_api_key'
FACE_PURPOSE = 'agent_api_key'  # security.models.FaceCheck.PURPOSE_CHOICES
LAST_USED_RESOLUTION_SECONDS = 60
# Failed key checks per IP per minute; past it a bad signature is answered
# 429 and not recorded, except a revoked key's use or a forgery against a
# real key's address (still recorded once a minute each,
# views._worth_recording). A good signature from that IP still works (shared
# NATs are common).
FAILED_AUTH_PER_IP_PER_MINUTE = 30

MESSAGES = {
    'auth_required': 'Inicia sesión para continuar.',
    'personal_only': 'Las claves de API se gestionan desde tu cuenta personal.',
    'no_account': 'No encontramos tu cuenta personal.',
    'android_only': 'Las claves de API se obtienen solo en la app de Confío para Android.',
    'update_required': 'Actualiza Confío desde Google Play para gestionar tus claves de API.',
    'kyc_required': 'Verifica tu identidad para obtener una clave de API.',
    'subscription_required': 'Las claves de API son un beneficio de la Cuenta inteligente.',
    'account_restricted': 'Tu cuenta no puede usar la API por ahora.',
    'key_exists': 'Ya tienes una clave de API. Puedes cambiarla o revocarla.',
    'no_key': 'Todavía no tienes una clave de API.',
    'bad_address': 'Esa no es una dirección válida. Copia la dirección pública de tu bot (0x seguida de 40 '
                   'caracteres).',
    'own_wallet_address': 'Esa es la dirección de tu billetera de Confío. Usa una clave nueva, solo para tu bot.',
    'address_in_use': 'Esa dirección ya es la clave de API de otra cuenta. Usa una clave nueva para tu bot.',
    'same_address': 'Esa ya es tu clave de API.',
    'bad_registration': 'La firma de registro no es válida. Fírmala con la clave de tu bot, para la dirección de '
                        'tu billetera de Confío, hace menos de 10 minutos.',
    'face_required': 'Confirma que eres tú con tu rostro para continuar.',
    'face_unavailable': 'La verificación con tu rostro no está disponible por ahora.',
    'unavailable': 'Las claves de API no están disponibles por ahora. Intenta de nuevo más tarde.',
}

# Operations whose refusals are recorded (AgentApiKeyEvent 'refused').
RECORDED_OPERATIONS = ('register', 'replace', 'revoke')
REFUSALS_PER_DAY = 200
# With the cache down (no de-duplication possible): per process, per minute.
NO_CACHE_REFUSALS_PER_MINUTE = 30
_NO_CACHE_REFUSALS = {'minute': None, 'count': 0}
_NO_CACHE_LOCK = threading.Lock()


class KeyRefused(Exception):
    def __init__(self, code: str, message: str | None = None):
        self.code = code
        self.message = message or MESSAGES.get(code, MESSAGES['unavailable'])
        super().__init__(code)


# ── The key: an address ─────────────────────────────────────────────────

_ADDRESS = re.compile(r'^0x[0-9a-fA-F]{40}$')
ZERO_ADDRESS = '0x' + '0' * 40


def normalize_address(value) -> str | None:
    """The lowercase address, or None. Mixed case must be a correct EIP-55
    checksum (a mistyped character is caught, never registered)."""
    from eth_utils import to_checksum_address

    text = str(value or '').strip()
    if not _ADDRESS.match(text):
        return None
    body = text[2:]
    if body != body.lower() and body != body.upper() and to_checksum_address(text) != text:
        return None
    text = text.lower()
    return None if text == ZERO_ADDRESS else text


def _own_addresses(user) -> set[str]:
    """The person's Confío wallets (personal and Cuenta inteligente): never a
    bot's key (a wallet's own key in a bot is a wallet key on a server)."""
    from smart_account.context import own_account, personal_account

    found = set()
    personal = personal_account(user)
    if personal is not None and personal.bsc_address:
        found.add(personal.bsc_address.lower())
    smart = own_account(user)
    if smart is not None and smart.contract_address:
        found.add(smart.contract_address.lower())
    return found


def _checked_address(user, value) -> str:
    address = normalize_address(value)
    if address is None:
        raise KeyRefused('bad_address')
    if address in _own_addresses(user):
        raise KeyRefused('own_wallet_address')
    return address


# Proof that the person registering an address holds its key: the bot signs
# RegisterAgentKey{owner: the person's personal Confío wallet, signedAt} and
# the member pastes that signature with the address. Nobody can register an
# address whose key they do not hold (a bot's address is public), and a
# signature made for one person's wallet registers it for nobody else.
REGISTRATION_WINDOW_SECONDS = 600
REGISTER_TYPES = {
    'RegisterAgentKey': [{'name': 'owner', 'type': 'address'}, {'name': 'signedAt', 'type': 'uint64'}],
}


def registration_typed(owner: str, signed_at: int) -> dict:
    return {'types': {'EIP712Domain': EIP712_TYPES['EIP712Domain'], **REGISTER_TYPES},
            'primaryType': 'RegisterAgentKey', 'domain': eip712_domain(),
            'message': {'owner': owner, 'signedAt': int(signed_at)}}


def _proved(user, address: str, signature, signed_at) -> None:
    """Raises KeyRefused unless `signature` is the bot's (address) for this
    person's personal wallet, signed within the window."""
    from smart_account.context import personal_account

    personal = personal_account(user)
    owner = (getattr(personal, 'bsc_address', '') or '').lower()
    if not owner:
        raise KeyRefused('no_account')
    stamp = str(signed_at or '').strip()
    text = str(signature or '').strip()
    if not stamp.isascii() or not stamp.isdigit() or len(stamp) > 12 or not _SIGNATURE.match(text):
        raise KeyRefused('bad_registration')
    if abs(time.time() - int(stamp)) > REGISTRATION_WINDOW_SECONDS:
        raise KeyRefused('bad_registration')
    signer, _digest = _recover(registration_typed(owner, int(stamp)), text)
    if signer != address:
        raise KeyRefused('bad_registration')


# ── Who may hold a key ───────────────────────────────────────────────────

@dataclass
class ClientInfo:
    """What the app's request says about itself, for the audit trail.
    platform, app_version and face_capable are what the CLIENT asserts
    (X-Confio-* headers): "Android only" is a header check, Face is the
    proof of the person."""
    ip: str | None
    user_agent: str
    platform: str
    app_version: str
    face_capable: bool

    @classmethod
    def from_request(cls, request) -> 'ClientInfo':
        from security.face_client import request_headers, supports_face
        from security.request_utils import extract_client_ip_from_meta

        headers = {str(k).lower(): str(v) for k, v in request_headers(request).items()}
        meta = getattr(request, 'META', {}) or {}
        from .text import clean_text, redact_value, valid_ip

        return cls(
            ip=valid_ip(extract_client_ip_from_meta(meta)),
            user_agent=redact_value(meta.get('HTTP_USER_AGENT', ''))[:200],
            platform=clean_text(headers.get('x-confio-platform', '')).lower()[:16],
            app_version=clean_text(headers.get('x-confio-version', ''))[:32],
            face_capable=supports_face(headers),
        )


def account_restriction(user) -> str:
    """'' or the code refusing this person any use of a key."""
    from security.utils import check_user_banned

    if user is None or not getattr(user, 'is_active', False) or getattr(user, 'deleted_at', None):
        return 'account_restricted'
    if check_user_banned(user)[0]:
        return 'account_restricted'
    return ''


def subscribed(user) -> bool:
    # own_account reads SmartAccount.objects (the soft-delete manager): a
    # deleted row never counts.
    from smart_account.context import own_account

    from smart_account import invitations

    account = own_account(user)
    # An account opened without an invitation gets no Confío service (decision 44).
    return bool(account is not None and not account.is_inherited and account.subscription_current()
                and invitations.account_allowed(user))


def holder_refusal(user) -> str:
    """'' when this person may hold a key now, else the code: the account is
    usable, KYC passed, a Cuenta inteligente paid period is running."""
    from security.identity_status import is_identity_verified

    code = account_restriction(user)
    if code:
        return code
    if not is_identity_verified(user):
        return 'kyc_required'
    if not subscribed(user):
        return 'subscription_required'
    return ''


def client_refusal(client: ClientInfo) -> str:
    """Keys are obtained in the Android app only, on a build with Confío Face."""
    if client.platform != 'android':
        return 'android_only'
    if not client.face_capable:
        return 'update_required'
    return ''


def _gate(user, client: ClientInfo) -> None:
    code = client_refusal(client) or holder_refusal(user)
    if code:
        raise KeyRefused(code)


def face_refusal(user) -> tuple[str, str | None]:
    """('', None) when a Face check could authorise a key operation now,
    else (code, message) when Face does not apply. Face is never skipped:
    it applies to anyone who passed KYC while the Face rollout is on
    (face_step_up.step_up_applies); if it does not apply, refuse rather
    than issue without it.

    The identity-review hold (identity_reuse.outgoing_identity_restriction)
    is deliberately NOT applied: it guards money leaving the account and is
    cleared only by staff, and a key moves no money (review flags never gate
    a user's next action). Bans still refuse (holder_refusal)."""
    from security.face_step_up import NO_REFERENCE_MESSAGE, _active_reference, step_up_applies

    if not step_up_applies(user):
        return 'face_unavailable', None
    # startFaceCheck refuses without a reference selfie: say so before.
    if _active_reference(user) is None:
        return 'face_unavailable', NO_REFERENCE_MESSAGE
    return '', None


def _face(user, op: str, identifier, face_session_id: str) -> str:
    """Spend THE Face check this request names (`face_session_id`, the
    sessionId startFaceCheck returned to the device that ran it): fresh,
    full, passed, purpose 'agent_api_key'. Returns the action key it was
    spent under; raises KeyRefused when that check is not usable.

    Named, never "any check the person has": these operations decide who
    may trade for the account, so a stolen session racing the owner's own
    Face check must not be able to spend it. Its own purpose: a check given
    for a key never approves a send, and a check given for a send never
    registers a key. Each operation spends its own check."""
    from security.face_step_up import CHALLENGE_FULL, WITHDRAWAL_WINDOW
    from security.models import FaceCheck

    code, message = face_refusal(user)
    if code:
        raise KeyRefused(code, message)
    face_session_id = str(face_session_id or '').strip()
    if not face_session_id or len(face_session_id) > 64:
        raise KeyRefused('face_required')
    # Its own label ('key:', never 'out:', which marks money leaving), 68
    # characters like the withdrawal keys (FaceCheck.consumed_by holds 80).
    action_key = 'key:' + hashlib.sha256(json.dumps(
        [FACE_NAMESPACE, f'{user.pk}:{identifier}', {'op': op, 'nonce': secrets.token_hex(16)}],
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    now = timezone.now()
    with transaction.atomic():
        _lock_user(user.pk)
        check = (FaceCheck.objects.select_for_update()
                 .filter(user=user, liveness_session_id=face_session_id, purpose=FACE_PURPOSE,
                         status='passed', challenge=CHALLENGE_FULL,
                         consumed_at__isnull=True, completed_at__gte=now - WITHDRAWAL_WINDOW)
                 .first())
        if check is None:
            raise KeyRefused('face_required')
        check.consumed_at = now
        check.consumed_by = action_key
        check.save(update_fields=['consumed_at', 'consumed_by'])
    return action_key


def _event(key, user, action, client: ClientInfo | None, face_action_key='', *, code='', operation='',
           actor=None):
    AgentApiKeyEvent.objects.create(
        key=key, user=user, action=action, operation=operation, code=code[:40], actor=actor,
        ip=(client.ip if client else None), user_agent=(client.user_agent if client else ''),
        platform=(client.platform if client else ''), app_version=(client.app_version if client else ''),
        face_action_key=face_action_key or '')


def record_refusal(user, operation: str, code: str, client: ClientInfo | None) -> None:
    """A refused register/replace/revoke of an identified person
    (probing with a stolen session shows up here), at most once per person,
    operation and reason per minute. Never raises. A Cuenta inteligente
    context never gets this far: SmartContextGateMiddleware refuses these
    mutations before they run (and logs it)."""
    from django.core.cache import cache

    if user is None or operation not in RECORDED_OPERATIONS:
        return
    slot = f'agent-api-refusal:{user.pk}:{operation}:{code}:{_minute()}'
    try:
        if not cache.add(slot, 1, timeout=70):
            return
        # And at most REFUSALS_PER_DAY a day per person: a loop through every
        # operation and reason stays a few hundred rows, not tens of thousands.
        day = f'agent-api-refusals-day:{user.pk}:{_day()}'
        cache.add(day, 0, timeout=90000)
        try:
            today = int(cache.incr(day))
        except ValueError:  # the counter lapsed in between: this is the first
            cache.add(day, 1, timeout=90000)
            today = 1
        if today > REFUSALS_PER_DAY:
            return
    except Exception:  # noqa: BLE001 — no cache: a small per-process bound instead
        slot = None
        minute = _minute()
        with _NO_CACHE_LOCK:
            if _NO_CACHE_REFUSALS['minute'] != minute:
                _NO_CACHE_REFUSALS.update(minute=minute, count=0)
            _NO_CACHE_REFUSALS['count'] += 1
            over = _NO_CACHE_REFUSALS['count'] > NO_CACHE_REFUSALS_PER_MINUTE
        if over:
            logger.warning('agent api: refusal not recorded (cache down, bound reached): %s %s', operation, code)
            return
    try:
        _event(live_key(user), user, 'refused', client, code=code, operation=operation)
    except Exception:  # noqa: BLE001 — the refusal stands either way
        logger.exception('agent api: refusal record failed (%s %s)', operation, code)
        if slot:
            # Not written: the next one this minute may be, and it does not
            # count toward the day's cap.
            try:
                cache.delete(slot)
                cache.decr(f'agent-api-refusals-day:{user.pk}:{_day()}')
            except Exception:  # noqa: BLE001
                pass


def live_key(user):
    return AgentApiKey.objects.filter(user=user, revoked_at__isnull=True).first()


# ── Operations (the app, JWT person) ─────────────────────────────────────
# The Face check is spent inside the same transaction as the operation:
# anything that refuses or fails after it rolls the spend back, so a check
# is consumed only by an operation that happened. Locks: the user row first,
# then the key row, on every path; the holder checks run again under it.

def _cancel_unsent_orders(key) -> int:
    """A key that stops stops its orders too: the ones not yet sent are
    cancelled in the same transaction ('key_revoked'). One already sent or
    being sent is left to its receipt (the executor's claim only takes a
    'pending' row, and checks the key again right before sending)."""
    from smart_account.models import SmartRelayTrade

    cancelled = SmartRelayTrade.objects.filter(agent_order__key=key, source='api', status='pending').update(
        status='cancelled', error_code='key_revoked', updated_at=timezone.now())
    # Futuros for agents: a pull not sent fails, an Open not relayed waits (futuros_agent.flow.on_key_revoked).
    from futuros_agent.flow import on_key_revoked
    on_key_revoked(key)
    return cancelled


def _new_key(user, address, replaces=None) -> AgentApiKey:
    try:
        with transaction.atomic():
            return AgentApiKey.objects.create(user=user, address=address, replaces=replaces)
    except IntegrityError as exc:
        # Two registrations at once (one live key per person), or the
        # address is another account's live key (one live key per address).
        if AgentApiKey.objects.filter(address=address, revoked_at__isnull=True).exclude(user=user).exists():
            raise KeyRefused('address_in_use') from exc
        raise KeyRefused('key_exists') from exc


def register(user, client: ClientInfo, address, signature, signed_at, face_session_id: str) -> AgentApiKey:
    """The bot's address becomes the person's key (they had none)."""
    _gate(user, client)
    address = _checked_address(user, address)
    _proved(user, address, signature, signed_at)
    if live_key(user) is not None:
        raise KeyRefused('key_exists')
    if AgentApiKey.objects.filter(address=address, revoked_at__isnull=True).exists():
        raise KeyRefused('address_in_use')
    with transaction.atomic():
        _recheck(user.pk)
        face_key = _face(user, 'register', address, face_session_id)
        # Any refusal below rolls the Face spend back with it.
        key = _new_key(user, address)
        _event(key, user, 'issued', client, face_key)
    return key


def replace(user, client: ClientInfo, address, signature, signed_at, face_session_id: str) -> AgentApiKey:
    """A new address replaces the live key; the old one stops at once."""
    _gate(user, client)
    address = _checked_address(user, address)
    _proved(user, address, signature, signed_at)
    with transaction.atomic():
        _recheck(user.pk)
        old = AgentApiKey.objects.select_for_update().filter(user=user, revoked_at__isnull=True).first()
        if old is None:
            raise KeyRefused('no_key')
        if old.address == address:
            raise KeyRefused('same_address')
        if AgentApiKey.objects.filter(address=address, revoked_at__isnull=True).exists():
            raise KeyRefused('address_in_use')
        face_key = _face(user, 'replace', old.pk, face_session_id)
        old.revoked_at = timezone.now()
        old.revoked_reason = 'rotated'
        old.save(update_fields=['revoked_at', 'revoked_reason'])
        _cancel_unsent_orders(old)
        key = _new_key(user, address, replaces=old)
        _event(old, user, 'rotated', client, face_key)
        _event(key, user, 'issued', client, face_key)
    return key


def revoke(user, client: ClientInfo | None, reason: str = 'revoked', actor=None,
           key_id: int | None = None) -> AgentApiKey | None:
    """Takes access away; asks for nothing (any platform, no Face, no
    subscription). None when there was no live key (or `key_id`, when
    given, is no longer the live one). `actor` is the staff member when ops
    revokes (reason 'admin')."""
    with transaction.atomic():
        _lock_user(user.pk)
        live = AgentApiKey.objects.select_for_update().filter(user=user, revoked_at__isnull=True)
        if key_id is not None:
            live = live.filter(pk=key_id)
        key = live.first()
        if key is None:
            return None
        key.revoked_at = timezone.now()
        key.revoked_reason = reason
        key.save(update_fields=['revoked_at', 'revoked_reason'])
        _cancel_unsent_orders(key)
        _event(key, user, 'revoked', client, actor=actor)
    return key


# ── Checking a key (the API) ─────────────────────────────────────────────

class ApiAuthError(Exception):
    def __init__(self, code: str, status: int, key=None, address_known: bool = False):
        self.code = code
        self.status = status
        self.key = key
        # A bad signature naming a real key's address (a forgery attempt).
        self.address_known = address_known
        super().__init__(code)


def _ip_bucket(ip: str | None) -> str:
    """The address a flood bound counts: an IPv6 /64 (one subscriber's
    block), an IPv4 address as it is."""
    import ipaddress

    if not ip:
        return '-'
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip[:64]
    if address.version == 6 and address.ipv4_mapped is not None:
        # ::ffff:a.b.c.d is an IPv4 client: its own address, not ::/64.
        return str(address.ipv4_mapped)
    if address.version == 6:
        return str(ipaddress.ip_network(f'{address}/64', strict=False))
    return str(address)


def _bump(name: str) -> int:
    from django.core.cache import cache

    if cache.add(name, 1, timeout=70):
        return 1
    try:
        return int(cache.incr(name))
    except ValueError:
        cache.set(name, 1, timeout=70)
        return 1


def spend_budget(name: str, cost: int, limit: int, minute: int | None = None) -> bool:
    """Add `cost` to this minute's counter `name` if it stays within
    `limit`; False (nothing spent) when it would not."""
    from django.core.cache import cache

    name = f'{name}:{_minute() if minute is None else minute}'
    cache.add(name, 0, timeout=70)
    try:
        # Atomic: add first, give back when it went over.
        if int(cache.incr(name, cost)) > limit:
            try:
                cache.decr(name, cost)
            except ValueError:
                pass  # the counter is gone: nothing left to give back
            return False
    except ValueError:
        # The counter lapsed in between: start it with this cost, or (another
        # request just started it) add to it once more.
        if cost > limit:
            return False
        if cache.add(name, cost, timeout=70):
            return True
        try:
            if int(cache.incr(name, cost)) > limit:
                cache.decr(name, cost)
                return False
        except ValueError:
            return False
    return True


def spend_budgets(*budgets, cost: int) -> bool:
    """Spend `cost` on every (name, limit) budget or on none: one that
    refuses gives back what the earlier ones took."""
    from django.core.cache import cache

    minute = _minute()  # one minute for every charge and its refund
    spent = []
    for name, limit in budgets:
        if not spend_budget(name, cost, limit, minute):
            for done in spent:
                try:
                    cache.decr(f'{done}:{minute}', cost)
                except ValueError:
                    pass
            return False
        spent.append(name)
    return True


def _day() -> int:
    return int(timezone.now().timestamp()) // 86400


def _minute() -> int:
    return int(timezone.now().timestamp()) // 60


def ip_bucket_name(kind: str, ip: str | None) -> str:
    return f'agent-api-{kind}:{_ip_bucket(ip)}:{_minute()}'


def count_key_call(key) -> int:
    """This minute's calls of `key` so far, this one included (the per-key
    rate limit, shared by entitled and refused calls)."""
    return _bump(f'agent-api-rate:{key.pk}:{_minute()}')


def rate_limit() -> int:
    from django.conf import settings
    return int(getattr(settings, 'AGENT_API_RATE_LIMIT_PER_MINUTE', 60))


SCHEME = 'Confio-Agent'
# A signed request is good this long either side of its timestamp.
TIMESTAMP_WINDOW_SECONDS = 30
MAX_BODY_BYTES = 8192
EIP712_TYPES = {
    'EIP712Domain': [{'name': 'name', 'type': 'string'}, {'name': 'version', 'type': 'string'},
                     {'name': 'chainId', 'type': 'uint256'}],
    'AgentRequest': [{'name': 'method', 'type': 'string'}, {'name': 'path', 'type': 'string'},
                     {'name': 'query', 'type': 'string'}, {'name': 'timestamp', 'type': 'uint64'},
                     {'name': 'bodyHash', 'type': 'bytes32'}],
}
_HEADER_FIELDS = ('address', 'timestamp', 'signature')


def eip712_domain() -> dict:
    """Per network (BSC_CHAIN_ID: 56 mainnet, 97 testnet): a request signed
    for testnet is never good on mainnet, even from the same bot key."""
    from django.conf import settings

    return {'name': 'Confio Agent API', 'version': '1', 'chainId': int(getattr(settings, 'BSC_CHAIN_ID', 56))}
_SIGNATURE = re.compile(r'^0x[0-9a-fA-F]{130}$')


@dataclass
class SignedRequest:
    address: str
    timestamp: int
    signature: str


def parse_authorization(value) -> SignedRequest | None:
    """`Confio-Agent address=0x…,timestamp=<unix seconds>,signature=0x…`
    (fields in any order, each once), else None."""
    if isinstance(value, bytes):
        try:
            value = value.decode('ascii')
        except UnicodeDecodeError:
            return None
    text = str(value or '').strip()
    if len(text) > 400:
        return None
    scheme, _, rest = text.partition(' ')
    if scheme.lower() != SCHEME.lower():
        return None
    fields = {}
    for part in rest.split(','):
        name, sep, item = part.strip().partition('=')
        name = name.strip().lower()
        if not sep or name not in _HEADER_FIELDS or name in fields:
            return None
        fields[name] = item.strip()
    if set(fields) != set(_HEADER_FIELDS):
        return None
    address = normalize_address(fields['address'])
    stamp = fields['timestamp']
    if address is None or not stamp.isascii() or not stamp.isdigit() or len(stamp) > 12:
        return None
    if not _SIGNATURE.match(fields['signature']):
        return None
    return SignedRequest(address, int(stamp), fields['signature'])


def typed_request(method: str, path: str, query: str, timestamp: int, body: bytes) -> dict:
    """The EIP-712 message a request's signature covers (docs: DOCS['auth'])."""
    from eth_utils import keccak

    return {'types': EIP712_TYPES, 'primaryType': 'AgentRequest', 'domain': eip712_domain(),
            'message': {'method': method.upper(), 'path': path, 'query': query, 'timestamp': int(timestamp),
                        'bodyHash': keccak(body or b'')}}


def _recover(typed: dict, signature: str) -> tuple[str | None, bytes]:
    """(signer, the signed digest), signer None when it does not recover."""
    from eth_account import Account
    from eth_account.messages import _hash_eip191_message, encode_typed_data

    signable = encode_typed_data(full_message=typed)
    digest = _hash_eip191_message(signable)
    try:
        return Account._recover_hash(digest, signature=bytes.fromhex(signature[2:])).lower(), digest
    except Exception:  # noqa: BLE001 — a malformed or non-canonical signature recovers nobody
        return None, digest


def authenticate(signed: SignedRequest | None, *, method: str, path: str, query: str, body: bytes,
                 ip: str | None = None) -> AgentApiKey:
    """The live key that signed this request, its owner still entitled.
    Raises ApiAuthError: 401 for a bad or stale signature, an unknown or
    revoked key; 429 'rate_limited' past the live key's
    per-minute limit (counted right after the signature checks, before any
    other work, so calls refused for the owner count too); 403 for an owner
    no longer entitled; 429 'auth_rate_limited' for bad signatures from an
    IP that keeps failing (a good one from that IP still works)."""
    from django.core.cache import cache

    flooded = int(cache.get(ip_bucket_name('authfail', ip)) or 0) >= FAILED_AUTH_PER_IP_PER_MINUTE
    try:
        return _authenticate(signed, method=method, path=path, query=query, body=body, ip=ip)
    except ApiAuthError as exc:
        if exc.status == 401:
            if flooded:
                # Keeps what was learnt: the trail still records a revoked
                # key's use or a forgery against a real key from this IP.
                raise ApiAuthError('auth_rate_limited', 429, exc.key, address_known=exc.address_known) from exc
            _bump(ip_bucket_name('authfail', ip))
        raise


def _authenticate(signed, *, method, path, query, body, ip) -> AgentApiKey:
    # No replay cache: a signature is good for TIMESTAMP_WINDOW_SECONDS, and
    # every write is idempotent by a signed id (orders: client_order_id), so
    # a copy of a signed request repeats it, never adds to it; a copy of a
    # refused one is refused again (orders.place). A bot may send the same
    # GET twice in a second. A new write endpoint must keep that rule.
    if signed is None:
        raise ApiAuthError('invalid_api_key', 401)
    if abs(time.time() - signed.timestamp) > TIMESTAMP_WINDOW_SECONDS:
        raise ApiAuthError('stale_timestamp', 401)
    if len(body or b'') > MAX_BODY_BYTES:
        raise ApiAuthError('bad_request', 400)
    signer, digest = _recover(typed_request(method, path, query, signed.timestamp, body), signed.signature)
    key = (AgentApiKey.objects.select_related('user').filter(address=signed.address, revoked_at__isnull=True)
           .first())
    if signer != signed.address:
        # Never put on the address's owner: an address is public.
        known = key is not None or AgentApiKey.objects.filter(address=signed.address).exists()
        raise ApiAuthError('invalid_api_key', 401, address_known=known)
    if key is None:
        # A real signature by a key that is no longer live: the owner's own
        # old key, theirs to see in the trail.
        old = (AgentApiKey.objects.select_related('user').filter(address=signed.address)
               .order_by('-revoked_at').first())
        raise ApiAuthError('invalid_api_key', 401, old)
    # Which signed request this is (orders.place: a copy of a refused order
    # gets the same refusal).
    key.request_digest = digest.hex()
    if count_key_call(key) > rate_limit():
        raise ApiAuthError('rate_limited', 429, key)
    user = key.user
    code = account_restriction(user)
    if code:
        raise ApiAuthError(code, 403, key)
    if not subscribed(user):
        raise ApiAuthError('subscription_required', 403, key)
    # KYC that still stands (an expired document does; one found borrowed
    # does not): getting a key needs a current one, using it needs this.
    from security.identity_status import has_ever_passed_kyc

    if not has_ever_passed_kyc(user):
        raise ApiAuthError('kyc_required', 403, key)
    now = timezone.now()
    if (key.last_used_at is None or (now - key.last_used_at).total_seconds() >= LAST_USED_RESOLUTION_SECONDS
            or key.last_used_ip != ip):
        AgentApiKey.objects.filter(pk=key.pk).update(last_used_at=now, last_used_ip=ip)
    return key
