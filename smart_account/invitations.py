"""Who may open a Cuenta inteligente: free, with an invitation (spec
decisions 43 to 45, open points I1 to I3, founder 2026-12-06).

- Gate off (SMART_ACCOUNT_INVITES_LAUNCH_AT empty): nobody needs an
  invitation; the offer is as before.
- A person registered before the launch time is an existing user: they may
  open an account and have 10 invitations, for life.
- Anyone else needs an invitation from someone who may invite: an existing
  user, or a person whose own invitation was used (their account opened).
  The invitation is the person's existing referrer (the invite link or the
  @usuario they typed when they joined), else whoever first sent them money
  they claimed (a WhatsApp link or a send to their phone), or an @usuario they choose for
  Cuenta inteligente when that one cannot invite them.
- An invitation counts against the inviter's 10 only when it is used, that
  is when the invited person's account opens. While that person's opening
  batch is in flight their invitation is reserved, so two people never take
  an inviter's last one at the same time.

Enforced on Confío's server: the opening is sponsored only after
`reserve` (services.prepare_subscribe), and an account whose owner was never
allowed (opened directly on the factory) gets no rules run and no IA+
(`account_allowed`).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

# Longer than offer.OPENING_WINDOW_MINUTES: a reservation outlives the batch
# it was made for, and reconcile marks it used once the account opens.
RESERVATION_MINUTES = 60

BLOCKED = {
    'invitation_needed': 'Necesitas una invitación de alguien que ya tenga su Cuenta inteligente.',
    'invitation_full': 'Quien te invitó ya usó sus invitaciones. Pide una invitación a otra persona.',
}

CHOOSE_ERRORS = {
    'not_needed': 'Ya puedes abrir tu Cuenta inteligente. No necesitas una invitación.',
    'already_used': 'Tu invitación ya se usó: tu Cuenta inteligente se abrió con ella.',
    'bad_username': 'Escribe el @usuario de quien te invitó.',
    'not_found': 'No encontramos ese @usuario en Confío.',
    'self': 'No puedes invitarte a ti mismo.',
    'cannot_invite': 'Esa persona todavía no puede invitar a nadie.',
    'full': 'Esa persona ya usó sus invitaciones.',
    'in_flight': 'Tu Cuenta inteligente se está abriendo. Espera unos minutos.',
}


# What launch_at returns for a value it cannot read: the gate stays on for
# new openings, nobody counts as existing, and accounts already open keep
# their service (account_allowed). A typo never opens to everyone and never
# cuts anyone off.
UNREADABLE = datetime.min.replace(tzinfo=dt_timezone.utc)


class InvitationError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
        self.message = CHOOSE_ERRORS.get(code) or BLOCKED.get(code) or code


def launch_at() -> datetime | None:
    """The launch time, or None while the gate is off. A value that cannot
    be read keeps the gate ON with nobody counted as existing: never 'open
    to everyone' by a typo."""
    raw = str(getattr(settings, 'SMART_ACCOUNT_INVITES_LAUNCH_AT', '') or '').strip()
    if not raw:
        return None
    try:
        value = parse_datetime(raw)
    except ValueError:  # well formed, impossible (month 13)
        value = None
    if value is None:
        logger.error('SMART_ACCOUNT_INVITES_LAUNCH_AT unreadable: %r', raw)
        return UNREADABLE
    if timezone.is_naive(value):
        value = timezone.make_aware(value, dt_timezone.utc)
    return value


def gate_on() -> bool:
    return launch_at() is not None


def per_person() -> int:
    return max(0, int(getattr(settings, 'SMART_ACCOUNT_INVITES_PER_PERSON', 10) or 0))


def is_existing(user) -> bool:
    """Registered before the launch (I1). Verification is still checked by
    offer.subscribe_block like for anyone."""
    at = launch_at()
    joined = getattr(user, 'date_joined', None)
    return at is not None and joined is not None and joined < at


def _row(user):
    from .models import SmartAccountInvitation
    return SmartAccountInvitation.objects.filter(invitee_id=getattr(user, 'pk', None)).select_related('inviter').first()


