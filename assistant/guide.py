"""First-steps guide: the assistant starts the conversation and walks a person
to the first top-up, then to a first real use of the money.

The app renders one generic contract (text, chips, pointer), so a new
situation needs a server change, not a build. The server picks the step and
its actions; the model only words the sentence, and a fixed line stands in
when it is slow, wrong or down. The assistant never moves a screen by itself:
every move is a chip the person taps.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from datetime import timedelta

from django.core.cache import cache
from django.db.models import F
from django.db.models.functions import Least
from django.utils import timezone

from security.geo import country_of

from . import conf
from .rails import local_account_topup, topup_entry, topup_route
from .suggestions import GUIDE_ANSWERS, GUIDE_ANSWERS_SHORT, PROBE_ID, _state, record_probe_answer

logger = logging.getLogger(__name__)

# A step is never over by itself: what ends it is the real record (a top-up, a
# send, a purchase). Saying no only rests it, the person still needs the step.
SHOWN_REST = timedelta(hours=24)
ACCEPTED_REST = timedelta(hours=24)
DISMISSED_REST = timedelta(days=3)
MAX_EVENTS_PER_DAY = 200
# A position that really reached Hyperliquid, not a refunded attempt.
# An order somebody actually paid for, not a checkout left unpaid or cancelled.
PAID_ORDER_STATUSES = ('funded', 'shipped', 'disputed', 'released')
PERP_OPENED_STATES = ('funded', 'open', 'closed', 'liquidated', 'returning', 'return_failed', 'landed', 'done')
PREVIEW_SECONDS = 7 * 24 * 3600
PREVIEW_UNFUNDED = 'as_if_unfunded'
WALK_PREFIX = 'walk:'
OPEN_ORDER_DAYS = 3
REJECTED_REST = timedelta(days=1)
TEXT_CACHE_SECONDS = 24 * 3600
FALLBACK_CACHE_SECONDS = 300
MAX_TEXT_CHARS = 240
EVENTS = {'shown', 'accepted', 'dismissed', 'replied', 'opened', 'pointer_shown', 'pointer_missing',
          'pointer_tapped', 'pointer_closed', 'reason'}
# One tap after closing "Ya puedes recargar": why a verified person isn't topping
# up yet, asked before any price (ramps' EXIT_REASONS covers leaving a price).
# The app shows the labels; 'skipped' = asked, and closed without answering.
TOP_UP_DECLINE_REASONS = ('no_money', 'trust', 'no_use', 'fees', 'pay_method', 'looking', 'loan', 'other',
                          'skipped')
LATER = 'Ahora no'

# The guide in Portuguese, for people who write in it (or, before they write, live
# in Brazil): a Spanish chip tapped is a Spanish message, answered in Spanish
# (Brazil, 2026-11-28). Keyed by the Spanish text; a text not here stays Spanish.
# The walks' screen sentences stay Spanish: they name the app's own (Spanish) buttons.
PORTUGUESE = {
    'Soy tu asistente en Confío. Puedes ponerme un nombre y elegir cómo me veo.':
        'Sou seu assistente no Confío. Você pode me dar um nome e escolher como eu apareço.',
    'Elegir cómo te ves': 'Escolher sua aparência',
    'Seguir así': 'Continuar assim',
    'Cuéntame con tus palabras: ¿para qué te gustaría usar Confío?':
        'Me conta com suas palavras: para que você gostaria de usar o Confío?',
    '¿Qué es Confío?': 'O que é o Confío?',
    '¿Qué puedo hacer aquí?': 'O que posso fazer aqui?',
    '¿Mi dinero está seguro?': 'Meu dinheiro está seguro?',
    'No sé todavía': 'Ainda não sei',
    '¿Para qué te gustaría usar Confío?': 'Para que você gostaria de usar o Confío?',
    'Ahorrar en dólares': 'Poupar em dólares',
    'Enviar o recibir dinero de mi familia': 'Enviar ou receber dinheiro da minha família',
    'Invertir': 'Investir',
    'Comprar': 'Comprar',
    'Ya tengo dólares (Binance u otra)': 'Já tenho dólares (Binance ou outra)',
    'Ahora no': 'Agora não',
    'Para recargar, primero necesitas verificar tu identidad.':
        'Para recarregar, primeiro você precisa verificar sua identidade.',
    'Sí, empezar': 'Sim, começar',
    'Tu verificación sigue en revisión.': 'Sua verificação continua em análise.',
    'Ya puedes recargar.': 'Você já pode recarregar.',
    'Sí, ir a Recargar': 'Sim, ir para Recargar',
    # The country entries' chips (assistant/rails.py TopupEntry.chip).
    'Sí, ir a Pago Móvil': 'Sim, ir para Pago Móvil',
    'Sí, ir a QR Bolivia': 'Sim, ir para QR Bolivia',
    'Sí, ir a Bre-B': 'Sim, ir para Bre-B',
    'Actualiza Confío para poder recargar con Pago Móvil.': 'Atualize o Confío para poder recarregar com Pago Móvil.',
    'Tu orden de recarga sigue esperando el pago.': 'Sua ordem de recarga continua esperando o pagamento.',
    'Sí, muéstrame': 'Sim, me mostra',
    ('La recarga internacional todavía no está disponible en tu país y no tenemos fecha. Mientras tanto, puedes '
     'recibir USDT desde Binance u otra billetera.'):
        ('A recarga internacional ainda não está disponível no seu país e não temos data. Enquanto isso, você pode '
         'receber USDT da Binance ou de outra carteira.'),
    'Ver cómo recibir USDT': 'Ver como receber USDT',
    'Ya puedes recargar desde tu país.': 'Você já pode recarregar do seu país.',
    'Puedes recibir USDT desde Binance u otra billetera.': 'Você pode receber USDT da Binance ou de outra carteira.',
    '¿Te muestro cómo enviarle a alguien?': 'Quer que eu mostre como enviar para alguém?',
    'Sí, enviar': 'Sim, enviar',
    '¿Qué te gustaría comprar? Tú eliges, y el precio puede subir o bajar.':
        'O que você gostaria de comprar? Você escolhe, e o preço pode subir ou cair.',
    '¿Quieres conocer Comprar?': 'Quer conhecer o Comprar?',
    'Sí, ver Comprar': 'Sim, ver Comprar',
    'Acciones': 'Ações',
    'Oro y Bitcoin': 'Ouro e Bitcoin',
    'Futuros': 'Futuros',
    'Quiero recargar': 'Quero recarregar',
    '¿Cómo pago mi recarga pendiente?': 'Como pago minha recarga pendente?',
    '¿Cómo recibo USDT?': 'Como recebo USDT?',
    'Quiero enviarle dinero a alguien': 'Quero enviar dinheiro para alguém',
    '¿Qué hay en Comprar?': 'O que tem no Comprar?',
    'Quiero comprar acciones': 'Quero comprar ações',
    'Quiero comprar oro o Bitcoin': 'Quero comprar ouro ou Bitcoin',
    'Quiero ver los futuros': 'Quero ver os futuros',
    'Ahorrar': 'Poupar',
    'Enviar': 'Enviar',
    'Ya tengo USDT': 'Já tenho USDT',
}


@lru_cache(maxsize=1)
def guide_chip_texts():
    """Every guide chip, in both languages, normalized: what a tap sends is never the person's own words."""
    return frozenset(' '.join(text.lower().split()) for pair in PORTUGUESE.items() for text in pair)


