"""Issue, show again, rotate, revoke and check agent API keys.

Founder decisions (2026-11-27, docs/designs/futuros-agent-account.md §9):
- Cuenta inteligente subscribers only, obtained by a person who passed KYC,
  in the Android app only (never iOS, no website login).
- Shown again in Perfil, so the token is sealed, not only hashed; showing it
  again, creating and rotating it ask for Confío Face. Revoking asks for
  nothing: it only takes access away.
- Rotating kills the old key at once (same transaction).
- The key moves no money. A request it lets in reads the owner's own data;
  calls are recorded, floods bounded (views.py::_worth_recording).

Identity always comes from the app's JWT (the person) or from the key (its
owner): never from an id or address a client sends.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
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


MARKER = 'cfa'
FACE_NAMESPACE = 'agent_api_key'
FACE_PURPOSE = 'agent_api_key'  # security.models.FaceCheck.PURPOSE_CHOICES
LAST_USED_RESOLUTION_SECONDS = 60
# Failed key checks per address per minute; past it a bad key is answered
# 429 and not recorded, except a revoked key's use or a guess at a real
# prefix (still recorded once a minute each, views._worth_recording). A good
# key from that address still works (shared NATs are common). The key is
# still looked up.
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
    'key_exists': 'Ya tienes una clave de API. Puedes verla o cambiarla.',
    'key_unreadable': 'Ya no podemos mostrarte esta clave. Cámbiala para obtener una nueva.',
    'no_key': 'Todavía no tienes una clave de API.',
    'face_required': 'Confirma que eres tú con tu rostro para continuar.',
    'face_unavailable': 'La verificación con tu rostro no está disponible por ahora.',
    'unavailable': 'Las claves de API no están disponibles por ahora. Intenta de nuevo más tarde.',
}

# Operations whose refusals are recorded (AgentApiKeyEvent 'refused').
RECORDED_OPERATIONS = ('create', 'reveal', 'rotate', 'revoke')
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


class KeysUnavailable(RuntimeError):
    """AGENT_API_SECRET_KEY is missing or not a Fernet key: fail closed."""


# ── Secrets ──────────────────────────────────────────────────────────────

def _secret_key() -> bytes:
    """AGENT_API_SECRET_KEY both seals the keys and (derived) checks them:
    changing it ends every key at once (calls answer invalid_api_key; Perfil
    says the key can no longer be shown, key_unreadable, before any Face is
    spent; the owner rotates it). Change it only to end every key on purpose."""
    from security.face_step_up import _setting

    value = str(_setting('AGENT_API_SECRET_KEY', '') or '').strip()
    if not value:
        raise KeysUnavailable('AGENT_API_SECRET_KEY is not configured')
    try:
        Fernet(value.encode())
    except (ValueError, TypeError) as exc:
        raise KeysUnavailable('AGENT_API_SECRET_KEY is not a Fernet key') from exc
    return value.encode()


def configured() -> bool:
    try:
        _secret_key()
        return True
    except KeysUnavailable:
        return False


def _fernet() -> Fernet:
    return Fernet(_secret_key())


def _digest(token: str) -> str:
    # Its own derivation of the sealing key: the HMAC key is never the
    # Fernet key itself.
    mac_key = hashlib.sha256(b'confio-agent-api-hmac:' + _secret_key()).digest()
    return hmac.new(mac_key, token.encode('utf-8'), hashlib.sha256).hexdigest()


def _mint() -> tuple[str, str]:
    prefix = secrets.token_hex(8)
    return prefix, f'{MARKER}_{prefix}_{secrets.token_urlsafe(32)}'


def _seal(token: str) -> str:
    return _fernet().encrypt(token.encode('utf-8')).decode('ascii')


def _unseal(blob: str) -> str:
    try:
        return _fernet().decrypt(blob.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError) as exc:
        raise KeysUnavailable('sealed token unreadable') from exc


def parse(token: str) -> tuple[str, str] | None:
    """(prefix, token) of a well-formed key, else None."""
    if not isinstance(token, str) or len(token) > 200:
        return None
    parts = token.split('_', 2)
    if len(parts) != 3 or parts[0] != MARKER or len(parts[1]) != 16 or not parts[2]:
        return None
    if any(c not in '0123456789abcdef' for c in parts[1]):
        return None
    return parts[1], token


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

    account = own_account(user)
    return bool(account is not None and not account.is_inherited and account.subscription_current())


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
    if not configured():
        raise KeyRefused('unavailable')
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

    Named, never "any check the person has": the answer to these
    operations is the key itself, so a stolen session racing the owner's
    own Face check must not be able to spend it. Its own purpose: a check
    given to see a key never approves a send, and a check given for a send
    never shows a key. Each operation spends its own check."""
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
    """A refused create/reveal/rotate/revoke of an identified person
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

def create(user, client: ClientInfo, face_session_id: str) -> tuple[AgentApiKey, str]:
    _gate(user, client)
    if live_key(user) is not None:
        raise KeyRefused('key_exists')
    prefix, token = _mint()
    with transaction.atomic():
        _recheck(user.pk)
        face_key = _face(user, 'create', 'new', face_session_id)
        try:
            with transaction.atomic():
                key = AgentApiKey.objects.create(user=user, prefix=prefix, secret_hmac=_digest(token),
                                                 sealed_token=_seal(token))
        except IntegrityError as exc:
            # Two creates at once: the unique live-key constraint kept one
            # (and this refusal rolls this one's Face spend back).
            raise KeyRefused('key_exists') from exc
        _event(key, user, 'issued', client, face_key)
    return key, token


def readable(key) -> bool:
    """The key can be shown again (its seal opens with today's secret)."""
    if key is None or not key.sealed_token:
        return False
    try:
        _unseal(key.sealed_token)
        return True
    except KeysUnavailable:
        return False


def reveal(user, client: ClientInfo, face_session_id: str) -> tuple[AgentApiKey, str]:
    _gate(user, client)
    with transaction.atomic():
        _recheck(user.pk)
        key = AgentApiKey.objects.select_for_update().filter(user=user, revoked_at__isnull=True).first()
        if key is None:
            raise KeyRefused('no_key')
        # Opened before Face is spent: a key sealed under an earlier secret
        # can only be rotated, and nobody pays a check to learn that.
        try:
            token = _unseal(key.sealed_token) if key.sealed_token else None
        except KeysUnavailable:
            token = None
        if token is None:
            raise KeyRefused('key_unreadable')
        face_key = _face(user, 'reveal', key.pk, face_session_id)
        _event(key, user, 'revealed', client, face_key)
    return key, token


def rotate(user, client: ClientInfo, face_session_id: str) -> tuple[AgentApiKey, str]:
    _gate(user, client)
    prefix, token = _mint()
    with transaction.atomic():
        _recheck(user.pk)
        old = AgentApiKey.objects.select_for_update().filter(user=user, revoked_at__isnull=True).first()
        if old is None:
            raise KeyRefused('no_key')
        face_key = _face(user, 'rotate', old.pk, face_session_id)
        old.revoked_at = timezone.now()
        old.revoked_reason = 'rotated'
        old.sealed_token = ''
        old.save(update_fields=['revoked_at', 'revoked_reason', 'sealed_token'])
        key = AgentApiKey.objects.create(user=user, prefix=prefix, secret_hmac=_digest(token),
                                         sealed_token=_seal(token), replaces=old)
        _event(old, user, 'rotated', client, face_key)
        _event(key, user, 'issued', client, face_key)
    return key, token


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
        key.sealed_token = ''
        key.save(update_fields=['revoked_at', 'revoked_reason', 'sealed_token'])
        _event(key, user, 'revoked', client, actor=actor)
    return key


# ── Checking a key (the API) ─────────────────────────────────────────────

class ApiAuthError(Exception):
    def __init__(self, code: str, status: int, key=None, prefix_known: bool = False):
        self.code = code
        self.status = status
        self.key = key
        # A wrong secret on a real key's prefix (a guess at someone's key).
        self.prefix_known = prefix_known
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


def authenticate(token: str, ip: str | None = None) -> AgentApiKey:
    """The live key behind `token`, its owner still entitled. Raises
    ApiAuthError: 401 for a bad key; 429 'rate_limited' past the live key's
    per-minute limit (counted right after the key matches, before any other
    work, so calls refused for the owner count too); 403 for an owner no
    longer entitled; 429 'auth_rate_limited' for a bad or revoked key from
    an address that keeps failing (a good key from that address still
    works); 503 when keys cannot be checked."""
    from django.core.cache import cache

    flooded = int(cache.get(ip_bucket_name('authfail', ip)) or 0) >= FAILED_AUTH_PER_IP_PER_MINUTE
    try:
        return _authenticate(token, ip)
    except ApiAuthError as exc:
        if exc.status == 401:
            if flooded:
                # Keeps what was learnt: the trail still records a revoked
                # key's use or a guess at a real key from this address.
                raise ApiAuthError('auth_rate_limited', 429, exc.key, prefix_known=exc.prefix_known) from exc
            _bump(ip_bucket_name('authfail', ip))
        raise


def _authenticate(token: str, ip: str | None) -> AgentApiKey:
    parsed = parse(token)
    if parsed is None:
        raise ApiAuthError('invalid_api_key', 401)
    prefix, token = parsed
    try:
        digest = _digest(token)
    except KeysUnavailable as exc:
        raise ApiAuthError('unavailable', 503) from exc
    key = AgentApiKey.objects.select_related('user').filter(prefix=prefix).first()
    if key is None:
        raise ApiAuthError('invalid_api_key', 401)
    if not hmac.compare_digest(key.secret_hmac, digest):
        # A wrong secret is never put on the prefix's owner: the prefix is
        # not secret (it is the hint shown in Perfil and admin).
        raise ApiAuthError('invalid_api_key', 401, prefix_known=True)
    if key.revoked_at is not None:
        # The owner's own old key: theirs to see in the trail.
        raise ApiAuthError('invalid_api_key', 401, key)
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
