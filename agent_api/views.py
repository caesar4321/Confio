"""The agent API, read-only (v1): account, markets, prices, positions, history.

    Authorization: Bearer cfa_<prefix>_<secret>

The key names its owner; nothing a client sends names an account, a wallet
or a user. Calls are recorded (AgentApiRequest) with their key, owner,
time, IP and outcome; floods are bounded (_worth_recording). Errors: {"error": {"code", "message", "request_id"}},
codes in English for programs, messages in Spanish for the member.

The project's REST_FRAMEWORK defaults are the billing API's (its key class,
its throttle, its error handler): every view here sets its own.
"""
from __future__ import annotations

import logging
import time
import uuid

from django.core.cache import cache
from django.core.exceptions import BadRequest, SuspiciousOperation
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404, HttpResponse
from django.utils.cache import patch_vary_headers
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed, NotAuthenticated
from rest_framework.exceptions import PermissionDenied as DrfPermissionDenied
from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.permissions import BasePermission
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from . import keys, products
from .text import _key_in, _redact, clean_text, redact_value, valid_ip
from .models import AgentApiRequest

logger = logging.getLogger(__name__)

API_MESSAGES = {
    'invalid_api_key': 'La clave de API no es válida.',
    'subscription_required': keys.MESSAGES['subscription_required'],
    'kyc_required': keys.MESSAGES['kyc_required'],
    'account_restricted': keys.MESSAGES['account_restricted'],
    'rate_limited': 'Demasiadas solicitudes. Intenta de nuevo en un minuto.',
    'auth_rate_limited': 'Demasiados intentos con una clave no válida. Intenta de nuevo en un minuto.',
    'bad_request': 'Solicitud no válida.',
    'key_in_url': 'No envíes la clave de API en la dirección: va solo en el encabezado Authorization. '
                  'Cámbiala en Perfil, porque pudo quedar registrada.',
    'bad_product': 'Producto no válido: usa stocks, crypto o futuros.',
    'product_not_available': 'Este producto no está disponible para tu cuenta.',
    'upstream_unavailable': 'No pudimos leer el mercado ahora. Intenta de nuevo en unos segundos.',
    'not_found': 'No encontrado.',
    'positions_in_progress': 'Estamos leyendo tus posiciones. Intenta de nuevo en unos segundos.',
    'history_in_progress': 'Estamos preparando tu historial. Intenta de nuevo en unos segundos.',
    'forbidden': 'No tienes acceso a esto.',
    'method_not_allowed': 'Método no permitido.',
    'unavailable': 'La API no está disponible por ahora. Intenta de nuevo más tarde.',
}


class ApiError(APIException):
    def __init__(self, code: str, status: int, message: str | None = None):
        self.status_code = status
        self.api_code = code
        self.api_message = message or API_MESSAGES.get(code, API_MESSAGES['unavailable'])
        super().__init__(detail=self.api_message, code=code)


def _request_id(request) -> str:
    django_request = getattr(request, '_request', request)
    rid = getattr(django_request, 'agent_api_request_id', None)
    if not rid:
        rid = 'req_' + uuid.uuid4().hex
        django_request.agent_api_request_id = rid
    return rid


def _ip(request) -> str | None:
    from security.request_utils import extract_client_ip_from_meta
    return valid_ip(extract_client_ip_from_meta(getattr(request, 'META', {}) or {}))


