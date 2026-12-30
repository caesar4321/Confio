"""How a person pays in local money from this chat, from each rail's live switch.

Asked "¿cómo pago con Pix / SPEI / Bre-B / Pago Móvil / un QR?", the assistant
used to answer from prompt text that froze each rail's state (Bolivia's QR
"llegará muy pronto", Bre-B paused, Pix "sí se puede"). Here every rail's state
is read from the same switches the app and the payment code obey, per person and
per build, so the answer flips the moment ops switches a rail on or off:

  - Pix, SPEI, Bre-B, Argentina (CVU/CBU, QR): payment_accounts.local_money.rail_status
    (flags, LOCAL_MONEY_METHODS, eligibility rules such as the Bre-B partner pause,
    verified documents), plus payment_intents.word_rails() for a key typed in words.
  - Venezuela Pago Móvil: ramps.ve_pagomovil SEND switch and app floor.
  - Bolivia QR: ramps.bolivia_qr SEND switch, testers and app floor.
  - Peru (Yape, Plin, QR): not built, only its "Próximamente" waitlist.

A rail can be on and still not be this person's to use yet: paying a Pix, a CLABE
or a Bre-B key goes out of the person's own local account, which is opened once
(Recibir) and paid from their dollars. The chat used to say "disponible, pega el
código" to someone with no such account and refuse only once the code was pasted
(2026-12-03). The account's step is now part of the rail's state, with what is
missing in order: dollars first when the opening does not fit in the balance,
then the opening, then the payment.

What is ON is prepared here (prepare_payment, the Pago Móvil form, the QR button
beside the composer). What is OFF is said plainly, with what works instead and
the rail's waitlist (`notify_rail`), never a date.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

logger = logging.getLogger(__name__)

CACHE_SECONDS = 60


@dataclass(frozen=True)
class PayRail:
    key: str
    country: str        # ISO-2
    name: str           # how it is said
    methods: tuple = ()  # payment_accounts.local_money.METHODS ids
    way: str = ''       # 'code' (paste or scan), 'words' (a key or account typed), 'form', 'scan'
    word_rail: str = ''  # payment_intents.WORD_RAILS id, for 'words'
    probe: str = ''     # users.models_rail_waitlist.KNOWN_RAIL_IDS ("Avísame")
    off_note: str = ''  # said when off, besides "no disponible por ahora"


RAILS = (
    PayRail('pix_code', 'BR', 'Pix con QR o código «Pix copia e cola»', ('br_qr',), 'code', probe='send_br_pix'),
    PayRail('pix_key', 'BR', 'Pix a una chave Pix', ('br_pix',), 'words', 'br_pix', 'send_br_pix'),
    PayRail('spei', 'MX', 'SPEI a una CLABE', ('mx_clabe',), 'words', 'mx_clabe', 'send_mx_clabe'),
    PayRail('breb_key', 'CO', 'Bre-B a una llave Bre-B', ('co_breb',), 'words', 'co_breb', 'send_co_breb'),
    PayRail('breb_qr', 'CO', 'un QR Bre-B', ('co_qr',), 'code', probe='send_co_breb'),
    PayRail('ar_cvu', 'AR', 'pagar a un CVU o CBU de otra persona (22 dígitos; un alias de texto todavía no)',
            ('ar_cvu',), 'words', 'ar_cvu', 'send_ar_alias'),
    PayRail('ar_qr', 'AR', 'un QR interoperable de Argentina', ('ar_qr',), 'code', probe='send_ar_alias'),
    PayRail('pagomovil', 'VE', 'Pago Móvil (bolívares)', way='form', probe='send_ve_pagomovil'),
    PayRail('bo_qr', 'BO', 'un QR de bancos o billeteras de Bolivia', way='scan', probe='send_bo_qr',
            off_note='Pagar QR de bancos de Bolivia llegará muy pronto (sin fecha); hoy Pagar sirve para QR de cobro de '
                     'Confío.'),
    PayRail('pe_qr', 'PE', 'Yape, Plin o un QR de Perú', probe='send_pe_qr'),
)
BY_KEY = {rail.key: rail for rail in RAILS}

# What each state lets the assistant do, said to the model.
HOW = {
    'code': ('se hace aquí: que pegue en este chat el código o el texto del QR, o lo escanee con el botón de QR junto '
             'a donde escribe, y lo preparas con `prepare_payment` (rail null)'),
    'words': ('se hace aquí: que escriba en este chat {what} de quien recibe y lo preparas con `prepare_payment` '
              '(`{rail}`); el monto lo pregunta el servidor'),
    'form': 'se hace aquí: deja el formulario `ask_details` (`pagomovil_payment`); a alguien guardado, `prepare_payment` '
            '(`ve_pagomovil_send`)',
    'scan': 'se hace con el botón de QR junto a donde escribe (escanea el QR); no hay código que pegar',
}
WHAT = {'pix_key': 'la chave Pix', 'spei': 'la CLABE', 'breb_key': 'la llave Bre-B', 'ar_cvu': 'el CVU o CBU'}
STATES = {
    'verify': ('necesita verificar su identidad primero: deja la tarjeta de Verificación con `navigate` y, si pidió '
               'hacer un pago, guárdalo con `remember_payment`'),
    'document': 'necesita otro documento de identidad para este medio (Verificación)',
    'update': 'está disponible, pero su versión de la app no lo tiene: que actualice Confío desde la tienda',
    'screen': 'está disponible en la app, pero no desde este chat: deja la tarjeta de Enviar con `navigate`',
    'not_for_you': 'no está disponible para su cuenta (país o nacionalidad): dilo sin dar más motivos',
    'paused': 'está en pausa por ahora, sin fecha',
    'off': 'no está disponible por ahora, sin fecha',
}
# The person's own local account is not ready: what is missing before this rail pays.
ACCOUNT_STEPS = frozenset({'open', 'finish_open', 'opening', 'account_off'})
TERMINAL = ('rejected', 'closed', 'failed')     # local_money.pair_status; as activation.reconcile
# The app's words (LocalReceiveScreen): the opening is asked for with «Solicitar…»; one asked for and not finished
# shows «Completar apertura».
OPEN_PATH = 'en Recibir, en la cuenta local de ese país, toca «Solicitar…» y sigue hasta abrirla'
FINISH_PATH = ('en Recibir, en la cuenta local de ese país, toca «Completar apertura» (o el botón que la app muestre '
               'para continuarla)')
# Reasons of local_money.rail_status that mean "switched off" rather than "paused".
OFF_REASONS = frozenset({'not_enabled', 'policy_not_configured'})


def _infinia_state(rail, viewer, belt):
    from payment_accounts import local_money, payment_intents
    method = local_money.METHODS[rail.methods[0]]
    account = getattr(viewer, 'account', None)
    if account is None:
        return 'off'
    status, reason, _requirement = local_money.rail_status(account, payment_intents._identity(account), method)
    if status == 'needs_verification':
        return 'verify'
    if status == 'needs_document':
        return 'document'
    if status != 'live':
        if reason in local_money.IDENTITY_BLOCKED_REASONS or reason == local_money.REGION_UNSUPPORTED_REASON:
            return 'not_for_you'
        return 'off' if reason in OFF_REASONS else 'paused'
    step = _account_step(account, method)
    if step:
        return step
    return 'on' if _in_chat(rail, belt) else 'screen'


def _in_chat(rail, belt):
    """Whether this rail's payment is prepared in the chat (else on the app's Enviar screen)."""
    from payment_accounts import payment_intents
    if not (belt is not None and belt.payments_ready()):
        return False
    from payment_accounts import chat_recipient, local_money
    if chat_recipient.enabled(rail.word_rail):
        return local_money.fixed_qr_build_supported(belt.viewer.request_meta)
    return rail.way != 'words' or rail.word_rail in payment_intents.word_rails()


def _activation(account, method):
    from payment_accounts.models import AccountActivation
    return AccountActivation.objects.select_related('payment').filter(
        confio_account=account, country=method.country, asset=method.asset).first()


def _account_step(account, method):
    """What the person's own local account still needs before this rail can pay: 'open' (never asked for),
    'finish_open' (asked for, something of theirs left: the payment, or dollars for it), 'opening' (nothing of
    theirs left: being opened, or their payment on its way), 'account_off' (refused, suspended or closed);
    '' when it is active."""
    from django.conf import settings
    from payment_accounts import activation, local_money
    from payment_accounts.shortfall import opening_shortfall
    if method.iso2 == 'CO' and getattr(settings, 'COBRE_PAYMENT_ACCOUNTS_ENABLED', False):
        return ''       # Bre-B is then asked for through its own application, never this opening: no step is named
    row = _activation(account, method)
    if row is None:
        return 'open'
    if row.status in activation.PAID_STATES:
        pair = local_money.pair_status(*local_money.accounts_for(account, method.country, method.asset))
        return '' if pair == 'active' else 'opening' if pair in ('none', 'provisioning') else 'account_off'
    if row.status == 'failed':
        return 'account_off'
    if local_money.pair_status(*local_money.accounts_for(account, method.country, method.asset)) in TERMINAL:
        return 'account_off'    # refused before it was paid: there is no opening left to finish
    if row.status == 'provisioning':
        # An opening waits, silently, while its price does not fit in the balance (activation.prepare).
        due = activation._due(row)
        return 'finish_open' if due > 0 and opening_shortfall(account, due) is not None else 'opening'
    if row.status == 'payment_pending' and row.payment_id and row.payment.status not in ('PENDING', 'FAILED'):
        return 'opening'    # signed and on its way: nothing left for the person to do
    return 'finish_open'


def _opening_cost(rail, viewer):
    """(what the opening costs this person, dollars missing for it); None where not known. An opening already
    asked for costs what activation will charge for it, never more than today's price."""
    try:
        from payment_accounts import activation, local_money
        from payment_accounts.shortfall import opening_shortfall
        method = local_money.METHODS[rail.methods[0]]
        row = _activation(viewer.account, method)
        if row is not None and row.status in activation.OPEN_STATES:
            fee = activation._due(row)
        else:
            fee = activation.fee_for(viewer.account, method.country)
        return fee, (opening_shortfall(viewer.account, fee) if fee > 0 else None)
    except Exception:  # noqa: BLE001 - the step is still said, without figures
        logger.warning('Confio Assistant: opening cost unavailable for %s', rail.key, exc_info=True)
        return None, None


