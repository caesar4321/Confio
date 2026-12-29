"""A live quote for a top-up or a withdrawal, priced the way the app prices it.

"¿A cuánto me cambian 500 bolivianos?", "¿cuánto me cobran por retirar 100
dólares?": until 2026-12-12 the chat could only give Home's reference rate and
say "the app shows the exact amount" (a user asked for exactly this). Here the
same quotes the app's screens ask for, from the same code:

  - Koywe ("Recargar ahora" / withdraw to a bank): ramps.schema.koywe_ramp_quote,
    the top-up and withdrawal screens' quote, kept out of their quote funnel.
  - The person's own local account (Pix, Bre-B, CLABE…; Infinia), top-ups only:
    payment_accounts.local_money.deposit_estimate, the price a received deposit
    is converted at. A withdrawal from it is priced per destination account,
    which the app asks for first, so it is not quoted here.
  - Pago Móvil in bolívares (Recibir → Pago Móvil; VEXPay), top-ups only:
    ramps.vexpay_topup.quote, the screen's own quote. "Tengo 200.000 bolívares,
    ¿cuánto recibiré?" got no figure until 2026-12-18 (Víctor).

Nothing is created or reserved: these are estimates, and the provider's figure
changes by the minute. The app still shows the exact amount before confirming.
"""
import logging
import re
from decimal import ROUND_DOWN, Decimal, InvalidOperation

logger = logging.getLogger(__name__)

NAME = 'get_ramp_quote'
SPEC = {
    'type': 'function',
    'name': NAME,
    'description': (
        'Cotización en vivo del proveedor para una recarga (moneda local → dólares) o un retiro (dólares → '
        'moneda local), con el tipo de cambio, cada costo y cuánto llega, igual que la app antes de confirmar. '
        'Úsala cuando pregunte a cuánto le cambian, cuánto le cobran o cuánto le llega por recargar o retirar '
        'un monto; si no dijo el monto, pregúntalo antes de llamarla. direction: "recargar" o "retirar". amount: en una recarga, en su moneda local; en un retiro, '
        'en dólares. llegar_usd: solo en una recarga en la que pide cuánto tiene que pagar para que le lleguen X '
        'dólares ("¿cuántos pesos para tener 200 dólares?"): X, con amount null; si no, null. currency: código ISO de la moneda local (BOB, BRL, COP, VES…); null = la de su país. method: el '
        'medio que nombró ("Pix", "PSE", "Nequi", "transferencia"…), o null.'
    ),
    'parameters': {
        'type': 'object',
        'properties': {
            'direction': {'type': 'string', 'enum': ['recargar', 'retirar']},
            'amount': {'type': ['number', 'null']},
            'llegar_usd': {'type': ['number', 'null']},
            'currency': {'type': ['string', 'null']},
            'method': {'type': ['string', 'null']},
        },
        'required': ['direction', 'amount', 'llegar_usd', 'currency', 'method'],
        'additionalProperties': False,
    },
    'strict': True,
}

NOTE = ('Cifras del proveedor en este momento, para este monto: cambian con el mercado y la app muestra el monto '
        'a pagar antes de confirmar. El abono de Pago Móvil es estimado. Da cada costo y el abono en sus monedas; no los '
        'recalcules ni los pases a otra moneda. Si hay más de una vía disponible, da todas, aunque nombre una; '
        'compáralas solo con estas cifras, y si una dice "al menos" (un mínimo garantizado), dilo al comparar.')
LOCAL_ACCOUNT_RAILS = {'BRL': 'Pix', 'COP': 'Bre-B', 'MXN': 'CLABE (SPEI)', 'ARS': 'CVU'}


def _money(value, places=2, down=False):
    """1234.5 → '1.234,50' (Spanish separators). down: never round an amount
    that arrives up (a guaranteed minimum stays a minimum)."""
    value = Decimal(str(value))
    if down:
        value = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_DOWN)
    text = f'{value:,.{places}f}'
    return text.replace(',', ' ').replace('.', ',').replace(' ', '.')


def _usd(value, down=False):
    return f'US$ {_money(value, down=down)}'


def _local(value, code, down=False):
    from .engine import CURRENCY_NAMES_ES
    return f'{_money(value, down=down)} {CURRENCY_NAMES_ES.get(code, code)}'


def _in(value, unit):
    """A provider fee in its own unit: US$ for dollar tokens, else local money."""
    from ramps.currencies import USD_DISPLAY
    return _usd(value) if unit == USD_DISPLAY else _local(value, unit)


def _rate(local_per_dollar, code):
    """'1 dólar = 6,96 bolivianos'."""
    return f'1 dólar = {_local(Decimal(local_per_dollar), code)}'