def has_used_invitation(user) -> bool:
    from .models import SmartAccountInvitation
    return SmartAccountInvitation.objects.filter(invitee_id=getattr(user, 'pk', None), status='used').exists()


def can_invite(user) -> bool:
    """May this person invite others (decision 45)? An existing user, or one
    whose own invitation was used. Never while the gate is off (there is
    nothing to invite to)."""
    at = launch_at()
    if user is None or at is None or at == UNREADABLE or not getattr(user, 'is_active', True):
        # Unreadable: nobody invites (and no screen says "es gratis").
        return False
    return is_existing(user) or has_used_invitation(user)


# A sponsored opening batch that went out and has not failed: the account
# may already be open on chain while reconciliation catches up.
LIVE_BATCH = ('signed', 'sent', 'confirmed')


def _opening_sent(invitee_ref, since_ref):
    """Exists: this invitee's server-prepared opening went out after their
    invitation row was made."""
    from django.db.models import Exists

    from .models import SmartAccountPreparedAction
    return Exists(SmartAccountPreparedAction.objects.filter(
        user_id=invitee_ref, kind='smart_subscribe', consumed=True,
        consumed_at__gte=since_ref, sponsored_batch__status__in=LIVE_BATCH))


# A batch that never opened the account: its reservation is released at
# once (decision D21) instead of holding the inviter's slot for an hour.
# 'reorged' is left out: a reorged batch can still be mined again.
DEAD_BATCH = ('reverted', 'noop_failed', 'dropped')


def _reservation_live_q(now):
    """A pending row's reservation that still holds a slot: not expired, and
    no opening prepared under it has already failed on chain."""
    from django.db.models import Exists, ExpressionWrapper, DateTimeField, F, OuterRef, Q

    from .models import SmartAccountPreparedAction
    started = ExpressionWrapper(OuterRef('reserved_until') - timedelta(minutes=RESERVATION_MINUTES),
                                output_field=DateTimeField())
    failed = Exists(SmartAccountPreparedAction.objects.filter(
        user_id=OuterRef('invitee_id'), kind='smart_subscribe', consumed=True,
        consumed_at__gte=started, sponsored_batch__status__in=DEAD_BATCH))
    # Another opening prepared for this person that can still be signed (a
    # second tap, another phone) keeps the slot: it opens without a new check.
    signable = Exists(SmartAccountPreparedAction.objects.filter(
        user_id=OuterRef('invitee_id'), kind='smart_subscribe', consumed=False, expires_at__gt=now))
    return Q(reserved_until__gt=now) & ~(Q(failed) & ~Q(signable))


def taken(inviter, *, now=None, exclude_invitee_id=None) -> int:
    """Invitations of this inviter that are used, reserved for an opening
    being prepared, or held by an opening batch that went out and is waiting
    for reconciliation (however late that is)."""
    from django.db.models import OuterRef, Q

    from .models import SmartAccountInvitation
    now = now or timezone.now()
    rows = SmartAccountInvitation.objects.filter(inviter=inviter).filter(
        Q(status='used')
        | (Q(status='pending') & _reservation_live_q(now))
        | Q(_opening_sent(OuterRef('invitee_id'), OuterRef('created_at')), status='pending'))
    if exclude_invitee_id is not None:
        rows = rows.exclude(invitee_id=exclude_invitee_id)
    return rows.count()


def left(inviter) -> int:
    if not can_invite(inviter):
        return 0
    return max(0, per_person() - taken(inviter))


def invitees(inviter, *, now=None) -> list[dict]:
    """Who holds this inviter's invitations (decision D10): 'open' once the
    account opened, 'opening' while a reservation or an opening batch holds
    the slot. A pending choice that holds nothing is not listed."""
    from django.db.models import OuterRef, Q

    from .models import SmartAccountInvitation
    if inviter is None or not gate_on():
        return []
    now = now or timezone.now()
    rows = (SmartAccountInvitation.objects.filter(inviter=inviter).filter(
        Q(status='used')
        | (Q(status='pending') & _reservation_live_q(now))
        | Q(_opening_sent(OuterRef('invitee_id'), OuterRef('created_at')), status='pending'))
        .select_related('invitee').order_by('-used_at', '-updated_at'))
    return [{'username': getattr(r.invitee, 'username', None) or None,
             'state': 'open' if r.status == 'used' else 'opening'} for r in rows]