def _other_opening(rail, viewer):
    """Whether the person has an opening of another local account unfinished: one at a time (activation._opening)."""
    try:
        from payment_accounts import activation, local_money
        from payment_accounts.models import AccountActivation
        method = local_money.METHODS[rail.methods[0]]
        return AccountActivation.objects.filter(
            confio_account__user_id=viewer.user.id, status__in=activation.OPEN_STATES,
        ).exclude(confio_account=viewer.account, country=method.country, asset=method.asset).exists()
    except Exception:  # noqa: BLE001 - the app says it when they ask for the account
        return False


def _account_line(rails, current, viewer, belt):
    """The line of the rails of one country whose local account is not ready: the steps this person is missing,
    in order. One account serves every rail of its country, so they are said once."""
    names = ' / '.join(rail.name for rail in rails)
    return (f'- {names} ({rails[0].country}): todavía no puede pagar con este medio: '
            f'{_missing(rails[0], current, viewer, belt, rails)}')


def _then(rails, belt):
    """Where the payment is made once the account is active: some rails of one account here, others on the screen."""
    here = [rail.name for rail in rails if _in_chat(rail, belt)]
    there = [rail.name for rail in rails if not _in_chat(rail, belt)]
    if here and there:
        return (f'Con la cuenta activa, {" / ".join(here)} se paga en este chat y {" / ".join(there)}, desde Enviar en '
                'la app: dile solo lo del medio que pidió.')
    return 'Con la cuenta activa, el pago se hace ' + ('en este chat' if here else 'desde Enviar en la app') + '.'


