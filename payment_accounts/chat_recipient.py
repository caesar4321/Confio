"""Exact key transfers. A chat answer can request a quote, never authorize payment."""
import re
from contextvars import ContextVar
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.utils import timezone

CURRENCIES = {'mx_clabe': 'MXN', 'br_pix': 'BRL'}
_review = ContextVar('local_transfer_review', default=None)


def enabled(rail):
    from . import intent_rails, payment_intents
    return (rail in CURRENCIES and getattr(settings, 'FIO_LOCAL_KEYS', False)
            and not getattr(settings, 'INFINIA_ACCOUNT_VALIDATION_ENABLED', False)
            and 'unverified' in payment_intents.allowed_levels()
            and intent_rails.provider_for(rail) == intent_rails.JOURNEY_PROVIDER)


def valid_key(rail, key):
    from . import local_money, payment_intents
    if not key or not key.isascii() or len(key) > 77:
        return False
    if rail == 'mx_clabe':
        return len(set(key)) > 1 and local_money.clabe_valid(key)
    if rail != 'br_pix':
        return False
    if key.isdigit():
        return payment_intents._cpf_ok(key) or payment_intents._cnpj_ok(key)
    if '@' in key:
        try:
            validate_email(key)
        except ValidationError:
            return False
        return bool(re.fullmatch(r'[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+\.[A-Za-z]{2,}', key))
    return bool(re.fullmatch(r'\+55[1-9]{2}(?:9[0-9]{8}|[2-5][0-9]{7})', key)
                or re.fullmatch(r'[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}', key))


def prepare(viewer, request):
    from . import payment_intents as intents
    rail, key, amount = (request.get(k) for k in ('method_id', 'value', 'amount_local'))
    if (set(request) != {'method_id', 'value', 'amount_local'} or not enabled(rail)
            or not valid_key(rail, key) or not re.fullmatch(r'[0-9]{1,9}\.[0-9]{2}', amount or '')):
        raise intents._refuse('payee_level')
    handle = _review.set((viewer.account.pk, viewer.user.pk, rail, key, Decimal(amount)))
    try:
        return intents.prepare(viewer.account, viewer.user, created_by='assistant', source='owner_words',
                               request={**request, 'meta': viewer.request_meta}, retire_earlier=False)
    finally:
        _review.reset(handle)


def identity(card):
    return (card.confio_account_id, card.user_id, card.rail_method_id, card.payee_account, card.amount_local)


def guard(card):
    """Inside prepare's atomic block. Only an explicit review or its unchanged re-quote."""
    from . import payment_intents as intents, intent_rails
    rail = card.rail_method_id
    reviewed = _review.get()
    restricted = card.payee_level == 'unverified' and getattr(settings, 'FIO_RESTRICT_UNVERIFIED', True)
    local = rail in CURRENCIES and card.created_by == 'assistant' and card.source == 'owner_words'
    if not (restricted or reviewed or (local and card.supersedes_id and card.params.get('exact_local'))):
        return
    prior = card.supersedes
    if (not enabled(rail) or card.created_by != 'assistant' or card.source != 'owner_words'
            or card.provider != intent_rails.JOURNEY_PROVIDER or card.family != 'local_transfer'
            or not card.amount_exact or card.currency != CURRENCIES[rail]
            or card.minimum_local != card.amount_local or card.params != {'exact_local': str(card.amount_local)}
            or not valid_key(rail, card.payee_account)
            or identity(card) != (identity(prior) if prior else reviewed)
            or (prior and (prior.source != 'owner_words' or prior.created_by != 'assistant'
                           or prior.payee_level != card.payee_level or prior.params != card.params))):
        raise intents._refuse('payee_level')
    owner = card.confio_account
    type(owner).objects.select_for_update().get(pk=owner.pk)
    now = timezone.now()
    others = type(card).objects.filter(confio_account=owner, rail_method_id=rail,
                                       payee_account__iexact=card.payee_account, amount_local=card.amount_local)
    if prior:
        others = others.exclude(pk=prior.pk)
    conflict = intents._refuse('in_progress', 'Ya hay un envío igual. Revisa su estado antes de repetirlo.')
    if others.filter(state='quoted', expires_at__gt=now).exists():
        raise conflict
    # The quote's age says nothing about a rail still processing a transfer.
    for other in others.filter(state__in=['submitted', 'awaiting_signature']).select_related('bridge'):
        state, journey = intents.status(other)
        if state in ('expired', 'failed', 'refunded'):
            continue
        if state == 'paid' and journey and journey.updated_at < now - timedelta(minutes=15):
            continue
        raise conflict