def _referrer(user):
    from achievements.models import UserReferral
    ref = (UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True, referrer_user__isnull=False)
           .select_related('referrer_user').order_by('created_at').first())
    return ref.referrer_user if ref is not None else None


def _sender(user):
    """Who first sent this person money they claimed (a WhatsApp link or a
    send to their phone): their inviter when they have no referrer
    (decision D26)."""
    from send.models import PhoneInvite
    invite = (PhoneInvite.objects.filter(claimed_by=user, status='claimed', deleted_at__isnull=True,
                                         inviter_user__isnull=False)
              .exclude(inviter_user=user).select_related('inviter_user').order_by('claimed_at', 'pk').first())
    return invite.inviter_user if invite is not None else None


def invitation(user):
    """The person's invitation row, made the first time it is needed from
    their referrer, else from whoever first sent them money they claimed.
    None when they have neither."""
    row = _row(user)
    if row is not None:
        return row
    inviter, source = _referrer(user), 'referral'
    if inviter is None or inviter.pk == user.pk:
        inviter, source = _sender(user), 'send'
    if inviter is None or inviter.pk == user.pk:
        return None
    from .models import SmartAccountInvitation
    row, _ = SmartAccountInvitation.objects.get_or_create(
        invitee=user, defaults={'inviter': inviter, 'source': source})
    return row


def block(user) -> str | None:
    """'invitation_needed' or 'invitation_full' when this person may not
    open an account for want of an invitation, else None."""
    if user is None or not gate_on():
        return None
    if is_existing(user):
        return None
    row = invitation(user)
    if row is None:
        return 'invitation_needed'
    if row.status == 'used':
        return None
    if not can_invite(row.inviter):
        return 'invitation_needed'
    if taken(row.inviter, exclude_invitee_id=user.pk) >= per_person():
        return 'invitation_full'
    return None


def state(user) -> dict:
    """What the offer screen shows about invitations."""
    on = gate_on()
    out = {
        'required': False, 'reason': None, 'inviter_username': None,
        'can_invite': False, 'left': 0, 'per_person': per_person(),
    }
    if user is None or not on:
        return out
    reason = block(user)
    row = None if is_existing(user) else _row(user)
    out.update({
        'required': not is_existing(user),
        'reason': reason,
        'inviter_username': getattr(getattr(row, 'inviter', None), 'username', None) or None,
        'can_invite': can_invite(user),
        'left': left(user),
    })
    return out


def reserve(user) -> None:
    """Called inside prepare_subscribe: hold this person's invitation for
    their opening batch, or raise InvitationError. Locks the inviter so the
    last invitation is never given twice."""
    if user is None or not gate_on() or is_existing(user):
        return
    from django.contrib.auth import get_user_model

    from .models import SmartAccountInvitation
    if invitation(user) is None:
        raise InvitationError('invitation_needed')
    with transaction.atomic():
        # Lock order everywhere: the invited person, then the inviter. With
        # the invited person held, `choose` cannot switch the inviter under
        # us, so the inviter locked is the inviter counted.
        get_user_model().objects.select_for_update().filter(pk=user.pk).first()
        row = SmartAccountInvitation.objects.get(invitee_id=user.pk)
        if row.status == 'used':
            return
        get_user_model().objects.select_for_update().filter(pk=row.inviter_id).first()
        row = SmartAccountInvitation.objects.select_for_update().select_related('inviter').get(pk=row.pk)
        if row.status == 'used':
            return
        if not can_invite(row.inviter):
            raise InvitationError('invitation_needed')
        now = timezone.now()
        if taken(row.inviter, now=now, exclude_invitee_id=user.pk) >= per_person():
            raise InvitationError('invitation_full')
        row.reserved_until = now + timedelta(minutes=RESERVATION_MINUTES)
        row.save(update_fields=['reserved_until', 'updated_at'])