QUOTE_SECONDS = 1800           # older is refreshed, and still said meanwhile
QUOTE_KEPT_SECONDS = 86400


def quote_least_topup(fiat, minimum):
    """What the least top-up leaves in dollars, kept for the prompt. Several provider calls, so never inside a chat
    turn (assistant.tasks.least_topup), and nobody's in particular: no person goes with the quote."""
    import time

    from django.core.cache import cache
    from ramps.schema import koywe_ramp_quote

    from .ramp_quotes import _koywe_country
    country, config = _koywe_country(fiat)
    method = next((m for m in (config or {}).get('methods') or [] if m.get('supports_on_ramp')), None)
    if method is None:
        return None
    quote = koywe_ramp_quote(None, 'ON_RAMP', str(minimum), country, fiat, method['code'], 'cusd_plus', record=False)
    received = Decimal(str(quote.amount_out or 0))
    if received <= 0:
        return None
    cache.set(_quote_key(fiat, minimum), (received, time.time()), QUOTE_KEPT_SECONDS)
    return received


def _quote_key(fiat, minimum):
    return f'assistant:least_topup:{fiat}:{minimum}'


def _least_received(fiat, minimum):
    """The kept figure, or None; asks for a fresh one in the background when it is missing or old."""
    import time

    from django.core.cache import cache
    received, at = cache.get(_quote_key(fiat, minimum)) or (None, 0)
    if time.time() - at > QUOTE_SECONDS and cache.add(f'{_quote_key(fiat, minimum)}:asked', 1, 300):
        try:
            from .tasks import least_topup
            least_topup.apply_async(args=[fiat, str(minimum)], queue='analytics', retry=False, expires=300)
        except Exception:  # noqa: BLE001 - the least amount is said alone
            logger.warning('Confio Assistant: least top-up not asked', exc_info=True)
    return received


