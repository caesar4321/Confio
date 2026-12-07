"""
Business logic for syncing referral rewards with the Algorand vault.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Optional
from urllib.parse import quote

from django.db import transaction
from django.utils import timezone

from achievements.models import ReferralRewardEvent, UserReferral
from achievements.referral_security import get_duplicate_referral_reward_error
from blockchain.rewards_service import ConfioRewardsService
from django.conf import settings
from notifications.models import NotificationType as NotificationTypeChoices
from notifications.utils import create_notification
from users.models import Account

DEFAULT_EVENT_REWARD_CONFIG: Dict[str, Dict[str, Any]] = {
    # Event slug -> configuration:
    #   threshold: minimum fiat/token amount (Decimal, optional)
    #   referee_confio: CONFIO tokens to award the referred user (Decimal)
    #   referrer_confio: CONFIO tokens to award the referrer (Decimal)
    #   reward_cusd: cUSD notion used for vault accounting (Decimal, optional)
    # The scheme is a DEPOSIT: the invited friend puts money in, and both sides
    # earn. A deposit used to record a checkpoint and nothing else — the reward
    # only landed if a to_savings conversion followed — so a user who deposited
    # US$20 and left it as USDC earned nothing while the app told them the bonus
    # was theirs. The deposit now carries the reward itself.
    #
    # The conversion keeps its own reward for money that arrives that way
    # without a tracked deposit. Both cannot pay twice: sync returns early once
    # the referral is 'eligible'.
    "top_up": {
        "threshold": Decimal("19"),
        "reward_cusd": Decimal("5"),
        # Referrer reward mirrors the referee's CONFIO
        "referrer_confio": None,
    },
    "conversion_usdc_to_cusd": {
        "threshold": Decimal("19"),
        "reward_cusd": Decimal("5"),
        "referrer_confio": None,
    },
    # "send": {
    #     "reward_cusd": Decimal("5"),
    #     # Mirror referee allocation for referrer so both earn the same $ value
    #     "referrer_confio": None,
    #     "notification_type": NotificationTypeChoices.REFERRAL_FIRST_TRANSACTION,
    # },
    # "payment": {
    #     "reward_cusd": Decimal("5"),
    #     "referrer_confio": None,
    # },
    # "p2p_trade": {
    #     "reward_cusd": Decimal("5"),
    #     "referrer_confio": None,
    # },
}

MICRO_MULTIPLIER = Decimal("1000000")
logger = logging.getLogger(__name__)

TOP_UP_CHECKPOINT_KEY = "top_up_checkpoint"

EVENT_NOTIFICATION_TEMPLATES: Dict[str, Dict[str, Dict[str, str]]] = {
    "top_up": {
        "notification_type": NotificationTypeChoices.REFERRAL_EVENT_TOP_UP,
        # No referee entry on purpose: the deposit now PAYS, and
        # notify_reward_ready already tells them they earned it. Leaving the old
        # "haz tu primera conversión para ganar tus CONFIO" line here sent two
        # contradictory notifications for one event — one saying the bonus was
        # still pending an action, the other saying it had landed.
        "referrer": {
            "title": "Tu referido recargó su billetera",
            "message": "¡Listo! Ambos ganaron US$5 en $CONFIO por su primera recarga.",
        },
    },
    "conversion_usdc_to_cusd": {
        "notification_type": NotificationTypeChoices.REFERRAL_EVENT_CONVERSION,
        "referee": {
            "title": "Conversión lista ✅",
            "message": "Tu saldo ya está en cUSD. Comparte tu enlace e invita a otro amigo para seguir ganando CONFIO.",
        },
        "referrer": {
            "title": "Tu amigo convirtió a cUSD",
            "message": "Tus CONFIO de recompensa están listos. Invita a otro contacto y repite la fórmula.",
        },
    },
    "send": {
        "notification_type": NotificationTypeChoices.REFERRAL_EVENT_SEND,
        "referee": {
            "title": "Primer envío completado",
            "message": "Demostraste que puedes enviar dinero gratis. Invita a un amigo y gana CONFIO juntos.",
        },
        "referrer": {
            "title": "Tu referido ya envió su primer pago",
            "message": "Comparte tu enlace otra vez y sigue sumando recompensas.",
        },
    },
    "payment": {
        "notification_type": NotificationTypeChoices.REFERRAL_EVENT_PAYMENT,
        "referee": {
            "title": "Pagaste con Confío",
            "message": "Tu compra quedó registrada. Cuenta tu experiencia e invita a otro amigo.",
        },
        "referrer": {
            "title": "Tu referido pagó con Confío",
            "message": "Tus CONFIO están en camino. Comparte el enlace con otro contacto.",
        },
    },
    "p2p_trade": {
        "notification_type": NotificationTypeChoices.REFERRAL_EVENT_P2P_TRADE,
        "referee": {
            "title": "Primer trade P2P completado",
            "message": "Ya dominas el intercambio. Invita a otro amigo para ganar más CONFIO.",
        },
        "referrer": {
            "title": "Tu referido cerró su primer trade",
            "message": "Tus recompensas están reservadas. Sigue invitando para multiplicarlas.",
        },
    },
}


@dataclass
class EventContext:
    """Input payload describing the qualifying event."""

    event: str
    amount: Optional[Decimal] = None
    metadata: Optional[Dict[str, Any]] = None


def to_micro(amount: Decimal, decimals: int = 6) -> int:
    """Convert a token amount (Decimal) into base units. Defaults to 6dp
    (Algorand micro); pass decimals=18 for BSC wei."""
    scale = MICRO_MULTIPLIER if decimals == 6 else Decimal(10) ** decimals
    return int((Decimal(amount) * scale).to_integral_value())


def get_primary_algorand_address(user) -> Optional[str]:
    """Return the personal Algorand address for the given user."""
    account = (
        Account.objects.filter(
            user=user,
            account_type="personal",
            account_index=0,
            deleted_at__isnull=True,
        )
        .order_by("id")
        .first()
    )
    return account.algorand_address if account else None


def get_primary_bsc_address(user) -> Optional[str]:
    """Return the personal BSC address for the given user (client-registered
    on app entry; may be absent until the user opens a post-EVM build)."""
    account = (
        Account.objects.filter(
            user=user,
            account_type="personal",
            account_index=0,
            deleted_at__isnull=True,
        )
        .order_by("id")
        .first()
    )
    addr = (getattr(account, "bsc_address", None) or "") if account else ""
    return addr or None


def _get_referred_user_referral(user) -> Optional[UserReferral]:
    return (
        UserReferral.objects.filter(
            referred_user=user,
            deleted_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )


def _user_label(user) -> str:
    if not user:
        return "tu amigo"
    for attr in [user.first_name, user.username, user.email, getattr(user, 'phone_number', None)]:
        if attr:
            return attr
    return f"usuario {user.id}"


def _mark_top_up_checkpoint(referral: UserReferral, event: ReferralRewardEvent, event_ctx: EventContext) -> None:
    """Persist that the referred user completed the minimum top-up."""
    metadata = event.metadata or {}
    metadata.update(event_ctx.metadata or {})
    metadata["checkpoint"] = "top_up_recorded"
    event.metadata = metadata
    event.reward_status = "skipped"
    event.error = "Recarga registrada; esperando conversión a cUSD."
    event.save(update_fields=["metadata", "reward_status", "error", "updated_at"])

    referral_meta = referral.reward_metadata or {}
    referral_meta[TOP_UP_CHECKPOINT_KEY] = {
        "amount": str(event_ctx.amount or Decimal("0")),
        "recorded_at": timezone.now().isoformat(),
        "transaction_reference": (event_ctx.metadata or {}).get("transaction_hash"),
    }
    referral.reward_metadata = referral_meta
    referral.save(update_fields=["reward_metadata", "updated_at"])
    notify_referral_stage(referral, event_ctx)


def _has_top_up_checkpoint(referral: UserReferral) -> bool:
    """Return True if the referral has already met the top-up prerequisite."""
    checkpoint = (referral.reward_metadata or {}).get(TOP_UP_CHECKPOINT_KEY)
    return bool(checkpoint and checkpoint.get("recorded_at"))


def notify_referral_stage(referral: UserReferral, event_ctx: EventContext) -> None:
    """Send stage-specific notifications for both referee and referrer."""
    template = EVENT_NOTIFICATION_TEMPLATES.get(event_ctx.event)
    if not template:
        return

    transaction.on_commit(
        lambda: _notify_referral_stage(referral, event_ctx, template),
        robust=True,
    )


def _notify_referral_stage(
    referral: UserReferral,
    event_ctx: EventContext,
    template: Dict[str, Any],
) -> None:
    """Create stage notifications only after the surrounding write commits."""

    referral_id = referral.id
    friend_name = _user_label(referral.referred_user)

    def _action_url(role: str) -> str:
        return (
            f"confio://referrals/event-detail?"
            f"event={quote(event_ctx.event)}&"
            f"referral_id={referral_id}&"
            f"role={role}"
        )

    referee_template = template.get("referee")
    if referral.referred_user and referee_template:
        create_notification(
            user=referral.referred_user,
            notification_type=template["notification_type"],
            title=referee_template["title"],
            message=referee_template["message"],
            data={
                "event": event_ctx.event,
                "referral_id": referral_id,
                "role": "referee",
                "friend_name": friend_name,
            },
            action_url=_action_url("referee"),
        )

    referrer_template = template.get("referrer")
    if referral.referrer_user and referrer_template:
        create_notification(
            user=referral.referrer_user,
            notification_type=template["notification_type"],
            title=referrer_template["title"],
            message=referrer_template["message"],
            data={
                "event": event_ctx.event,
                "referral_id": referral_id,
                "role": "referrer",
                "friend_name": friend_name,
            },
            action_url=_action_url("referrer"),
        )


def notify_referral_joined(referral: UserReferral) -> None:
    """Notify referrer and referee that the link is active."""
    transaction.on_commit(lambda: _notify_referral_joined(referral), robust=True)


def _notify_referral_joined(referral: UserReferral) -> None:
    """Create joined notifications only after the referral commits."""
    from cusd_plus.fee_referral import confio_bonus_ended, enabled as commission_enabled
    if commission_enabled():
        _notify_commission_referral_joined(referral)
        return
    if confio_bonus_ended():
        # Neither the US$5 bonus nor the commission runs (decision 46): the
        # referrer only hears that their friend joined; no reward is named.
        _notify_plain_referral_joined(referral)
        return
    referred_name = _user_label(referral.referred_user)
    if referral.referrer_user:
        create_notification(
            user=referral.referrer_user,
            notification_type=NotificationTypeChoices.REFERRAL_FRIEND_JOINED,
            title="Tu referido ya está en Confío",
            message=f"{referred_name} se registró con tu invitación. Ayúdale a completar su primera transacción para que ambos ganen las recompensas.",
            data={
                'referral_id': referral.id,
                'referred_user_id': referral.referred_user_id,
            },
            action_url=f"confio://referrals/friend-joined?referral_id={referral.id}&friend_name={quote(referred_name)}",
        )

    if referral.referred_user:
        create_notification(
            user=referral.referred_user,
            notification_type=NotificationTypeChoices.REFERRAL_ACTION_REMINDER,
            title="¡Tienes US$5 en $CONFIO por ganar!",
            message="Completa tu primera transacción y los US$5 en $CONFIO quedan guardados en tu cuenta.",
            data={
                'referral_id': referral.id,
                'referrer_user_id': referral.referrer_user_id,
            },
            action_url=f"confio://referrals/action?step=pending&referral_id={referral.id}",
        )


def _notify_plain_referral_joined(referral: UserReferral) -> None:
    friend = referral.referred_user
    if not referral.referrer_user:
        return
    handle = f"@{friend.username}" if friend and friend.username else "Tu amigo"
    create_notification(
        user=referral.referrer_user,
        notification_type=NotificationTypeChoices.REFERRAL_FRIEND_JOINED,
        title="Tu invitado ya está en Confío",
        message=f"{handle} se registró con tu invitación.",
        data={'referral_id': referral.id, 'referred_user_id': referral.referred_user_id},
        action_url="confio://achievements",
    )


def _notify_commission_referral_joined(referral: UserReferral) -> None:
    """Once the fee-referral commission replaced the US$5 bonus: the
    referrer learns what starts their commission (both verified), and the
    friend learns, up front, what their inviter can and cannot see."""
    from cusd_plus.fee_referral import commission_share_percent

    share = commission_share_percent()
    friend = referral.referred_user
    handle = f"@{friend.username}" if friend and friend.username else "Tu amigo"
    if referral.referrer_user:
        create_notification(
            user=referral.referrer_user,
            notification_type=NotificationTypeChoices.REFERRAL_FRIEND_JOINED,
            title="Tu invitado ya está en Confío",
            message=(f"{handle} se registró con tu invitación. Cuando ambos verifiquen su identidad, "
                     f"recibes el {share} de la comisión de sus operaciones, al instante."),
            data={'referral_id': referral.id, 'referred_user_id': referral.referred_user_id},
            action_url="confio://achievements",
        )
    if friend:
        create_notification(
            user=friend,
            notification_type=NotificationTypeChoices.REFERRAL_ACTION_REMINDER,
            title="Te uniste por invitación",
            message=("Quien te invitó recibe parte de la comisión de Confío cuando recargas, retiras, inviertes o envías fuera de Confío, también desde tus negocios. A ti no te cuesta nada extra. En la app ve tu @usuario, si verificaste tu identidad y cuánto gana con cada comisión y cuándo, de lo que puede deducir el monto y el momento de tus operaciones; no le mostramos qué operación haces."),
            data={'referral_id': referral.id, 'referrer_user_id': referral.referrer_user_id},
            action_url="confio://achievements",
        )


def notify_reward_ready(referral: UserReferral, referee_confio: Decimal) -> None:
    """Let the referred user know they earned their CONFIO.

    The bonus is recorded in their account, not paid out: nothing moves until
    $CONFIO launches, so this must not promise a withdrawal they can't make.
    """
    if not referral.referred_user or referee_confio <= Decimal("0"):
        return

    transaction.on_commit(
        lambda: _notify_reward_ready(referral, referee_confio),
        robust=True,
    )


def _notify_reward_ready(referral: UserReferral, referee_confio: Decimal) -> None:
    """Create the earned notification only after reward state commits."""

    from users.number_format import format_amount

    amount_str = f"{referee_confio:.2f}"
    friend_name = _user_label(referral.referrer_user) if referral.referrer_user else ""
    create_notification(
        user=referral.referred_user,
        notification_type=NotificationTypeChoices.REFERRAL_REWARD_READY,
        title="¡Ganaste tus $CONFIO!",
        message=f"Ganaste {format_amount(referee_confio, referral.referred_user)} $CONFIO de tu bono por referidos. Ya están guardados en tu cuenta.",
        data={
            "referral_id": referral.id,
            "amount": amount_str,
            "friend_name": friend_name,
        },
        action_url="confio://referrals/reward-claim",
    )


def _locate_referral_for_user(user):
    """The referral whose reward THIS user's activity can trigger.

    Only their own referral-as-referee counts. The reward is bought by the
    invited friend's deposit, so the qualifying event has to be theirs.

    There used to be a fallback here: if the user wasn't anyone's referee, it
    took the newest referral where they were the REFERRER and treated their
    activity as the trigger. That paid both sides off the inviter's own money —
    invite a fresh account, deposit and convert US$19 yourself, and both legs
    became eligible while the invited friend did nothing at all. An inviter can
    still earn, but only when their friend actually qualifies, which is the
    path that fires with actor_role='referrer' from the referee's own event.
    """
    referral = UserReferral.objects.filter(
        referred_user=user,
        deleted_at__isnull=True,
    ).order_by('-created_at').first()
    if referral:
        return referral, 'referee'

    return None, None


def sync_referral_reward_for_event(user, event_ctx: EventContext) -> Optional[UserReferral]:
    """
    Attempt to sync referral reward eligibility for a given user/event.

    Returns the updated referral when eligibility was triggered, otherwise None.
    """
    # The US$5 $CONFIO bonus ended when the fee-referral commission launched
    # and stays ended now that the commission has stopped too
    # (cusd_plus/fee_referral.py). Bonuses already earned stay; no new one
    # is granted, pending ones included.
    from cusd_plus.fee_referral import confio_bonus_ended
    if confio_bonus_ended():
        return None

    referral, actor_role = _locate_referral_for_user(user)

    config = DEFAULT_EVENT_REWARD_CONFIG.get(event_ctx.event)
    if not config:
        return None

    if referral and referral.reward_status == "eligible":
        return referral

    threshold: Optional[Decimal] = config.get("threshold")
    if threshold is not None:
        if event_ctx.amount is None or event_ctx.amount < threshold:
            return None

    referee_confio = config.get("referee_confio")
    _raw_referrer_confio = config.get("referrer_confio")
    referrer_confio_defined = "referrer_confio" in config
    mirror_referee_confio = referrer_confio_defined and _raw_referrer_confio is None
    referrer_confio = _raw_referrer_confio if _raw_referrer_confio is not None else Decimal("0")
    reward_cusd = config.get("reward_cusd")

    event_defaults = {
        "actor_role": actor_role or "referee",
        "amount": event_ctx.amount or Decimal("0"),
        "transaction_reference": (event_ctx.metadata or {}).get("transaction_hash", ""),
        "occurred_at": timezone.now(),
        "metadata": event_ctx.metadata or {},
        "referral": referral,
    }

    event, created = ReferralRewardEvent.objects.get_or_create(
        user=user,
        trigger=event_ctx.event,
        defaults=event_defaults,
    )
    if not created:
        updated_fields = []
        if referral and event.referral_id != referral.id:
            event.referral = referral
            updated_fields.append("referral")
        if event.metadata != (event_ctx.metadata or {}):
            combined = event.metadata
            combined.update(event_ctx.metadata or {})
            event.metadata = combined
            updated_fields.append("metadata")
        if updated_fields:
            event.save(update_fields=updated_fields + ["updated_at"])

    if event.reward_status in {"eligible", "claimed"}:
        return referral if referral else None

    if referral is None:
        return None

    duplicate_reward_error = get_duplicate_referral_reward_error(referral, actor_role or "referee")
    if duplicate_reward_error:
        event.reward_status = "failed"
        event.error = duplicate_reward_error
        event.save(update_fields=["reward_status", "error", "updated_at"])
        referral.reward_error = duplicate_reward_error
        referral.reward_last_attempt_at = timezone.now()
        referral.reward_status = "failed"
        update_fields = [
            "reward_error",
            "reward_last_attempt_at",
            "reward_status",
            "updated_at",
        ]
        if (actor_role or "referee") == "referrer":
            referral.referrer_reward_status = "failed"
            update_fields.append("referrer_reward_status")
        else:
            referral.referee_reward_status = "failed"
            update_fields.append("referee_reward_status")
        referral.save(update_fields=update_fields)
        return referral

    # Handle chained prerequisites (e.g., top_up -> conversion)
    if config.get("records_checkpoint") and referral:
        _mark_top_up_checkpoint(referral, event, event_ctx)
        return referral

    requires_checkpoint = config.get("requires_checkpoint")
    if requires_checkpoint == "top_up" and not _has_top_up_checkpoint(referral):
        event.reward_status = "skipped"
        event.error = "Necesitamos registrar una recarga mínima antes de esta conversión."
        event.save(update_fields=["reward_status", "error", "updated_at"])
        return referral

    # Wholesale migration (Julian, 2026-07-31): when BSC_REWARD_ENABLED, the
    # reward is recorded OFF-CHAIN only. CONFIO has no liquidity before the
    # DEX launch, so nothing is written on-chain now — the DB is the source
    # of truth for what each user earned, and the ConfioRewardVault pays it
    # out (signature-authorized) only after claims unlock at DEX. The CONFIO
    # amount is locked at the LIVE presale-curve price at the moment earned.
    use_bsc = bool(getattr(settings, "BSC_REWARD_ENABLED", False))

    if use_bsc:
        service = None  # no on-chain attestation in the BSC model
    else:
        try:
            service = ConfioRewardsService()
        except Exception as exc:
            logger.exception("Failed to initialize rewards service")
            event.reward_status = "failed"
            event.error = f"Service init failed: {str(exc)}"
            event.save(update_fields=["reward_status", "error", "updated_at"])
            referral.reward_error = f"Service init failed: {str(exc)}"
            referral.save(update_fields=["reward_error"])
            return referral

    if reward_cusd and (not referee_confio or referee_confio <= 0):
        try:
            if use_bsc:
                from presale.price_utils import get_confio_current_price
                price = get_confio_current_price()
                referee_confio = (Decimal(reward_cusd) / price) if price > 0 else Decimal("0")
            else:
                referee_confio = service.convert_cusd_to_confio(reward_cusd)
        except Exception as exc:
            logger.warning(
                "Unable to convert reward_cusd to CONFIO (reward=%s): %s",
                reward_cusd,
                exc,
            )
            referee_confio = Decimal("0")

    if not reward_cusd:
        reward_cusd = referee_confio or Decimal("0")

    referee_confio = referee_confio or Decimal("0")

    # A reward that is owed must never be finalized at zero. Pricing degrades
    # through several fallbacks (live curve -> last known -> phase price ->
    # floor), so reaching zero means every one of them failed — and the row
    # below would be written 'eligible' with nothing in it, after which sync
    # returns early forever and the US$5 is gone with no error anyone sees.
    # 'failed' keeps it retryable: it is not in the early-return set, and the
    # resync command picks it up.
    if reward_cusd and referee_confio <= Decimal("0"):
        logger.error(
            "[referral_reward] refusing to finalize a zero allocation "
            "(user=%s referral=%s reward_cusd=%s)",
            getattr(user, "id", None),
            getattr(referral, "id", None),
            reward_cusd,
        )
        event.reward_status = "failed"
        event.error = "No pudimos calcular el monto en $CONFIO; se reintentará."
        event.save(update_fields=["reward_status", "error", "updated_at"])
        return referral

    if mirror_referee_confio:
        referrer_confio = referee_confio

    resolve_address = get_primary_bsc_address if use_bsc else get_primary_algorand_address

    # An address is only needed to WRITE to a chain. The BSC model writes
    # nothing when the reward is earned — the DB is the record, and payment
    # happens post-launch through a claim that binds to msg.sender, so the
    # address matters then, not now. The Algorand model does write, so there it
    # is still required.
    address_required = not use_bsc

    referee_address = resolve_address(referral.referred_user)
    if not referee_address and address_required:
        event.reward_status = "failed"
        event.error = "Usuario referido sin dirección Algorand."
        event.save(update_fields=["reward_status", "error", "updated_at"])
        return referral

    referrer_address: Optional[str] = None
    # What the referrer is OWED, kept separate from what we can assign on chain
    # right now. These diverge when they have no address yet.
    referrer_confio_owed = referrer_confio
    referrer_address_missing = False
    if referrer_confio > 0 and referral.referrer_user:
        referrer_address = resolve_address(referral.referrer_user)
        if not referrer_address and address_required:
            # Algorand only: the referee is still paid, but the referrer's share
            # can't be assigned on chain without their address. Drop ONLY the
            # chain leg — the allocation stays in the DB and their status stays
            # 'pending'.
            #
            # Zeroing the stored amount (the old behavior) erased the
            # obligation for good: this referral is marked eligible, sync
            # returns early for an eligible referral, and the management resync
            # then reads back the zero. A referrer who simply hadn't opened an
            # EVM-capable build lost their bonus permanently.
            #
            # Under the DB-only model there is nothing to assign, so a missing
            # address changes nothing: they earned it, and it is recorded.
            referrer_confio = Decimal("0")
            referrer_address_missing = True

    try:
        if use_bsc:
            # DB-only accrual: no chain write until the user claims post-DEX.
            # The DB fields set below ARE the record; the reward vault pays
            # the signed cumulative later. A synthetic result keeps the
            # downstream DB-write block uniform.
            from types import SimpleNamespace
            result = SimpleNamespace(tx_id="bsc-db", box_name="")
        else:
            result = service.mark_eligibility(
                user_address=referee_address,
                reward_cusd_micro=to_micro(reward_cusd),
                referee_confio_micro=to_micro(referee_confio),
                referrer_confio_micro=to_micro(referrer_confio),
                referrer_address=referrer_address,
            )
    except Exception as exc:  # pylint: disable=broad-except
        logger.error(
            "Error syncing referral reward: %s (user=%s, referral=%s, event=%s)",
            exc,
            getattr(user, "id", None),
            referral.id if referral else None,
            event_ctx.event,
            exc_info=True,
        )
        event.reward_status = "failed"
        event.error = str(exc)
        event.save(
            update_fields=[
                "reward_status",
                "error",
                "updated_at",
            ]
        )
        referral.reward_error = str(exc)
        referral.reward_last_attempt_at = timezone.now()
        referral.save(update_fields=["reward_error", "reward_last_attempt_at"])
        return referral

    try:
        with transaction.atomic():
            event.reward_status = "eligible"
            event.reward_tx_id = result.tx_id
            event.referee_confio = referee_confio
            # The owed amount, not the chain-assignable one: this row is the
            # record of what was earned.
            event.referrer_confio = referrer_confio_owed
            event.error = ""
            event.save(
                update_fields=[
                    "reward_status",
                    "reward_tx_id",
                    "referee_confio",
                    "referrer_confio",
                    "error",
                    "updated_at",
                ]
            )

            referral.reward_status = "eligible"
            referral.reward_tx_id = result.tx_id
            referral.reward_box_name = result.box_name
            referral.reward_error = ""
            referral.reward_event = referral.reward_event or event_ctx.event
            referral.reward_referee_confio = referee_confio
            referral.reward_referrer_confio = referrer_confio_owed
            
            # Robust metadata update
            if referral.reward_metadata is None:
                referral.reward_metadata = {}
            referral.reward_metadata.update(event_ctx.metadata or {})
            
            referral.reward_submitted_at = timezone.now()
            referral.reward_last_attempt_at = referral.reward_submitted_at
            referral.referee_reward_status = "eligible"
            if referrer_confio > Decimal("0") and referral.referrer_user:
                referral.referrer_reward_status = "eligible"
            elif referrer_address_missing and referral.referrer_user:
                # Owed but not assignable yet. 'pending' is the honest state:
                # the amount is on the row, and it stays claimable once they
                # register an address, instead of vanishing.
                referral.referrer_reward_status = "pending"
            referral.save(
                update_fields=[
                    "reward_status",
                    "reward_tx_id",
                    "reward_box_name",
                    "reward_error",
                    "reward_event",
                    "reward_referee_confio",
                    "reward_referrer_confio",
                    "reward_metadata",
                    "reward_submitted_at",
                    "reward_last_attempt_at",
                    "referee_reward_status",
                    "referrer_reward_status",
                ]
            )

            # Ensure the referred user has an actionable reward event even if the sync
            # was triggered from the referrer's context.
            if referral.referred_user and event.user_id != referral.referred_user_id:
                referee_event, _ = ReferralRewardEvent.objects.get_or_create(
                    user=referral.referred_user,
                    trigger=event_ctx.event,
                    defaults={
                        "actor_role": "referee",
                        "amount": event_ctx.amount or Decimal("0"),
                        "transaction_reference": (event_ctx.metadata or {}).get(
                            "transaction_hash", ""
                        ),
                        "occurred_at": event.occurred_at,
                        "metadata": event_ctx.metadata or {},
                        "referral": referral,
                    },
                )
                metadata = referee_event.metadata or {}
                metadata.update(event_ctx.metadata or {})
                referee_event.metadata = metadata
                referee_event.reward_status = "eligible"
                referee_event.reward_tx_id = result.tx_id
                referee_event.referee_confio = referee_confio
                referee_event.referrer_confio = referrer_confio
                referee_event.error = ""
                referee_event.save(
                    update_fields=[
                        "metadata",
                        "reward_status",
                        "reward_tx_id",
                        "referee_confio",
                        "referrer_confio",
                        "error",
                        "updated_at",
                    ]
                )

            if referral.referrer_user and referrer_confio > Decimal("0"):
                # First, update ALL existing referrer events for this referral to eligible
                # This fixes any events created earlier with pending status
                existing_referrer_events = ReferralRewardEvent.objects.filter(
                    user=referral.referrer_user,
                    actor_role="referrer",
                    referral=referral,
                    reward_status__in=["pending", "skipped"],
                )
                for existing_event in existing_referrer_events:
                    existing_event.reward_status = "eligible"
                    existing_event.reward_tx_id = result.tx_id
                    existing_event.referee_confio = referee_confio
                    existing_event.referrer_confio = referrer_confio
                    existing_event.error = ""
                    existing_event.save(
                        update_fields=[
                            "reward_status",
                            "reward_tx_id",
                            "referee_confio",
                            "referrer_confio",
                            "error",
                            "updated_at",
                        ]
                    )
                    logger.info(
                        "Updated existing referrer event %s to eligible (referral=%s)",
                        existing_event.id,
                        referral.id,
                    )

                # Then ensure at least one referrer event exists
                ref_event, _ = ReferralRewardEvent.objects.get_or_create(
                    user=referral.referrer_user,
                    trigger="referral_pending",
                    referral=referral,
                    defaults={
                        "actor_role": "referrer",
                        "amount": Decimal("0"),
                        "transaction_reference": event.transaction_reference,
                        "occurred_at": event.occurred_at,
                    },
                )
                metadata = ref_event.metadata or {}
                metadata.update(event_ctx.metadata or {})
                ref_event.metadata = metadata
                ref_event.reward_status = "eligible"
                ref_event.reward_tx_id = result.tx_id
                ref_event.referee_confio = referee_confio
                ref_event.referrer_confio = referrer_confio
                ref_event.error = ""
                ref_event.save(
                    update_fields=[
                        "metadata",
                        "reward_status",
                        "reward_tx_id",
                        "referee_confio",
                        "referrer_confio",
                        "error",
                        "updated_at",
                    ]
                )

    except Exception as exc:
        logger.exception("Failed to save referral reward outcome")
        # The atomic block rolled back, so 'event' and 'referral' are in previous state.
        # We need to explicitly fail the event to avoid 'pending' zombie state.
        try:
            event.reward_status = "failed"
            event.error = f"DB Update Failed: {str(exc)}"
            event.save(update_fields=["reward_status", "error", "updated_at"])
            
            referral.reward_error = f"DB Update Failed: {str(exc)}"
            referral.save(update_fields=["reward_error"])
        except Exception as e:
            logger.error(f"FATAL: Could not even save failure state: {e}")
        return referral

    notify_referral_stage(referral, event_ctx)
    notify_reward_ready(referral, referee_confio)
    return referral