def mark_used(user, at=None) -> list:
    """The invited person's account opened (reconcile, Subscribed): their
    invitation is used and they may now invite. An existing user, or an
    account opened without an invitation row, records nothing. Returns the
    inviters to tell, for the caller to notify after its transaction
    commits (decision D11)."""
    if user is None or not gate_on() or is_existing(user):
        return []
    from django.db.models import OuterRef

    from .models import SmartAccountInvitation
    # Only an opening Confío prepared (after `reserve` checked the inviter
    # and the count) uses an invitation. An account opened directly on the
    # factory leaves the row pending: no rules, no IA+, no invitations.
    rows = SmartAccountInvitation.objects.filter(invitee_id=user.pk, status='pending').filter(
        _opening_sent(OuterRef('invitee_id'), OuterRef('created_at')))
    inviters = [row.inviter for row in rows.select_related('inviter')]
    if rows.update(status='used', used_at=at or timezone.now(), reserved_until=None,
                   updated_at=timezone.now()):
        return inviters
    else:
        if SmartAccountInvitation.objects.filter(invitee_id=user.pk, status='pending').exists():
            logger.warning('smart account invitation: account opened without a sponsored opening; left pending')
    return []


def _opened_before(at):
    """Subscribed events before the launch: accounts opened when anyone could."""
    from .models import SmartAccountEvent
    return SmartAccountEvent.objects.filter(name='Subscribed', block_time__lt=at)


def account_allowed(user) -> bool:
    """May Confío run this owner's rules and grant IA+? Everyone while the
    gate is off; afterwards existing users and people whose invitation was
    used. An account opened directly on the factory by anyone else gets no
    service from Confío."""
    at = launch_at()
    if at is None or at == UNREADABLE:
        return True
    if user is None:
        return False
    if is_existing(user) or has_used_invitation(user):
        return True
    # Opened before the launch, when anyone could: never taken away.
    return _opened_before(at).filter(smart_account__owner_user_id=user.pk).exists()


USERNAME = re.compile(r'^[a-zA-Z0-9_]{3,20}$')


def preview(user, username: str) -> dict:
    """What `choose` would do, without saving (decision D22): the confirm
    row shows who this is before the invitation is bound. Raises
    InvitationError like `choose`."""
    from django.contrib.auth import get_user_model
    from django.db.models import OuterRef

    from users.name_visibility import display_name_for

    from .models import SmartAccountInvitation
    if user is None or not gate_on() or is_existing(user):
        raise InvitationError('not_needed')
    name = str(username or '').strip().strip('*~ ').lstrip('@').strip('*~ ')
    if not USERNAME.match(name):
        raise InvitationError('bad_username')
    inviter = get_user_model().objects.filter(username__iexact=name, is_active=True).first()
    if inviter is None:
        raise InvitationError('not_found')
    if inviter.pk == user.pk:
        raise InvitationError('self')
    row = SmartAccountInvitation.objects.filter(invitee=user).first()
    if row is not None and row.status == 'used':
        raise InvitationError('already_used')
    if row is not None and row.status == 'pending' and (
            SmartAccountInvitation.objects.filter(pk=row.pk).filter(
                _reservation_live_q(timezone.now())).exists()
            or SmartAccountInvitation.objects.filter(pk=row.pk).filter(
                _opening_sent(OuterRef('invitee_id'), OuterRef('created_at'))).exists()):
        raise InvitationError('in_flight')
    if not can_invite(inviter):
        raise InvitationError('cannot_invite')
    if taken(inviter, exclude_invitee_id=user.pk) >= per_person():
        raise InvitationError('full')
    # The name only between people who have moved money with each other
    # (users/name_visibility.py); otherwise the @usuario alone.
    shown = display_name_for(user, inviter)
    return {'username': inviter.username, 'display_name': None if shown.startswith('@') else shown}


def choose(user, username: str, *, source: str = 'chosen', record_referral: bool = True):
    """The person names who invites them (I2), for when their referrer
    cannot. Replaces a pending choice; never a used invitation.

    One meaning for "¿Quién te invitó?": a person typed here who has no
    referrer yet also becomes their referrer, after this commits
    (`_record_referrer`). source='referral' is SetReferrer making its new
    referrer the inviter; that path already recorded the referral.
    record_referral=False when the request came from a business account
    (SetReferrer refuses those)."""
    row = _choose(user, username, source=source)
    if source == 'chosen' and record_referral:
        transaction.on_commit(lambda: _record_referrer(user, row.inviter))
    return row