def _least_topup(viewer, belt):
    """(currency, least amount of one top-up, dollars it leaves or None) where this person's top-up goes through
    Koywe; None elsewhere or when it can't be read. "Le faltan US$1" sent people to a form whose least is US$25 to
    US$43 (2026-12-17)."""
    try:
        from . import topup_limits
        if belt is None or not topup_limits.offered(belt):
            return None
        why, fiat, minimum, _maximum, _live, _country = topup_limits._limits(viewer)
        if why:
            return None
        return fiat, minimum, _least_received(fiat, minimum)
    except Exception:  # noqa: BLE001 - the step is said without its figures
        logger.warning('Confio Assistant: least top-up unavailable', exc_info=True)
        return None


def _whole(dollars):
    return f'US${int(dollars):,}'       # "unos US$24": never more than it is


def topup_figures(viewer, belt, fee, lang='es'):
    """' El mínimo por recarga es …' for the person, with what is left to pay with after the opening; '' unknown."""
    least = _least_topup(viewer, belt)
    if least is None:
        return ''
    from payment_accounts.shortfall import dollars_held

    from .engine import CURRENCY_NAMES_ES
    from .topup_limits import _amount
    fiat, minimum, received = least
    shown = f'{minimum:,.0f}' if lang == 'en' else _amount(minimum)
    amount = f'{shown} {CURRENCY_NAMES_ES.get(fiat, fiat) if lang == "es" else fiat}'
    text = {'es': f' El mínimo por recarga es {amount}', 'pt': f' O mínimo por recarga é {amount}',
            'en': f' The least you can top up is {amount}'}[lang]
    if received is None:
        return text + '.'
    about = {'es': 'unos', 'pt': 'cerca de', 'en': 'about'}[lang]
    text += f' ({about} {_whole(received)}).'
    left = received + (dollars_held(viewer.account) or 0) - (fee or 0)
    if fee and left > 0:
        text += {'es': f' Con eso, después de abrir tu cuenta local te quedarían unos {_whole(left)} para el pago: si '
                       'cuesta más, recarga más.',
                 'pt': f' Com isso, depois de abrir sua conta local sobrariam cerca de {_whole(left)} para o pagamento: '
                       'se custar mais, recarregue mais.',
                 'en': f' With that, about {_whole(left)} would be left for the payment after opening your local '
                       'account: if it costs more, top up more.'}[lang]
    return text