def _in_portuguese(step):
    return replace(step, text=PORTUGUESE.get(step.text, step.text),
                   chips=tuple(replace(c, label=PORTUGUESE.get(c.label, c.label)) for c in step.chips))


@dataclass(frozen=True)
class TrailStop:
    """What to say on one screen of a walk. No pointer: only the sentence."""
    route: str
    text: str
    pointer: str = ''


@dataclass(frozen=True)
class Chip:
    label: str
    # navigate | probe | dismiss, and in the home conversation: pet (opens the
    # pet's picker), skip (no, and on to the next step now), ask (the chip's
    # own words are sent as the person's question; the step stays).
    kind: str
    answer: str = ''
    trail: tuple = ()


# Nobody is carried anywhere: from wherever they are, the pencil points at the
# real buttons and they tap the way themselves, so they know it next time.
_OFF_PATH = (TrailStop('*tab', 'Toca Inicio para seguir.', 'tab_home'),
             TrailStop('*back', 'Toca la flecha para volver; desde ahí te sigo mostrando el camino.', 'nav_back'))


def _walk(*stops):
    return (*stops, *_OFF_PATH)


def _go(label, *stops):
    return (Chip(label, 'navigate', trail=_walk(*stops)), Chip(LATER, 'dismiss'))


# Said before Didit opens: many left on its first screen (2026-11-22).
VERIFY_START_TEXT = 'Ten tu documento a mano: toma unos 2 minutos. Toca aquí para empezar.'
_TO_RECEIVE = TrailStop('Home', 'Toca Recibir.', 'home_receive')
_TO_USDT = (_TO_RECEIVE, TrailStop('Receive', 'Toca aquí para ver tu dirección de USDT.', 'advanced_receive'))
_TO_TOP_UP = (_TO_RECEIVE, TrailStop('Receive', 'Toca aquí para crear tu recarga.', 'recharge_now'))


@dataclass(frozen=True)
class Step:
    stage: str
    text: str  # also the fallback when the model doesn't answer
    brief: str = ''  # what the model should say; empty keeps the fixed text
    chips: tuple = ()


# The first conversation where the chat is Inicio (2026-11-22): the person
# meets their assistant and makes it theirs, then says in their own words
# what they want Confío for. What they write is more exact than a chip, and
# the conversation guides them from it; the chips here only answer what
# people ask first ("what is this?"), plus a way out.
OPENING_STEPS = ('opening', 'opening_words')
MEET_MAX_SHOWS = 3

