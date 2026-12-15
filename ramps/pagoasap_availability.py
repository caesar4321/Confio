"""Pago ASAP payout availability: which destination banks and channels are down.

Pago ASAP posts (same signed webhook as payments) when a payout channel
(`pago_movil` | `direct_transfer`) or a destination bank on a channel stops
taking payouts, and when it comes back:

  payout_bank_unavailable | payout_bank_available        (payload.bank.code)
  payout_channel_unavailable | payout_channel_available  (no bank)

Each event names when the state began (`unavailableSince` / `availableSince`);
arrival order is not guaranteed, so the state of a channel or bank is its
event with the latest such time. Test sends (`test: true`) never count.

The state is read from the stored RampWebhookEvent rows (no table of its own).
A payout to a bank that is down is held without spending its automatic
retries (ve_send._claim_payout); on recovery the held sends are tried at once.
A hold never outlives HOLD_MAX from the outage's start: a missed "available"
webhook can only delay a send, never strand it (it is then dispatched, and a
failure goes through the usual retries to ops).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ramps.models import RampWebhookEvent

logger = logging.getLogger(__name__)

PROVIDER = 'pagoasap'
BANK_DOWN, BANK_UP = 'payout_bank_unavailable', 'payout_bank_available'
CHANNEL_DOWN, CHANNEL_UP = 'payout_channel_unavailable', 'payout_channel_available'
EVENTS = (BANK_DOWN, BANK_UP, CHANNEL_DOWN, CHANNEL_UP)
DOWN_EVENTS = (BANK_DOWN, CHANNEL_DOWN)
# The channel our sends use (POST /payments/pago-movil).
PAGO_MOVIL = 'pago_movil'
HOLD_MAX = timedelta(hours=6)
CHANNEL_NAMES = {'pago_movil': 'Pago Móvil', 'direct_transfer': 'Transferencia'}


@dataclass(frozen=True)
class Change:
    """One availability event, as read from its stored row."""
    event: str
    payment_type: str
    bank: str           # '' for a channel event
    bank_name: str
    since: datetime
    event_id: str

    @property
    def down(self) -> bool:
        return self.event in DOWN_EVENTS

    @property
    def key(self) -> tuple[str, str]:
        return (self.payment_type, self.bank)


def parse(event_type: str, body: dict) -> Change | None:
    """The event's change, or None for a test send or anything malformed."""
    if event_type not in EVENTS or not isinstance(body, dict) or body.get('test') is True:
        return None
    payload = body.get('payload')
    if not isinstance(payload, dict) or payload.get('test') is True:
        return None
    payment_type = str(payload.get('paymentType') or '').strip().lower()
    since = parse_datetime(str(payload.get('unavailableSince' if event_type in DOWN_EVENTS else 'availableSince')
                               or ''))
    if not payment_type or since is None:
        return None
    if timezone.is_naive(since):
        since = timezone.make_aware(since, dt_timezone.utc)
    bank, bank_name = '', ''
    if event_type in (BANK_DOWN, BANK_UP):
        info = payload.get('bank') if isinstance(payload.get('bank'), dict) else {}
        bank = str(info.get('code') or '').strip()
        bank_name = str(info.get('name') or '').strip()[:80]
        if not (len(bank) == 4 and bank.isdigit()):
            return None
    return Change(event=event_type, payment_type=payment_type, bank=bank, bank_name=bank_name, since=since,
                  event_id=str(payload.get('id') or '')[:80])


def _changes():
    for row in RampWebhookEvent.objects.filter(provider=PROVIDER, event_type__in=EVENTS).only(
            'event_type', 'payload'):
        change = parse(row.event_type, row.payload)
        if change is not None:
            yield change


def current() -> dict[tuple[str, str], Change]:
    """The latest change of every channel (bank '') and bank."""
    latest: dict[tuple[str, str], Change] = {}
    for change in _changes():
        known = latest.get(change.key)
        if known is None or change.since > known.since:
            latest[change.key] = change
    return latest