def _left_after(viewer, fee):
    """What stays to pay with once the opening is paid, for the model; '' when the balance is not known."""
    from payment_accounts.shortfall import dollars_held, usd
    held = dollars_held(viewer.account)
    if held is None or fee is None or held < fee:
        return ''
    if held - fee < 1:
        return (' Después de la apertura no le quedan dólares para el pago: dile que, además, tendrá que recargar '
                'antes de pagar.')
    if not fee:
        return ''
    return (f' Después de la apertura le quedan {usd(held - fee, down=True)} para el pago: si sabes que el pago cuesta '
            'más, dile que además tendrá que recargar antes de pagar; si no sabes cuánto cuesta en dólares, no lo '
            'calcules.')


def any_on_screen(viewer, belt):
    """Whether some rail is this person's to use now from Enviar only (never prepared in the chat)."""
    return any(state(rail, viewer, belt) == 'screen' for rail in RAILS if rail.way == 'words')


def line_of_word_rail(word_rail, viewer, belt):
    """The rail's line when a typed key or account cannot be paid from Enviar either; '' when it can."""
    rail = next((rail for rail in RAILS if rail.word_rail == word_rail), None)
    current = state(rail, viewer, belt) if rail is not None else ''
    return '' if current in ('', 'on', 'screen') else _line(rail, current, viewer, belt)


REMEMBER = (' Si pidió hacer un pago, llama también a `remember_payment` ({rail}) en esta misma respuesta: así el '
            'servidor le escribe aquí cuando termine cada paso.')


def _remember(rails):
    """One account serves several rails, and what is kept is the one they asked to pay with: the server writes back
    with that rail's way of paying (a code pasted here, or the Enviar screen)."""
    if len(rails) == 1:
        return REMEMBER.format(rail=f'`{rails[0].key}`')
    return REMEMBER.format(rail='con el medio que pidió: ' + '; '.join(
        f'`{rail.key}` si es {rail.name}' for rail in rails))


def _missing(rail, current, viewer, belt, rails=None):
    from payment_accounts.shortfall import usd
    never = ' No le pidas el código, la clave ni la cuenta de quien recibe todavía, ni digas que ya está disponible.'
    if current == 'opening':
        return ('su cuenta local está en apertura y todavía no está activa; no le falta hacer nada. Dilo así; no le '
                f'digas que lo intente de nuevo ni des un plazo.{_remember(rails or [rail])}{never}')
    if current == 'account_off':
        return ('su cuenta local de este medio no está activa (no fue aprobada o fue cerrada). Dilo así, sin '
                'dar motivos que no tienes; no le digas que lo intente de nuevo. Si el equipo de Confío ya le '
                f'escribió sobre esto en la conversación, sigue lo que le dijeron.{never}')
    done = current == 'finish_open'
    if not done and _other_opening(rail, viewer):
        return ('tiene sin terminar la apertura de otra cuenta local, y se abre una a la vez: primero completa esa '
                '(deja la tarjeta de Recibir con `navigate` (`receive`); ahí toca «Completar apertura»), y después '
                f'podrá pedir la de este medio.{never}')
    fee, missing = _opening_cost(rail, viewer)
    if fee is None:
        cost = 'tiene un costo único que la app muestra antes de confirmar y sale de su saldo en dólares'
    elif fee > 0:
        cost = f'cuesta {usd(fee)} una sola vez, que salen de su saldo en dólares'
    else:
        cost = 'no le cuesta nada'
    then = _then(rails or [rail], belt)
    path = FINISH_PATH if done else OPEN_PATH
    opening = (('ya pidió su cuenta local y le falta completar la apertura' if done
                else 'primero tiene que abrir su cuenta local de este medio')
               + f' ({cost}): deja la tarjeta de Recibir con `navigate` (`receive`); {path}')
    if missing is None:
        return (f'{opening}. {then}{_left_after(viewer, fee)} Dile ese paso en una frase, con su costo tal cual.'
                f'{_remember(rails or [rail])}{never}')
    form = False
    try:
        from . import here
        form = belt is not None and 'topup' in here.forms_for(viewer, belt)
    except Exception:  # noqa: BLE001 - the step is said without the form
        logger.warning('Confio Assistant: top-up form state unavailable', exc_info=True)
    topup = ('deja el formulario de recarga con `ask_details` (`topup`)' if form
             else 'deja la tarjeta de Recargar con `navigate` (`top_up`)')
    least = topup_figures(viewer, belt, fee)
    if least:
        least = f' Díselo también, con estas cifras: «{least.strip()}»'
    second = ('completar la apertura de la cuenta local que ya pidió' if done else 'abrir su cuenta local de este medio')
    return ('le faltan dos pasos, en este orden. 1) Recargar: su saldo no alcanza para la apertura, le '
            f'faltan {usd(missing)} (según el saldo que se ve ahora); {topup}.{least} 2) Después, {second} ({cost}): '
            f'{path}. {then} Di los dos pasos en ese orden, una frase cada uno, con esas cifras tal cual; en esta '
            f'respuesta deja solo lo del paso 1.{_remember(rails or [rail])}{never}')