STEPS = {
    'meet': Step(
        'meet', 'Soy tu asistente en Confío. Puedes ponerme un nombre y elegir cómo me veo.',
        brief='Salúdala por su nombre, di que eres su asistente en Confío y que puede ponerte un nombre y elegir '
              'cómo te ves.',
        chips=(Chip('Elegir cómo te ves', 'pet'), Chip('Seguir así', 'skip'))),
    'opening_words': Step(
        'opening', 'Cuéntame con tus palabras: ¿para qué te gustaría usar Confío?',
        brief='Pregúntale para qué le gustaría usar Confío y pídele que te lo cuente con sus palabras.',
        chips=(Chip('¿Qué es Confío?', 'ask'), Chip('¿Qué puedo hacer aquí?', 'ask'),
               Chip('¿Mi dinero está seguro?', 'ask'), Chip('No sé todavía', 'probe', answer='other'))),
    'opening': Step(
        'opening', '¿Para qué te gustaría usar Confío?',
        brief='Salúdala por su nombre, di que eres su asistente y pregúntale para qué le gustaría usar Confío.',
        chips=(*(Chip(label, 'probe', answer=key) for key, label in GUIDE_ANSWERS), Chip(LATER, 'dismiss'))),
    'verify': Step(
        'verify', 'Para recargar, primero necesitas verificar tu identidad.',
        brief='Dile que para recargar primero debe verificar su identidad y pregúntale si empiezan ahora.',
        chips=_go('Sí, empezar',
                  TrailStop('Home', 'Toca Perfil.', 'tab_profile'),
                  TrailStop('Profile', 'Toca Verificación.', 'profile_verification'),
                  TrailStop('Verification', VERIFY_START_TEXT, 'verify_start'))),
    'verifying': Step('verifying', 'Tu verificación sigue en revisión.'),
    'top_up': Step(
        'top_up', 'Ya puedes recargar.',
        brief='Dile que ya puede recargar (en la app se llama {entry}) y que le muestras el camino paso a paso. '
              'Pregúntale si empiezan.',
        chips=_go('Sí, ir a Recargar', *_TO_TOP_UP)),
    'top_up_update': Step('top_up_update', 'Actualiza Confío para poder recargar con Pago Móvil.'),
    'awaiting_payment': Step(
        'awaiting_payment', 'Tu orden de recarga sigue esperando el pago.',
        brief='Dile que su orden de recarga sigue esperando el pago y pregúntale si le muestras dónde verla.',
        chips=_go('Sí, muéstrame', _TO_RECEIVE, TrailStop('Receive', 'Toca aquí para ver tu recarga.', 'recharge_now'))),
    'international_soon': Step(
        'international_waitlist', 'La recarga internacional todavía no está disponible en tu país y no tenemos fecha. '
        'Mientras tanto, puedes recibir USDT desde Binance u otra billetera.',
        chips=_go('Ver cómo recibir USDT', *_TO_USDT)),
    'international': Step(
        'international_top_up', 'Ya puedes recargar desde tu país.',
        chips=_go('Sí, ir a Recargar', *_TO_TOP_UP)),
    'usdt': Step(
        'usdt_only', 'Puedes recibir USDT desde Binance u otra billetera.',
        brief='Dile que puede poner dólares recibiendo USDT desde Binance u otra billetera y pregúntale si le muestras cómo.',
        chips=_go('Ver cómo recibir USDT', *_TO_USDT)),
    'send': Step(
        'first_action', '¿Te muestro cómo enviarle a alguien?',
        brief='Dile que ya tiene dólares en Confío y pregúntale si le muestras cómo enviarle a alguien.',
        chips=_go('Sí, enviar', TrailStop('Home', 'Toca Enviar.', 'home_send'),
                  TrailStop('Send', 'Elige a quién quieres enviarle.'))),
    # Fixed on purpose: no generated sentence may lean towards an investment.
    # The options come from _invest_options, each with its walk to the purchase.
    'invest': Step('first_action', '¿Qué te gustaría comprar? Tú eliges, y el precio puede subir o bajar.'),
    'comprar': Step(
        'first_action', '¿Quieres conocer Comprar?',
        brief='Pregúntale si quiere conocer Comprar, donde vendedores verificados venden productos.',
        chips=_go('Sí, ver Comprar', TrailStop('Home', 'Toca Comprar.', 'tab_comprar'),
                  TrailStop('Comprar', 'Mira lo que venden y elige lo que quieras.'))),
}
# The walk never names an asset: the person picks, the last tap is theirs.
_TO_INVEST = TrailStop('Home', 'Toca Invertir.', 'tab_invest')
_CONFIRM = 'Revisa el monto y el costo. Si estás de acuerdo, confirma.'
INVEST_OPTIONS = {
    'stocks': Chip('Acciones', 'navigate', answer='stocks', trail=_walk(
        _TO_INVEST,
        TrailStop('Invest', 'Toca aquí para ver las acciones.', 'invest_stocks'),
        TrailStop('StocksList', 'Elige la que tú quieras. Yo no te recomiendo ninguna.'),
        TrailStop('StockDetail', 'Si quieres comprarla, toca aquí.', 'asset_buy'),
        TrailStop('BuyStock', _CONFIRM, 'asset_confirm'),
    )),
    'crypto': Chip('Oro y Bitcoin', 'navigate', answer='crypto', trail=_walk(
        _TO_INVEST,
        TrailStop('Invest', 'Elige aquí oro o Bitcoin.', 'invest_crypto'),
        TrailStop('CryptoDetail', 'Si quieres comprarlo, toca aquí.', 'asset_buy'),
        TrailStop('BuyCrypto', _CONFIRM, 'asset_confirm'),
    )),
    'perps': Chip('Futuros', 'navigate', answer='perps', trail=_walk(
        _TO_INVEST,
        TrailStop('Invest', 'Toca aquí para ver los futuros.', 'invest_futures'),
        TrailStop('FuturesMarkets', 'Elige el mercado que tú quieras. Yo no te recomiendo ninguno.'),
        TrailStop('FuturesMarket', 'Largo gana si sube y corto si baja. Con apalancamiento puedes perder tu margen.'),
        TrailStop('FuturesOrder', 'Revisa el margen, el apalancamiento y el costo antes de seguir.', 'asset_confirm'),
    )),
}
COUNTRY_ENTRY_STEPS = {'top_up', 'awaiting_payment'}
# Where the chat is Inicio, a step is done in the chat: its chip says the person's
# words as their message (kind 'ask') and the reply brings the form or the card,
# instead of a pencil walking them through screens. Verification keeps its chip:
# it opens Didit's own flow directly (AssistantGuideCard DIRECT_STOPS).
CHAT_ASKS = {
    'top_up': 'Quiero recargar', 'international': 'Quiero recargar',
    'awaiting_payment': '¿Cómo pago mi recarga pendiente?',
    'international_soon': '¿Cómo recibo USDT?', 'usdt': '¿Cómo recibo USDT?',
    'send': 'Quiero enviarle dinero a alguien', 'comprar': '¿Qué hay en Comprar?',
    'stocks': 'Quiero comprar acciones', 'crypto': 'Quiero comprar oro o Bitcoin', 'perps': 'Quiero ver los futuros',
}
CHAT_BRIEFS = {
    'top_up': ('Dile que ya puede recargar (en la app se llama {entry}) y que lo hacen aquí mismo, en esta '
               'conversación. Pregúntale si empiezan.'),
}