def down(bank_code: str, payment_type: str = PAGO_MOVIL, *, now: datetime | None = None) -> Change | None:
    """The outage holding a payout on `payment_type` to `bank_code`, if any:
    the channel's or the bank's latest change, when it is "down" and began
    less than HOLD_MAX ago."""
    now = now or timezone.now()
    state = current()
    for key in ((payment_type, ''), (payment_type, str(bank_code or ''))):
        change = state.get(key)
        if change is not None and change.down and change.since > now - HOLD_MAX:
            return change
    return None


def describe(change: Change) -> str:
    channel = CHANNEL_NAMES.get(change.payment_type, change.payment_type)
    if not change.bank:
        return f'{channel} (todos los bancos)'
    return f'{channel} a {change.bank_name or "banco"} ({change.bank})'


def handle(event_pk: int) -> str:
    """A stored availability event: if it is the newest for its channel or
    bank and changes that state, alert ops; on recovery, retry held sends now."""
    row = RampWebhookEvent.objects.filter(pk=event_pk, provider=PROVIDER).first()
    change = parse(row.event_type, row.payload) if row is not None else None
    if change is None:
        return 'ignored'
    if change.event_id and change.event_id in _earlier_ids(row):
        return 'duplicate'          # Pago ASAP's manual resend keeps the id
    before = None
    for other in _changes():
        if other.key != change.key or other == change:
            continue
        if other.since > change.since:
            return 'stale'          # an older event arriving late: never undoes a newer one
        if before is None or other.since > before.since:
            before = other
    if before is not None and before.down == change.down:
        return 'unchanged'
    if before is None and not change.down:
        # Nothing known to be down: only the held sends (if any) move.
        return f'up:{resume(change)}'
    when = change.since.astimezone(dt_timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    if change.down:
        _alert(f'🔴 Pago ASAP: pagos por {describe(change)} no disponibles desde {when}. '
               f'Los envíos a ese destino esperan (hasta {int(HOLD_MAX.total_seconds() // 3600)} h).', change)
        return 'down'
    resumed = resume(change)
    _alert(f'🟢 Pago ASAP: pagos por {describe(change)} disponibles de nuevo desde {when}. '
           f'Envíos reanudados: {resumed}.', change)
    return f'up:{resumed}'


def _earlier_ids(row) -> set[str]:
    """Ids of the real (non-test) events of this type stored before `row`."""
    ids = set()
    for other in RampWebhookEvent.objects.filter(provider=PROVIDER, event_type=row.event_type,
                                                 pk__lt=row.pk).only('event_type', 'payload'):
        parsed = parse(other.event_type, other.payload)
        if parsed is not None and parsed.event_id:
            ids.add(parsed.event_id)
    return ids


def resume(change: Change) -> int:
    """Held sends to the recovered channel or bank: their pause is cleared and
    each is synced now (the claim checks the state again under its lock)."""
    from ramps import ve_send
    from ramps.tasks import sync_ve_pagomovil_order
    if change.payment_type != PAGO_MOVIL:
        return 0
    rows = ve_send._sends().filter(provider=PROVIDER, status='PROCESSING',
                                   **{f'metadata__{ve_send.SECTION}__phase': 'settled'})
    if change.bank:
        rows = rows.filter(**{f'metadata__{ve_send.SECTION}__beneficiary__bank_code': change.bank})
    resumed = 0
    for pk in rows.values_list('pk', flat=True):
        updated = ve_send._update(pk, require=lambda c: c.status == 'PROCESSING' and ve_send._phase(c) == 'settled',
                                  payout_retry_after=None)
        if updated is None:
            continue
        resumed += 1
        try:
            sync_ve_pagomovil_order.delay(pk)
        except Exception:  # noqa: BLE001 - the poller syncs it within a minute
            logger.warning('Pago ASAP resume enqueue failed for %s', pk, exc_info=True)
    return resumed


def _alert(text: str, change: Change) -> None:
    try:
        from config.ops_alerts import send_ops_alert
        send_ops_alert(text, dedupe_key=f'pagoasap:availability:{change.event}:{change.key}:{change.since.isoformat()}',
                       dedupe_seconds=86400)
    except Exception:  # noqa: BLE001 - the state is stored either way
        logger.exception('Pago ASAP availability alert failed')