def exception_handler(exc, context):
    request = context.get('request')
    if isinstance(exc, ApiError):
        code, status, message = exc.api_code, exc.status_code, exc.api_message
    elif isinstance(exc, (AuthenticationFailed, NotAuthenticated)):
        code, status, message = 'invalid_api_key', 401, API_MESSAGES['invalid_api_key']
    elif isinstance(exc, APIException) and exc.status_code == 405:
        code, status, message = 'method_not_allowed', 405, API_MESSAGES['method_not_allowed']
    elif isinstance(exc, (APIException, Http404)) and getattr(exc, 'status_code', 404) == 404:
        code, status, message = 'not_found', 404, API_MESSAGES['not_found']
    elif isinstance(exc, (SuspiciousOperation, BadRequest)):
        # A malformed request (e.g. too many query fields): the client's
        # error, not an outage.
        code, status, message = 'bad_request', 400, API_MESSAGES['bad_request']
    elif isinstance(exc, (DjangoPermissionDenied, DrfPermissionDenied)):
        code, status, message = 'forbidden', 403, API_MESSAGES['forbidden']
    elif isinstance(exc, APIException) and 400 <= exc.status_code < 500:
        # Any other request error keeps its own status, never a 500.
        code, status, message = 'bad_request', exc.status_code, API_MESSAGES['bad_request']
    else:
        logger.error('agent api: unhandled error', exc_info=exc)
        code, status, message = 'unavailable', 500, API_MESSAGES['unavailable']
    rid = _request_id(request) if request is not None else 'req_' + uuid.uuid4().hex
    response = Response({'error': {'code': code, 'message': message, 'request_id': rid}}, status=status)
    if status == 401:
        response['WWW-Authenticate'] = 'Bearer'
    if status == 429:
        response['Retry-After'] = str(max(1, 60 - int(time.time()) % 60))
    if code in ('upstream_unavailable', 'positions_in_progress', 'history_in_progress'):
        # A few seconds; a configuration outage ('unavailable') gets no hint.
        response['Retry-After'] = str(products.MARKETS_DOWN_CACHE_SECONDS)
    if request is not None:
        getattr(request, '_request', request).agent_api_error_code = code
    return response


class AgentKeyAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return 'Bearer'

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if len(parts) != 2 or parts[0].lower() != b'bearer':
            raise ApiError('invalid_api_key', 401)
        try:
            token = parts[1].decode('ascii')
        except UnicodeDecodeError as exc:
            raise ApiError('invalid_api_key', 401) from exc
        django_request = getattr(request, '_request', request)
        parsed = keys.parse(token)
        django_request.agent_api_claimed_prefix = parsed[0] if parsed else ''
        try:
            key = keys.authenticate(token, _ip(request))
        except keys.ApiAuthError as exc:
            if exc.key is not None:
                django_request.agent_api_key = exc.key
            django_request.agent_api_prefix_known = exc.prefix_known
            raise ApiError(exc.code, exc.status) from exc
        django_request.agent_api_key = key
        return key.user, key


class HasAgentKey(BasePermission):
    def has_permission(self, request, view):
        return request.auth is not None


class JsonOnly(BaseContentNegotiation):
    """Always JSON (CSV is an HttpResponse of its own). `format` is this
    API's own parameter, not DRF's renderer switch."""

    def select_parser(self, request, parsers):
        return parsers[0] if parsers else None

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class AgentApiView(APIView):
    authentication_classes = [AgentKeyAuthentication]
    permission_classes = [HasAgentKey]
    # The per-key limit is counted in keys.authenticate, before any other work.
    throttle_classes = []
    renderer_classes = [JSONRenderer]
    parser_classes = []
    content_negotiation_class = JsonOnly
    # No OPTIONS self-description (it would serve these docstrings): 405.
    metadata_class = None

    def get_exception_handler(self):
        return exception_handler

    def initial(self, request, *args, **kwargs):
        django_request = getattr(request, '_request', request)
        django_request.agent_api_started = time.monotonic()
        # A key in the URL has already reached proxy and edge logs: refused,
        # whatever else the request carries, so no bot learns the habit.
        # Both parts, always: a key match wins over a part that never settles.
        parts = (_key_in(str(django_request.path or ''), query=False),
                 _key_in(str((getattr(request, 'META', {}) or {}).get('QUERY_STRING', '') or '')))
        found = next((p for p in parts if p not in (None, True)), None) or (True if True in parts else None)
        if found is True:
            raise ApiError('bad_request', 400)
        if found:
            # Which key leaked, findable by ops (claimed_prefix), never put
            # on its owner: the secret part was not checked.
            from .models import AgentApiKey

            prefix = found.group('prefix').lower()
            django_request.agent_api_claimed_prefix = prefix
            django_request.agent_api_prefix_known = AgentApiKey.objects.filter(prefix=prefix).exists()
            raise ApiError('key_in_url', 400)
        super().initial(request, *args, **kwargs)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        rid = _request_id(request)
        recorded = _record(request, response, rid)
        django_request = getattr(request, '_request', request)
        if not recorded and getattr(django_request, 'agent_api_key', None) is not None and response.status_code != 500:
            # An owner's answer (data, or a refusal that can hint at their
            # country) never goes out without its trail row. (Calls the flood
            # bounds deliberately leave unrecorded carry no such answer.)
            django_request.agent_api_error_code = 'unavailable'
            response = super().finalize_response(request, Response(
                {'error': {'code': 'unavailable', 'message': API_MESSAGES['unavailable'], 'request_id': rid}},
                status=500), *args, **kwargs)
        response['Confio-Request-Id'] = rid
        # Per-key answers (addresses, holdings, history): never cached by an
        # edge or a proxy for anyone else.
        response['Cache-Control'] = 'no-store, private'
        patch_vary_headers(response, ['Authorization'])
        if response.status_code >= 400:
            # Django's request logger would write the raw path (a key a
            # client put in the URL); this line is the redacted one.
            logger.info('agent api %s %s -> %s (%s)', request.method,
                        _redact(str(getattr(request, 'path', '') or ''), query=False)[:200], response.status_code, rid)
            response._has_been_logged = True
        return response

    # ── helpers ──
    @property
    def owner(self):
        return self.request.auth.user

    def meta(self):
        # Once per request (it resolves the IP country).
        if not hasattr(self, '_api_meta'):
            self._api_meta = products.api_meta(self.request)
        return self._api_meta

    def product_param(self, required=True) -> str | None:
        product = str(self.request.query_params.get('product', '') or '').strip().lower()
        if not product and not required:
            return None
        if product not in products.PRODUCTS:
            raise ApiError('bad_product', 400)
        return product