def in_chat_chips(key, chips):
    """The step's chips for the chat that is Inicio: each walk becomes the person's own words."""
    out = []
    for chip in chips:
        said = CHAT_ASKS.get(chip.answer or key) if chip.kind == 'navigate' and chip.trail else None
        out.append(Chip(said, 'ask', answer=chip.answer) if said else chip)
    return tuple(out)
LADDERS = {
    'invest': ('invest', 'send', 'comprar'),
    'comprar': ('comprar', 'send', 'invest'),
    'family': ('send', 'invest', 'comprar'),
    'devaluation': ('invest', 'send', 'comprar'),
    'savings': ('invest', 'send', 'comprar'),
    'pay': ('comprar', 'send', 'invest'),
    'usdt': ('send', 'invest', 'comprar'),
    'other': ('send', 'invest', 'comprar'),
}
# No answer → invest first: funders who stay are the ones who invest, and a send
# step after a first deposit went untouched (Nov 2026: 5 of 7 did nothing).
DEFAULT_LADDER = ('invest', 'send', 'comprar')


# Amounts and promises in words: the digit check can't see these.
_PROMISE = re.compile(r'\b(un|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|veinte|treinta|cincuenta|cien|'
                      r'quinientos|mil|mill[oó]n)\s+(d[oó]lar|boliviano|peso|sol\b|soles|real|reales|bol[ií]var)'
                      r'|\bgratis\b|\bsin (costo|comisi[oó]n)|\bgarantiz|\bm[ií]nimo\b|\bdesde\s+(un|una|solo)\b'
                      r'|\bganar\b|\bganancia|\brendimiento'
                      # The same in Portuguese, for a line written in it.
                      r'|\b(um|uma|dois|duas|tr[eê]s|dez|vinte|cem|mil)\s+(d[oó]lar|reais|real\b)'
                      r'|\bganh|\bgr[aá]tis\b|\bgratuit|\bsem (custo|taxa)|\bgarant|\blucr|\brende\b|\brendiment', re.I)


@dataclass(frozen=True)
class Guide:
    key: str
    stage: str
    text: str
    chips: tuple
    presentation: str = 'bubble'  # full | bubble; the app treats anything else as bubble


# In the conversation home the opening question is asked at most this many
# times: left unanswered twice, it stops holding the real step back.
OPENING_MAX_SHOWS_IN_CONVERSATION = 2


def _resting(row, now, conversation=False):
    """Shown, accepted or refused recently. The opening question is only ever
    optional: once answered or refused it doesn't come back.

    The rests are the same wherever the step is said: once a day at most,
    whether it is a card over the tabs or the assistant's first message in
    the home conversation (said every session it would greet most people
    with the same question at every launch, forever).

    conversation: there the opening question can be answered in words or
    simply left under newer messages, which settles nothing; it is capped by
    how often it was shown so it stops holding the real step back."""
    if row is None:
        return False
    if row.step in OPENING_STEPS and (row.dismissed_at or row.accepted_at):
        return True
    if conversation and row.step in OPENING_STEPS and row.shown_count >= OPENING_MAX_SHOWS_IN_CONVERSATION:
        return True
    return any(moment and now - moment < rest for moment, rest in (
        (row.shown_at, SHOWN_REST), (row.accepted_at, ACCEPTED_REST), (row.dismissed_at, DISMISSED_REST)))


def _rejected_order(user):
    """A Koywe order rejected in the last day, unless a top-up completed since:
    the person may have paid it, so they are asked before being nudged again."""
    from ramps.models import RampTransaction

    top_ups = RampTransaction.objects.filter(actor_user=user, direction='on_ramp')
    order = (top_ups.filter(provider='koywe', status='FAILED', metadata__koywe_status__iexact='REJECTED',
                            updated_at__gte=timezone.now() - REJECTED_REST).order_by('-created_at').first())
    if order is None or top_ups.filter(status='COMPLETED', created_at__gt=order.created_at).exists():
        return None
    return order


def _just_rejected(user):
    return _rejected_order(user) is not None


def rejected_order_note(viewer):
    """For the prompt: "quiero recargar" calls no status tool, so the model
    would offer a second payment without asking about the first."""
    from .engine import next_order_step
    from .prompts import REJECTED_ORDER_NOTE

    try:
        if viewer.is_employee or not getattr(viewer.user, 'pk', None):
            return ''
        order = _rejected_order(viewer.user)
        if order is None:
            return ''
        amount = f' de {order.fiat_amount.normalize():f} {order.fiat_currency}' if order.fiat_amount else ''
        asked = f'{timezone.localtime(order.created_at, getattr(viewer, "tz", None)):%Y-%m-%d %H:%M}'
        return REJECTED_ORDER_NOTE.format(amount=amount, asked=asked, then=next_order_step(order, viewer.user))
    except Exception:  # noqa: BLE001 - unknown is no note, never a broken reply
        logger.warning('Confio Assistant: rejected order state unavailable', exc_info=True)
        return ''


