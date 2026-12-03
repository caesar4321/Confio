"""Relay quote boundary. No signing, broadcasting, or automatic retries.

Amounts are base units. Quote details are checked against caller-owned terms,
not against other fields supplied by the same response. Execution integration
must additionally validate the selected funding mechanism.
"""
from copy import deepcopy
import logging
import re
import sys
import threading
import time

import requests

from .allbridge_next import NextError, TOKENS, address, uint

logger = logging.getLogger(__name__)
# A test run (manage.py test or pytest) never reaches the ops channel, whatever CONFIO_ENV says.
_RUNNING_TESTS = sys.argv[1:2] == ['test'] or 'pytest' in sys.modules


CHAINS = {'BSC:USDT': 56, 'POL:USDC': 137}
PROTOCOL_CHAINS = {'BSC:USDT': 'bnb', 'POL:USDC': 'polygon'}

# Relay's cost is roughly fixed per crossing (~$0.05 measured 2026-09-15 from
# $0.50 to $10), so its own tolerance is amount-aware: 200 bps at $5 and above,
# rising to 452 bps at $0.50. We omit slippageTolerance to take that tier and
# bound it here instead. The bound is in dollars, not basis points: a flat bps
# ceiling rejects every small transfer, which is the size this product must
# keep serving. Above ~$6 the bps term binds; below it the floor does.
DETERIORATION_BPS = 250
DETERIORATION_FLOOR_CENTS = 15
# Without this the dollar floor leaves no ceiling at all where it applies: on a
# $1 send $0.15 is 15.7% of the output, on a $0.75 send it is 75%. Observed
# tiers peak at 495 bps, so 10% keeps ~2x headroom over any real quote.
DETERIORATION_MAX_BPS = 1000
# Relay prices tiny routes it cannot serve economically rather than refusing
# them: on 2026-09-15 it quoted $0.05 USDT -> $0.0031 USDC, destroying 94%.
# AMOUNT_TOO_LOW is not a reliable backstop, so cap the loss itself. This is a
# cost rule, not a size floor: legitimate small sends measured 11.5% at $0.75.
TOTAL_COST_MAX_BPS = 2500
# Relay refunds "minus the cost of gas", so a full refund never equals the
# deposit and an equality check sent every refund to review -- which blocks the
# wallet's next bridge outright. Refund gas is an absolute cost, unrelated to
# transfer size, so the allowance is absolute too. Observed 2026-09-15:
# $0.034466 on BSC. This only widens what counts as a *complete* refund to the
# user's own wallet; a genuinely short return still goes to review.
REFUND_GAS_ALLOWANCE_CENTS = 25


