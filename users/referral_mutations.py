"""Unified referral system mutations for Confío usernames or phone numbers."""
import json
import logging
import graphene
from decimal import Decimal
from django.db import transaction as db_transaction
from .models import User, Account
from achievements.models import UserReferral, UserAchievement, AchievementType
from .decorators import rate_limit, check_suspicious_activity
from .jwt_context import get_jwt_business_context_with_validation
from django.utils import timezone
import re

_logger = logging.getLogger(__name__)


class SetReferrer(graphene.Mutation):
    """Registers who invited the current user, by @usuario."""
    class Arguments:
        referrer_identifier = graphene.String(required=True)
        referral_type = graphene.String()  # kept for backward compatibility
        attribution_data = graphene.JSONString()
    
    success = graphene.Boolean()
    error = graphene.String()
    referral_type = graphene.String()
    message = graphene.String()
    
    @classmethod
    @rate_limit('referral_submit')
    @check_suspicious_activity('referral_submit')
    def mutate(cls, root, info, referrer_identifier, referral_type=None, attribution_data=None):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return SetReferrer(success=False, error="Authentication required")
        account_context = get_jwt_business_context_with_validation(info, required_permission=None)
        if account_context and account_context.get('account_type') == 'business':
            return SetReferrer(
                success=False,
                error="Registra quién te invitó desde tu cuenta personal.",
            )

        try:
            click_attribution = _normalize_attribution_data(attribution_data, info)
            referral, error = register_referrer(user, referrer_identifier, click_attribution=click_attribution)
            if error:
                return SetReferrer(success=False, error=error)
        except Exception:
            # Ensure we always have a valid logger reference even if module state is odd
            _logger.exception("Error setting referrer", exc_info=True)
            return SetReferrer(
                success=False,
                error="No pudimos registrar quién te invitó. Intenta de nuevo."
            )

        # One meaning for "¿Quién te invitó?": the same person invites them
        # to Cuenta inteligente when that can still matter.
        _make_smart_account_inviter(user, referral.referrer_user)

        from cusd_plus.fee_referral import confio_bonus_ended
        return SetReferrer(
            success=True,
            referral_type='friend',
            message=("¡Listo! Verifica tu identidad en la app para usar todo Confío."
                     if confio_bonus_ended() else
                     "¡Listo! Registraste quién te invitó. Tienes US$5 en $CONFIO bloqueados. Completa tu primera operación para desbloquearlos.")
        )