def _unfunded_key(viewer, state, answer):
    from ramps.koywe import on_ramp_paused, on_ramp_rejection_locked
    from ramps.models import RampTransaction
    from .engine import _identity_status, _ve_topup

    if answer == 'usdt':
        return 'usdt'
    route = topup_route(state.country)
    if route == 'international_soon' or route == 'international':
        return route
    # A paused Koywe top-up is replaced by the person's own local account
    # where they have one to open (Colombia: Bre-B); Koywe's own lock on
    # rejected orders does not apply to it.
    local_account = local_account_topup(state.country, viewer)
    if route == 'usdt' or (not local_account and (
            on_ramp_paused(state.country) or on_ramp_rejection_locked(viewer.user))):
        return 'usdt'
    if state.country == 'VE':
        topup = _ve_topup(viewer, state.country)
        if topup is None:
            return 'usdt'
        if topup == 'update':
            return 'top_up_update'
    recent = timezone.now() - timedelta(days=OPEN_ORDER_DAYS)
    orders = RampTransaction.objects.filter(actor_user=viewer.user, direction='on_ramp', created_at__gte=recent)
    # A Koywe order made before the pause cannot be paid now, and its row is
    # hidden on Recibir: with a local account the person is shown that instead.
    if not local_account and _just_rejected(viewer.user):  # a local account is another rail
        return None
    if not local_account and orders.filter(status='PENDING').exists():
        return 'awaiting_payment'
    if state.topup_in_progress:
        return None  # paid, on its way: nothing to teach
    identity = _identity_status(viewer)
    if identity is None:
        return None
    if identity == 'other_country_in_review':
        return 'top_up' if (state.country == 'VE' or local_account) else 'verifying'
    if identity == 'in_review':
        return 'verifying'
    if identity == 'pending':
        return 'verify'  # never finished, or sent back to the person: still has a step
    # Venezuela's top-up takes any verified document, not one from Venezuela;
    # so does a local account (its own rail already said this person may open it).
    if identity == 'other_country' and (state.country == 'VE' or local_account):
        return 'top_up'
    return 'top_up' if identity == 'verified' else 'verify'


def _ladder_done(user, key):
    if key == 'send':
        from users.models_unified import UnifiedTransactionTable
        return UnifiedTransactionTable.objects.filter(
            sender_user=user, sender_business__isnull=True, status='CONFIRMED', deleted_at__isnull=True,
            transaction_type__in=('send', 'payment')).exists()
    if key == 'invest':
        from blockchain.models import PerpPosition, SponsoredBatch
        return (SponsoredBatch.objects.filter(user=user, kind__in=('stock_buy', 'crypto_buy'),
                                              status='confirmed').exists()
                or PerpPosition.objects.filter(user=user, state__in=PERP_OPENED_STATES).exists())
    from marketplace.models import Order
    return Order.objects.filter(buyer=user, status__in=PAID_ORDER_STATUSES).exists()


def _invest_options(viewer, state):
    """What this person may buy, by the same rules the Invertir tab uses."""
    from django.conf import settings

    from cusd_plus import crypto_risk, perps_risk
    from cusd_plus.eligibility import check_stock_buy_eligibility, perps_promotion_blocked
    from cusd_plus.schema import _stock_execution_ready

    meta = viewer.request_meta or {}
    # Buying, not only seeing: the walk ends on the Comprar button.
    stocks = (getattr(settings, 'CUSD_PLUS_STOCKS_ENABLED', False) and _stock_execution_ready()
              and check_stock_buy_eligibility(viewer.user, meta))
    options = ['stocks'] if stocks else []
    if crypto_risk.buy_enabled(viewer.user, meta):
        options.append('crypto')
    # Where Futuros may be used but never promoted, the guide doesn't offer it.
    if perps_risk.open_enabled(viewer.user, meta) and not perps_promotion_blocked(viewer.user):
        options.append('perps')
    return options


def _ladder_usable(viewer, state, key):
    if key == 'invest':
        return bool(_invest_options(viewer, state))
    if key == 'comprar':
        # Comprar is open in every city unless the country is closed.
        from marketplace.checkout import country_is_closed
        return bool(state.country) and not country_is_closed(state.country)
    return True


def _funded_key(viewer, state, rows, answer, now, conversation=False):
    chosen = answer in LADDERS
    for key in LADDERS.get(answer, DEFAULT_LADDER):
        if _ladder_usable(viewer, state, key) and not _ladder_done(viewer.user, key):
            row = rows.get(key)
            if _resting(row, now, conversation):
                return None
            # Nobody chose investing here: after one "Ahora no" has rested, move on for good.
            if not chosen and key == 'invest' and row is not None and row.dismissed_at:
                continue
            return key
    return None


def is_preview_user(user_id):
    return user_id in conf.get('ASSISTANT_GUIDE_PREVIEW_USER_IDS')


def _preview_key(user_id):
    return f'assistant:guide:preview:{user_id}'


def set_preview(user_id, key):
    """Show a test account this step on every app start; None goes back to normal."""
    if not is_preview_user(user_id) or (key is not None and key not in STEPS):
        raise ValueError('Solo cuentas de prueba y pasos conocidos')
    cache.delete(_preview_key(user_id)) if key is None else cache.set(_preview_key(user_id), key, PREVIEW_SECONDS)