def _pagomovil_state(viewer, belt):
    from ramps import ve_pagomovil
    if not ve_pagomovil.enabled(ve_pagomovil.SEND):
        return 'off'
    if not ve_pagomovil.client_supports(ve_pagomovil.SEND, viewer.request_meta or {}):
        return 'update'
    if viewer.account_type != 'personal':
        return 'not_for_you'
    return 'on' if belt is not None and belt.payments_ready() else 'screen'


def _bo_qr_state(viewer):
    from ramps import bolivia_qr
    user = viewer.user
    if not (bolivia_qr.enabled(bolivia_qr.SEND) or bolivia_qr.is_tester(user)):
        return 'off'
    if not bolivia_qr.client_supports(bolivia_qr.SEND, viewer.request_meta or {}):
        return 'update'
    return 'on' if viewer.account_type == 'personal' else 'not_for_you'


def state(rail, viewer, belt=None):
    """'on', 'verify', 'document', 'update', 'screen', 'not_for_you', 'paused', 'off', or one of ACCOUNT_STEPS
    (the rail is on and the person's own local account is not ready). Unknown: 'off'
    is never claimed for a rail that might be on, so a failed read says nothing ('')."""
    try:
        if rail.methods:
            return _infinia_state(rail, viewer, belt)
        if rail.key == 'pagomovil':
            return _pagomovil_state(viewer, belt)
        if rail.key == 'bo_qr':
            return _bo_qr_state(viewer)
        return 'off'                       # not built: only its waitlist
    except Exception:  # noqa: BLE001 - unknown is no line, never a guess
        logger.warning('Confio Assistant: rail state unavailable for %s', rail.key, exc_info=True)
        return ''


def _line(rail, current, viewer=None, belt=None):
    if current in ACCOUNT_STEPS:
        return _account_line([rail], current, viewer, belt)
    if current == 'on':
        from payment_accounts import chat_recipient
        if chat_recipient.enabled(rail.word_rail):
            from .local_chat import _EXAMPLE
            return (f'- {rail.name}: escribe «{_EXAMPLE[rail.word_rail]}» con la clave completa. '
                    'Sin verificar titular. Solo texto directo del usuario, no uses herramientas para prepararlo.')
        how = HOW[rail.way].format(what=WHAT.get(rail.key, ''), rail=rail.word_rail)
        return f'- {rail.name} ({rail.country}): disponible; {how}.'
    text = STATES[current]
    extra = f' {rail.off_note}' if current in ('off', 'paused') and rail.off_note else ''
    probe = (' Para ofrecerle avisarle cuando esté, llama `notify_rail` '
             f'(`{rail.key}`): el servidor agrega la pregunta debajo de tu respuesta y la anota si dice que sí. No '
             'escribas tú «¿Te aviso?».') if current in ('off', 'paused') and rail.probe else ''
    return f'- {rail.name} ({rail.country}): {text}.{extra}{probe}'