def _record_referrer(user, inviter) -> None:
    """The inviter chosen for Cuenta inteligente becomes the person's
    referrer when they have none (users.referral_mutations.register_referrer,
    the SetReferrer path). A different referrer already recorded is left
    alone: the inviter may differ when the referrer has no invitations left.
    Never fails `choose`."""
    try:
        from achievements.models import UserReferral
        if UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True).exists():
            return
        # The same guards SetReferrer runs: its referral_submit rate limit
        # and the device check that blocks one phone with many accounts.
        from users.abuse_prevention import AbusePreventionService
        allowed, _wait = AbusePreventionService.check_rate_limit(user.id, 'referral_submit')
        if not allowed:
            logger.info('smart account inviter: referral not recorded (rate limited)')
            return
        metadata = {'referred_username': inviter.username}
        flags = AbusePreventionService.check_suspicious_patterns(user, 'referral_submit', metadata)
        if flags:
            AbusePreventionService.log_suspicious_activity(user, 'referral_submit', flags, metadata)
            if 'multiple_accounts_per_device' in flags:
                logger.info('smart account inviter: referral not recorded (shared device)')
                return
        from users.referral_mutations import register_referrer
        _, error = register_referrer(user, inviter.username, attach_method='smart_account_inviter',
                                     source_type='smart_account_inviter')
        if error:
            logger.info('smart account inviter: referral not recorded (%s)', error)
    except Exception:
        logger.warning('smart account inviter: could not record the referral', exc_info=True)


def _choose(user, username: str, *, source: str):
    if user is None or not gate_on() or is_existing(user):
        raise InvitationError('not_needed')
    name = str(username or '').strip().strip('*~ ').lstrip('@').strip('*~ ')
    if not USERNAME.match(name):
        raise InvitationError('bad_username')
    from django.contrib.auth import get_user_model
    from django.db.models import OuterRef

    from .models import SmartAccountInvitation
    inviter = get_user_model().objects.filter(username__iexact=name, is_active=True).first()
    if inviter is None:
        raise InvitationError('not_found')
    if inviter.pk == user.pk:
        raise InvitationError('self')
    if not can_invite(inviter):
        raise InvitationError('cannot_invite')
    with transaction.atomic():
        # Same lock order as `reserve`: the invited person, then the inviter.
        # Two choices for one person queue here, so the row is made once.
        get_user_model().objects.select_for_update().filter(pk=user.pk).first()
        get_user_model().objects.select_for_update().filter(pk=inviter.pk).first()
        row = SmartAccountInvitation.objects.select_for_update().filter(invitee=user).first()
        if row is not None and row.status == 'used':
            raise InvitationError('already_used')
        if row is not None and row.status == 'pending' and (
                SmartAccountInvitation.objects.filter(pk=row.pk).filter(
                    _reservation_live_q(timezone.now())).exists()
                or SmartAccountInvitation.objects.filter(pk=row.pk).filter(
                    _opening_sent(OuterRef('invitee_id'), OuterRef('created_at'))).exists()):
            # An opening is being prepared or went out on the current
            # invitation: it counts for that inviter, never a new one.
            raise InvitationError('in_flight')
        if taken(inviter, exclude_invitee_id=user.pk) >= per_person():
            raise InvitationError('full')
        if row is None:
            # get_or_create: an offer read (`invitation`) may make the
            # referral row at the same moment without our lock.
            row, made = SmartAccountInvitation.objects.get_or_create(
                invitee=user, defaults={'inviter': inviter, 'source': source})
            if made:
                return row
            row = SmartAccountInvitation.objects.select_for_update().get(pk=row.pk)
            if row.status == 'used':
                raise InvitationError('already_used')
        row.inviter = inviter
        row.source = source
        row.reserved_until = None
        row.save(update_fields=['inviter', 'source', 'reserved_until', 'updated_at'])
    return row