KEYLESS_RECORDS_PER_IP_PER_MINUTE = 30
# Across all addresses: one IPv6 /48 holds 65,536 /64 buckets.
KEYLESS_RECORDS_PER_MINUTE = 120


def _worth_recording(key, error_code: str, ip, *, claimed_prefix: str = '', prefix_known: bool = False) -> bool:
    """Every call is recorded, except floods: a bad key from an address that
    keeps failing (answered 429 auth_rate_limited), past the first
    'rate_limited' answer per key per minute, a revoked key, a lapsed or
    banned owner's key, or a wrong secret on a real prefix past once per key
    (prefix) per minute, and
    other calls that name no key past KEYLESS_RECORDS_PER_IP_PER_MINUTE per
    address (IPv6: per /64) or KEYLESS_RECORDS_PER_MINUTE in all, per minute
    (those keyless rows are also kept shorter: tasks.KEYLESS_RETENTION_DAYS)."""
    window = int(time.time() // 60)
    # Before the flood drop: a failing address never hides the use of a
    # revoked (leaked) key or a guess at a real key's prefix; each once per
    # key (prefix) per minute, whatever addresses it comes from.
    if error_code in ('invalid_api_key', 'auth_rate_limited') and key is not None:
        return cache.add(f'agent-api-revoked-logged:{key.pk}:{window}', 1, timeout=70)
    if prefix_known and claimed_prefix and error_code in ('invalid_api_key', 'auth_rate_limited'):
        return cache.add(f'agent-api-guess-logged:{claimed_prefix}:{window}', 1, timeout=70)
    if error_code == 'auth_rate_limited':
        return False
    if error_code == 'rate_limited':
        return cache.add(f'agent-api-rl-logged:{getattr(key, "pk", "-")}:{window}', 1, timeout=70)
    if error_code in ('subscription_required', 'account_restricted', 'kyc_required') and key is not None:
        # A lapsed or banned owner's bot left polling: once per key per minute.
        return cache.add(f'agent-api-refused-logged:{key.pk}:{window}', 1, timeout=70)
    if prefix_known and claimed_prefix:
        # A real key's prefix in a URL (a leak): its own bucket, never shared
        # with guesses, so neither hides the other, nor a keyless flood.
        return cache.add(f'agent-api-leak-logged:{claimed_prefix}:{window}', 1, timeout=70)
    if key is None:
        if keys._bump(keys.ip_bucket_name('keyless', ip)) > KEYLESS_RECORDS_PER_IP_PER_MINUTE:
            return False
        return keys._bump(f'agent-api-keyless-all:{window}') <= KEYLESS_RECORDS_PER_MINUTE
    return True


def _record(request, response, rid) -> bool:
    """False only when a row that should be written could not be."""
    django_request = getattr(request, '_request', request)
    try:
        key = getattr(django_request, 'agent_api_key', None)
        claimed = str(getattr(django_request, 'agent_api_claimed_prefix', '') or '')
        if not _worth_recording(key, str(getattr(django_request, 'agent_api_error_code', '') or ''), _ip(request),
                                claimed_prefix=claimed,
                                prefix_known=bool(getattr(django_request, 'agent_api_prefix_known', False))):
            return True
        started = getattr(django_request, 'agent_api_started', None)
        meta = getattr(request, 'META', {}) or {}
        AgentApiRequest.objects.create(
            key=key, user=(key.user if key is not None else None), request_id=rid,
            claimed_prefix=str(getattr(django_request, 'agent_api_claimed_prefix', '') or '')[:24],
            method=clean_text(str(request.method or ''))[:8],
            path=_redact(str(django_request.path or ''), query=False)[:200],
            query=_redact(str(meta.get('QUERY_STRING', '') or ''))[:500], status_code=int(response.status_code),
            error_code=str(getattr(django_request, 'agent_api_error_code', '') or '')[:40],
            ip=_ip(request), user_agent=redact_value(meta.get('HTTP_USER_AGENT', ''))[:200],
            duration_ms=int((time.monotonic() - started) * 1000) if started else 0)
        return True
    except Exception:  # noqa: BLE001 — finalize_response refuses a keyed answer without its row
        logger.exception('agent api: request record failed (%s)', rid)
        return False


# ── Endpoints ────────────────────────────────────────────────────────────

DOCS = {
    'name': 'API de agentes de Confío',
    'version': 'v1',
    'auth': 'Authorization: Bearer cfa_… — la clave se obtiene en Perfil de la app de Confío para Android, '
            'con Cuenta inteligente. Se puede ver de nuevo, cambiar o revocar allí.',
    'money': 'La clave no mueve dinero: esta versión solo lee.',
    'errors': '{"error": {"code", "message", "request_id"}}; code en inglés para programas, message en español.',
    'rate_limit': 'Hasta {limit} llamadas por minuto por clave, contando las rechazadas; 429 rate_limited al '
                  'pasarlas.',
    'endpoints': [
        {'get': '/api/agent/v1/account', 'returns': 'Tus cuentas y qué productos puedes usar hoy.'},
        {'get': '/api/agent/v1/markets?product=stocks|crypto|futuros',
         'returns': 'Mercados del producto con precios; 403 product_not_available si no está disponible para ti.'},
        {'get': '/api/agent/v1/prices?product=…&symbols=A,B', 'returns': 'Solo precios.'},
        {'get': '/api/agent/v1/positions',
         'returns': 'Lo que tienes en tu cuenta personal y tu Cuenta inteligente, y tus futuros en curso '
                    '(abiertos o con dinero en camino: mira state; null = no se pudo leer ahora).'},
        {'get': '/api/agent/v1/history?product=…&format=csv|json',
         'returns': 'Tus operaciones confirmadas, las más nuevas primero (máximo 5000).'},
    ],
}


class DocsView(AgentApiView):
    """GET /api/agent/v1/: what the API offers. No key (it says nothing
    about anyone); recorded within the keyless bounds (_worth_recording)."""
    authentication_classes = []
    permission_classes = []
    throttle_classes = []

    def get(self, request):
        return Response({**DOCS, 'rate_limit': DOCS['rate_limit'].format(limit=keys.rate_limit())})


class NotFoundView(AgentApiView):
    """Any other path under /api/agent (itself, v2/…, typos): a JSON 404, recorded (never the
    website's page). Asks no key, so a wrong path says so even without one."""
    authentication_classes = []
    permission_classes = []
    throttle_classes = []

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        raise ApiError('not_found', 404)


class AccountView(AgentApiView):
    """GET /api/agent/v1/account: the key's owner, accounts and products."""

    def get(self, request):
        from smart_account.context import own_account, personal_account

        user = self.owner
        personal = personal_account(user)
        smart = own_account(user)
        return Response({
            'key': request.auth.hint,
            'accounts': {
                'personal': (personal.bsc_address or '').lower() or None if personal else None,
                'smart': (smart.contract_address or '').lower() or None if smart else None,
            },
            'subscription': {'paid_until': smart.paid_until.isoformat() if smart and smart.paid_until else None},
            'products': products.all_access(user, self.meta()),
        })


def _available(view, product):
    access = products.access(view.owner, view.meta(), product)
    if not access.available:
        raise ApiError('product_not_available', 403, access.message)
    return access


class MarketsView(AgentApiView):
    """GET /api/agent/v1/markets?product=stocks|crypto|futuros"""

    def get(self, request):
        product = self.product_param()
        access = _available(self, product)
        try:
            data = products.MARKETS[product]()
        except products.UpstreamUnavailable as exc:
            raise ApiError('upstream_unavailable', 503) from exc
        data['can_open'] = access.can_open
        return Response(data)


class PricesView(AgentApiView):
    """GET /api/agent/v1/prices?product=…[&symbols=A,B]"""

    def get(self, request):
        product = self.product_param()
        _available(self, product)
        raw = str(request.query_params.get('symbols', '') or '')
        symbols = {s.strip() for s in raw.split(',') if s.strip()} if raw else None
        # A filter that names nothing (?symbols=,) is malformed, not "all".
        if symbols is not None and (not symbols or len(symbols) > 100):
            raise ApiError('bad_request', 400)
        try:
            found = products.prices(product, symbols)
        except products.UpstreamUnavailable as exc:
            raise ApiError('upstream_unavailable', 503) from exc
        return Response({'product': product, **found})


class PositionsView(AgentApiView):
    """GET /api/agent/v1/positions: holdings of the personal wallet and the
    Cuenta inteligente, and live Futuros positions. null = could not be read
    now (never shown as empty)."""

    def get(self, request):
        try:
            return Response(products.positions(self.owner))
        except products.PositionsBusy as exc:
            raise ApiError('positions_in_progress', 503) from exc


HISTORY_CACHE_SECONDS = 30


class HistoryView(AgentApiView):
    """GET /api/agent/v1/history?product=…[&format=csv|json]

    The same confirmed trades as the app's file (cusd_plus/trade_export.py):
    the personal wallet's, with the person's own Cuenta inteligente stock
    and crypto trades. Never gated by country."""

    def get(self, request):
        from cusd_plus import trade_export
        from smart_account.context import personal_account

        product = self.product_param()
        fmt = str(request.query_params.get('format', 'csv') or 'csv').strip().lower()
        if fmt not in ('csv', 'json'):
            raise ApiError('bad_request', 400)
        # The whole export (up to 5000 rows, joins and fee lookups) is built
        # at most once per HISTORY_CACHE_SECONDS per person and product.
        name = f'agent-api-history:{self.owner.pk}:{product}'
        cached = cache.get(name)
        release = None
        if cached is None:
            # One build at a time per person and product (a bot firing its
            # calls in parallel builds one export, not sixty).
            from cusd_plus.schema import _acquire_gm_quote_lock

            release = _acquire_gm_quote_lock(cache, f'{name}:building', timeout=120)
            if release is None:
                raise ApiError('history_in_progress', 503)
            try:
                cached = cache.get(name)
            except Exception:
                release()
                raise
        if cached is not None:
            if release:
                release()
            rows, capped = cached
        else:
            try:
                account = personal_account(self.owner)
                if account is None or not account.bsc_address:
                    rows, capped = [], False
                elif product == 'futuros':
                    rows, capped = trade_export.futuros_rows(self.owner, account.bsc_address)
                elif product == 'stocks':
                    rows, capped = trade_export.stock_rows(self.owner, account)
                else:
                    rows, capped = trade_export.crypto_rows(self.owner, account)
                cache.set(name, (rows, capped), timeout=HISTORY_CACHE_SECONDS)
            finally:
                release()
        columns = {'futuros': trade_export.FUTUROS_COLUMNS, 'stocks': trade_export.STOCK_COLUMNS,
                   'crypto': trade_export.CRYPTO_COLUMNS}[product]
        if fmt == 'json':
            return Response({'product': product, 'columns': columns, 'capped': capped,
                             'trades': [{c: r.get(c, '') for c in columns} for r in rows]})
        body = trade_export.render_csv(columns, rows)
        response = HttpResponse(body, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="confio_{product}_trades.csv"'
        response['Confio-Capped'] = 'true' if capped else 'false'
        return response