def allowed_deterioration(output, destination):
    """Ceiling on the shortfall Relay's tolerance may authorize, in base units.

    Both destinations are dollar stablecoins, so the floor converts directly.
    """
    floor = DETERIORATION_FLOOR_CENTS * 10 ** TOKENS[destination][1] // 100
    return min(max(output * DETERIORATION_BPS // 10000, floor),
               output * DETERIORATION_MAX_BPS // 10000)


def refund_gas_allowance(token):
    """How far below the deposit a complete refund may land, in base units."""
    return REFUND_GAS_ALLOWANCE_CENTS * 10 ** TOKENS[token][1] // 100


def rebase(amount, source, destination):
    """Restate a source base-unit amount in destination units, both dollar pegs.

    Amounts cross this module as integer strings; coerce rather than assume.
    """
    return uint(amount, positive=True) * 10 ** TOKENS[destination][1] // 10 ** TOKENS[source][1]


class RelayError(NextError):
    """Safe provider error compatible with existing bridge error handling."""

    def __init__(self, message, *, code='', status_code=None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class RelayAmountTooSmall(RelayError):
    """Fixed route costs exceed the allowed share of this amount."""


class RelayShapeError(RelayError):
    """A /quote/v3 answer in a format we no longer read."""


class RelayRequestMismatch(RelayError):
    """One answer whose steps name another request than the quote."""


class RelayTermsRefused(RelayError):
    """Relay's deposit address is not what was asked (none or more than one,
    not single-use, already used, without the recovery address, or with a
    recovery address nobody asked for). Systematic if Relay changes
    behaviour. `reason` names which, for the ops alert."""

    def __init__(self, message, *, reason=''):
        super().__init__(message)
        self.reason = reason

    def __reduce__(self):
        return (self.__class__, (str(self),), {'reason': self.reason, 'code': self.code,
                                               'status_code': self.status_code})


QUOTE_PATH = '/quote/v3'
PERMITS_PATH = '/execute/permits/v2'
# Where Relay checks our API key (not a member's signature).
KEYED_PATHS = (QUOTE_PATH, '/requests/v3')
# Relay's documented permit refusals that blame the member's signature (not our key or App).
MEMBER_SIGNATURE_CODES = frozenset({'INVALID_SIGNATURE', 'UNSUPPORTED_SIGNATURE'})
# Our reading of a v3 depositAddress (grouped_steps): never accepted from Relay.
PRIVATE_DEPOSIT_KEYS = ('depositAddressType', 'depositAddressRecovery', 'depositAddressUsed')


def _same_request(step, request_id):
    """A step's own requestId, if it has one: malformed is a format we no
    longer read; well formed but another request is a mismatch."""
    if 'requestId' not in step:
        return
    own = step['requestId']
    if not isinstance(own, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', own):
        raise RelayShapeError('Relay returned an invalid step')
    if own != request_id:
        raise RelayRequestMismatch('Relay step and quote request IDs differ')


def grouped_steps(result):
    """A /quote/v3 answer with its steps grouped the /quote/v2 way.

    v3 lists one flat step per action, without `items`, takes the request ID
    off the step and returns the deposit address as an object. Our validators,
    stored routes and released apps (Futuros reads relayQuoteJson) read the
    grouped shape: consecutive steps of one id and kind become one step with
    `items` (never when either carries a deposit address or a non-null
    depositAddressId), each step carries the top-level requestId, and depositAddress is
    the address string, with our reading of it beside it (PRIVATE_DEPOSIT_KEYS:
    depositAddressType and depositAddressRecovery as v3 gave them, and
    depositAddressUsed, true when a depositTxHash or depositor shows it was
    already paid into). Relay never supplies these keys. An answer whose every step
    already holds a list of items passes through unchanged: that exists for
    the recorded v2 answers tests feed in. Live v3 answers never take it, and
    a passed-through answer has no depositAddressType, so post_quote refuses
    it wherever strict or a recovery address was asked. (Stored v2 routes
    never come here: build() does not regroup.)"""
    steps = result.get('steps')
    if not isinstance(steps, list):
        raise RelayShapeError('Relay returned no steps')
    if not isinstance(result.get('requestId'), str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', result['requestId']):
        raise RelayShapeError('Relay returned no request ID')
    if steps and all(isinstance(step, dict) and isinstance(step.get('items'), list) for step in steps):
        if any(key in step for step in steps for key in PRIVATE_DEPOSIT_KEYS):
            raise RelayShapeError('Relay returned an invalid step')
        for step in steps:
            _same_request(step, result['requestId'])
        return result
    grouped = []
    request_id = result['requestId']
    status_check = '/intents/status/v3?requestId=' + request_id
    for step in steps:
        if (not isinstance(step, dict) or 'items' in step
                or not isinstance(step.get('id'), str) or not isinstance(step.get('kind'), str)):
            raise RelayShapeError('Relay returned an invalid step')
        _same_request(step, request_id)
        check = step.get('check')
        if check is not None:
            # Exactly what build() and the permit check bind: anything else is a format we no longer read.
            endpoint = check.get('endpoint') if isinstance(check, dict) else None
            if (not isinstance(endpoint, str) or set(check) != {'method', 'endpoint'} or check['method'] != 'GET'
                    or not re.fullmatch(r'/intents/status/v3\?requestId=0x[0-9a-fA-F]{64}', endpoint)):
                raise RelayShapeError('Relay returned an invalid step')
            if endpoint != status_check:
                raise RelayRequestMismatch('Relay step and quote request IDs differ')
        item = {key: step[key] for key in ('status', 'data', 'check') if key in step}
        deposit = step.get('depositAddress')
        last = grouped[-1] if grouped else None
        if (last is not None and last['id'] == step.get('id') and last.get('kind') == step.get('kind')
                and deposit is None and step.get('depositAddressId') is None
                and last.get('depositAddressId') is None
                and 'depositAddress' not in last):
            last['items'].append(item)
            continue
        # Only our own reading of depositAddress names these: never Relay's keys.
        outer = {key: value for key, value in step.items()
                 if key not in ('status', 'data', 'check', 'depositAddress') + PRIVATE_DEPOSIT_KEYS}
        outer['requestId'] = request_id
        if isinstance(deposit, dict):
            try:
                address(deposit.get('address'))
            except (NextError, TypeError, ValueError, AttributeError) as exc:
                raise RelayShapeError('Relay returned an invalid deposit address') from exc
            outer['depositAddress'] = deposit.get('address')
            outer['depositAddressType'] = deposit.get('type')
            outer['depositAddressRecovery'] = deposit.get('recoveryAddress')
            # A strict address someone already paid into is not a fresh one.
            outer['depositAddressUsed'] = bool(deposit.get('depositTxHash') or deposit.get('depositor'))
        elif deposit is not None:
            raise RelayShapeError('Relay returned an invalid deposit address')
        outer['items'] = [item]
        grouped.append(outer)
    return dict(result, steps=grouped)


def _in_background(fn):
    threading.Thread(target=fn, name='relay-ops-alert', daemon=True).start()


_ALERTED = {}               # key -> monotonic time sent from this process
_ALERTED_LOCK = threading.Lock()
ALERT_EVERY_SECONDS = 3600
ALERT_RETRY_SECONDS = 300


def _first_in_process(key):
    """An outage hits every request: only the first in an hour starts a thread
    (the shared cache then dedupes across workers)."""
    now = time.monotonic()
    with _ALERTED_LOCK:
        if now - _ALERTED.get(key, -ALERT_EVERY_SECONDS) < ALERT_EVERY_SECONDS:
            return False
        _ALERTED[key] = now
        return True


def ops_alert(text, key):
    """Something every Relay caller meets until a person acts: tell ops,
    once an hour per key. Mainnet only and never under tests (elsewhere it is
    logged). Sent on its own thread: it depends on no row, so a rollback must
    not drop it, and a slow Telegram must not hold the person's request.
    Never raises. Accepted gap: a process that exits right after taking the
    dedupe slot loses that alert; the next one comes within the hour."""
    from django.conf import settings
    logger.warning('Relay alert [%s]: %s', key, text)   # the trace, whether or not Telegram gets it
    if getattr(settings, 'CONFIO_ENV', '') != 'mainnet' or _RUNNING_TESTS or not _first_in_process(key):
        return

    def send():
        sent = False
        try:
            from config.ops_alerts import send_ops_alert
            sent = send_ops_alert(f'Relay: {text}', dedupe_key=f'relay:{key}', dedupe_seconds=ALERT_EVERY_SECONDS)
        except Exception:  # noqa: BLE001 — an alert never hides the refusal
            logger.exception('Relay ops alert failed')
        if not sent:
            # Not delivered from here (Telegram failed, or another worker holds the
            # shared slot): try again in a few minutes, not an hour.
            with _ALERTED_LOCK:
                _ALERTED[key] = time.monotonic() - ALERT_EVERY_SECONDS + ALERT_RETRY_SECONDS
    try:
        _in_background(send)
    except Exception:  # noqa: BLE001
        logger.exception('Relay ops alert could not start')
        with _ALERTED_LOCK:
            _ALERTED[key] = time.monotonic() - ALERT_EVERY_SECONDS + ALERT_RETRY_SECONDS


class RelayClient:
    BASE_URL = 'https://api.relay.link'

    def __init__(self, session=None):
        self.session = session or requests.Session()

    def _request(self, method, path, *, body=None, params=None):
        from django.conf import settings

        # Relay requires a key on /quote/v3 (401 without) and /requests/v3; sent whenever configured.
        key = getattr(settings, 'RELAY_API_KEY', '') or ''
        try:
            response = self.session.request(
                method, self.BASE_URL + path, json=body, params=params,
                headers={'x-api-key': key} if key else None,
                timeout=(5, 20), allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise RelayError('Relay is temporarily unavailable') from exc
        if not 200 <= response.status_code < 300:
            # Do not expose arbitrary upstream bodies, addresses, or HTML.
            code = ''
            payload = None
            try:
                payload = response.json()
                value = payload.get('errorCode', payload.get('error', payload.get('code', '')))
                if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_]{1,80}', value):
                    code = value
            except (ValueError, AttributeError):
                pass
            if response.status_code in (401, 403) and path in KEYED_PATHS:
                # v3 has no keyless mode: no quote anywhere (bridge, Futuros, VE, Bolivia, Koywe).
                # Only key-authenticated paths: a member's refused permit is a 401/403 too.
                status = response.status_code
                ops_alert(f'{path} respondió {status} ({code or "sin código"}): '
                          + ('la API key no está configurada (SSM /confio/secrets/prod/relay-api-key).'
                             if not key else 'Relay rechaza la API key, o algo delante de Relay la '
                             'bloquea; revisar la App de Relay.'),
                          f'http_{status}_{path.strip("/").replace("/", "_")}_'
                          + ('missing' if not key else 'rejected'))
            elif (response.status_code in (401, 403) and path == PERMITS_PATH
                  and code.upper() not in MEMBER_SIGNATURE_CODES):
                # Not the member's signature (that answer names it): our side of the permit failed.
                ops_alert(f'{path} respondió {response.status_code} ({code or "sin código"}) sin culpar la firma: '
                          'revisar la App de Relay.', f'http_{response.status_code}_permits')
            elif path == QUOTE_PATH and code == 'INVALID_REQUEST_PARAMS':
                # v3 refuses any field it does not take: a retired one stops every quote we make.
                body = body or {}
                route = f"{body.get('originChainId')}→{body.get('destinationChainId')} {body.get('tradeType')}"
                said = payload.get('message') if isinstance(payload, dict) else ''
                if isinstance(said, str) and said:
                    # Log only, never Telegram; anything outside a plain set is masked, not dropped.
                    said = re.sub(r'[^A-Za-z0-9_ .,:()\'"/\[\]-]', '?', said)[:200]
                    logger.warning('Relay %s refused %s: %s', path, route, said)
                ops_alert(f'{path} rechazó la solicitud en {route} (campos enviados: {", ".join(sorted(body))}): '
                          'puede ser un campo que Relay retiró o un valor inválido.',
                          f"http_400_quote_v3_params_{body.get('originChainId')}_{body.get('destinationChainId')}"
                          f"_{body.get('tradeType')}_{'-'.join(sorted(body))}")
            message = {
                'AMOUNT_TOO_LOW': 'The amount is too low for this Relay route',
                'amount_too_low': 'The amount is too low for this Relay route',
                'NO_QUOTES': 'No Relay route is available for this amount',
                'INSUFFICIENT_LIQUIDITY': 'Relay has insufficient liquidity for this route',
            }.get(code, 'Relay request failed' + (f' ({code})' if code else ''))
            raise RelayError(message, code=code, status_code=response.status_code)
        try:
            result = response.json()
        except ValueError as exc:
            raise RelayError('Relay returned invalid JSON') from exc
        if not isinstance(result, dict):
            raise RelayError('Relay returned an invalid response')
        return result

    def quote_body(self, body):
        """Subclasses add terms every quote of theirs must carry."""
        return body

    def post_quote(self, body):
        """POST /quote/v3, with its steps regrouped (see grouped_steps).

        Refused (each alerting ops): an answer we cannot read or whose steps
        name another request; no signed order (protocol.v2) when
        includeProtocolData was sent; and a deposit address that is not what
        was asked (_check_deposit_terms): not exactly one when strict or a
        recovery address was asked, not strict or already paid into when
        strict was asked, without the recoveryAddress the body named, or with
        a recoveryAddress nobody asked for."""
        body = self.quote_body(dict(body))
        answer = self._request('POST', QUOTE_PATH, body=body)
        try:
            result = grouped_steps(answer)
        except RelayRequestMismatch as exc:
            ops_alert(f'{exc}: una respuesta de {QUOTE_PATH} se contradice; se rechazó.', 'request_id')
            raise
        except RelayError as exc:
            # A shape we no longer read stops every quote, as a terms change would.
            ops_alert(f'{exc}: una respuesta de {QUOTE_PATH} no se pudo leer y se rechazó (si se repite, '
                      'Relay cambió la forma y no hay cotizaciones).', 'shape')
            raise
        protocol = result.get('protocol')
        if body.get('includeProtocolData') and not (isinstance(protocol, dict) and isinstance(protocol.get('v2'), dict)):
            # Every binding check reads the signed order: without it no quote is usable.
            ops_alert(f'{QUOTE_PATH} respondió sin protocol.v2 (la orden firmada); no hay cotizaciones.', 'protocol_v2')
            raise RelayShapeError('Relay returned no signed order')
        try:
            self._check_deposit_terms(body, result)
        except RelayTermsRefused as exc:
            # Systematic when Relay changes behaviour: every such quote would meet it.
            route = f"{body.get('originChainId')}→{body.get('destinationChainId')} {body.get('tradeType')}"
            ops_alert(f'{exc} ({route}). Esas cotizaciones se rechazan hasta revisarlo con Relay.',
                      'terms_' + exc.reason)
            raise
        return result

    @staticmethod
    def _check_deposit_terms(body, result):
        if not body.get('recoveryAddress'):
            # A recovery address nobody asked for could withdraw what is stranded at the address.
            for step in result['steps']:
                if step.get('depositAddressRecovery') is not None:
                    raise RelayTermsRefused('Relay recorded a recovery address that was not asked for',
                                            reason='recovery')
        if not (body.get('strict') or body.get('recoveryAddress')):
            for step in result['steps']:
                if step.get('depositAddressUsed'):
                    # Normal for an open address (reusable by design); a trace, not a refusal.
                    logger.info('Relay open deposit address %s was already paid into', step.get('depositAddress'))
            return
        deposits = [step for step in result['steps']
                    if 'depositAddressType' in step or step.get('depositAddress')]
        if len(deposits) != 1:
            raise RelayTermsRefused('Relay gave no single deposit address', reason='none')
        step = deposits[0]
        if body.get('strict'):
            if step.get('depositAddressType') != 'strict':
                raise RelayTermsRefused('Relay gave a reusable deposit address', reason='strict')
            if step.get('depositAddressUsed'):
                raise RelayTermsRefused('Relay gave a deposit address already used', reason='used')
        if body.get('recoveryAddress'):
            try:
                echoed = address(step.get('depositAddressRecovery'))
            except (NextError, TypeError, ValueError, AttributeError) as exc:
                raise RelayTermsRefused('Relay did not record the recovery address', reason='recovery') from exc
            if echoed != address(body['recoveryAddress']):
                raise RelayTermsRefused('Relay did not record the recovery address', reason='recovery')

    def quote(self, source, destination, amount, *, source_address,
              destination_address, deposit_address=False, permit=False, exact_output=False):
        """`amount` is the input, or with exact_output the output the
        recipient must receive exactly (Relay then names the input)."""
        if {source, destination} != set(TOKENS):
            raise RelayError('Only BSC USDT and Polygon USDC are supported')
        uint(amount, positive=True)
        if exact_output and (not deposit_address or permit):
            raise RelayError('Exact-output Relay quotes are deposit-address only')
        sender, recipient = address(source_address), address(destination_address)
        body = {
            'user': sender, 'recipient': recipient, 'refundTo': sender,
            'originChainId': CHAINS[source], 'destinationChainId': CHAINS[destination],
            'originCurrency': TOKENS[source][0], 'destinationCurrency': TOKENS[destination][0],
            'amount': amount, 'tradeType': 'EXACT_OUTPUT' if exact_output else 'EXACT_INPUT',
            'includeProtocolData': True,
        }
        if permit:
            # USDC's EIP-3009: the owner signs, Relay submits and pays origin
            # gas from the input. Execution validates the signature step.
            body['usePermit'] = True
        if deposit_address:
            # Without strict an EXACT_INPUT deposit address is open and can be
            # requoted on deposit. Never claim strict guarantees from this flag.
            body['useDepositAddress'] = True
        if exact_output:
            # Per Relay's deposit-address docs: EXACT_OUTPUT addresses are
            # single-use, fill the quoted output, refund any surplus, and
            # refund an underpayment whole rather than partially filling it.
            # post_quote refuses an address v3 does not call strict.
            body['strict'] = True
        result = self.post_quote(body)
        self.validate_quote(result, source, destination, amount, sender, recipient,
                            exact_output=exact_output)
        return deepcopy(result)

    @staticmethod
    def validate_quote(result, source, destination, amount, sender, recipient, exact_output=False):
        """With exact_output, `amount` is the output the recipient gets and
        the input is Relay's, bounded only by the total-cost ceiling (up to
        ~33% over the output): callers must cap the input they will fund."""
        try:
            details = result['details']
            if address(details['sender']) != sender or address(details['recipient']) != recipient:
                raise RelayError('Relay recipient or sender mismatch')
            for field, token in [('currencyIn', source), ('currencyOut', destination),
                                 ('refundCurrency', source)]:
                currency = details[field]['currency']
                if (currency['chainId'] != CHAINS[token]
                        or address(currency['address']) != TOKENS[token][0]
                        or currency['decimals'] != TOKENS[token][1]):
                    raise RelayError('Relay asset or network mismatch')
            output = uint(details['currencyOut']['amount'], positive=True)
            minimum = uint(details['currencyOut']['minimumAmount'], positive=True)
            if exact_output:
                paid = details['currencyIn']['amount']
                if not isinstance(paid, str) or str(uint(paid, positive=True)) != paid:
                    raise RelayError('Relay input amount is invalid')
                if output != uint(amount, positive=True) or minimum != output:
                    raise RelayError('Relay exact output mismatch')
            else:
                paid = amount
                if details['currencyIn']['amount'] != amount:
                    raise RelayError('Relay input amount mismatch')
                if minimum > output or output - minimum > allowed_deterioration(output, destination):
                    raise RelayError('Relay output exceeds the allowed slippage')
            if minimum * 10000 < rebase(paid, source, destination) * (10000 - TOTAL_COST_MAX_BPS):
                # NextError text reaches the user verbatim via _public_error.
                raise RelayAmountTooSmall('Este monto es muy pequeño para enviar en este momento.')
            order = result['protocol']['v2']['orderData']
            inputs, output_order = order['inputs'], order['output']
            if len(inputs) != 1 or len(output_order['payments']) != 1:
                raise RelayError('Unsupported Relay split order')
            payment = inputs[0]['payment']
            if (payment['chainId'] != PROTOCOL_CHAINS[source]
                    or address(payment['currency']) != TOKENS[source][0]
                    or payment['amount'] != paid):
                raise RelayError('Relay order input mismatch')
            output_payment = output_order['payments'][0]
            if (output_order['chainId'] != PROTOCOL_CHAINS[destination]
                    or address(output_payment['currency']) != TOKENS[destination][0]
                    or address(output_payment['recipient']) != recipient
                    or output_payment['minimumAmount'] != str(minimum)
                    or output_payment['expectedAmount'] != str(output)):
                raise RelayError('Relay order output mismatch')
            if output_order['calls'] or order['fees']:
                raise RelayError('Relay extra calls or order fees are not supported')
            refunds = inputs[0]['refunds']
            if not refunds:
                raise RelayError('Relay refund terms are missing')
            origin_refund = False
            for refund in refunds:
                token, owner = (source, sender) if refund['chainId'] == PROTOCOL_CHAINS[source] else (destination, recipient)
                if (refund['chainId'] != PROTOCOL_CHAINS[token]
                        or address(refund['currency']) != TOKENS[token][0]
                        or address(refund['recipient']) != owner):
                    raise RelayError('Relay refund terms mismatch')
                origin_refund |= token == source
            if not origin_refund:
                raise RelayError('Relay origin refund is missing')
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise RelayError('Relay quote is missing required binding data') from exc

    def execute_permit(self, body, signature):
        """Hand Relay a signed permit; Relay submits it on the origin chain."""
        if not isinstance(signature, str) or not re.fullmatch(r'0x[0-9a-fA-F]{130}', signature):
            raise RelayError('Invalid permit signature')
        return self._request('POST', PERMITS_PATH, body=body, params={'signature': signature})

    def status(self, request_id):
        if not isinstance(request_id, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', request_id):
            raise RelayError('Invalid Relay request ID')
        return self._request('GET', '/intents/status/v3', params={'requestId': request_id})

    def routes(self, source, destination, amount, sender, recipient, exact_output=False):
        """With exact_output, `amount` is the output and the route's
        'amount' is the input Relay requires (what the deposit transfers)."""
        started = int(time.time())
        response = self.quote(source, destination, amount, source_address=sender,
                              destination_address=recipient, deposit_address=True,
                              exact_output=exact_output)
        route = {'sourceTokenId': source, 'destinationTokenId': destination,
                 'amount': response['details']['currencyIn']['amount'] if exact_output else amount,
                 'messenger': 'relay', 'relayerFees': [],
                 'amountOut': response['details']['currencyOut']['amount'],
                 'amountOutMin': response['details']['currencyOut']['minimumAmount'],
                 'relay': response, 'relayRequestedAt': started}
        if exact_output:
            route['exactOutput'] = amount
        # Validate the actual payment step before displaying an actionable quote.
        self.build(route, source_address=sender, destination_address=recipient)
        return [route]

    def build(self, route, *, source_address, destination_address):
        from .bridge_binding import deposit_call
        source, destination, amount = (route['sourceTokenId'], route['destinationTokenId'], route['amount'])
        if route.get('messenger') != 'relay' or {source, destination} != set(TOKENS):
            raise RelayError('Invalid Relay route')
        sender, recipient = address(source_address), address(destination_address)
        response = route['relay']
        exact = route.get('exactOutput')
        if exact is not None:
            self.validate_quote(response, source, destination, exact, sender, recipient,
                                exact_output=True)
            if response['details']['currencyIn']['amount'] != amount:
                raise RelayError('Relay input amount mismatch')
        else:
            self.validate_quote(response, source, destination, amount, sender, recipient)
        try:
            steps = response['steps']
            if len(steps) != 1 or steps[0]['id'] != 'deposit' or steps[0]['kind'] != 'transaction':
                raise RelayError('Relay must supply a single deposit transfer')
            step = steps[0]
            if len(step['items']) != 1:
                raise RelayError('Relay must supply a single deposit transfer')
            item = step['items'][0]
            tx = item['data']
            request_id = step['requestId']
            if not re.fullmatch(r'0x[0-9a-fA-F]{64}', request_id):
                raise RelayError('Invalid Relay request ID')
            if (response.get('requestId', request_id) != request_id
                    or item['check'] != {'method': 'GET', 'endpoint': '/intents/status/v3?requestId=' + request_id}
                    or tx['chainId'] != CHAINS[source] or address(tx['from']) != sender):
                raise RelayError('Relay deposit binding mismatch')
            build = {'amountOut': response['details']['currencyOut']['amount'],
                     'amountOutMin': response['details']['currencyOut']['minimumAmount'],
                     'tx': {'contractAddress': tx['to'], 'value': tx['value'], 'tx': tx['data']}}
            deposit, _ = deposit_call(build, source, amount)
            if deposit != address(step['depositAddress']) or deposit in {sender, recipient, TOKENS[source][0]}:
                raise RelayError('Relay deposit address mismatch')
            if (route['amountOut'] != build['amountOut'] or route['amountOutMin'] != build['amountOutMin']):
                raise RelayError('Relay stored price mismatch')
            requested = route['relayRequestedAt']
            if type(requested) is not int or requested > int(time.time()) + 5:
                raise RelayError('Invalid Relay quote time')
            order_deadline = response['protocol']['v2']['orderData']['output']['deadline']
            if type(order_deadline) is not int:
                raise RelayError('Invalid Relay order deadline')
            deadline = min(order_deadline, requested + 600)
            if deadline <= int(time.time()) + 60:
                raise RelayError('Relay deposit expires too soon')
            build['relay'] = {'provider': 'relay', 'request_id': request_id,
                              'response': deepcopy(response), 'deadline': deadline}
            return build
        except (KeyError, TypeError, AttributeError) as exc:
            raise RelayError('Relay deposit is missing required binding data') from exc