def current_key(viewer, request_meta):
    from .models import AssistantGuideStep, ProbeAnswer

    if not conf.get('ASSISTANT_GUIDE_ENABLED') or viewer.user is None or viewer.account_type == 'business':
        return None
    if is_preview_user(viewer.user.pk):
        previewed = cache.get(_preview_key(viewer.user.pk))
        if previewed in STEPS:
            return previewed
        if previewed == PREVIEW_UNFUNDED:
            state = _state(viewer, request_meta)
            answer = ProbeAnswer.objects.filter(user=viewer.user, probe_id=PROBE_ID).values_list(
                'answer', flat=True).first()
            return _unfunded_key(viewer, state, answer)
    state = _state(viewer, request_meta)
    if not state.personal or state.employee:
        return None
    from .prompts import conversation_home

    now = timezone.now()
    rows = {r.step: r for r in AssistantGuideStep.objects.filter(user=viewer.user)}
    answer = ProbeAnswer.objects.filter(user=viewer.user, probe_id=PROBE_ID).values_list('answer', flat=True).first()
    conversation = conversation_home(request_meta)
    if conversation and _meet_due(viewer, rows.get('meet'), now):
        return 'meet'
    if state.funded:
        return _funded_key(viewer, state, rows, answer, now, conversation)
    if not answer:
        if not conversation:
            if not _resting(rows.get('opening'), now, conversation):
                return 'opening'
        # In words there. Someone who already refused the chips is not asked again.
        elif not any(_resting(rows.get(key), now, conversation) for key in OPENING_STEPS):
            return 'opening_words'
    key = _unfunded_key(viewer, state, answer)
    return None if key is None or _resting(rows.get(key), now, conversation) else key


def _meet_due(viewer, row, now):
    """Meeting the assistant, once: until they chose (a name, a look) or said
    no, a few showings at most, and never to someone who already made it theirs."""
    if row is not None and (row.accepted_at or row.dismissed_at or row.shown_count >= MEET_MAX_SHOWS
                            or (row.shown_at and now - row.shown_at < SHOWN_REST)):
        return False
    try:
        from .models import AssistantProfile, Mascot
        profile = AssistantProfile.objects.filter(user=viewer.user).first()
    except Exception:  # noqa: BLE001 - unknown: no step
        logger.warning('Confio Assistant: pet profile unavailable for the guide', exc_info=True)
        return False
    return profile is None or (not profile.mascot_name and profile.mascot == Mascot.CONFI)


def _usable_text(text, fallback):
    text = ' '.join((text or '').split())
    if not text or len(text) > MAX_TEXT_CHARS or '*' in text:
        return None
    # Numbers come from code, and a model's "US$1" here would be a promise.
    allowed = set(re.findall(r'\d+', fallback))
    if set(re.findall(r'\d+', text)) > allowed or _PROMISE.search(text):
        return None
    return text


def _generate(viewer, step, *, conversation, first_name, account_label, country):
    from .engine import (_bo_withdraw, _identity_status, _local_account_topup, _openai_post, _output_text, TurnResult, _ve_send, _ve_topup,
                         allowed_destinations)
    from .models import AssistantTurn
    from .prompts import GUIDE_OPENING_NOTE, build_system_prompt, conversation_home, dex_offered

    local_now = timezone.now().astimezone(viewer.tz)
    system = build_system_prompt(
        first_name=first_name, account_label=account_label, country=country, screen=viewer.screen,
        local_now=f'{local_now:%Y-%m-%d %H:%M} ({viewer.tz})', destinations=allowed_destinations(viewer),
        identity=_identity_status(viewer), ve_topup=_ve_topup(viewer, country),
        ve_send=_ve_send(viewer, country),
        dex=dex_offered(viewer.request_meta),
        conversation=conversation_home(viewer.request_meta),
        local_account_topup=_local_account_topup(viewer, country),
        bo_withdraw=_bo_withdraw(viewer, country),
    ) + GUIDE_OPENING_NOTE
    model = conf.get('CONFIO_ASSISTANT_MODEL')
    data = _openai_post({
        'model': model, 'instructions': system, 'input': step.brief, 'max_output_tokens': 600,
        'reasoning': {'effort': conf.get('CONFIO_ASSISTANT_REASONING_EFFORT')}, 'store': False,
    }, timeout=conf.get('ASSISTANT_GUIDE_MODEL_TIMEOUT_SECONDS'))
    usage = TurnResult(reply='')
    usage.add_usage(data.get('_provider_model') or model, data.get('usage'))
    AssistantTurn.objects.create(
        user=viewer.user, conversation=conversation, screen='guide', models_used=usage.models_used,
        input_tokens=usage.input_tokens, cached_input_tokens=usage.cached_input_tokens,
        output_tokens=usage.output_tokens, cost_usd=usage.cost_usd, google_cost_usd=usage.google_cost_usd)
    return _output_text(data)


def _text(viewer, key, step, **context):
    if not step.brief:
        return step.text
    wording = hashlib.sha256(step.brief.encode()).hexdigest()[:16]
    cache_key = f'assistant:guide:{viewer.user.pk}:{key}:{wording}'
    cached = cache.get(cache_key)
    if cached:
        return cached
    try:
        text = _usable_text(_generate(viewer, step, **context), step.text)
    except Exception:  # noqa: BLE001 - the card never waits on the model
        logger.warning('assistant guide: wording unavailable for %s', key, exc_info=True)
        text = None
    # A miss is only remembered briefly: the next app start can get the real one.
    cache.set(cache_key, text or step.text, TEXT_CACHE_SECONDS if text else FALLBACK_CACHE_SECONDS)
    return text or step.text


def _first_meeting(viewer):
    """The full screen happens once, ever. Stored here, so a reinstall or a new
    phone doesn't repeat it. Test accounts see it every time."""
    from .models import AssistantGuideStep

    if is_preview_user(viewer.user.pk):
        return True
    return not AssistantGuideStep.objects.filter(user=viewer.user, step='opening', shown_count__gt=0).exists()


def _for_country(step, entry):
    chip = step.chips[0]
    top_up = chip.label == 'Sí, ir a Recargar'
    trail = tuple(replace(stop, pointer=entry.pointer, text=entry.pointer_text if top_up else stop.text)
                  if stop.route == 'Receive' else stop for stop in chip.trail)
    return replace(step, brief=step.brief.format(entry=entry.name),
                   chips=(replace(chip, label=entry.chip if top_up else chip.label, trail=trail), *step.chips[1:]))