def register_referrer(user, referrer_identifier, *, click_attribution=None,
                      attach_method='set_referrer', source_type='referral_link'):
    """Record who invited `user` (by @usuario): the one place a referral is
    made from a typed or linked @usuario. Returns (referral, None) or
    (None, error message for the person). Never for a business context:
    the caller checks that."""
    click_attribution = dict(click_attribution or {})
    if not _has_personal_account(user):
        return None, "Necesitas una cuenta personal para registrar quién te invitó."

    # Check if user already has a referral
    existing_referral = UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True).first()
    if existing_referral:
        return None, f"Ya registraste quién te invitó: @{existing_referral.referrer_identifier}."

    # Always remove @ if present and normalize spaces. A code pasted from a
    # formatted chat may carry *bold* / ~strike~ marks (never strip '_':
    # usernames may start or end with it).
    identifier = (referrer_identifier or '').strip().lower()
    identifier = identifier.strip('*~ ').lstrip('@').strip('*~ ')

    # Determine whether identifier is phone or username
    is_phone = re.fullmatch(r'^\+?\d{10,15}$', identifier.replace(' ', '')) is not None
    if is_phone:
        # By @usuario only. A number lookup told anyone whether a
        # number has an account and which @usuario holds it, and a
        # verified number never connects to a person
        # (users/name_visibility.py). Older apps still send numbers.
        return None, "Escribe el @usuario de quien te invitó. Lo encuentras en su perfil de Confío."
    if not re.match(r'^[a-zA-Z0-9_]{3,20}$', identifier):
        return None, "Nombre de usuario inválido. Usa solo letras, números o guión bajo (3-20 caracteres)."
    from security.service_holds import blocked_ids
    referrer_user = User.objects.filter(username__iexact=identifier, is_active=True).exclude(pk__in=blocked_ids()).first()
    if not referrer_user:
        return None, "No encontramos ese @usuario."
    referrer_identifier = referrer_user.username

    if referrer_user.id == user.id:
        return None, "No puedes invitarte a ti mismo."
    if not _has_personal_account(referrer_user):
        return None, "Esa persona necesita una cuenta personal para invitarte."

    # Calculate reward amounts based on current CONFIO price
    # Both referee and referrer get $5 USD worth of CONFIO each
    try:
        from blockchain.rewards_service import ConfioRewardsService
        service = ConfioRewardsService()
        reward_per_person_cusd = Decimal('5')  # $5 USD per person
        confio_per_person = service.convert_cusd_to_confio(reward_per_person_cusd)

        # Both get the same amount (e.g., 20 CONFIO at $0.25/CONFIO)
        referee_confio = confio_per_person.quantize(Decimal('0.01'))
        referrer_confio = confio_per_person.quantize(Decimal('0.01'))
    except Exception:
        # Fallback to default amounts if service unavailable
        referee_confio = Decimal('20')  # $5 at $0.25/CONFIO
        referrer_confio = Decimal('20')  # $5 at $0.25/CONFIO

    click_session_id = (click_attribution.get('session_id') or '')[:64]

    # Create the referral record
    with db_transaction.atomic():
        try:
            from users.funnel import emit_referral_signup_step
            # Choosing a Cuenta inteligente inviter happens long after
            # signup: no signup step for it.
            if attach_method != 'smart_account_inviter':
                emit_referral_signup_step(
                    'signup_completed',
                    user=user,
                    referrer_identifier=referrer_identifier,
                    source_type=source_type,
                    channel='app',
                    session_id=click_session_id,
                    properties={
                        'referral_type': 'friend',
                        'attach_method': attach_method,
                        **click_attribution,
                    },
                )
        except Exception:
            pass
        # get_or_create, not create: the existence check above is a
        # separate statement, so two concurrent submissions both passed
        # it and both inserted. Prod already carries one such pair.
        # With the partial unique index on referred_user (live rows),
        # the loser now collides here instead of creating a second row
        # that would permanently block the referee's bonus — identity
        # uniqueness picks one winner and answers the other with a
        # duplicate error.
        # The US$5 bonus ended with the commission launch: a new
        # referral records no bonus amount (it earns commission).
        from cusd_plus.fee_referral import confio_bonus_ended
        if confio_bonus_ended():
            referee_confio = referrer_confio = Decimal('0')
        referral, _created = UserReferral.objects.get_or_create(
            referred_user=user,
            deleted_at__isnull=True,
            defaults=dict(
                referrer_identifier=referrer_identifier,
                referrer_user=referrer_user,
                status='pending',
                # Populate reward amounts based on current CONFIO price
                # so users can see what they're working toward
                reward_referee_confio=referee_confio,
                reward_referrer_confio=referrer_confio,
                attribution_data={
                    'referral_type': 'friend',
                    'identifier_used': referrer_identifier,
                    'referral_code': referrer_identifier,
                    'registered_at': timezone.now().isoformat(),
                    **click_attribution,
                },
            ),
        )
        # Lost the race: another request attached a referrer first, and
        # get_or_create handed back THEIR row. Reporting success here
        # would tell this client its referrer was registered while the
        # database holds someone else's, and would file analytics under
        # an identifier that never won.
        if not _created:
            return None, f"Ya registraste quién te invitó: @{referral.referrer_identifier}."

        try:
            from users.funnel import emit_referral_signup_step
            emit_referral_signup_step(
                'referral_attached',
                user=user,
                referrer_identifier=referrer_identifier,
                source_type=source_type,
                channel='app',
                session_id=click_session_id,
                properties={
                    'referral_type': 'friend',
                    'attach_method': attach_method,
                    'referral_id': referral.id,
                    **click_attribution,
                },
            )
        except Exception:
            pass

        # Note: Rewards will be synced to on-chain vault when first qualifying event occurs
        # This is handled by sync_referral_reward_for_event() via signals
    return referral, None