def section(viewer, belt=None):
    """The prompt section: every rail's state for this person now. '' for business employees."""
    if viewer.user is None or getattr(viewer, 'is_employee', False):
        return ''
    from django.core.cache import cache
    meta = viewer.request_meta or {}
    key = (f'assistant:pay_rails:{viewer.user.pk}:{viewer.account_type}:'
           f'{meta.get("HTTP_X_CONFIO_VERSION", "")}:{meta.get("HTTP_X_CONFIO_HOME", "")}:'
           f'{int(bool(belt is not None and belt.payments_ready()))}')
    cached = cache.get(key)
    if cached is not None:
        return cached
    lines, steps = [], {}
    for rail in RAILS:
        current = state(rail, viewer, belt)
        if current in ACCOUNT_STEPS:
            # One local account serves every rail of its country: its step is said once, where its first rail is.
            if (rail.country, current) not in steps:
                steps[rail.country, current] = []
                lines.append((current, steps[rail.country, current]))
            steps[rail.country, current].append(rail)
        elif current:
            lines.append(_line(rail, current, viewer, belt))
    stepping = bool(steps)
    said = []
    for row in lines:
        if isinstance(row, str):
            said.append(row)
            continue
        try:
            said.append(_account_line(row[1], row[0], viewer, belt))
        except Exception:  # noqa: BLE001 - unknown is no line, never a guess
            logger.warning('Confio Assistant: account step unavailable for %s', row[1][0].key, exc_info=True)
    lines = said
    text = ('\n# Pagar en moneda local: el estado de hoy de cada medio (lo dice el sistema, manda sobre las respuestas '
            'aprobadas)\nSi pregunta cómo pagar o enviar con uno de estos medios, o pega un código o quiere pagar un '
            'QR, sigue su línea. Lo que está disponible se hace en este chat: no abras ni dejes la pantalla de Enviar '
            'o Pagar para eso, salvo en los medios cuya línea dice que es desde Enviar. Lo que no, dilo en una frase, '
            'con lo que sí puede hacer. Si quiere pagar un QR y el '
            'QR de su país no está disponible, díselo antes de nada (y que los QR de cobro de Confío sí se pagan con el '
            'botón de QR); no abras el escáner como si su QR se pudiera pagar. Si a un medio le falta un paso de la '
            'persona (recargar, abrir su cuenta local), dile qué le falta y en qué orden antes de cualquier otra cosa '
            'de ese pago. Estas líneas son solo para pagar o enviar a otra persona o a un comercio: recargar y retirar a una '
            'cuenta a su propio nombre (Recargar; Enviar → A mi propia cuenta) es otra cosa, sigue las respuestas '
            'aprobadas de recargas y retiros, y nunca digas que está en pausa porque una de estas líneas lo esté.\n'
            + '\n'.join(lines) + '\n') if lines else ''
    # Someone between steps tops up or opens the account and asks again at once: their lines are read fresh.
    if not stepping:
        cache.set(key, text, CACHE_SECONDS)
    return text


NOTIFY = 'notify_rail'


def notify_spec():
    return {
        'type': 'function',
        'name': NOTIFY,
        'description': ('Le ofrece avisarle cuando un medio de pago que hoy no está disponible se abra: el '
                        'servidor agrega «¿Te aviso…?» debajo de tu respuesta y la anota si responde que sí. '
                        'Llámala cuando ella pide que le avisen o cuando quieras ofrecérselo.'),
        'parameters': {'type': 'object',
                       'properties': {'rail': {'type': 'string', 'enum': [r.key for r in RAILS if r.probe]}},
                       'required': ['rail'], 'additionalProperties': False},
        'strict': True,
    }