def current(viewer, request_meta, **context):
    """The step to show now, or None. Any doubt means no guide."""
    key = current_key(viewer, request_meta)
    if key is None:
        return None
    step = STEPS[key]
    presentation = 'bubble'
    from .prompts import conversation_home
    conversation = conversation_home(request_meta)
    if conversation and key in CHAT_BRIEFS:
        step = replace(step, brief=CHAT_BRIEFS[key])
    if key in COUNTRY_ENTRY_STEPS:
        # Only the top-up itself moves to the local account; an order still
        # waiting for payment is a Koywe order and stays where it was made.
        step = _for_country(step, topup_entry(context.get('country'), viewer.user, request_meta,
                                              viewer=viewer if key == 'top_up' else None))
    if key == 'opening':
        state = _state(viewer, request_meta)
        hidden = {job for job in ('invest', 'comprar') if not _ladder_usable(viewer, state, job)}
        chips = tuple(c for c in step.chips if c.answer not in hidden)
        if _first_meeting(viewer):
            presentation = 'full'
        else:
            chips = tuple(replace(c, label=GUIDE_ANSWERS_SHORT.get(c.answer, c.label)) for c in chips)
        step = replace(step, chips=chips)
    if key == 'invest':
        options = _invest_options(viewer, _state(viewer, request_meta))
        step = replace(step, chips=(*(INVEST_OPTIONS[o] for o in options), Chip(LATER, 'dismiss')))
    if conversation:
        step = replace(step, chips=in_chat_chips(key, step.chips))
    if _language(viewer, context.get('country')) == 'pt':
        step = _in_portuguese(step)
        if step.brief:  # the model writes the line; told the language, it has its own cache key
            step = replace(step, brief=step.brief + ' Escríbelo en portugués de Brasil.')
    return Guide(key=key, stage=step.stage, text=_text(viewer, key, step, **context), chips=step.chips,
                 presentation=presentation)


def _language(viewer, country):
    try:
        from .suggestions import person_language
        return person_language(viewer, country)
    except Exception:  # noqa: BLE001 - Spanish, as before
        logger.warning('assistant guide: language unknown', exc_info=True)
        return 'es'


def steering_note(key, country=None, viewer=None, request_meta=None):
    """For a question typed in the card: answer it, then back to this step.
    The key comes from the app, so a promise only reaches where it holds."""
    from .prompts import GUIDE_CONVERSATION_NOTE, GUIDE_STEERING_NOTE, conversation_home

    step = STEPS.get(key)
    if step is None or (key in ('international_soon', 'international') and topup_route(country) != key):
        return ''
    # The key comes from the app and may predate the rejection.
    if (key in ('top_up', 'awaiting_payment') and viewer is not None and getattr(viewer.user, 'pk', None)
            and _just_rejected(viewer.user)):
        return ''
    # The entry this person's guide step itself names (Bre-B, Pago Móvil, QR
    # Bolivia), so the note never contradicts the rails note beside it.
    entry = 'Recargar ahora'
    if viewer is not None and key in COUNTRY_ENTRY_STEPS:
        try:
            entry = topup_entry(country, viewer.user, request_meta or {},
                                viewer=viewer if key == 'top_up' else None).name
        except Exception:  # noqa: BLE001 - the default name, never a broken reply
            logger.warning('Confio Assistant: guide entry unavailable', exc_info=True)
    note = GUIDE_CONVERSATION_NOTE if conversation_home(request_meta) else GUIDE_STEERING_NOTE
    return note.format(step=step.brief.format(entry=entry) if step.brief else step.text)


# Walks on request: anyone, any time, however far along they are. The model only
# picks a key; the route comes from here, and only if this person can use it.
WALKS = {
    'top_up': 'Recargar dinero en su cuenta Confío',
    'usdt': 'Recibir USDT desde Binance u otra billetera',
    'verify': 'Verificar su identidad',
    'send': 'Enviarle dinero a otra persona',
    'withdraw': 'Retirar a su propia cuenta bancaria',
    'pay_qr': 'Pagar con un código QR',
    'share_number': 'Compartir su usuario para que le envíen dinero',
    'invite': 'Invitar a un amigo a Confío (referidos)',
    'stocks': 'Comprar acciones',
    'crypto': 'Comprar oro o Bitcoin',
    'perps': 'Abrir una posición en futuros',
    'comprar': 'Comprar productos en Comprar',
}
_WITHDRAW = (TrailStop('Home', 'Toca Enviar.', 'home_send'),
             TrailStop('Send', 'Toca aquí para retirar a tu cuenta.', 'own_account'))
_PAY_QR = (TrailStop('Home', 'Toca Pagar.', 'tab_pay'), TrailStop('Scan', 'Apunta la cámara al código QR.'))
_SHARE = (_TO_RECEIVE, TrailStop('Receive', 'Toca aquí para compartir tu usuario.', 'username_share'))
_INVITE = (TrailStop('Home', 'Toca Perfil.', 'tab_profile'),
           TrailStop('Profile', 'Toca aquí para invitar a tus amigos por WhatsApp.', 'profile_invite'))


def _invite_on_this_build(request_meta):
    """Perfil's invite button is a pointer anchor only from this build on (2026-11-13:
    a referral question was walked to Recibir instead)."""
    from django.conf import settings

    from users.paid_offers import _version

    floor = _version(getattr(settings, 'ASSISTANT_INVITE_WALK_MIN_APP_VERSION', '5.3.8'))
    version = _version(str((request_meta or {}).get('HTTP_X_CONFIO_VERSION', '') or ''))
    return floor is not None and version is not None and version >= floor