def _amount(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not amount.is_finite():
        return None
    amount = amount.quantize(Decimal('0.01'))
    return amount if amount > 0 else None


def _currency(viewer, currency):
    from exchange_rates.currency_mapping import get_currency_for_country
    from ramps.koywe import COUNTRY_METHODS
    from ramps.rail_country import primary_rail_country, rail_countries
    code = (currency or '').strip().upper()
    if not code:
        # The country the top-up and withdrawal screens open on: the first rail
        # country with a route (ramps.schema._resolve_ramp_country_code).
        countries = rail_countries(viewer.user) if viewer.user else []
        country = next((c for c in countries if c in COUNTRY_METHODS), None) or primary_rail_country(viewer.user)
        code = get_currency_for_country((country or '').upper()) or ''
    return code if re.fullmatch(r'[A-Z]{3}', code) and code != 'USD' else ''


def _koywe_country(code):
    from ramps.koywe import COUNTRY_METHODS
    for country, config in COUNTRY_METHODS.items():
        if config.get('fiat_currency') == code and config.get('methods'):
            return country, config
    return None, None


def _withdrawal_limits(country, config, amount):
    """The withdrawal screen's per-operation band (SellScreen: the provider's
    live limits, else the country's), which no server quote checks."""
    from ramps.koywe_client import KoyweClient
    try:
        limits = KoyweClient().get_dynamic_ramp_limits(fiat_symbol=config['fiat_currency'])
    except Exception:  # noqa: BLE001 - the screen falls back to the static band too
        limits = {}
    minimum = limits.get('off_ramp_min_amount') or config.get('off_ramp_min_amount')
    maximum = limits.get('off_ramp_max_amount') or config.get('off_ramp_max_amount')
    if minimum and amount < Decimal(str(minimum)):
        return f'El monto es menor al mínimo permitido para retirar. Ingresa al menos {_usd(minimum)}.'
    if maximum and amount > Decimal(str(maximum)):
        return f'El monto supera el máximo permitido para retirar. Ingresa como máximo {_usd(maximum)}.'
    return None


_BANK_WORDS = ('transferencia', 'banco', 'bancaria', 'cuenta', 'clabe', 'cbu', 'cvu', 'spei')


def _pick(methods, wanted):
    """(method, named): the method the person named (by code or name), else
    the screen's first with named=False."""
    wanted = (wanted or '').strip().lower()
    if wanted:
        for method in methods:
            if wanted == method['code'].lower() or wanted in method.get('display_name', '').lower():
                return method, True
        if any(word in wanted for word in _BANK_WORDS):
            # A bank transfer, or an account number it pays to (CLABE, CBU/CVU),
            # is the WIRE* method (SPEI, transferencia bancaria).
            wire = next((m for m in methods if m['code'].startswith('WIRE')), None)
            if wire:
                return wire, True
    return methods[0], False


UNAVAILABLE = 'El proveedor no respondió. Intenta de nuevo en un rato.'
TOO_SMALL = 'Ese monto no alcanza para cubrir los costos de conversión: haría falta un monto mayor.'
# The quote's refusals written for the person (ramps.schema's formatters,
# ramps.koywe_polygon, ramps.breb). Anything else (a provider's raw text, an
# HTML error page, a connection error with hosts) is said as UNAVAILABLE.
_FOR_THE_PERSON = ('El monto es menor al mínimo', 'El monto supera el máximo', 'Las recargas en', 'Los retiros en',
                   'Las recargas no están disponibles', 'Tu dirección guardada', 'No pudimos calcular la comisión',
                   'El monto es muy pequeño', 'El costo de la red cambió', 'El máximo por retiro Bre-B',
                   'No se pudo validar el monto', 'Tu cuenta debe tener un email')
# Koywe's compliance hold (koywe-compliance-block): lasting, never "try later".
BLOCKED = 'Koywe tiene su cuenta en revisión de cumplimiento: por ahora esta vía no está disponible para usted.'


def _error(exc):
    messages = getattr(exc, 'messages', None)
    text = ' '.join(messages) if messages else str(exc)
    if 'account is blocked' in text.lower():
        return BLOCKED
    return text if text.startswith(_FOR_THE_PERSON) and '<' not in text else UNAVAILABLE


def _koywe(viewer, direction, amount, code, wanted):
    from ramps.bolivia_qr import koywe_replaced
    from ramps.koywe import off_ramp_offered, on_ramp_paused
    from ramps.schema import koywe_ramp_quote

    country, config = _koywe_country(code)
    if country is None:
        return None
    top_up = direction == 'recargar'
    name = 'Recargar ahora' if top_up else 'Retirar a tu banco'
    replaced = koywe_replaced(viewer.user, viewer.request_meta or {}) if country == 'BO' else {}
    if replaced.get('top_up' if top_up else 'withdraw'):
        return {'via': 'QR Bolivia', 'disponible': False,
                'motivo': 'Por QR Bolivia el monto exacto lo muestra la app al crear la orden, antes de pagar.'}
    if viewer.account_type == 'business':
        # ramps.schema.CreateRampOrder: Koywe serves personal accounts only.
        return {'via': name, 'disponible': False,
                'motivo': 'En las cuentas de negocio todavía no hay recargas ni retiros con banco local.'}
    if top_up and on_ramp_paused(country):
        return {'via': name, 'disponible': False, 'motivo': 'La recarga con banco local está pausada en su país.'}
    if not top_up and country == 'BO':
        # The same state the prompt's Bolivia note is built from: 'unknown' (no
        # platform header, no store build at the floor) promises no update.
        from .engine import _bo_withdraw
        state = _bo_withdraw(viewer, 'BO')
        if state is None:
            return {'via': name, 'disponible': False, 'motivo': 'El retiro a banco no está disponible en este momento.'}
        if state == 'business':
            # Every non-personal account (prompts.BO_WITHDRAW_NOTES['business']).
            return {'via': name, 'disponible': False,
                    'motivo': 'El retiro a banco en Bolivia se hace solo desde una cuenta personal.'}
        if state == 'down':
            return {'via': name, 'disponible': False,
                    'motivo': ('El retiro a banco en Bolivia no está funcionando ahora mismo; lo que sí funciona es '
                               'Efectivo con un agente o enviar USDT por BNB Smart Chain.')}
        if state == 'update':
            return {'via': name, 'disponible': False,
                    'motivo': 'Su versión de la app todavía no muestra el retiro a banco: actualizando Confío lo verá.'}
    elif not top_up and not off_ramp_offered(country, viewer.request_meta or {}):
        return {'via': name, 'disponible': False, 'motivo': 'El retiro a banco no está disponible en este momento.'}
    # Every catalog method, as the screens list them (ramps.schema.resolve_ramp_availability).
    methods = [m for m in config['methods'] if m.get('supports_on_ramp' if top_up else 'supports_off_ramp')]
    if not methods:
        return {'via': name, 'disponible': False, 'motivo': 'No hay medios para esto en su país.'}
    method, named = _pick(methods, wanted)
    if not top_up:
        refusal = _withdrawal_limits(country, config, amount)
        if refusal:
            return {'via': name, 'disponible': False, 'motivo': refusal}
    try:
        # A withdrawal's method only when named, as the withdrawal screen passes the
        # selected one (Bre-B's own maximum is checked on it).
        code_for_quote = method['code'] if top_up or named else None
        quote = koywe_ramp_quote(viewer.user, 'ON_RAMP' if top_up else 'OFF_RAMP', str(amount), country,
                                 code, code_for_quote, 'cusd_plus', record=False)
    except Exception as exc:  # noqa: BLE001 - ValidationError carries the person's message
        from django.core.exceptions import ValidationError
        if not isinstance(exc, ValidationError):
            logger.warning('Confio Assistant: Koywe quote failed', exc_info=True)
            return {'via': name, 'disponible': False, 'motivo': UNAVAILABLE}
        motivo = _error(exc)
        if not top_up and motivo.startswith('Las recargas'):
            motivo = UNAVAILABLE  # koywe_polygon's route message names top-ups only
        return {'via': name, 'disponible': False, 'motivo': motivo}
    paid, received = Decimal(quote.amount_in), Decimal(quote.amount_out)
    out = {
        'via': name,
        'proveedor': 'Koywe',
        'disponible': True,
        'tipo_de_cambio_del_proveedor': _rate(quote.exchange_rate, code),
        'comision_del_proveedor': _in(quote.fee_amount, quote.fee_currency),
        'costo_de_red': _in(quote.network_fee_amount, quote.network_fee_currency),
    }
    if Decimal(quote.confio_fee_amount or '0') > 0:
        percent = _money(Decimal(quote.confio_fee_bps) / 100, 1).removesuffix(',0')
        out['comision_de_confio'] = f'{_usd(quote.confio_fee_amount)} ({percent}%)'
    if top_up:
        out.update(medio=method.get('display_name') or method['code'], pagas=_local(paid, code),
                   recibes_en_tu_saldo=_usd(received, down=True), _recibe=received)
        if wanted and not named:
            out['medio_pedido'] = f'"{wanted}" no aparece entre los medios de esta vía: la cotización es con {out["medio"]}.'
        others = [m.get('display_name') or m['code'] for m in methods if m is not method]
        if others:
            out['otros_medios'] = others
            out['nota_medios'] = 'El costo puede cambiar según el medio: cotiza otro si lo pide.'
    else:
        out.update(entregas=_usd(paid), recibes_en_tu_banco=_local(received, code, down=True))
        if named:
            out['medio'] = method.get('display_name') or method['code']
        elif wanted:
            out['medio_pedido'] = f'"{wanted}" no aparece entre los medios de esta vía: la cotización es general.'
    if paid > 0 and received > 0:
        effective = paid / received if top_up else received / paid
        out['cambio_final_con_todo_incluido'] = _rate(effective, code)
    return out


VES_TOPUP = 'Pago Móvil (Recibir → Pago Móvil)'
# The Pago Móvil screen asks for dollars and shows the bolívares: the chat says which dollar amount to type.
VES_SCREEN_NOTE = ('La pantalla de Pago Móvil pide el monto en dólares: dile que escriba ahí "monto_en_la_app" y la app '
                   'le muestra los bolívares exactos a pagar. El neto y los costos son estimaciones. '
                   'La conversión se fija al procesar el pago y puede llegar menos. No garantices el abono.')


def _ve_gate(viewer):
    """The refusal the Pago Móvil screen (ve_pagomovil_schema._preflight, the app's build) would give, or None."""
    from ramps import ve_pagomovil
    from security.minors import minor_refusal
    if viewer.account_type != 'personal' or viewer.is_employee:
        return 'Pago Móvil solo está disponible para cuentas personales.'
    if not ve_pagomovil.enabled(ve_pagomovil.TOPUP):
        return 'Las recargas en bolívares no están disponibles por ahora.'
    if viewer.user is not None and minor_refusal(viewer.user):
        return minor_refusal(viewer.user)
    if not ve_pagomovil.client_supports(ve_pagomovil.TOPUP, viewer.request_meta or {}):
        return ('Su versión de la app todavía no muestra la recarga con Pago Móvil: que actualice Confío desde la '
                'tienda y la encuentra en Recibir → Pago Móvil.')
    return None


def _ves_per_dollar(viewer):
    """The bolívares the screen asks per dollar now (VEXPay's quote with the screen's cushion), once per turn."""
    from ramps.vexpay_topup import PAGO_MOVIL_CUSHION, _client
    memo = getattr(viewer, '_ves_per_dollar', None)
    if memo:
        return memo
    probe = _client().quote_usd(Decimal('100'))
    rate = Decimal(str(probe['vesAmount'])) / 100 * PAGO_MOVIL_CUSHION
    if rate <= 0:
        raise ValueError('no rate')
    try:
        viewer._ves_per_dollar = rate
    except Exception:  # noqa: BLE001 - asked again next time
        pass
    return rate


def _vexpay(viewer, ves=None, usd=None):
    """A Pago Móvil top-up priced by the screen's own quote (ramps.vexpay_topup.quote, asked in dollars): of `usd`
    dollars, the amount typed on the screen, or of `ves` bolívares, turned into the dollars to type at the quote's
    rate and never asking more bolívares than she has."""
    from ramps import ve_pagomovil, vexpay
    from ramps.vexpay_topup import PAGO_MOVIL_CUSHION, _client, quote
    from security.identity_status import is_identity_verified

    refusal = _ve_gate(viewer)
    if refusal:
        return {'via': VES_TOPUP, 'disponible': False, 'motivo': refusal}
    try:
        if not vexpay.fee_terms(_client()).get('payout_available'):
            # vexpay_topup.create refuses then: no quote that could not be paid.
            return {'via': VES_TOPUP, 'disponible': False,
                    'motivo': 'Las recargas en bolívares no están disponibles por ahora.'}
        if usd is None:
            usd = (Decimal(ves) / _ves_per_dollar(viewer)).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        maximum = ve_pagomovil.optional_limit('VE_PAGOMOVIL_TOPUP_MAX_USD')
        if maximum is not None and usd > maximum:
            return {'via': VES_TOPUP, 'disponible': False,
                    'motivo': f'El monto supera el máximo por recarga con Pago Móvil ({_usd(maximum)}).'}
        terms = quote(usd)
        if ves is not None and Decimal(terms['ves_amount']) > Decimal(ves):
            # The rate moved between the two asks: once more, scaled under her bolívares.
            usd = (usd * Decimal(ves) / Decimal(terms['ves_amount'])).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
            terms = quote(usd)
    except ve_pagomovil.BelowMinimumError as exc:
        motivo = str(exc)
        try:
            minimum = Decimal(re.search(r'\$([0-9]+(?:\.[0-9]+)?)', motivo).group(1))
            motivo += f' Son unos {_local(_round_up(minimum * _ves_per_dollar(viewer)), "VES")}.'
        except Exception:  # noqa: BLE001 - the dollar minimum alone
            pass
        return {'via': VES_TOPUP, 'disponible': False, 'motivo': motivo}
    except ve_pagomovil.VePagoMovilError as exc:
        return {'via': VES_TOPUP, 'disponible': False, 'motivo': str(exc)}
    except Exception:  # noqa: BLE001 - provider down or an odd payload
        logger.warning('Confio Assistant: Pago Móvil quote failed', exc_info=True)
        return {'via': VES_TOPUP, 'disponible': False, 'motivo': UNAVAILABLE}
    paid, received = Decimal(terms['ves_amount']), Decimal(terms['estimated_usdt'])
    out = {'via': VES_TOPUP, 'disponible': True, 'medio': 'Pago Móvil', 'monto_en_la_app': _usd(usd),
           'pagas': _local(paid, 'VES'), 'recibes_en_tu_saldo': _usd(received, down=True), '_recibe': received,
           'costos_estimados_con_cambio_y_envío': _usd(terms['processor_fee_usd']), 'nota_pantalla': VES_SCREEN_NOTE}
    if terms.get('rate'):
        out['tipo_de_cambio_del_proveedor'] = _rate(terms['rate'], 'VES')
        margin = _money((PAGO_MOVIL_CUSHION - 1) * 100, 1).removesuffix(',0')
        out['margen_en_bolivares'] = (f'Los bolívares a pagar ya incluyen un {margin}% más que ese tipo de cambio, por '
                                      'si la tasa se mueve antes de confirmar: dilo si das el desglose.')
    if Decimal(terms['confio_fee_usd']) > 0:
        out['comision_de_confio'] = _usd(terms['confio_fee_usd'])
    if paid > 0 and received > 0:
        out['cambio_estimado_con_todo_incluido'] = _rate(paid / received, 'VES')
    if viewer.user is not None and not is_identity_verified(viewer.user):
        out['antes_de_recargar'] = 'Para crear la recarga primero tiene que verificar su identidad.'
    return out


def _active_local(viewer, code):
    """The person's active, paid-for local account in this currency, or None:
    the one deposit_estimate and the app price against."""
    from payment_accounts.activation import usable
    from payment_accounts.local_money import _owned, accounts_for, pair_status
    for country in _owned(viewer.account).filter(asset=code).exclude(country='XXX').values_list(
            'country', flat=True).distinct():
        local, crypto = accounts_for(viewer.account, country, code)
        # Provisioned before it is charged: an unpaid opening is not usable yet.
        if pair_status(local, crypto) == 'active' and usable(local) and usable(crypto):
            return local
    return None


def _converts(owner, local):
    """Whether a deposit into this account would convert now: the checks every
    pay-in journey runs (infinia_journeys.enabled + validate_accounts), without
    recording a decision. A partner pause (Colombia's Bre-B) stops it here."""
    from payment_accounts.eligibility import context_from_identity, evaluate_active_policy
    from payment_accounts.infinia_journeys import enabled
    from payment_accounts.local_money import accounts_for
    from payment_accounts.services import PaymentAccountError
    try:
        enabled()
    except PaymentAccountError:
        return False
    crypto = accounts_for(owner, local.country, local.asset)[1]
    identity = getattr(getattr(crypto, 'provider_profile', None), 'identity_verification', None)
    if not identity or identity.status != 'verified':
        return False
    context = context_from_identity(identity, account_country=local.country, destination_country='XXX')
    try:
        return all(evaluate_active_policy(provider='infinia', scope=scope, context=context).allowed
                   for scope in ('conversion', 'payout'))
    except Exception:  # noqa: BLE001 - no policy configured: journeys refuse too
        return False


def _local_account(viewer, amount, code):
    """A top-up into the person's own local account in this currency, or None."""
    from payment_accounts.local_money import deposit_estimate
    from payment_accounts.infinia_fees import FeePricingError
    from payment_accounts.relay import RelayAmountTooSmall
    from payment_accounts.services import PaymentAccountError

    local = _active_local(viewer, code)
    if local is None:
        return None
    name = f'tu cuenta local ({LOCAL_ACCOUNT_RAILS.get(code, "transferencia")})'
    try:
        converts = _converts(viewer.account, local)
    except Exception:  # noqa: BLE001 - the other routes are still quoted
        logger.warning('Confio Assistant: local account eligibility failed', exc_info=True)
        return {'via': name, 'disponible': False, 'motivo': UNAVAILABLE}
    if not converts:
        return {'via': name, 'disponible': False,
                'motivo': ('Ahora tu cuenta local no convierte depósitos a dólares: lo que envíes puede quedar '
                           'sin convertir. Usa otra vía para recargar.')}
    try:
        quote = deposit_estimate(viewer.account, local, amount)
        confio_fee, arrives = quote['confio_fee'], quote['minimum_net_wallet_receipt']
        if arrives is None:
            # No processor fee: the vault's own fee still applies when the dollars
            # become Confío Dollar+, as on every top-up.
            from cusd_plus import cusd_vault
            preview = cusd_vault.preview_mint_wei(int(quote['minimum_wallet_output'] * 10**18))
            confio_fee, arrives = preview.fee, preview.net
    except RelayAmountTooSmall:
        # auto_payin: too small to convert; the deposit waits in review.
        return {'via': name, 'disponible': False, 'motivo': TOO_SMALL}
    except (PaymentAccountError, FeePricingError) as exc:
        # Most are internal or English ('Invalid journey amount'): only the
        # conversion maximum is written for the person.
        text = str(exc)
        return {'via': name, 'disponible': False,
                'motivo': text if text.startswith('Este depósito supera el máximo') else
                'No pude cotizar tu cuenta local con ese monto. La app muestra el detalle en Recibir.'}
    except Exception:  # noqa: BLE001 - a provider down is said, never guessed around
        logger.warning('Confio Assistant: local account estimate failed', exc_info=True)
        return {'via': name, 'disponible': False, 'motivo': UNAVAILABLE}
    if not arrives or arrives <= 0:
        # The deposit would wait in review, unconverted (auto_payin: fees exceed the amount).
        return {'via': name, 'disponible': False, 'motivo': TOO_SMALL}
    out = {
        'via': name,
        'disponible': True,
        'depositas': _local(quote['source_amount'], code),
        'tipo_de_cambio_del_proveedor': _rate(quote['rate'], code),
        'recibes_en_tu_saldo_al_menos': _usd(arrives, down=True),
        '_recibe': Decimal(str(arrives)),
        'nota_minimo': ('Es lo mínimo garantizado: suele llegar un poco más, porque el cambio y el puente entre '
                        'redes se cotizan con un margen de seguridad.'),
    }
    fee = quote.get('processor_fee')
    if fee:
        out['comision_del_procesador'] = _usd(fee['total_usd'])
        extras = [label for key, label in (('maintenance_usd', 'mantenimiento de la cuenta'),
                                           ('debt_usd', 'comisiones pendientes'))
                  if Decimal(fee.get(key) or '0') > 0]
        if extras:
            out['comision_del_procesador_incluye'] = extras
    if confio_fee:
        out['comision_de_confio'] = _usd(confio_fee)
    # From the guaranteed minimum, so a worst case: say so, or it reads as worse than a route's expected figure.
    out['cambio_final_en_el_peor_caso'] = _rate(quote['source_amount'] / Decimal(arrives), code)
    out['nota_cambio'] = ('Es el cambio con el mínimo garantizado: lo normal es algo mejor. Al comparar con otra vía, '
                          'di que esta cifra es el peor caso.')
    return out


# Local money words: "500 bolivianos", "100 mil pesos", "R$ 200".
_LOCAL_WORDS = {'peso', 'pesos', 'boliviano', 'bolivianos', 'bs', 'real', 'reales', 'r$', 'sol', 'soles',
                'mil', 'lucas', 'luca', 'palos'}


def _wrong_unit(texts, direction, amount, code):
    """The person wrote this amount in the other unit: a top-up in dollars, or a
    withdrawal only in local money (assistant.topup_limits._written). '' when
    the number is not in their messages (a question, a spoken turn): quoted."""
    from payment_accounts.payment_intents import _amount_values, _fold

    from .engine import CURRENCY_NAMES_ES
    from .topup_limits import _EDGE, _written
    if not texts:
        return ''
    currency = CURRENCY_NAMES_ES.get(code, code)
    if direction == 'recargar':
        if _written(texts, amount, code) == 'dollars':
            return (f'Lo escribió en dólares, y una recarga se cotiza en {currency}: no lo conviertas tú. '
                    f'Pregúntale cuántos {currency} quiere pagar.')
        return ''
    local = {_fold(word) for word in _LOCAL_WORDS | {code.lower(), currency.lower(), currency.lower().rstrip('s')}}
    seen = in_local = 0
    for text in texts:
        words = [_fold(raw).strip(_EDGE) for raw in text.split()]
        for index, token in enumerate(words):
            number = token.removeprefix('r$')
            if not number or not number[0].isdigit():
                continue
            try:
                if amount not in set(_amount_values(number)):
                    continue
            except ArithmeticError:
                continue
            seen += 1
            near = set(words[max(0, index - 1):index] + words[index + 1:index + 3])
            in_local += bool(near & local or token.startswith('r$'))
    if seen and seen == in_local:
        return (f'Lo escribió en {currency}, y un retiro se cotiza en dólares: no lo conviertas tú. '
                'Pregúntale cuántos dólares quiere retirar.')
    return ''


def data(viewer, direction, amount=None, currency=None, method=None, texts=None, llegar_usd=None):
    """One answer per question per turn: each quote is several provider calls,
    and the model may ask again for the same figures."""
    key = (direction, str(amount), str(llegar_usd), (currency or '').upper(), (method or '').lower())
    memo = getattr(viewer, '_ramp_quotes', None)
    if memo is None:
        memo = {}
        try:
            viewer._ramp_quotes = memo
        except Exception:  # noqa: BLE001 - a viewer that cannot hold it just asks again
            pass
    if key not in memo:
        memo[key] = _public(_data(viewer, direction, amount, currency, method, texts, llegar_usd))
    return memo[key]


def _public(result):
    """The raw figures the solver reads never reach the model."""
    for quote in result.get('cotizaciones') or ():
        for name in [k for k in quote if k.startswith('_')]:
            quote.pop(name)
    return result


# "¿Cuántos pesos para que me lleguen 200 dólares?" (Daniel, 2026-12-16: the chat
# could only ask him for a peso amount). The local amount is solved from the
# provider's own quotes, never from Home's reference rate: the rate only seeds
# the first guess.
MAX_SOLVE_QUOTES = 4
TARGET_NOTE = ('Es lo que pagarías en tu moneda para que lleguen al menos {target} con la cotización de ahora, '
               'redondeado hacia arriba: puede llegar un poco más. Cambia con el mercado; la app muestra el monto '
               'exacto antes de confirmar. Da el monto a pagar y lo que llega tal como vienen.')


def _round_up(value):
    """Up to a readable figure: 1.394 → 1.400, 287.432 → 288.000. Never down,
    so the dollars that arrive stay at or above the target."""
    value = Decimal(value)
    if value <= 0:
        return Decimal(0)
    digits = len(str(int(value)))
    step = Decimal(10) ** max(0, digits - 3)
    return (value / step).to_integral_value(rounding='ROUND_CEILING') * step


def _seed_rate(code):
    from exchange_rates.services import exchange_rate_service
    for kind in ('parallel', 'average', 'official'):
        row = exchange_rate_service.get_current_rate_row(code, 'USD', kind)
        if row and row.rate and row.rate > 0:
            return Decimal(str(row.rate))
    return None


def _solve(route, target, rate):
    """The smallest quoted local amount whose dollars reach `target`, from at
    most MAX_SOLVE_QUOTES quotes of one route (received ≈ a·paid − fixed fee:
    a secant step lands on it). A refusal is returned as it came."""
    seen = {}

    def ask(paid):
        paid = _round_up(paid)
        if paid not in seen:
            seen[paid] = route(paid)
        return paid, seen[paid]

    def refused(q):
        return not q or not q.get('disponible') or not q.get('_recibe')

    paid, quote = ask(target * rate * Decimal('1.03'))
    if refused(quote) and str((quote or {}).get('motivo', '')).startswith('El monto supera el máximo'):
        # A stale reference rate can overshoot the provider's maximum: one step down.
        paid, quote = ask(paid * Decimal('0.75'))
    previous = None
    for _ in range(MAX_SOLVE_QUOTES):
        if len(seen) >= MAX_SOLVE_QUOTES or refused(quote):
            break
        got = quote['_recibe']
        if previous is not None and previous[1] != got:
            slope = (got - previous[1]) / (paid - previous[0])
        else:
            slope = got / paid
        if slope <= 0:
            break
        step = paid + (target - got) / slope
        if got < target:
            step = max(step, paid * Decimal('1.002'))  # always upward when short
        new_paid, new_quote = ask(step)
        if new_paid == paid:
            break
        previous = (paid, got)
        paid, quote = new_paid, new_quote
    # The cheapest quoted amount that reaches the target, even when a later step
    # was refused (below the minimum, a provider hiccup).
    usable = [(p, q) for p, q in seen.items() if not refused(q)]
    reaching = [(p, q) for p, q in usable if q['_recibe'] >= target]
    if reaching:
        paid, quote = min(reaching, key=lambda item: item[0])
        note = ('Objetivo aproximado, no garantizado. El abono puede ser menor al procesarse el cambio.'
                if quote.get('via') == VES_TOPUP else TARGET_NOTE.format(target=_usd(target)))
        return dict(quote, para_que_lleguen=_usd(target), nota_objetivo=note)
    if not usable:
        return quote
    # Nothing reached it: the closest below, never labelled as reaching.
    paid, quote = max(usable, key=lambda item: item[1]['_recibe'])
    return dict(quote, nota_objetivo=(f'Con este monto no llegan {_usd(target)}: di lo que pagaría y lo que llega, '
                                      'y que la app muestra el monto a pagar antes de confirmar.'))


def _target_data(viewer, target, code, method):
    rate = _seed_rate(code)
    if rate is None:
        return {'disponible': False, 'motivo': 'Dime cuánto quieres pagar en tu moneda y te lo cotizo.'}
    quotes = []
    if _active_local(viewer, code) is not None:
        own = _solve(lambda paid: _local_account(viewer, paid, code), target, rate)
        if own:
            quotes.append(own)
    if code == 'VES':
        quotes.append(_solve(lambda paid: _vexpay(viewer, paid), target, rate))
    koywe = _solve(lambda paid: _koywe(viewer, 'recargar', paid, code, method), target, rate)
    if koywe:
        quotes.append(koywe)
    if not quotes:
        return {'disponible': False,
                'motivo': 'No hay una vía con cotización para esa moneda aquí. Usa lo que dicen las respuestas aprobadas.'}
    return {'disponible': any(q.get('disponible') for q in quotes), 'cotizaciones': quotes, 'nota': NOTE}


def _data(viewer, direction, amount, currency=None, method=None, texts=None, llegar_usd=None):
    if viewer.is_employee:
        return {'disponible': False, 'motivo': 'Las recargas y los retiros los hace el dueño del negocio.'}
    if direction not in ('recargar', 'retirar'):
        return {'disponible': False, 'motivo': 'Dime si es una recarga o un retiro.'}
    target = _amount(llegar_usd)
    if target is not None and direction == 'recargar':
        code = _currency(viewer, currency)
        if not code:
            return {'disponible': False, 'motivo': 'Dime en qué moneda local.'}
        from .topup_limits import _written
        if texts and _written(texts, target, code) == 'local':
            from .engine import CURRENCY_NAMES_ES
            return {'disponible': False,
                    'motivo': (f'Ese número lo escribió en {CURRENCY_NAMES_ES.get(code, code)}, no en dólares: '
                               'cotízalo con amount.')}
        return _target_data(viewer, target, code, method)
    value = _amount(amount)
    if value is None:
        return {'disponible': False, 'motivo': 'Dime el monto.'}
    code = _currency(viewer, currency)
    if not code:
        return {'disponible': False, 'motivo': 'Dime en qué moneda local.'}
    wrong = _wrong_unit(texts, direction, value, code)
    if wrong and code == 'VES' and direction == 'recargar' and wrong.startswith('Lo escribió en dólares'):
        # «Quiero recargar 50 dólares»: dollars are what the Pago Móvil screen asks for.
        quotes = [_vexpay(viewer, usd=value)]
        return {'disponible': any(q.get('disponible') for q in quotes), 'cotizaciones': quotes, 'nota': NOTE}
    if wrong:
        return {'disponible': False, 'motivo': wrong}
    quotes = []
    if direction == 'recargar':
        own = _local_account(viewer, value, code)
        if own:
            quotes.append(own)
    elif _active_local(viewer, code) is not None:
        quotes.append({'via': f'tu cuenta local ({LOCAL_ACCOUNT_RAILS.get(code, "transferencia")})',
                       'disponible': False,
                       'motivo': ('Un retiro desde tu cuenta local se cotiza según la cuenta de destino: la app lo '
                                  'muestra en Enviar → A mi propia cuenta, al elegirla, antes de confirmar.')})
    if code == 'VES' and direction == 'recargar':
        quotes.append(_vexpay(viewer, value))
    koywe = _koywe(viewer, direction, value, code, method)
    rail = LOCAL_ACCOUNT_RAILS.get(code, '').lower()
    if koywe and quotes and method and rail and (method.strip().lower() in rail or rail.split()[0] in method.lower()):
        koywe.pop('medio_pedido', None)  # they named their local account's rail, quoted above
    if koywe:
        quotes.append(koywe)
    if not quotes:
        return {'disponible': False,
                'motivo': 'No hay una vía con cotización para esa moneda aquí. Usa lo que dicen las respuestas aprobadas.'}
    return {'disponible': any(q.get('disponible') for q in quotes), 'cotizaciones': quotes, 'nota': NOTE}

