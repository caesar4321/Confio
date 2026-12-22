"""A bank withdrawal made in the chat: the form left under an answer.

The person writes how many dollars, picks one of their own saved accounts
(or adds it there), sees what arrives and confirms with Confío Face. The
phone runs the same code as the withdrawal screen
(apps/src/services/placeWithdrawal) and the server enforces every check
again (ramps.schema.CreateRampOrder). The assistant writes no amount and no
account: it only leaves the form (here.FORMS['withdraw']).

One form, one withdrawal: once this person has a withdrawal created after
the form's message, that order is what the message shows, never the form
again. Read from the orders themselves, so it holds when the phone lost the
answer or the app was closed right after creating it.
"""
import logging
from datetime import timedelta

logger = logging.getLogger(__name__)

FORM = 'withdraw'
# Builds that draw the form say so (apps/src/services/mobileClientHeaders).
HEADER = 'HTTP_X_CONFIO_WITHDRAW_FORM'
CARD_HOURS = 24


def offered(viewer) -> bool:
    """Where the form can be drawn and "Retirar a tu banco" is this person's
    way out: their own personal account, a country whose bank withdrawal
    goes through Koywe, working now and not replaced by another rail."""
    from .prompts import conversation_home

    meta = viewer.request_meta or {}
    if (not conversation_home(meta) or meta.get(HEADER) != '1' or getattr(viewer, 'user', None) is None
            or viewer.account_type != 'personal' or viewer.is_employee):
        return False
    try:
        from ramps.bolivia_qr import koywe_replaced
        from ramps.koywe import get_country_ramp_config, off_ramp_offered
        from ramps.rail_country import primary_rail_country

        # The country the withdrawal screen opens on (apps/src/hooks/useRampCountry).
        country = (primary_rail_country(viewer.user) or '').upper()
        config = get_country_ramp_config(country) or {}
        if not any(method.get('supports_off_ramp') for method in config.get('methods') or []):
            return False
        if not off_ramp_offered(country, meta):
            return False
        if country == 'BO':
            from .engine import _bo_withdraw
            return _bo_withdraw(viewer, 'BO') == 'live' and not koywe_replaced(viewer.user, meta).get('withdraw')
        return True
    except Exception:  # noqa: BLE001 - no form is always safe
        logger.warning('assistant: withdrawal form check failed', exc_info=True)
        return False


def _form_message(user, message_id):
    from inbox.models import SupportMessage

    try:
        message = SupportMessage.objects.filter(pk=int(message_id), conversation__user=user).first()
    except (TypeError, ValueError):
        return None
    if message is None or message.sender_type == 'USER':
        return None
    actions = (message.metadata or {}).get('actions') or []
    return message if any(isinstance(a, dict) and a.get('type') == 'form' and a.get('target') == FORM
                          for a in actions) else None


def card(user, message_id):
    """(state, order) for the form of this message: 'order' with what the
    card shows, 'creating' (reserved, the provider has not answered or never
    did: ramps.schema's guard refuses another meanwhile), 'none' (the form is
    live), 'expired' or 'gone'."""
    from django.utils import timezone

    from ramps.models import RampTransaction

    message = _form_message(user, message_id)
    if message is None:
        return 'gone', None
    row = RampTransaction.objects.filter(
        provider='koywe', direction='off_ramp', actor_user=user, actor_business__isnull=True,
        created_at__gte=message.created_at,
    ).order_by('created_at').first()
    if row is not None and not row.provider_order_id:
        return 'creating', None
    if row is not None:
        metadata = row.metadata or {}
        return 'order', {
            'order_id': row.provider_order_id, 'country_code': row.country_code, 'fiat_currency': row.fiat_currency,
            'fiat_amount': None if row.fiat_amount is None else f'{row.fiat_amount.normalize():f}',
            'payment_method_code': metadata.get('payment_method_code') or '',
            'payment_method_display': metadata.get('payment_method_display') or '',
        }
    if timezone.now() - message.created_at > timedelta(hours=CARD_HOURS):
        return 'expired', None
    return 'none', None