def _can_withdraw(country, request_meta=None):
    from ramps.koywe import get_country_ramp_config, off_ramp_offered

    config = get_country_ramp_config(country) or {}
    return (any(method.get('supports_off_ramp') for method in config.get('methods', []))
            and off_ramp_offered(country, request_meta))


def walks_on_this_build(request_meta):
    from django.conf import settings

    from users.paid_offers import _version

    floor = _version(getattr(settings, 'ASSISTANT_WALKS_MIN_APP_VERSION', '5.3.4'))
    version = _version(str((request_meta or {}).get('HTTP_X_CONFIO_VERSION', '') or ''))
    return floor is not None and version is not None and version >= floor


def walk_trail(viewer, key, request_meta):
    """The steps for this person now, or None if they can't do this. Read when
    the button is tapped, so an old message can't lead somewhere that changed."""
    from ramps.koywe import on_ramp_paused, on_ramp_rejection_locked

    if viewer.user is None or viewer.account_type == 'business' or key not in WALKS:
        return None
    country = (country_of(viewer.user) or '').upper()
    state = _state(viewer, request_meta)
    if key == 'top_up':
        from .engine import _identity_status, _ve_topup

        local_account = local_account_topup(country, viewer)
        if (topup_route(country) != 'local'
                or (not local_account and (on_ramp_paused(country) or on_ramp_rejection_locked(viewer.user)))
                or (country == 'VE' and _ve_topup(viewer, country) != 'live')):
            return None
        # Recargar needs a verified identity: three unverified people were walked
        # to a top-up screen they could not use (2026-11-03). Verification first,
        # with the same rule as the guide's own ladder (_unfunded_key).
        identity = _identity_status(viewer)
        if identity == 'other_country_in_review' and (country == 'VE' or local_account):
            identity = 'other_country'  # this rail takes the document they have
        can_top_up = identity == 'verified' or (identity == 'other_country' and (country == 'VE' or local_account))
        if identity in ('in_review', 'other_country_in_review'):
            return None  # nothing to do but wait
        if identity is not None and not can_top_up:
            return STEPS['verify'].chips[0].trail
        step = _for_country(STEPS['top_up'], topup_entry(country, viewer.user, request_meta, viewer=viewer))
        return step.chips[0].trail
    if key == 'usdt':
        return STEPS['usdt'].chips[0].trail
    if key == 'verify':
        from .engine import _identity_status
        return None if _identity_status(viewer) in ('verified', 'in_review', 'other_country_in_review') else STEPS['verify'].chips[0].trail
    if key == 'send':
        return STEPS['send'].chips[0].trail
    if key == 'withdraw':
        if (country or '').upper() == 'BO':
            from .engine import _bo_withdraw
            if _bo_withdraw(viewer, 'BO') == 'down':  # failing right now: never walk them into it
                return None
        return _walk(*_WITHDRAW) if _can_withdraw(country, request_meta) else None
    if key == 'pay_qr':
        return _walk(*_PAY_QR)
    if key == 'share_number':
        return _walk(*_SHARE)
    if key == 'invite':
        return _walk(*_INVITE) if _invite_on_this_build(request_meta) else None
    if key == 'comprar':
        return STEPS['comprar'].chips[0].trail if _ladder_usable(viewer, state, 'comprar') else None
    return INVEST_OPTIONS[key].trail if key in _invest_options(viewer, state) else None


def prune_guide_events(cutoff):
    """Runs with the nightly funnel rollup, on the same 90-day retention."""
    from .models import AssistantGuideEvent

    deleted, _ = AssistantGuideEvent.objects.filter(created_at__lt=cutoff).delete()
    return deleted


def record_event(viewer, key, event, *, answer=None, funded=False, detail=''):
    from .models import AssistantGuideEvent, AssistantGuideStep

    requested = key.startswith(WALK_PREFIX) and key[len(WALK_PREFIX):] in WALKS
    if (key not in STEPS and not requested) or event not in EVENTS:
        raise ValueError('Evento no válido')
    if event == 'reason' and (key != 'top_up' or detail not in TOP_UP_DECLINE_REASONS):
        raise ValueError('Evento no válido')
    now = timezone.now()
    today = AssistantGuideEvent.objects.filter(user=viewer.user, created_at__gte=now - timedelta(days=1)).count()
    if today >= MAX_EVENTS_PER_DAY:
        return
    AssistantGuideEvent.objects.create(user=viewer.user, step=key, stage='requested' if requested else STEPS[key].stage,
                                       event=event,
                                       detail=(detail or '')[:40],
                                       country=(country_of(viewer.user) or '')[:2].upper())
    if requested or event == 'reason':
        # Asked for by the person, or a why after a close: the guide's own steps don't rest for it.
        return
    row, _ = AssistantGuideStep.objects.get_or_create(user=viewer.user, step=key)
    if event == 'shown':
        # Capped at the column's ceiling: a counter must never fail the write.
        AssistantGuideStep.objects.filter(pk=row.pk).update(
            shown_count=Least(F('shown_count') + 1, 32767), shown_at=now)
    elif event == 'dismissed':
        AssistantGuideStep.objects.filter(pk=row.pk).update(dismissed_at=now)
    elif event == 'accepted':
        AssistantGuideStep.objects.filter(pk=row.pk).update(accepted_at=now)
        if key in OPENING_STEPS and answer:
            record_probe_answer(viewer.user, PROBE_ID, answer, funded=funded)
            # A test account walks on from the first meeting as a new person
            # would: its real identity decides, only its money is ignored.
            if is_preview_user(viewer.user.pk) and cache.get(_preview_key(viewer.user.pk)) == 'opening':
                cache.set(_preview_key(viewer.user.pk), PREVIEW_UNFUNDED, PREVIEW_SECONDS)