def allowed_owner_q(prefix: str = 'smart_account__owner_user'):
    """account_allowed as a queryset filter on an owner relation."""
    from django.db.models import Exists, OuterRef, Q

    at = launch_at()
    if at is None or at == UNREADABLE:
        return Q()
    opened_before = Exists(_opened_before(at).filter(smart_account__owner_user_id=OuterRef(prefix)))
    return (Q(**{f'{prefix}__date_joined__lt': at})
            | Q(**{f'{prefix}__smart_account_invitation__status': 'used'})
            | Q(opened_before))


# One sentence about the invitation, said wherever the chat offers Cuenta
# inteligente (the paywall replies, the agent's "abre tu Cuenta inteligente"
# notes, the nudge after a trade signed by hand). Never a price. "o dímelo
# aquí" only when the chat's propose_referrer can still take the @usuario:
# a person with no referrer yet (no invitation row).
PAYWALL_LINES = {
    'invited': {'es': 'Es gratis para ti: @{inviter} te invitó.',
                'pt': 'É grátis para você: @{inviter} te convidou.',
                'en': "It's free for you: @{inviter} invited you."},
    'free': {'es': 'Es gratis para ti.',
             'pt': 'É grátis para você.',
             'en': "It's free for you."},
    'needed': {'es': ('Es gratis, solo por invitación: pídele su @usuario a alguien que ya la tenga y escríbelo en '
                      '«¿Quién te invitó?», o dímelo aquí.'),
               'pt': ('É grátis, só por convite: peça o @usuario de alguém que já tenha a sua e escreva em '
                      '«¿Quién te invitó?», ou me diga aqui.'),
               'en': ("It's free, by invitation only: ask someone who has one for their @username and type it in "
                      '«¿Quién te invitó?», or tell me here.')},
    'needed_no_chat': {'es': ('Es gratis, solo por invitación: pídele su @usuario a alguien que ya la tenga y '
                              'escríbelo en «¿Quién te invitó?».'),
                       'pt': ('É grátis, só por convite: peça o @usuario de alguém que já tenha a sua e escreva em '
                              '«¿Quién te invitó?».'),
                       'en': ("It's free, by invitation only: ask someone who has one for their @username and type "
                              'it in «¿Quién te invitó?».')},
    'full': {'es': ('Es gratis, solo por invitación, y quien te invitó ya usó las suyas: pídele su @usuario a otra '
                    'persona que ya la tenga y escríbelo en «¿Quién te invitó?».'),
             'pt': ('É grátis, só por convite, e quem te convidou já usou os seus: peça o @usuario de outra pessoa '
                    'que já tenha a sua e escreva em «¿Quién te invitó?».'),
             'en': ("It's free, by invitation only, and whoever invited you has used theirs: ask someone else who "
                    'has one for their @username and type it in «¿Quién te invitó?».')},
}


def paywall_case(user) -> str | None:
    """Which PAYWALL_LINES entry fits this person, or None while the gate is
    off (or unreadable: no screen says "es gratis" then)."""
    at = launch_at()
    if user is None or at is None or at == UNREADABLE:
        return None
    reason = block(user)
    if reason == 'invitation_full':
        return 'full'
    if reason == 'invitation_needed':
        # "o dímelo aquí" only when the chat can still register a referrer.
        from achievements.models import UserReferral
        has_referral = UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True).exists()
        return 'needed' if _row(user) is None and not has_referral else 'needed_no_chat'
    if is_existing(user):
        return 'free'
    row = _row(user)
    inviter = getattr(getattr(row, 'inviter', None), 'username', None) if row is not None else None
    return 'invited' if inviter and row.status != 'used' else 'free'


def paywall_line(user, lang: str = 'es') -> str:
    """The sentence for the paywall replies ('' while the gate is off).
    Never blocks a reply: anything unread is ''."""
    try:
        case = paywall_case(user)
        if case is None:
            return ''
        texts = PAYWALL_LINES[case]
        text = texts.get(lang) or texts['es']
        if case == 'invited':
            text = text.format(inviter=_row(user).inviter.username)
        return text
    except Exception:  # noqa: BLE001 - the reply goes out without it
        logger.warning('smart account invitation: paywall line unread', exc_info=True)
        return ''