def _make_smart_account_inviter(user, referrer_user) -> None:
    """The referrer just registered also invites this person to Cuenta
    inteligente, when an invitation can still matter: the gate is on, they
    joined after the launch, and their invitation is missing or pending
    (never one already used). A refusal (no invitations left, cannot
    invite yet, an opening in flight) leaves the referral saved; nothing
    here ever fails SetReferrer."""
    if referrer_user is None:
        return
    try:
        from smart_account import invitations
        if not invitations.gate_on() or invitations.is_existing(user):
            return
        if invitations.has_used_invitation(user):
            return
        try:
            invitations.choose(user, referrer_user.username, source='referral')
        except invitations.InvitationError as exc:
            _logger.info('set_referrer: smart account inviter not changed (%s)', exc.code)
    except Exception:
        _logger.warning('set_referrer: could not make the referrer the smart account inviter', exc_info=True)


class CheckReferralStatus(graphene.Mutation):
    """Returns the registered referrer, if any."""
    
    can_set_referrer = graphene.Boolean()
    existing_referrer = graphene.String()
    
    @classmethod
    def mutate(cls, root, info):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return CheckReferralStatus(can_set_referrer=False)
        
        existing = UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True).first()
        if existing:
            return CheckReferralStatus(
                can_set_referrer=False,
                existing_referrer=existing.referrer_identifier
            )
        return CheckReferralStatus(can_set_referrer=True)


def _has_personal_account(user: User) -> bool:
    return Account.objects.filter(
        user=user, account_type='personal', deleted_at__isnull=True
    ).exists()


def _normalize_attribution_data(attribution_data, info) -> dict:
    """Bound and normalize app-provided click attribution metadata."""
    if not attribution_data:
        raw = {}
    elif isinstance(attribution_data, str):
        try:
            raw = json.loads(attribution_data)
        except Exception:
            raw = {}
    elif isinstance(attribution_data, dict):
        raw = attribution_data
    else:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}  # JSON that is not an object ('[1]', '"x"', '5')

    def pick(*keys, max_len=128, ad_id=False):
        for key in keys:
            value = raw.get(key)
            if value is not None:
                value = str(value)
                if ad_id:
                    # Whole, spaces included: checked_ids reads a space as the '+' it was.
                    return value[:max_len] if value.strip() else ''
                value = value.strip()
                if value:
                    return value[:max_len]
        return ''

    meta = {
        'click_id': pick('click_id', 'clickId', max_len=64),
        'session_id': pick('session_id', 'sessionId', max_len=64),
        'click_channel': pick('channel', max_len=64),
        'click_platform': pick('platform', max_len=16),
        'click_country': pick('country', max_len=64),
        'source_type': pick('source_type', 'sourceType', max_len=64),
        'invitation_id': pick('invitation_id', 'invitationId', max_len=80),
        'utm_source': pick('utm_source', 'utmSource', max_len=128),
        'utm_medium': pick('utm_medium', 'utmMedium', max_len=128),
        'utm_campaign': pick('utm_campaign', 'utmCampaign', max_len=128),
        'utm_content': pick('utm_content', 'utmContent', max_len=128),
        'utm_term': pick('utm_term', 'utmTerm', max_len=128),
        'ttclid': pick('ttclid', max_len=256, ad_id=True),
        'fbclid': pick('fbclid', max_len=256, ad_id=True),
        'gclid': pick('gclid', max_len=256, ad_id=True),
        'attach_method': pick('attach_method', 'attachMethod', max_len=64),
    }

    from users.funnel import clean_click_attribution
    meta = clean_click_attribution(meta)

    request = getattr(info, 'context', None)
    meta['signup_ip_address'] = (getattr(request, 'META', {}) or {}).get('REMOTE_ADDR', '')[:64]
    meta['signup_user_agent'] = (getattr(request, 'META', {}) or {}).get('HTTP_USER_AGENT', '')[:255]

    return {key: value for key, value in meta.items() if value}