def notify(belt, rail):
    """Offer the rail's "Próximamente" notice: code asks under the reply and joins on the person's "sí".

    The model wrote «¿Te aviso cuando esté?» itself and, when the answer was a
    bare "Si", repeated its last answer instead of calling the tool (2026-11-26):
    the person believed they were on the list and were not. The question and the
    join are now code's (service.confirm_pending_watch), like an alert's."""
    found = BY_KEY.get(rail)
    viewer = belt.viewer
    if found is None or not found.probe or viewer.user is None or getattr(viewer, 'is_employee', False):
        return {'ok': False, 'error': 'Ese medio no tiene lista de aviso.'}
    current = state(found, viewer, belt)
    if current in ACCOUNT_STEPS - {'account_off'} or current == 'verify':
        return {'ok': False, 'motivo': ('Ese medio ya está disponible y le falta un paso de la persona. Si pidió hacer '
                                        'un pago, usa `remember_payment`: el servidor le escribe aquí cuando termine '
                                        'cada paso.')}
    if current not in ('off', 'paused'):
        return {'ok': False, 'motivo': 'Ese medio ya está disponible o depende de otro paso: dile cómo usarlo.'}
    from users.models_rail_waitlist import LocalRailWaitlistEntry
    if LocalRailWaitlistEntry.objects.filter(user=viewer.user, rail_id=found.probe).exists():
        return {'ok': True, 'ya_anotada': True,
                'nota': 'Ya está anotada: dile que le avisaremos cuando esté, sin fecha. No le preguntes otra vez.'}
    from . import confirm
    if confirm.busy(belt.result, count_writes=False):
        return {'ok': False, '_denied': True, 'motivo': 'Ya hay otra pregunta en esta respuesta.'}
    belt.result.pending_watch = {'notice_rail': found.key, 'rail_name': found.name}
    return {'pendiente_de_confirmacion': True,
            'instruccion': ('Todavía NO está anotada. El servidor agrega debajo de tu respuesta la pregunta exacta '
                            '«¿Te aviso cuando esté?»: responde lo demás y no hagas tú esa pregunta ni otra.')}


def join(viewer, rail_key):
    """The person said yes to that offer: join the waitlist, as the app's "Sí, avísame" does
    (users.rail_waitlist_schema). 'joined'; 'open' when the rail opened meanwhile ('update' when only a newer
    app has it, 'other' when it opened but needs something of the person); '' when that is unknown
    (no list, or its state could not be read): never told it opened on a failed read."""
    found = BY_KEY.get(rail_key)
    if found is None or not found.probe or viewer.user is None or getattr(viewer, 'is_employee', False):
        return ''
    current = state(found, viewer)
    if current in ('on', 'screen', 'update', 'verify', 'document', 'not_for_you') or current in ACCOUNT_STEPS:
        return 'update' if current == 'update' else 'open' if current in ('on', 'screen') else 'other'
    if current not in ('off', 'paused'):
        return ''
    from users.models_rail_waitlist import KIND_COMING_SOON, LocalRailWaitlistEntry, parse_rail_id
    direction, country = parse_rail_id(found.probe)
    LocalRailWaitlistEntry.objects.get_or_create(
        user=viewer.user, rail_id=found.probe,
        defaults={'direction': direction, 'country': country, 'kind': KIND_COMING_SOON})
    return 'joined'


# The QR each country's people scan at a shop, for what Pagar's scanner can pay there.
COUNTRY_QR = {'BO': 'bo_qr', 'AR': 'ar_qr', 'CO': 'breb_qr', 'BR': 'pix_code'}


def scanner_note(viewer, belt=None):
    """When the scanner is opened for someone whose country's QR can't be paid now: the fact, for the reply.
    '' when it can, or when unknown."""
    try:
        from security.geo import country_of
        key = COUNTRY_QR.get((country_of(viewer.user) or '').upper()) if viewer.user is not None else None
        if not key:
            return ''
        rail = BY_KEY[key]
        current = state(rail, viewer, belt)
        if current in ('', 'on'):
            return ''
        if current in ACCOUNT_STEPS:
            return (f'Pagar {rail.name} todavía no puede: {_missing(rail, current, viewer, belt)} '
                    'Dilo antes que nada; el escáner solo sirve hoy para QR de cobro de Confío.')
        return (f'Pagar {rail.name} hoy no se puede ({STATES[current]}). Dilo antes que nada: el escáner solo '
                'sirve para QR de cobro de Confío. No digas que confirme el pago de su QR.')
    except Exception:  # noqa: BLE001 - no note
        logger.warning('Confio Assistant: scanner note unavailable', exc_info=True)
        return ''
