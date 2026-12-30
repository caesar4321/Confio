import hashlib
import graphene
from .phone_link_schema import ConfirmPhoneRelink
from graphene_django import DjangoObjectType
from django.contrib.auth import get_user_model
from .models import (
    User, Account, Business, Country, Bank, BankInfo
)
from security.models import IdentityVerification
from achievements.models import (
    AchievementType,
    UserAchievement,
    UserReferral,
    TikTokViralShare,
    ConfioRewardBalance,
    ConfioRewardTransaction,
    InfluencerAmbassador,
    AmbassadorActivity,
    ReferralRewardEvent,
)
from achievements.referral_security import (
    get_duplicate_referral_reward_error,
    get_referrer_claim_verification_error,
)
InfluencerReferral = UserReferral
from django.db import transaction as db_transaction
from django.db import IntegrityError
from .wallet_address_writes import WalletRegistrationChanged, persist_legacy_wallet_fields
from django.db.models import Sum, Q, F
from decimal import Decimal, ROUND_DOWN
from .country_codes import COUNTRY_CODES
from .phone_utils import normalize_any_phone
from .phone_utils import normalize_phone
from .phone_utils import phone_lookup_key
from .review_numbers import is_review_test_phone_key
from graphql_jwt.utils import jwt_encode
from graphql_jwt.shortcuts import create_refresh_token
from users.jwt import decode_refresh_token, loggable
from graphql_jwt.decorators import login_required
from datetime import datetime, timedelta
from django.utils import timezone
import logging
import re
import json
from django.utils.translation import gettext as _
from .legal.documents import TERMS, PRIVACY, DELETION
from graphql import GraphQLError
from .decorators import (
    rate_limit, 
    check_suspicious_activity, 
    require_trust_score,
    check_activity_requirements,
    log_achievement_activity
)
from .graphql_employee import (
    EmployeeQueries, EmployeeMutations,
    BusinessEmployeeType, EmployerBusinessType
)
from .referral_mutations import SetReferrer, CheckReferralStatus
from django.conf import settings
from security.s3_utils import (
    generate_presigned_put,
    build_s3_key,
    public_s3_url,
    generate_presigned_post,
)
from security.didit import (
    DiditAPIError,
    DiditConfigurationError,
    build_didit_callback_url,
    create_didit_session,
    sync_didit_session,
)
from django.core.cache import cache
import base64
import secrets
from blockchain.rewards_service import ConfioRewardsService
from blockchain.algorand_client import get_algod_client
from payroll.models import PayrollItem
from send.models import SendTransaction
from payments.models import PaymentTransaction
from notifications.models import NotificationType
from notifications.utils import create_notification
from achievements.services.referral_rewards import get_primary_algorand_address, to_micro
from algosdk import encoding as algo_encoding, transaction as algo_transaction
from algosdk import error as algo_error
from users.models_unified import UnifiedTransactionTable
from users.migration_safety import (
    get_address_reassignment_blocker,
    inspect_address_migration_risk,
)
# Removed circular import - P2PPaymentMethodType will be referenced by string

User = get_user_model()
logger = logging.getLogger(__name__)
REFERRAL_CLAIM_CACHE_PREFIX = "referral-claim:"
REFERRAL_CLAIM_SESSION_TTL = 10 * 60  # seconds


def _referral_claim_cache_key(token: str) -> str:
	return f"{REFERRAL_CLAIM_CACHE_PREFIX}{token}"


# Shown when a client asks to move a reward out of the DB before claims open.
# Deliberately not an error about wallets or chains: the reward is safe and
# recorded, it simply has nowhere to go until CONFIO has a market.
REWARD_CLAIMS_LOCKED_MESSAGE = (
	"Tus $CONFIO ya están guardados en tu cuenta. Podrás retirarlos cuando "
	"$CONFIO se lance al mercado."
)


def _reward_claims_locked() -> bool:
	"""True while rewards live only in the DB (pre-DEX).

	Older app builds still call the Algorand claim mutations, so the refusal
	has to live on the server: it is what keeps a stale client from failing
	with a message about an Algorand wallet the user never had.
	"""
	return not bool(getattr(settings, 'REWARD_CLAIMS_UNLOCKED', False))


def _breakdown_bsc_address(jwt_context, user):
	"""The JWT account's bsc_address, from an ALREADY-validated context.

	cusd_plus._active_bsc_address re-resolves the context with
	required_permission=None, which would hand a balance to an employee whose
	view_balance was revoked. The breakdown resolver validates once, up front,
	and passes that context here.
	"""
	idx = jwt_context.get('account_index', 0)
	if jwt_context.get('account_type') == 'business' and jwt_context.get('business_id'):
		account = Account.objects.filter(
			business_id=jwt_context['business_id'], account_type='business', account_index=idx,
		).first()
	else:
		account = Account.objects.filter(
			user=user, account_type='personal', account_index=idx,
		).first()
	return (account.bsc_address or None) if account else None


def _referral_reward_totals(user):
	"""(pending, earned) referral CONFIO for a user, across both roles.

	'pending' means the qualifying deposit hasn't happened — the user does not
	own it. 'eligible' means earned and recorded. One place decides which
	bucket a status falls in, so the balance surfaces cannot disagree.
	"""
	def _sum(role_field, status_field, amount_field, statuses):
		total = UserReferral.objects.filter(
			deleted_at__isnull=True,
			**{role_field: user, f"{status_field}__in": statuses},
		).aggregate(total=Sum(amount_field))['total']
		return total or Decimal('0')

	# Once the fee-referral commission replaced the US$5 bonus, a pending
	# bonus can never become earned: never show it as pending or locked.
	from cusd_plus.fee_referral import confio_bonus_ended
	if confio_bonus_ended():
		pending = Decimal('0')
	else:
		pending = (
			_sum('referred_user', 'referee_reward_status', 'reward_referee_confio', ['pending'])
			+ _sum('referrer_user', 'referrer_reward_status', 'reward_referrer_confio', ['pending'])
		)
	earned = (
		_sum('referred_user', 'referee_reward_status', 'reward_referee_confio', ['eligible'])
		+ _sum('referrer_user', 'referrer_reward_status', 'reward_referrer_confio', ['eligible'])
	)
	return pending, earned


def _record_referral_claim_payout(*, user, referral, event, claim_amount, tx_id):
	reward_timestamp = timezone.now()
	with db_transaction.atomic():
		if referral:
			referral.reward_claimed_at = reward_timestamp
			
			# Robustly determine actor role
			raw_role = (getattr(event, "actor_role", "") or "")
			actor_role = raw_role.strip().lower() if raw_role else ""
			
			# Fallback: if actor_role missing/invalid, deduce from user IDs
			if not actor_role and event:
				if user.id == referral.referred_user_id:
					actor_role = 'referee'
				elif referral.referrer_user_id and user.id == referral.referrer_user_id:
					actor_role = 'referrer'

			if actor_role == 'referee':
				if (
					referral.referee_confio_awarded is None
					or referral.referee_confio_awarded <= Decimal('0')
				):
					referral.referee_confio_awarded = (
						referral.reward_referee_confio or claim_amount
					)
				referral.referee_reward_status = 'claimed'
			elif actor_role == 'referrer':
				if (
					referral.referrer_confio_awarded is None
					or referral.referrer_confio_awarded <= Decimal('0')
				):
					referral.referrer_confio_awarded = (
						referral.reward_referrer_confio or claim_amount
					)
				referral.referrer_reward_status = 'claimed'
				
			if (
				referral.referee_reward_status == 'claimed'
				and referral.referrer_reward_status in {'claimed', 'pending', 'failed'}
			):
				referral.reward_status = 'claimed'
			referral.save(
				update_fields=[
					'reward_claimed_at',
					'reward_referee_confio',
					'reward_status',
					'referee_confio_awarded',
					'referrer_confio_awarded',
					'referee_reward_status',
					'referrer_reward_status',
					'updated_at',
				]
			)

		event.reward_status = 'claimed'
		event.reward_tx_id = tx_id
		event.error = ""
		event.save(update_fields=['reward_status', 'reward_tx_id', 'error', 'updated_at'])

		# Update placeholder events for THIS specific actor role only
		# to avoid marking the other party's event as claimed
		# (We re-derive actor_role from event if needed, but we already have robust actor_role above)
		placeholder_filters = {
			"trigger": "referral_pending",
			"reward_status__in": ["pending", "eligible"],
		}
		if referral:
			placeholder_filters["referral"] = referral
		else:
			placeholder_filters["user"] = user

		# CRITICAL: Only update events for the same actor_role
		if actor_role:
			placeholder_filters["actor_role__iexact"] = actor_role

		updated_count = ReferralRewardEvent.objects.filter(**placeholder_filters).update(
			reward_status='claimed',
			error="",
			updated_at=reward_timestamp,
		)

		if claim_amount <= Decimal('0'):
			return

		# Key on the ENTITLEMENT, not the event. A leg is owed once per
		# (referral, role) no matter how many events describe it — and since a
		# deposit and its conversion are both paying triggers, one leg really
		# can end up with two eligible events. Keying on event.id gave those two
		# different reference_keys, so the uniqueness constraint never saw a
		# collision and the leg could be credited twice. Falls back to the event
		# only when there is no referral to key on.
		if referral:
			ref_key_parts = [str(referral.id), (actor_role or 'referee')]
		else:
			ref_key_parts = ['event', str(event.id)]
		if user:
			ref_key_parts.append(str(user.id))
		reference_key = ":".join(ref_key_parts)

		# Serialize on the user's balance row BEFORE the existence check.
		# Unlocked, this was a classic check-then-act: two workers finalizing
		# the same claim both saw no ledger row and both credited it. The lock
		# is what makes the check meaningful, since every writer for this claim
		# targets this same row; the unique constraint on
		# (reference_type, reference_id) is the backstop for anything that
		# reaches the ledger by another path.
		balance, _ = ConfioRewardBalance.objects.get_or_create(user=user)
		balance = ConfioRewardBalance.objects.select_for_update().get(pk=balance.pk)

		paid_qs = ConfioRewardTransaction.objects.filter(
			reference_type='referral_claim',
			reference_id=reference_key,
		)
		if referral and user:
			# Every ledger row written before the key changed uses the old
			# "event:referral:user" format, so the new key matches none of them
			# — and all 41 rows on production are in that format. Without this,
			# reopening claims would credit each already-paid leg a second time.
			#
			# The suffix identifies the leg: the two legs of one referral belong
			# to different users, so ":referral:user" cannot collide across
			# roles.
			paid_qs = paid_qs | ConfioRewardTransaction.objects.filter(
				reference_type='referral_claim',
				reference_id__endswith=f":{referral.id}:{user.id}",
			)
		if paid_qs.exists():
			return

		ConfioRewardBalance.objects.filter(pk=balance.pk).update(
			total_unlocked=F('total_unlocked') + claim_amount,
			total_earned=F('total_earned') + claim_amount,
		)
		balance.refresh_from_db()
		ConfioRewardTransaction.objects.create(
			user=user,
			transaction_type='unlocked',
			amount=claim_amount,
			balance_after=balance.total_unlocked,
			reference_type='referral_claim',
			reference_id=reference_key,
			description='Bono por invitar',
		)

		user_address = get_primary_algorand_address(user)
		reward_identifier = f"referral_claim:{reference_key}"
		amount_str = format(claim_amount.normalize(), 'f')
		if '.' in amount_str:
			amount_str = amount_str.rstrip('0').rstrip('.')
		defaults = {
			'amount': amount_str,
			'token_type': 'CONFIO',
			'status': 'CONFIRMED',
			'transaction_hash': tx_id or '',
			'sender_user': None,
			'sender_business': None,
			'sender_type': 'external',
			'sender_display_name': 'Confío Rewards',
			'sender_phone': '',
			'sender_address': 'ConfioRewardsVault',
			'counterparty_user': user,
			'counterparty_business': None,
			'counterparty_type': 'user',
			'counterparty_display_name': user.get_full_name() or user.username or user.email or 'Tú',
			'counterparty_phone': '',
			'counterparty_address': user_address or '',
			'description': 'Bono por invitar',
			'invoice_id': None,
			'payment_reference_id': reward_identifier,
			'payment_transaction_id': None,
			'from_address': 'ConfioRewardsVault',
			'to_address': user_address or '',
			'is_invitation': False,
			'invitation_claimed': False,
			'invitation_reverted': False,
			'invitation_expires_at': None,
			'transaction_date': reward_timestamp,
			'referral_reward_event': event,
		}
		UnifiedTransactionTable.objects.update_or_create(
			transaction_type='reward',
			payment_reference_id=reward_identifier,
			defaults=defaults,
		)


def _repair_referral_box(
	service: ConfioRewardsService,
	referral,
	event,
	referee_address: str,
	referrer_address: str,
) -> None:
	referee_confio = (
		referral.reward_referee_confio
		or event.referee_confio
		or Decimal('0')
	)
	referrer_confio = (
		referral.reward_referrer_confio
		or event.referrer_confio
		or Decimal('0')
	)
	if referee_confio <= Decimal('0'):
		raise ValueError("No referee CONFIO configured for this referral")

	reward_cusd_micro = int(
		(referee_confio * Decimal(service.get_confio_price_micro_cusd())).to_integral_value()
	)

	service.mark_eligibility(
		user_address=referee_address,
		reward_cusd_micro=reward_cusd_micro,
		referee_confio_micro=to_micro(referee_confio),
		referrer_confio_micro=to_micro(referrer_confio),
		referrer_address=referrer_address if referrer_confio > Decimal('0') else None,
	)


def _sync_onchain_claim_if_needed(*, user, referral, event, user_address, claim_amount):
	if not user_address:
		return False

	try:
		service = ConfioRewardsService()
		addr_bytes = algo_encoding.decode_address(user_address)
		box_state = service._read_user_box(addr_bytes)
	except Exception:
		logger.debug(
			"Unable to inspect on-chain referral box for %s", user_address, exc_info=True
		)
		return False

	if not box_state:
		return False

	# Determine if this is a referee or referrer claim based on actor_role
	actor_role = (event.actor_role or '').lower()

	if actor_role == 'referrer':
		eligible_micro = box_state.get("ref_amount", 0)
		claimed_flag = box_state.get("ref_claimed_flag", 0)
	else:
		# _read_user_box returns eligible_amount/claimed_flag. This branch used
		# to ask for "amount"/"claimed", keys that do not exist, so both came
		# back 0 for EVERY referee — and 0/0 fell through the check below as
		# "already claimed", crediting total_unlocked for a payout that never
		# happened.
		eligible_micro = box_state.get("eligible_amount", 0)
		claimed_flag = box_state.get("claimed_flag", 0)

	# Positive evidence only. The chain has to SAY this leg was claimed before
	# we write a payout into the ledger. An empty or unreadable allocation is
	# not proof of payment — under the old "not (eligible > 0 and unclaimed)"
	# test, a user with no allocation at all was recorded as paid.
	if claimed_flag != 1:
		return False

	logger.info(
		"[referral_claim_sync] Detected claimed state user=%s actor_role=%s eligible_micro=%s claimed_flag=%s",
		getattr(user, "id", None),
		actor_role,
		eligible_micro,
		claimed_flag,
	)
	_record_referral_claim_payout(
		user=user,
		referral=referral,
		event=event,
		claim_amount=claim_amount,
		tx_id="already-claimed",
	)
	return True

def jwt_payload_handler(user):
	"""Add auth_token_version to the JWT payload"""
	# Ensure user has auth_token_version
	if not hasattr(user, 'auth_token_version'):
		user.auth_token_version = 1
		user.save()
	
	# Get current timestamp
	now = datetime.utcnow()
	
	# Create the payload with all required fields
	payload = {
		'user_id': user.id,
		'username': user.get_username(),
		'origIat': int(now.timestamp()),
		'auth_token_version': user.auth_token_version,
		'exp': int((now + timedelta(days=7)).timestamp()),  # 7 days for access token
		'type': 'access'  # Indicate this is an access token
	}
	return payload

class PendingModalEnum(graphene.Enum):
	NONE = 'NONE'
	ICP = 'ICP'
	RATING = 'RATING'


class RatingActionEnum(graphene.Enum):
	FEEDBACK = 'FEEDBACK'
	STORE = 'STORE'
	SKIP = 'SKIP'


class UserType(DjangoObjectType):
	# Define explicit safe fields
	is_identity_verified = graphene.Boolean()
	is_otp_verified = graphene.Boolean()
	last_verified_date = graphene.DateTime()
	verification_status = graphene.String()
	accounts = graphene.List(lambda: AccountType)
	is_staff = graphene.Boolean()
	requires_backup_completion = graphene.Boolean()

	# Post-deposit ICP/Rating modal coordinator (server-driven priority).
	pending_modal = graphene.Field(PendingModalEnum, description="Which onboarding modal (if any) should the client render next: ICP > RATING > NONE")
	confio_icp_captured_at = graphene.DateTime()
	confio_rating_prompted_at = graphene.DateTime()

	# Status tier (referral-count-gated)
	status_tier = graphene.String(description="Referral tier: member, early_supporter, community_builder, embajador")
	referral_count = graphene.Int(description="Number of successful referrals")
	next_tier_name = graphene.String(description="Name of the next tier to unlock (null if max)")
	next_tier_referrals_needed = graphene.Int(description="Referrals still needed for next tier (0 if max)")
	is_referral_verified = graphene.Boolean(description="Verified Badge: earned by having 1+ referral with claimable/claimed reward")

	# Explicitly define sensitive fields to enforce security
	phone_number = graphene.String()
	phone_key = graphene.String(description="Own account only")
	email = graphene.String()
	country = graphene.String(description="ISO-2 country the viewer lives in (residence). Own account only; phoneCountry is the phone number's country.")
	direct_receive_status = graphene.String(description="ok | nudge | blocked: direct personal sends to this account (users/direct_receive.py). Own account only.")

	class Meta:
		model = User
		# Include all fields, but our explicit definitions above take precedence
		fields = ('id', 'username', 'email', 'first_name', 'last_name', 'phone_country', 'phone_number', 'backup_provider', 'created_at')

	def resolve_phone_key(self, info):
		# Own account only, like phone_number: a send names its sender and
		# recipient through this type, and an account's verified number never
		# reaches another person.
		viewer = getattr(info.context, 'user', None)
		if viewer is None or not getattr(viewer, 'is_authenticated', False) or viewer.pk != self.pk:
			return None
		return getattr(self, 'phone_key', None)

	def resolve_phone_number(self, info):
		"""
		SECURITY: Only return phone_number if the requesting user IS this user.
		Prevents PII leakage through related objects (e.g., recipient_user in transactions).
		"""
		user = info.context.user
		if not user.is_authenticated:
			return None
		# Allow if it's the user's own data
		if str(user.id) == str(self.id):
			return self.phone_number
		# Otherwise hide it
		return None

	def resolve_first_name(self, info):
		"""Names go only where users/name_visibility.can_see_name allows:
		the person, staff, people they have moved money with, their business
		team and payroll. A username or a list never resolves a stranger's name."""
		from users.name_visibility import can_see_name
		return self.first_name if can_see_name(info, self) else ''

	def resolve_last_name(self, info):
		from users.name_visibility import can_see_name
		return self.last_name if can_see_name(info, self) else ''

	def resolve_direct_receive_status(self, info):
		user = info.context.user
		if not user.is_authenticated or str(user.id) != str(self.id):
			return None
		from users.direct_receive import status
		return status(self)

	def resolve_country(self, info):
		"""Own account only: where someone lives is not for other viewers."""
		user = info.context.user
		if not user.is_authenticated or str(user.id) != str(self.id):
			return None
		from security.geo import country_of
		return country_of(self) or None

	def resolve_requires_backup_completion(self, info):
		user = info.context.user
		if not user.is_authenticated:
			return False
		if str(user.id) != str(self.id):
			return False
		return bool(getattr(self, 'requires_backup_completion', False))

	def resolve_email(self, info):
		"""
		SECURITY: Only return email if the requesting user IS this user.
		"""
		user = info.context.user
		if not user.is_authenticated:
			return None
		# Allow if it's the user's own data
		if str(user.id) == str(self.id):
			return self.email
		# Otherwise hide it
		return None

	def resolve_is_staff(self, info):
		user = info.context.user
		if not user.is_authenticated:
			return False
		if str(user.id) == str(self.id):
			return bool(self.is_staff)
		return bool(user.is_staff)

	def resolve_is_otp_verified(self, info):
		user = info.context.user
		if not user.is_authenticated:
			return False
		if str(user.id) != str(self.id):
			return False
		is_verified = getattr(user, 'is_verified', None)
		return bool(callable(is_verified) and is_verified())


	def resolve_status_tier(self, info):
		"""A public badge, like the checkmark below (users/status_badges.py)."""
		user = info.context.user
		if not user.is_authenticated:
			return None
		return self.status_tier

	def resolve_referral_count(self, info):
		user = info.context.user
		if not user.is_authenticated or str(user.id) != str(self.id):
			return None
		return self.referral_count

	def resolve_next_tier_name(self, info):
		user = info.context.user
		if not user.is_authenticated or str(user.id) != str(self.id):
			return None
		return self.next_tier_info['next_tier']

	def resolve_next_tier_referrals_needed(self, info):
		user = info.context.user
		if not user.is_authenticated or str(user.id) != str(self.id):
			return None
		return self.next_tier_info['referrals_needed']

	def resolve_is_referral_verified(self, info):
		"""Verified Badge — visible to everyone (not just self). This is a
		public trust signal, like Instagram's checkmark."""
		return self.is_referral_verified

	def resolve_is_identity_verified(self, info):
		return self.is_identity_verified
	
	def resolve_last_verified_date(self, info):
		return self.last_verified_date
	
	def resolve_verification_status(self, info):
		return self.verification_status
	
	def resolve_accounts(self, info):
		# NOT self-only, deliberately. A business owner legitimately reads their
		# employees' accounts through currentBusinessEmployees (which is already
		# scoped to that owner's business) — PayrollSetupWizard needs account.id
		# and accountType to create payroll recipients. Making this self-only
		# breaks payroll setup.
		#
		# Cross-user EXPOSURE is closed at the entry points instead: Query.user
		# is self-only, and the remaining nested paths carry their own scoping.
		return Account.objects.filter(user=self).select_related('business')

	def resolve_pending_modal(self, info):
		"""Server-driven modal coordinator. ICP > RATING > NONE.

		Only the user themselves sees their own pending modal (privacy: the
		field could appear on UserType in transaction edges, etc.).
		"""
		user = getattr(info.context, 'user', None)
		if not user or not getattr(user, 'is_authenticated', False):
			return PendingModalEnum.NONE
		if str(user.id) != str(self.id):
			return PendingModalEnum.NONE
		if self.first_cusd_acquired_at and not self.confio_icp_captured_at:
			return PendingModalEnum.ICP
		if self.rating_prompt_due_at and not self.confio_rating_prompted_at:
			return PendingModalEnum.RATING
		return PendingModalEnum.NONE

	def resolve_confio_icp_captured_at(self, info):
		user = getattr(info.context, 'user', None)
		if not user or not getattr(user, 'is_authenticated', False):
			return None
		if str(user.id) != str(self.id):
			return None
		return self.confio_icp_captured_at

	def resolve_confio_rating_prompted_at(self, info):
		user = getattr(info.context, 'user', None)
		if not user or not getattr(user, 'is_authenticated', False):
			return None
		if str(user.id) != str(self.id):
			return None
		return self.confio_rating_prompted_at

class IdentityVerificationType(DjangoObjectType):
    status_detail = graphene.String()
    requires_manual_review = graphene.Boolean()

    class Meta:
        model = IdentityVerification
        fields = ('id', 'user', 'verified_first_name', 'verified_last_name', 'verified_date_of_birth', 'verified_nationality', 'verified_address', 'verified_address_neighborhood', 'verified_city', 'verified_state', 'verified_country', 'verified_postal_code', 'document_type', 'document_number', 'document_issuing_country', 'document_expiry_date', 'status', 'verified_by', 'verified_at', 'rejected_reason', 'created_at', 'updated_at')

    def resolve_verified_at(self, info):
        # Fallback to updated_at/created_at if verified_at is missing
        try:
            return self.verified_at or self.updated_at or self.created_at
        except Exception:
            return None

    def resolve_status_detail(self, info):
        return getattr(self, 'status_detail', '')

    def resolve_requires_manual_review(self, info):
        return bool(getattr(self, 'requires_manual_review', False))

class BusinessType(DjangoObjectType):
    is_verified = graphene.Boolean()
    verification_status = graphene.String()
    last_verified_date = graphene.DateTime()

    class Meta:
        model = Business
        fields = ('id', 'name', 'description', 'category', 'business_registration_number', 'address', 'created_at', 'updated_at')

    def resolve_is_verified(self, info):
        from security.identity_status import is_business_verified
        return is_business_verified(self.id)

    def resolve_verification_status(self, info):
        from security.identity_status import business_status
        return business_status(self.id)

    def resolve_last_verified_date(self, info):
        from security.identity_status import business_kyb
        iv = business_kyb(self.id)
        return (iv.verified_at or iv.updated_at or iv.created_at) if iv else None


COUNTRY_DISPLAY_MIN = 5


class CountryStatType(graphene.ObjectType):
    """Per-country verified user count for the LATAM community screen"""
    country_iso = graphene.String(required=True)
    country_name = graphene.String(required=True)
    verified_count = graphene.Int(required=True)


class StatsSummaryType(graphene.ObjectType):
    """Lightweight real-time stats for the $CONFIO info screen"""
    total_users = graphene.Int()
    didit_verified_users = graphene.Int()
    active_users_30d = graphene.Int()
    users_new_7d = graphene.Int()
    protected_savings = graphene.Float()
    total_value_locked = graphene.Float()
    usdy_reserve = graphene.Float()  # USD value of the USDY backing cUSD+ (BSC vault)
    cusd_bsc_circulating = graphene.Float()  # Universal cUSD owed to holders
    cusd_bsc_reserve = graphene.Float()  # USDT reserved for cUSD holders, excluding fees
    ondo_stocks_tvl = graphene.Float()  # Cached market value held by confirmed Confío stock traders
    circulating_cusd = graphene.Float()
    presale_cusd_raised = graphene.Float()
    presale_cusd_raised_7d = graphene.Float()
    daily_transactions = graphene.Int()
    users_by_country = graphene.NonNull(
        graphene.List(graphene.NonNull(CountryStatType))
    )
    stats_source = graphene.String()
    stats_as_of = graphene.DateTime()
    cusd_asset_id = graphene.String()
    cusd_app_id = graphene.String()
    cusd_asset_pera_url = graphene.String()
    cusd_app_pera_url = graphene.String()


class ReferralRewardEventType(DjangoObjectType):
    claimable_confio = graphene.Decimal()
    trigger_display = graphene.String()

    class Meta:
        model = ReferralRewardEvent
        fields = (
            "id",
            "referral",
            "user",
            "trigger",
            "actor_role",
            "amount",
            "transaction_reference",
            "occurred_at",
            "reward_status",
            "referee_confio",
            "referrer_confio",
            "reward_tx_id",
            "error",
            "metadata",
            "created_at",
            "updated_at",
        )

    def resolve_trigger_display(self, info):
        return self.get_trigger_display()

    def resolve_claimable_confio(self, info):
        referral = getattr(self, "referral", None)
        actor_role = (getattr(self, "actor_role", "") or "").lower()

        if not referral:
            return self.referrer_confio if actor_role == 'referrer' else self.referee_confio

        service = ConfioRewardsService()

        # Referrer bonus
        if actor_role == 'referrer':
            referee_address = get_primary_algorand_address(referral.referred_user)
            if not referee_address:
                return referral.reward_referrer_confio or self.referrer_confio
            try:
                box = service._read_user_box(algo_encoding.decode_address(referee_address))
                if (
                    box
                    and box.get("ref_amount", 0) > 0
                    and box.get("ref_claimed_flag", 0) == 0
                ):
                    return Decimal(box["ref_amount"]) / Decimal(1_000_000)
            except Exception:
                pass
            return referral.reward_referrer_confio or self.referrer_confio

        # Referee claim
        user_address = get_primary_algorand_address(referral.referred_user)
        if not user_address:
            return referral.reward_referee_confio or self.referee_confio

        try:
            amount = service.get_claimable_amount(user_address)
            if amount is not None and amount > Decimal("0"):
                return amount
        except Exception:
            pass

        return referral.reward_referee_confio or self.referee_confio

class EmployeePermissionsType(graphene.ObjectType):
	"""Employee permissions object type"""
	viewBalance = graphene.Boolean()
	sendFunds = graphene.Boolean()
	acceptPayments = graphene.Boolean()
	viewTransactions = graphene.Boolean()
	manageEmployees = graphene.Boolean()
	viewBusinessAddress = graphene.Boolean()
	viewAnalytics = graphene.Boolean()
	editBusinessInfo = graphene.Boolean()
	manageBankAccounts = graphene.Boolean()
	manageP2p = graphene.Boolean()
	createInvoices = graphene.Boolean()
	manageInvoices = graphene.Boolean()
	exportData = graphene.Boolean()


class WalletAnchorsType(graphene.ObjectType):
	"""
	The caller's OWN personal-account addresses, for anchoring wallet recovery.

	Both addresses derive from the same client-side master secret, so the client
	only needs one of them to prove a candidate secret is the right one — but
	BSC-only accounts (Algorand deprecated) have no algorand_address at all, and
	without any anchor an unanchored Drive scan can adopt the oldest decryptable
	backup over a good local wallet.

	Returned together in ONE read on purpose: fetching them in two requests let
	the two anchors come from different wallet generations if a migration landed
	in between, which could either resurrect a stale backup or deny a valid one.
	"""
	algorand_address = graphene.String()
	bsc_address = graphene.String()


class AccountType(DjangoObjectType):
	# Define computed fields explicitly
	account_id = graphene.String()
	display_name = graphene.String()
	avatar_letter = graphene.String()
	
	# Employee-related fields
	is_employee = graphene.Boolean()
	employee_role = graphene.String()
	employee_permissions = graphene.Field(EmployeePermissionsType)
	employee_record_id = graphene.ID()
	
	class Meta:
		model = Account
		fields = ('id', 'user', 'account_type', 'account_index', 'business', 'created_at', 'last_login_at', 'algorand_address', 'is_keyless_migrated')
		# Note: algorand_address added back for payroll delegate matching.
		#
		# bsc_address is deliberately NOT here. AccountType is reachable via
		# UserType.accounts, and resolve_user(id:) lets ANY authenticated caller
		# fetch ANY user ("can add more restrictions later"), so anything added
		# to this type is readable for arbitrary users. An address is public
		# on-chain, but its association with a named person or business is not —
		# that is what the viewBusinessAddress permission exists to protect.
		# Wallet recovery gets `myWalletAnchors` below instead: same data, scoped
		# to the caller. algorand_address being already exposed here is a
		# pre-existing leak, not a licence to widen it.
	
	@classmethod
	def get_queryset(cls, queryset, info):
		# This ensures we can handle both Account querysets and mixed lists
		return queryset
	
	def resolve_account_id(self, info):
		if hasattr(self, 'account_id'):
			return self.account_id
		# Generate account_id
		# For business accounts (both owned and employee), include business_id
		if self.account_type == 'business' and self.business:
			return f"business_{self.business.id}_{self.account_index}"
		return f"{self.account_type}_{self.account_index}"
	
	def resolve_display_name(self, info):
		# Personal accounts first: Account.display_name (the model property)
		# carries the full name, so it may not short-circuit the name rule.
		if self.account_type == 'personal':
			user = self.user
			from users.name_visibility import can_see_name
			if (user.first_name or user.last_name) and can_see_name(info, user):
				return f"Personal - {user.first_name} {user.last_name}".strip()
			return f"Personal - {user.username}"
		if hasattr(self, 'display_name'):
			return self.display_name
		elif self.business:
			# Check if this is an employee account
			if getattr(self, 'is_employee', False):
				return f"{self.business.name} (Empleado)"
			return f"Negocio - {self.business.name}"
		return "Account"
	
	def resolve_is_employee(self, info):
		return getattr(self, 'is_employee', False)
	
	def resolve_employee_role(self, info):
		return getattr(self, 'employee_role', None)
	
	# Note: resolve_algorand_address removed - client computes addresses on-demand
	# The client will generate unique addresses based on OAuth subject + account context
	# and update the server via updateAccountAlgorandAddress mutation when needed
	
	def resolve_employee_permissions(self, info):
		permissions = getattr(self, 'employee_permissions', None)
		if not permissions:
			return None
		
		# Create EmployeePermissionsType object with camelCase field names
		return EmployeePermissionsType(
			viewBalance=permissions.get('view_balance', False),
			sendFunds=permissions.get('send_funds', False),
			acceptPayments=permissions.get('accept_payments', False),
			viewTransactions=permissions.get('view_transactions', False),
			manageEmployees=permissions.get('manage_employees', False),
			viewBusinessAddress=permissions.get('view_business_address', False),
			viewAnalytics=permissions.get('view_analytics', False),
			editBusinessInfo=permissions.get('edit_business_info', False),
			manageBankAccounts=permissions.get('manage_bank_accounts', False),
			manageP2p=permissions.get('manage_p2p', False),
			createInvoices=permissions.get('create_invoices', False),
			manageInvoices=permissions.get('manage_invoices', False),
			exportData=permissions.get('export_data', False)
		)
	
	def resolve_employee_record_id(self, info):
		return getattr(self, 'employee_record_id', None)
	
	def resolve_avatar_letter(self, info):
		if hasattr(self, 'avatar_letter'):
			return self.avatar_letter
		# Generate avatar letter for regular accounts
		display_name = self.resolve_display_name(info)
		return display_name[0].upper() if display_name else 'A'


class CountryType(DjangoObjectType):
	class Meta:
		model = Country
		fields = ('id', 'code', 'name', 'flag_emoji', 'currency_code', 'currency_symbol', 
		         'requires_identification', 'identification_name', 'identification_format',
		         'account_number_length', 'supports_phone_payments', 'is_active', 'display_order')


class BankType(DjangoObjectType):
	account_type_choices = graphene.List(graphene.String)
	
	class Meta:
		model = Bank
		fields = ('id', 'country', 'code', 'name', 'short_name', 'supports_checking', 
		         'supports_savings', 'supports_payroll', 'is_active', 'display_order')
	
	def resolve_account_type_choices(self, info):
		return [choice[0] for choice in self.get_account_type_choices()]


class BankInfoType(DjangoObjectType):
	# Define computed fields explicitly
	masked_account_number = graphene.String()
	full_bank_name = graphene.String()
	summary_text = graphene.String()
	requires_identification = graphene.Boolean()
	identification_label = graphene.String()
	payment_details = graphene.JSONString()
	provider_metadata = graphene.JSONString()
	payment_method = graphene.Field('p2p_exchange.schema.P2PPaymentMethodType')
	ramp_payment_method = graphene.Field('ramps.schema.RampPaymentMethodCatalogType')
	
	class Meta:
		model = BankInfo
		fields = ('id', 'account', 'country', 'bank', 'account_holder_name', 'account_number',
		         'account_type', 'identification_number', 'phone_number', 'email', 'username', 'provider_metadata', 'is_default',
		         'is_public', 'is_verified', 'verified_at', 'created_at', 'updated_at')
	
	def resolve_masked_account_number(self, info):
		return self.get_masked_account_number()
	
	def resolve_full_bank_name(self, info):
		return self.full_bank_name
	
	def resolve_summary_text(self, info):
		return self.summary_text
	
	def resolve_requires_identification(self, info):
		return self.requires_identification
	
	def resolve_identification_label(self, info):
		return self.identification_label
	
	def resolve_payment_details(self, info):
		return self.get_payment_details()

	def resolve_provider_metadata(self, info):
		return self.provider_metadata or {}
	
	def resolve_payment_method(self, info):
		return self.payment_method

	def resolve_ramp_payment_method(self, info):
		if getattr(self, 'ramp_payment_method', None):
			return self.ramp_payment_method
		payment_method = getattr(self, 'payment_method', None)
		if not payment_method:
			return None
		try:
			from ramps.models import RampPaymentMethod
			return RampPaymentMethod.objects.filter(
				code=payment_method.name.upper().replace('_', '-'),
				country_code=(payment_method.country_code or '').upper(),
			).first()
		except Exception:
			return None


# Achievement System GraphQL Types
class AchievementTypeType(DjangoObjectType):
	# Define computed fields explicitly
	reward_display = graphene.String()
	
	class Meta:
		model = AchievementType
		fields = ('id', 'slug', 'name', 'description', 'category', 'icon_emoji', 'color',
				 'confio_reward', 'is_repeatable', 'requires_manual_review', 'is_active', 
				 'display_order', 'created_at', 'updated_at')
	
	def resolve_reward_display(self, info):
		return self.reward_display


class UserAchievementType(DjangoObjectType):
	# Define computed fields explicitly
	can_claim_reward = graphene.Boolean()
	reward_amount = graphene.Decimal()
	
	class Meta:
		model = UserAchievement
		fields = ('id', 'user', 'achievement_type', 'status', 'earned_at', 
				 'claimed_at', 'progress_data', 'earned_value', 'expires_at',
				 'device_fingerprint_hash', 'claim_ip_address', 'security_metadata',
				 'created_at', 'updated_at')
	
	def resolve_can_claim_reward(self, info):
		return self.can_claim_reward
	
	def resolve_reward_amount(self, info):
		return self.reward_amount


class InfluencerReferralType(DjangoObjectType):
	influencer_user = graphene.Field(lambda: UserType)
	viewer_reward_event_id = graphene.ID()
	referrer_reward_event_id = graphene.ID()
	referee_reward_event_id = graphene.ID()

	class Meta:
		model = InfluencerReferral
		fields = ('id', 'referred_user', 'referrer_identifier', 'referrer_user', 'status',
				 'first_transaction_at', 'total_transaction_volume', 'referrer_confio_awarded',
				 'referee_confio_awarded', 'reward_claimed_at', 'attribution_data',
				 'reward_referee_confio', 'reward_referrer_confio',
				 'referee_reward_status', 'referrer_reward_status',
				 'created_at', 'updated_at')

	def resolve_influencer_user(self, info):
		# Its names go through UserType.resolve_first_name (name_visibility):
		# naming someone your referrer does not reveal who they are.
		return getattr(self, 'referrer_user', None)

	def resolve_viewer_reward_event_id(self, info):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		return _resolve_reward_event_id(self, user=user)

	def resolve_referrer_reward_event_id(self, info):
		return _resolve_reward_event_id(self, getattr(self, 'referrer_user', None), role='referrer')

	def resolve_referee_reward_event_id(self, info):
		return _resolve_reward_event_id(self, getattr(self, 'referred_user', None), role='referee')


def _normalize_provider_metadata(provider_metadata):
	if not provider_metadata:
		return {}
	if isinstance(provider_metadata, str):
		try:
			parsed = json.loads(provider_metadata)
		except ValueError:
			return {}
		provider_metadata = parsed
	if not isinstance(provider_metadata, dict):
		return {}
	normalized = {}
	for key, value in provider_metadata.items():
		if value is None:
			continue
		cleaned = str(value).strip()
		if cleaned:
			normalized[str(key)] = cleaned
	return normalized


def _resolve_reward_event_id(referral_obj, user, role=None):
	"""Fetch latest relevant reward event id for a referral/user/role"""
	if not user or not getattr(referral_obj, 'id', None):
		return None
	try:
		qs = ReferralRewardEvent.objects.filter(
			referral_id=referral_obj.id,
			user=user,
		)
		if role:
			qs = qs.filter(actor_role=role)
		event = (
			qs.filter(reward_status__in=['eligible', 'pending'])
			.order_by('-occurred_at')
			.first()
			or qs.order_by('-occurred_at').first()
		)
		return str(event.id) if event else None
	except Exception:
		return None


class TikTokViralShareType(DjangoObjectType):
	# Define computed fields explicitly
	has_required_hashtags = graphene.Boolean()
	performance_tier = graphene.String()
	
	class Meta:
		model = TikTokViralShare
		fields = ('id', 'user', 'achievement', 'tiktok_url', 'tiktok_username', 'hashtags_used',
				 'share_type', 'status', 'view_count', 'like_count', 'share_count',
				 'base_confio_reward', 'view_bonus_confio', 'total_confio_awarded',
				 'verified_by', 'verified_at', 'verification_notes', 'created_at', 'updated_at')
	
	def resolve_has_required_hashtags(self, info):
		return self.has_required_hashtags
	
	def resolve_performance_tier(self, info):
		return self.performance_tier


class InfluencerStatsType(graphene.ObjectType):
	"""Stats for a specific TikTok influencer"""
	total_referrals = graphene.Int()
	active_referrals = graphene.Int()
	converted_referrals = graphene.Int()
	total_volume = graphene.Float()
	total_confio_earned = graphene.Float()
	is_ambassador_eligible = graphene.Boolean()


class AmbassadorBenefitsType(graphene.ObjectType):
	"""Ambassador tier benefits"""
	referral_bonus = graphene.Float()
	viral_rate = graphene.Float()
	custom_code = graphene.Boolean()
	dedicated_support = graphene.Boolean()
	monthly_bonus = graphene.Float()
	exclusive_events = graphene.Boolean()
	early_features = graphene.Boolean()


class InfluencerAmbassadorType(DjangoObjectType):
	"""Ambassador profile with tier and performance metrics"""
	benefits = graphene.Field(AmbassadorBenefitsType)
	tier_progress = graphene.Int()
	tier_display = graphene.String()
	status_display = graphene.String()
	
	class Meta:
		model = InfluencerAmbassador
		fields = ('id', 'user', 'tier', 'status', 'total_referrals', 'active_referrals',
				 'total_viral_views', 'monthly_viral_views', 'referral_transaction_volume',
				 'confio_earned', 'tier_achieved_at', 'tier_progress', 'custom_referral_code',
				 'performance_score', 'dedicatedSupport', 'last_activity_at', 'created_at')
	
	def resolve_benefits(self, info):
		if not self.benefits:
			return None
		return AmbassadorBenefitsType(
			referral_bonus=self.benefits.get('referral_bonus', 0),
			viral_rate=self.benefits.get('viral_rate', 0),
			custom_code=self.benefits.get('custom_code', False),
			dedicated_support=self.benefits.get('dedicated_support', False),
			monthly_bonus=self.benefits.get('monthly_bonus', 0),
			exclusive_events=self.benefits.get('exclusive_events', False),
			early_features=self.benefits.get('early_features', False)
		)
	
	def resolve_tier_progress(self, info):
		return self.calculate_tier_progress()
	
	def resolve_tier_display(self, info):
		return self.get_tier_display()
	
	def resolve_status_display(self, info):
		return self.get_status_display()


class AmbassadorActivityType(DjangoObjectType):
	"""Ambassador activity log"""
	activity_type_display = graphene.String()
	
	class Meta:
		model = AmbassadorActivity
		fields = ('id', 'ambassador', 'activity_type', 'description', 'confio_earned',
				 'metadata', 'created_at')
	
	def resolve_activity_type_display(self, info):
		return self.get_activity_type_display()


class ConfioBalanceType(DjangoObjectType):
	"""User's CONFIO token balance (pre-blockchain accounting)"""
	# Override decimal fields to return Float
	total_earned = graphene.Float()
	total_locked = graphene.Float()
	total_unlocked = graphene.Float()
	total_spent = graphene.Float()
	next_unlock_amount = graphene.Float()
	achievement_rewards = graphene.Float()
	referral_rewards = graphene.Float()
	viral_rewards = graphene.Float()
	presale_purchase = graphene.Float()
	other_rewards = graphene.Float()
	daily_reward_amount = graphene.Float()
	
	class Meta:
		model = ConfioRewardBalance
		fields = [
			'id', 'user', 'total_earned', 'total_locked', 'total_unlocked',
			'total_spent', 'next_unlock_date', 'next_unlock_amount',
			'created_at', 'updated_at'
		]


class ConfioRewardTransactionType(DjangoObjectType):
	"""CONFIO reward transaction history"""
	# Override decimal fields to return Float
	amount = graphene.Float()
	balance_after = graphene.Float()
	
	class Meta:
		model = ConfioRewardTransaction
		fields = [
			'id', 'internal_id', 'user', 'transaction_type', 'amount', 'balance_after',
			'reference_type', 'reference_id', 'description', 'created_at'
		]


class CountryCodeType(graphene.ObjectType):
	code = graphene.String()
	name = graphene.String()
	flag = graphene.String()

class BusinessCategoryType(graphene.ObjectType):
	id = graphene.String()
	name = graphene.String()

class LegalDocumentType(graphene.ObjectType):
	title = graphene.String()
	content = graphene.List(graphene.JSONString)
	version = graphene.String()
	last_updated = graphene.String()
	language = graphene.String()
	is_legally_binding = graphene.Boolean()

class LegalDocumentError(GraphQLError):
	"""Custom error for legal document related issues"""
	def __init__(self, message, code=None, params=None):
		super().__init__(message)
		self.code = code or 'LEGAL_DOCUMENT_ERROR'
		self.params = params or {}

class InvalidateAuthTokens(graphene.Mutation):
	class Arguments:
		pass  # No arguments needed, uses the authenticated user

	success = graphene.Boolean()
	error = graphene.String()

	@classmethod
	def mutate(cls, root, info):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return InvalidateAuthTokens(success=False, error="Authentication required")

		try:
			user.increment_auth_token_version()
			return InvalidateAuthTokens(success=True, error=None)
		except Exception as e:
			return InvalidateAuthTokens(success=False, error=str(e))

class UserByPhoneType(graphene.ObjectType):
	phone_number = graphene.String()
	user_id = graphene.ID()
	username = graphene.String()
	first_name = graphene.String()
	last_name = graphene.String()
	is_on_confio = graphene.Boolean()
	active_account_id = graphene.ID()
	active_account_algorand_address = graphene.String()
	status_tier = graphene.String(description="Referral status tier of this contact")
	is_referral_verified = graphene.Boolean(description="Verified Badge for this contact")

class SendRecipientType(graphene.ObjectType):
	user_id = graphene.ID()
	username = graphene.String()
	# First name and last initial: enough to recognise a friend, not a dossier.
	display_name = graphene.String()
	identity_verified = graphene.Boolean()
	# Paid through Cobrar only (users/direct_receive.py): sending would be refused.
	receives_by_qr_only = graphene.Boolean()
	is_self = graphene.Boolean()


class VerifiedTransactionType(graphene.ObjectType):
	is_valid = graphene.Boolean()
	status = graphene.String()
	transaction_hash = graphene.String()
	amount = graphene.String()
	currency = graphene.String()
	timestamp = graphene.DateTime()
	sender_name = graphene.String()
	recipient_name_masked = graphene.String()
	recipient_phone_masked = graphene.String()
	verification_message = graphene.String()
	transaction_type = graphene.String()
	metadata = graphene.JSONString()


from users.product_waitlist_schema import PaidOfferQueries  # noqa: E402


class Query(EmployeeQueries, PaidOfferQueries, graphene.ObjectType):
	me = graphene.Field(UserType)
	user = graphene.Field(UserType, id=graphene.ID(required=True))
	business = graphene.Field(BusinessType, id=graphene.ID(required=True))
	country_codes = graphene.List(CountryCodeType)
	business_categories = graphene.List(BusinessCategoryType)
	user_verifications = graphene.List(IdentityVerificationType, user_id=graphene.ID())
	user_accounts = graphene.List(AccountType)
	my_wallet_anchors = graphene.Field(
		'users.schema.WalletAnchorsType',
		description=(
			"The authenticated caller's own personal-account chain addresses, used "
			"to anchor wallet recovery. Deliberately NOT fields on AccountType: that "
			"type is reachable via user(id:){ accounts } for arbitrary users."
		),
	)
	account_balance = graphene.String(token_type=graphene.String(required=True))
	current_account_permissions = graphene.Field(graphene.JSONString)
	legalDocument = graphene.Field(
		LegalDocumentType,
		docType=graphene.String(required=True),
		language=graphene.String()
	)
	
	# Bank info queries
	countries = graphene.List(CountryType, is_active=graphene.Boolean())
	banks = graphene.List(BankType, country_code=graphene.String())
	user_bank_accounts = graphene.List(BankInfoType)
	bank_info = graphene.Field(BankInfoType, id=graphene.ID(required=True))
	
	# Contact sync queries
	check_users_by_phones = graphene.List(UserByPhoneType, phone_numbers=graphene.List(graphene.String, required=True))
	check_users_by_usernames = graphene.List(UserByPhoneType, usernames=graphene.List(graphene.String, required=True))
	send_recipient_by_username = graphene.Field(lambda: SendRecipientType, username=graphene.String(required=True),
		description="Who '@username' is, for Enviar a @usuario: confirm by name before sending.")
	
	# Achievement system queries
	achievement_types = graphene.List(AchievementTypeType, category=graphene.String())
	user_achievements = graphene.List(UserAchievementType, status=graphene.String())
	achievement_leaderboard = graphene.List(UserAchievementType, achievement_slug=graphene.String())
	influencer_stats = graphene.Field(InfluencerStatsType, referrer_identifier=graphene.String(required=True))
	my_influencer_stats = graphene.Field(InfluencerStatsType)
	user_influencer_referrals = graphene.List(InfluencerReferralType)
	
	# Ambassador system queries
	my_ambassador_profile = graphene.Field(InfluencerAmbassadorType)
	ambassador_leaderboard = graphene.List(InfluencerAmbassadorType, tier=graphene.String())
	my_ambassador_activities = graphene.List(AmbassadorActivityType, limit=graphene.Int())
	
	# CONFIO balance queries
	my_confio_balance = graphene.Field(ConfioBalanceType)
	my_balances = graphene.Field(lambda: BalancesType, description="Current account balances for cUSD, CONFIO, CONFIO presale-locked, USDC")
	my_confio_transactions = graphene.List(ConfioRewardTransactionType, limit=graphene.Int(), offset=graphene.Int())
	user_tiktok_shares = graphene.List(TikTokViralShareType, status=graphene.String())
	my_referral_rewards = graphene.List(ReferralRewardEventType, status=graphene.String())
	my_referrals = graphene.List(InfluencerReferralType, status=graphene.String(), first=graphene.Int(), offset=graphene.Int())

	my_confio_breakdown = graphene.Field(
		lambda: ConfioBreakdownType,
		description=(
			"$CONFIO split by when each pot becomes movable: available now, "
			"waiting on presale claims, or waiting on the launch."
		),
	)

	rewards_claims_unlocked = graphene.Boolean(
		description=(
			"Whether earned $CONFIO rewards can be moved out of the DB yet. False "
			"before the DEX launch: rewards accrue in the DB and no claim path may "
			"run. A reward's 'eligible' status means EARNED, never claimable — this "
			"flag is the only thing that says a claim is possible."
		)
	)

	# Real-time stats for $CONFIO info screen
	stats_summary = graphene.Field(StatsSummaryType)

	# Transaction Verification
	verify_transaction = graphene.Field(
		VerifiedTransactionType,
		transaction_hash=graphene.String(required=True)
	)

	def resolve_verify_transaction(self, info, transaction_hash):
		if not transaction_hash:
			return None

		# SECURITY: Only allow verification by Internal ID.
		# We must support:
		# 1. Integer Primary Keys (e.g., "153") - Used by SendTransaction
		# 2. Custom String IDs (e.g., "A1B2C3D4") - Used by PayrollItem (item_id), PaymentTransaction (payment_transaction_id)
		# 3. UUIDs (if ever used)
		# BLOCKED: 64-char Hex Strings (Blockchain Hashes) to prevent scraping/deanonymization.

		input_str = str(transaction_hash).strip()
		
		# 1. Block Blockchain Hashes (64 chars, hex)
		if len(input_str) > 40:
			return VerifiedTransactionType(
				is_valid=False,
				status='INVALID',
				verification_message="Verificación por hash de blockchain deshabilitada por seguridad. Use el código QR o enlace oficial."
			)

		# Helper for names
		def format_name(u):
			if not u: return "Usuario"
			fn = u.first_name or ""
			ln = u.last_name or ""
			return f"{fn} {ln[0]}." if ln else fn or u.username or "Usuario"

		# Helpers to find transaction
		payroll = None
		payment = None
		transfer = None

		# Try Custom ID Lookup (UUID/internal_id only)
		# We explicitly skip Integer PK lookup to prevent enumeration attacks.
		if not (payroll or payment or transfer):
			payroll = PayrollItem.objects.select_related('run__business', 'recipient_user').filter(internal_id=input_str).first()
			
		if not (payroll or payment or transfer):
			payment = PaymentTransaction.objects.select_related('merchant_business', 'payer_user').filter(internal_id=input_str).first()
			
		if not (payroll or payment or transfer):
			transfer = SendTransaction.objects.select_related('sender_user', 'recipient_user').filter(internal_id=input_str).first()

		# If found, format response
		if payroll:
			user = payroll.recipient_user
			
			# Handle business name safely
			business_name = "Empresa"
			if payroll.run and payroll.run.business:
				business_name = payroll.run.business.name
				
			return VerifiedTransactionType(
				is_valid=True,
				status='COMPLETED', # Payroll is usually completed if it exists here, or map status
				transaction_hash=payroll.transaction_hash,
				amount=f"{payroll.net_amount:.2f}",
				currency=payroll.token_type,
				timestamp=payroll.executed_at or payroll.created_at,
				sender_name=business_name,
				recipient_name_masked=format_name(user),
				# Never any digits of a verified number on a receipt.
				recipient_phone_masked="",
				verification_message="Pago de nómina verificado exitosamente.",
				transaction_type="PAYROLL",
				metadata=json.dumps({"referenceId": str(payroll.run.id) if payroll.run else "", "memo": "Nómina"})
			)


		if payment:
			# Note: PaymentTransaction uses 'payer_user' (sender) and 'merchant' (recipient)
			return VerifiedTransactionType(
				is_valid=True,
				status=payment.status,
				transaction_hash=payment.transaction_hash,
				amount=f"{payment.amount:.2f}",
				currency=payment.token_type,
				timestamp=payment.created_at,
				sender_name=format_name(payment.payer_user),
				recipient_name_masked=payment.merchant_display_name or (payment.merchant_business.name if payment.merchant_business else "Comercio"),
				recipient_phone_masked="",
				verification_message="Pago a comercio verificado exitosamente.",
				transaction_type="PAYMENT",
				metadata=json.dumps({"referenceId": str(payment.id), "memo": payment.description or "Pago en comercio"})
			)

		if transfer:
			# Handle external sender (no sender_user)
			if transfer.sender_user:
				sender_name = format_name(transfer.sender_user)
			elif transfer.sender_business:
				sender_name = transfer.sender_business.name
			else:
				# External wallet
				addr = transfer.sender_address or ""
				sender_name = f"Externo ({addr[:4]}...{addr[-4:]})" if len(addr) > 8 else "Billetera Externa"

			recipient_name = format_name(transfer.recipient_user) if transfer.recipient_user else "Externo"
			# Never any digits of a verified number on a receipt.
			recipient_phone_masked = ""
			if transfer.status != 'CONFIRMED':
				# A receipt for money that has not moved (an unsigned send is
				# enough to get an id) names nobody: handles only
				# (users/name_visibility.py).
				if transfer.sender_user:
					sender_name = f"@{transfer.sender_user.username}"
				if transfer.recipient_user:
					recipient_name = f"@{transfer.recipient_user.username}"
				recipient_phone_masked = ""
			if str(transfer.idempotency_key or '').startswith('tip-'):
				# A Propina: Comunidad names as stored, never a real name or phone.
				sender_name = transfer.sender_display_name or "Miembro de Comunidad"
				recipient_name = transfer.recipient_display_name or "Miembro de Comunidad"
				recipient_phone_masked = ""
			is_tip = str(transfer.idempotency_key or '').startswith('tip-')

			return VerifiedTransactionType(
				is_valid=True,
				status=transfer.status,
				# A Propina: no hash and no wallet (on-chain they name both sides).
				transaction_hash='' if is_tip else transfer.transaction_hash,
				amount=f"{transfer.amount:.2f}",
				currency=transfer.token_type,
				timestamp=transfer.created_at,
				sender_name=sender_name,
				recipient_name_masked=recipient_name,
				recipient_phone_masked=recipient_phone_masked,
				verification_message="Transferencia confirmada.",
				transaction_type="TRANSFER",
				metadata=json.dumps({"memo": transfer.memo or "Transferencia",
				                     **({} if is_tip else {"sender_address": transfer.sender_address})})
			)

		# Not found
		return VerifiedTransactionType(
			is_valid=False,
			status='INVALID',
			verification_message="Transacción no encontrada."
		)

	def resolve_my_balances(self, info):
		"""Return current balances from DB cache only (fast path).

		Client can call refreshAccountBalance mutation to force a blockchain sync,
		then refetch this query for up-to-date values without UI flicker.
		"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission='view_balance')
		if not jwt_context:
			return None
		account_type = jwt_context['account_type']
		account_index = jwt_context['account_index']
		business_id_from_context = jwt_context.get('business_id')
		try:
			# Locate account
			if account_type == 'business' and business_id_from_context:
				account = Account.objects.get(
					business_id=business_id_from_context,
					account_type='business',
					account_index=account_index
				)
			else:
				account = Account.objects.get(
					user=user,
					account_type=account_type,
					account_index=account_index
				)

			# Mirror previous working logic: always fetch live from blockchain.
			# Efficient due to single account_info snapshot under the hood.
			from blockchain.balance_service import BalanceService
			all_balances = BalanceService.get_all_balances(account, force_refresh=True)
			
			# Add pending referral rewards to locked balance (virtual locked)
			pending_referral_amount = Decimal('0')
			confio_lock_val = Decimal(all_balances.get('confio_presale', {}).get('amount', 0))
			
			if account_type == 'personal':
				# Unearned + earned, the way builds before the launch taxonomy
				# expect it. Newer clients read myConfioBreakdown, which keeps
				# the two apart instead of showing unearned CONFIO as balance.
				unearned, earned_bonuses = _referral_reward_totals(user)
				pending_referral_amount = unearned + earned_bonuses

				if pending_referral_amount > 0:
					confio_lock_val += pending_referral_amount

			cusd_amount = Decimal(all_balances['cusd']['amount']).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
			return BalancesType(
				algo=f"{all_balances['algo']['amount']:.6f}",
				cusd=f"{cusd_amount:.2f}",
				confio=f"{all_balances['confio']['amount']:.2f}",
				confioPresaleLocked=f"{all_balances.get('confio_presale', {}).get('amount', 0):.2f}",
				confioLocked=f"{confio_lock_val:.2f}",
				pendingReferralReward=f"{pending_referral_amount:.2f}",
				# Preserve full asset precision so client threshold checks match on-chain minimums.
				usdc=f"{all_balances['usdc']['amount']:.6f}"
			)
		except Exception as exc:
			logger.error("resolve_my_balances failed: %s", exc, exc_info=True)
			# Fall back to DB-cached balances instead of zeros
			try:
				from blockchain.balance_service import BalanceService
				# Re-locate account for cache lookup (may have been set above)
				fallback_account = locals().get('account')
				if fallback_account:
					cached = BalanceService.get_all_balances(fallback_account, force_refresh=False)
					cusd_amount = Decimal(cached['cusd']['amount']).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
					return BalancesType(
						algo=f"{cached['algo']['amount']:.6f}",
						cusd=f"{cusd_amount:.2f}",
						confio=f"{cached['confio']['amount']:.2f}",
						confioPresaleLocked=f"{cached.get('confio_presale', {}).get('amount', 0):.2f}",
						confioLocked=f"{cached.get('confio_presale', {}).get('amount', 0):.2f}",
						pendingReferralReward="0.00",
						usdc=f"{cached['usdc']['amount']:.6f}"
					)
			except Exception:
				pass
			# Last resort: zeros
			return BalancesType(algo="0.000000", cusd="0.00", confio="0.00", confioPresaleLocked="0.00", confioLocked="0.00", pendingReferralReward="0.00", usdc="0.00")

	def resolve_stats_summary(self, info):
		"""Compute small set of aggregates with a short cache TTL."""
		from django.core.cache import cache

		# Bump cache key version to invalidate old aggregation behavior
		cache_key = 'stats_summary_v15'
		cached = cache.get(cache_key)
		if cached:
			return StatsSummaryType(**cached)

		now = timezone.now()
		last_7d = now - timedelta(days=7)
		last_30d = now - timedelta(days=30)
		# Reuse the exact predicate as total_users so the two diverge only via
		# the country filter + COUNTRY_DISPLAY_MIN threshold below.
		# The admin's definition (users.analytics): Google Play pre-launch
		# robots are not users, so the app and the admin show one number.
		from users.analytics import get_real_users_queryset
		verified_qs = get_real_users_queryset()
		total_users = verified_qs.count()
		users_new_7d = verified_qs.filter(date_joined__gte=last_7d).count()
		active_users_30d = User.objects.exclude(is_platform_test_account=True).filter(
			last_activity_at__gte=last_30d).count()

		from security.models import IdentityVerification
		from security.identity_status import verified_user_ids
		didit_verified_users = verified_user_ids().count()

		from django.db.models import Count
		from .country_codes import COUNTRY_CODES
		from .country_names_es import COUNTRY_NAMES_ES
		_iso_to_en = {row[2]: row[0] for row in COUNTRY_CODES}
		country_rows = (
			verified_qs
			.exclude(country__isnull=True)
			.exclude(country='')
			.values('country')
			.annotate(count=Count('id'))
			.filter(count__gte=COUNTRY_DISPLAY_MIN)
			.order_by('-count')
		)
		users_by_country = [
			{
				'country_iso': r['country'],
				'country_name': (
					COUNTRY_NAMES_ES.get(r['country'])
					or _iso_to_en.get(r['country'])
					or r['country']
				),
				'verified_count': r['count'],
			}
			for r in country_rows
		]

		# Legacy a-cUSD savings and TVL come from Algorand when available.
		from cusd_plus import vault as cusd_plus_vault
		from cusd_plus.metrics import get_cusd_bsc_platform_metrics
		from blockchain.cusd_metrics import get_cusd_platform_metrics
		cusd_metrics = get_cusd_platform_metrics()
		cusd_bsc_metrics = get_cusd_bsc_platform_metrics()
		protected_savings = float(cusd_metrics.total_supply)
		total_value_locked = float(cusd_metrics.tvl_cusd)
		circulating_cusd = float(cusd_metrics.circulating_cusd)

		from presale.models import PresalePurchase
		presale_cusd_raised = PresalePurchase.objects.filter(status='completed').aggregate(
			total=Sum('cusd_amount')
		)['total'] or Decimal('0')
		presale_cusd_raised_7d = PresalePurchase.objects.filter(
			status='completed', completed_at__gte=last_7d
		).aggregate(total=Sum('cusd_amount'))['total'] or Decimal('0')

		from django.conf import settings
		from cusd_plus import gm_tvl
		network = (getattr(settings, 'ALGORAND_NETWORK', '') or '').lower()
		pera_base_url = 'https://testnet.explorer.perawallet.app' if network == 'testnet' else 'https://explorer.perawallet.app'
		cusd_asset_id = getattr(settings, 'ALGORAND_CUSD_ASSET_ID', None)
		cusd_app_id = getattr(settings, 'ALGORAND_CUSD_APP_ID', None)
		cusd_asset_id = str(cusd_asset_id) if cusd_asset_id else None
		cusd_app_id = str(cusd_app_id) if cusd_app_id else None

		payload = {
			'total_users': total_users,
			'didit_verified_users': didit_verified_users,
			'active_users_30d': active_users_30d,
			'users_new_7d': users_new_7d,
			'protected_savings': protected_savings,
			'total_value_locked': total_value_locked,
			# USD value of the USDY backing cUSD+ (vault balance x oracle
			# price — USDY accrues in price, so a token count would both
			# understate the reserve and look frozen). Kept SEPARATE from
			# total_value_locked, which is the legacy a-cUSD/USDC side: the app shows
			# one pill per rail, each labelled with its own asset.
			'usdy_reserve': cusd_plus_vault.usdy_reserve_usd(),
			'cusd_bsc_circulating': (
				float(cusd_bsc_metrics.circulating_cusd)
				if cusd_bsc_metrics.circulating_cusd is not None else None
			),
			'cusd_bsc_reserve': (
				float(cusd_bsc_metrics.usdt_reserve_usd)
				if cusd_bsc_metrics.usdt_reserve_usd is not None else None
			),
			# Current chain balances × current Ondo display prices. This is a
			# marked-to-market holdings metric, intentionally distinct from the
			# settled buy/sell volume shown in operations.
			'ondo_stocks_tvl': gm_tvl.value_usd(),
			'circulating_cusd': circulating_cusd,
			'presale_cusd_raised': float(presale_cusd_raised),
			'presale_cusd_raised_7d': float(presale_cusd_raised_7d),
			'users_by_country': users_by_country,
			'daily_transactions': None,
			'stats_source': cusd_metrics.source,
			'stats_as_of': cusd_metrics.as_of,
			'cusd_asset_id': cusd_asset_id,
			'cusd_app_id': cusd_app_id,
			'cusd_asset_pera_url': f'{pera_base_url}/asset/{cusd_asset_id}/' if cusd_asset_id else None,
			'cusd_app_pera_url': f'{pera_base_url}/application/{cusd_app_id}/' if cusd_app_id else None,
		}
		# Cache briefly to reduce load but avoid staleness
		cache.set(cache_key, payload, 30)
		return StatsSummaryType(**payload)

	def resolve_legalDocument(self, info, docType, language=None):
		logger.info(f"Received legal document request for type: {docType}, language: {language}")
		from notifications.i18n import request_language
		from .legal.translations import localized

		documents = {'terms': TERMS, 'privacy': PRIVACY, 'deletion': DELETION}
		if docType not in documents:
			return None
		# The app's language when the caller did not name one (pt only for a fully translated version).
		requested = language or request_language(getattr(info.context, 'META', None))
		document, served = localized(documents[docType], docType, requested)
		return LegalDocumentType(
			title=document['title'],
			content=document['sections'],
			version=document['version'],
			last_updated=document['last_updated'],
			language=served,
			is_legally_binding=document['is_legally_binding']
		)

	def resolve_me(self, info):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		return user
	
	def resolve_user(self, info, id):
		"""Resolve user by ID"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		
		# Self only. The old behaviour ("allow fetching any user's basic info,
		# can add more restrictions later") let any authenticated caller walk
		# the user-id space and read other people's profiles and accounts.
		#
		# Nothing in the app needs this: the only document that used it,
		# GET_USER_BY_ID, has no callers, and contact discovery goes through
		# phone-hash matching (CheckUsersByPhones), not id lookup. Kept as a
		# field rather than removed so older shipped builds that still send the
		# query get an empty result instead of a schema error.
		if str(user.id) != str(id):
			logger.warning(f"Blocked cross-user lookup: user {user.id} requested user {id}")
			return None

		return user

	def resolve_business(self, info, id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		
		try:
			# Check if the user has access to this business through their accounts
			from .models import Business, Account
			business = Business.objects.get(id=id, owner_ban_suspended_at=None)
			
			# Verify that the current user has an account linked to this business
			user_has_access = Account.objects.filter(
				user=user,
				business=business,
				account_type='business'
			).exists()
			
			if user_has_access:
				return business
			else:
				return None
		except Business.DoesNotExist:
			return None

	def resolve_country_codes(self, info):
		# Map ISO codes to flag emojis
		flag_map = {
			'AF': '🇦🇫', 'AL': '🇦🇱', 'DZ': '🇩🇿', 'AS': '🇦🇸', 'AD': '🇦🇩',
			'AO': '🇦🇴', 'AI': '🇦🇮', 'AG': '🇦🇬', 'AR': '🇦🇷', 'AM': '🇦🇲',
			'AW': '🇦🇼', 'AU': '🇦🇺', 'AT': '🇦🇹', 'AZ': '🇦🇿', 'BS': '🇧🇸',
			'BH': '🇧🇭', 'BD': '🇧🇩', 'BB': '🇧🇧', 'BY': '🇧🇾', 'BE': '🇧🇪',
			'BZ': '🇧🇿', 'BJ': '🇧🇯', 'BM': '🇧🇲', 'BT': '🇧🇹', 'BO': '🇧🇴',
			'BA': '🇧🇦', 'BW': '🇧🇼', 'BR': '🇧🇷', 'IO': '🇮🇴', 'VG': '🇻🇬',
			'BN': '🇧🇳', 'BG': '🇧🇬', 'BF': '🇧🇫', 'BI': '🇧🇮', 'KH': '🇰🇭',
			'CM': '🇨🇲', 'CA': '🇨🇦', 'CV': '🇨🇻', 'BQ': '🇧🇶', 'KY': '🇰🇾',
			'CF': '🇨🇫', 'TD': '🇹🇩', 'CL': '🇨🇱', 'CN': '🇨🇳', 'CX': '🇨🇽',
			'CC': '🇨🇨', 'CO': '🇨🇴', 'KM': '🇰🇲', 'CD': '🇨🇩', 'CG': '🇨🇬',
			'CK': '🇨🇰', 'CR': '🇨🇷', 'CI': '🇨🇮', 'HR': '🇭🇷', 'CU': '🇨🇺',
			'CW': '🇨🇼', 'CY': '🇨🇾', 'CZ': '🇨🇿', 'DK': '🇩🇰', 'DJ': '🇩🇯',
			'DM': '🇩🇲', 'DO': '🇩🇴', 'EC': '🇪🇨', 'EG': '🇪🇬', 'SV': '🇸🇻',
			'GQ': '🇬🇶', 'ER': '🇪🇷', 'EE': '🇪🇪', 'ET': '🇪🇹', 'FK': '🇫🇰',
			'FO': '🇫🇴', 'FJ': '🇫🇯', 'FI': '🇫🇮', 'FR': '🇫🇷', 'GF': '🇬🇫',
			'PF': '🇵🇫', 'GA': '🇬🇦', 'GM': '🇬🇲', 'GE': '🇬🇪', 'DE': '🇩🇪',
			'GH': '🇬🇭', 'GI': '🇬🇮', 'GR': '🇬🇷', 'GL': '🇬🇱', 'GD': '🇬🇩',
			'GP': '🇬🇵', 'GU': '🇬🇺', 'GT': '🇬🇹', 'GG': '🇬🇬', 'GN': '🇬🇳',
			'GW': '🇬🇼', 'GY': '🇬🇾', 'HT': '🇭🇹', 'HN': '🇭🇳', 'HK': '🇭🇰',
			'HU': '🇭🇺', 'IS': '🇮🇸', 'IN': '🇮🇳', 'ID': '🇮🇩', 'IR': '🇮🇷',
			'IQ': '🇮🇶', 'IE': '🇮🇪', 'IM': '🇮🇲', 'IL': '🇮🇱', 'IT': '🇮🇹',
			'JM': '🇯🇲', 'JP': '🇯🇵', 'JE': '🇯🇪', 'JO': '🇯🇴', 'KZ': '🇰🇿',
			'KE': '🇰🇪', 'KI': '🇰🇮', 'XK': '🇽🇰', 'KW': '🇰🇼', 'KG': '🇰🇬',
			'LA': '🇱🇦', 'LV': '🇱🇻', 'LB': '🇱🇧', 'LS': '🇱🇸', 'LR': '🇱🇷',
			'LY': '🇱🇾', 'LI': '🇱🇮', 'LT': '🇱🇹', 'LU': '🇱🇺', 'MO': '🇲🇴',
			'MK': '🇲🇰', 'MG': '🇲🇬', 'MW': '🇲🇼', 'MY': '🇲🇾', 'MV': '🇲🇻',
			'ML': '🇲🇱', 'MT': '🇲🇹', 'MH': '🇲🇭', 'MQ': '🇲🇶', 'MR': '🇲🇷',
			'MU': '🇲🇺', 'YT': '🇾🇹', 'MX': '🇲🇽', 'FM': '🇫🇲', 'MD': '🇲🇩',
			'MC': '🇲🇨', 'MN': '🇲🇳', 'ME': '🇲🇪', 'MS': '🇲🇸', 'MA': '🇲🇦',
			'MZ': '🇲🇿', 'MM': '🇲🇲', 'NA': '🇳🇦', 'NR': '🇳🇷', 'NP': '🇳🇵',
			'NL': '🇳🇱', 'NC': '🇳🇨', 'NZ': '🇳🇿', 'NI': '🇳🇮', 'NE': '🇳🇪',
			'NG': '🇳🇬', 'NU': '🇳🇺', 'NF': '🇳🇫', 'KP': '🇰🇵', 'MP': '🇲🇵',
			'NO': '🇳🇴', 'OM': '🇴🇲', 'PK': '🇵🇰', 'PW': '🇵🇼', 'PS': '🇵🇸',
			'PA': '🇵🇦', 'PG': '🇵🇬', 'PY': '🇵🇾', 'PE': '🇵🇪', 'PH': '🇵🇭',
			'PL': '🇵🇱', 'PT': '🇵🇹', 'PR': '🇵🇷', 'QA': '🇶🇦', 'RE': '🇷🇪',
			'RO': '🇷🇴', 'RU': '🇷🇺', 'RW': '🇷🇼', 'BL': '🇧🇱', 'SH': '🇸🇭',
			'KN': '🇰🇳', 'LC': '🇱🇨', 'MF': '🇲🇫', 'PM': '🇵🇲', 'VC': '🇻🇨',
			'WS': '🇼🇸', 'SM': '🇸🇲', 'ST': '🇸🇹', 'SA': '🇸🇦', 'SN': '🇸🇳',
			'RS': '🇷🇸', 'SC': '🇸🇨', 'SL': '🇸🇱', 'SG': '🇸🇬', 'SX': '🇸🇽',
			'SK': '🇸🇰', 'SI': '🇸🇮', 'SB': '🇸🇧', 'SO': '🇸🇴', 'ZA': '🇿🇦',
			'KR': '🇰🇷', 'SS': '🇸🇸', 'ES': '🇪🇸', 'LK': '🇱🇰', 'SD': '🇸🇩',
			'SR': '🇸🇷', 'SJ': '🇸🇯', 'SZ': '🇸🇿', 'SE': '🇸🇪', 'CH': '🇨🇭',
			'SY': '🇸🇾', 'TW': '🇹🇼', 'TJ': '🇹🇯', 'TZ': '🇹🇿', 'TH': '🇹🇭',
			'TL': '🇹🇱', 'TG': '🇹🇬', 'TK': '🇹🇰', 'TO': '🇹🇴', 'TT': '🇹🇹',
			'TN': '🇹🇳', 'TR': '🇹🇷', 'TM': '🇹🇲', 'TC': '🇹🇨', 'TV': '🇹🇻',
			'VI': '🇻🇮', 'UG': '🇺🇬', 'UA': '🇺🇦', 'AE': '🇦🇪', 'GB': '🇬🇧',
			'US': '🇺🇸', 'UY': '🇺🇾', 'UZ': '🇺🇿', 'VU': '🇻🇺', 'VA': '🇻🇦',
			'VE': '🇻🇪', 'VN': '🇻🇳', 'WF': '🇼🇫', 'EH': '🇪🇭', 'YE': '🇾🇪',
			'ZM': '🇿🇲', 'ZW': '🇿🇼'
		}
		return [
			CountryCodeType(
				code=code[2],  # ISO code (e.g., 'VE')
				name=f"{code[0]} ({code[1]})",  # e.g., "Venezuela (+58)"
				flag=flag_map.get(code[2], '🏳️')  # Flag emoji or default flag
			) 
			for code in COUNTRY_CODES
		]

	def resolve_business_categories(self, info):
		from .models import Business
		return [BusinessCategoryType(id=choice[0], name=choice[1]) for choice in Business.BUSINESS_CATEGORY_CHOICES]

	def resolve_user_verifications(self, info, user_id=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		# If user_id is provided, check if current user is admin or the same user
		if user_id:
			if not user.is_staff and str(user.id) != user_id:
				return []
			return IdentityVerification.all_documents.filter(user_id=user_id)
		
		# If no user_id provided, return current user's verifications
		# (all_documents: additional documents are this person's too)
		return IdentityVerification.all_documents.filter(user=user)

	def resolve_my_wallet_anchors(self, info):
		"""Caller's own personal account (index 0) only. Never takes an id."""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None

		account = Account.objects.filter(
			user=user,
			account_type='personal',
			account_index=0,
			deleted_at__isnull=True,
		).first()
		if not account:
			return None

		return WalletAnchorsType(
			algorand_address=account.algorand_address or None,
			bsc_address=account.bsc_address or None,
		)

	def resolve_user_accounts(self, info):
		user = getattr(info.context, 'user', None)
		
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		# Get owned accounts (excluding soft-deleted ones)
		owned_accounts = Account.objects.filter(
			owner_ban_suspended_at=None, business__owner_ban_suspended_at=None,
			user=user,
			deleted_at__isnull=True
		).select_related('business')
		
		# Start with owned accounts
		all_accounts = list(owned_accounts)
		
		# Get businesses where user is an employee
		from .models_employee import BusinessEmployee
		employee_records = BusinessEmployee.objects.filter(
			business__owner_ban_suspended_at=None,
			user=user,
			is_active=True,
			deleted_at__isnull=True
		).select_related('business')
		
		# For each employee relationship, get the business owner's account
		for emp_record in employee_records:
			# Skip if user is the owner (they already have the account in owned_accounts)
			# Owner role means they own the business, so skip to avoid duplicates
			if emp_record.role == 'owner':
				continue
				
			# Find the business account (owned by someone else)
			business_account = Account.objects.filter(
				business=emp_record.business,
				account_type='business',
				deleted_at__isnull=True
			).first()
			
			if business_account:
				# Clone the account object and add employee metadata
				# We can't modify the original as it might affect other queries
				from copy import copy
				employee_account = copy(business_account)
				employee_account.is_employee = True
				employee_account.employee_role = emp_record.role
				employee_account.employee_permissions = emp_record.get_effective_permissions()
				employee_account.employee_record_id = emp_record.id
				# Ensure this account is marked as not owned by this user
				employee_account._is_employee_view = True
				all_accounts.append(employee_account)
		
		# Sort accounts: personal first, owned business, then employee business
		def get_sort_key(acc):
			if acc.account_type == 'personal':
				return (0, acc.account_index, '')
			elif getattr(acc, 'is_employee', False):
				return (2, acc.account_index, acc.business.name if acc.business else '')
			else:
				return (1, acc.account_index, acc.business.name if acc.business else '')
		
		return sorted(all_accounts, key=get_sort_key)

	def resolve_account_balance(self, info, token_type):
		"""Resolve account balance for a specific token type and active account"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return "0"
		# Get JWT context with validation and permission check
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission='view_balance')
		if not jwt_context:
			return "0"
		account_type = jwt_context['account_type']
		account_index = jwt_context['account_index']
		business_id_from_context = jwt_context.get('business_id')
		employee_record = jwt_context.get('employee_record')
		# Get the specific account
		try:
			from .models import Account
			from .permissions import check_employee_permission
			from django.core.exceptions import PermissionDenied
			# For business accounts, permission is already checked via role-based matrix
			if account_type == 'business' and business_id_from_context and employee_record:
				# Get the business account (normalize index if needed)
				try:
					account = Account.objects.get(
						business_id=business_id_from_context,
						account_type='business',
						account_index=account_index
					)
				except Account.DoesNotExist:
					account = Account.objects.filter(
						business_id=business_id_from_context,
						account_type='business'
					).order_by('account_index').first()
					if not account:
						raise
			else:
				# Personal account - user must own it
				account = Account.objects.get(
					user=user,
					account_type=account_type,
					account_index=account_index
				)
		except (Account.DoesNotExist, Business.DoesNotExist):
			return "0"
		except PermissionDenied:
			# Already handled above
			pass
		# Normalize token type - always use uppercase for consistency
		normalized_token_type = token_type.upper()
		# Check if account has an Algorand address
		if not account.algorand_address:
			return "0"
		# Use the blockchain integration to get real balance with graceful fallback to DB cache
		from decimal import Decimal, ROUND_DOWN
		asset_decimals = 6
		try:
			from blockchain.balance_service import BalanceService
			# First try a force refresh for up-to-date value
			balance_data = BalanceService.get_balance(
				account,
				normalized_token_type,
				force_refresh=True
			)
		except Exception:
			# Fallback: use last known DB value (no force refresh)
			try:
				from blockchain.balance_service import BalanceService
				balance_data = BalanceService.get_balance(
					account,
					normalized_token_type,
					force_refresh=False
				)
			except Exception:
				# As a last resort, return 0
				return "0"
		# Format balance as string with asset precision, rounding DOWN to avoid overstating balance
		amt = Decimal(str(balance_data['amount']))
		quant = Decimal('1').scaleb(-asset_decimals)
		safe_amt = amt.quantize(quant, rounding=ROUND_DOWN)
		balance = f"{safe_amt:.6f}"
		return balance
	
	def resolve_current_account_permissions(self, info):
		"""Get permissions for the current active account"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return {}
		
		# Get JWT context for account determination
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
		if not jwt_context:
			return {}
			
		account_type = jwt_context['account_type']
		business_id = jwt_context.get('business_id')
		
		# Personal accounts have no permission restrictions
		if account_type == 'personal':
			return {
				'accept_payments': True,
				'view_transactions': True,
				'view_balance': True,
				'send_funds': True,
				'manage_employees': False,
				'view_business_address': False,
				'view_analytics': False,
				'delete_business': False,
				'edit_business_info': False,
				'manage_bank_accounts': True,
			}
		
		# Business accounts - check employee permissions
		from .permissions import get_user_permissions_for_business
		
		if business_id:
			try:
				business = Business.objects.get(id=business_id)
				return get_user_permissions_for_business(user, business)
			except Business.DoesNotExist:
				return {}
		else:
			# Owner accessing their own business - full permissions
			from .models_employee import BusinessEmployee
			return BusinessEmployee.DEFAULT_PERMISSIONS['owner']

	def resolve_countries(self, info, is_active=None):
		"""Resolve available countries for bank accounts"""
		queryset = Country.objects.all()
		if is_active is not None:
			queryset = queryset.filter(is_active=is_active)
		return queryset.order_by('display_order', 'name')

	def resolve_banks(self, info, country_code=None):
		"""Resolve banks for a specific country"""
		queryset = Bank.objects.filter(is_active=True)
		if country_code:
			queryset = queryset.filter(country__code=country_code)
		return queryset.order_by('country__display_order', 'display_order', 'name')

	def resolve_user_bank_accounts(self, info):
		"""Resolve bank accounts for the current user based on active account context"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		# Get JWT context with validation and permission check
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission='manage_bank_accounts')
		if not jwt_context:
			return []
		
		account_type = jwt_context['account_type']
		account_index = jwt_context['account_index']
		business_id = jwt_context.get('business_id')
		
		queryset = BankInfo.objects.select_related('country', 'bank', 'account')
		
		if account_type == 'business' and business_id:
			# Business account context - filter by business
			try:
				business = Business.objects.get(id=business_id)
				
				# Check if user has access to this business (owner or employee)
				has_access = False
				
				# Check if user owns this business
				if Account.objects.filter(user=user, business=business, account_type='business').exists():
					has_access = True
				else:
					# Check if user is an employee with permission
					from .models_employee import BusinessEmployee
					employee_record = BusinessEmployee.objects.filter(
						user=user, 
						business=business, 
						is_active=True,
						deleted_at__isnull=True
					).first()
					
					if employee_record:
						try:
							from .permissions import check_employee_permission
							check_employee_permission(user, business, 'manage_bank_accounts')
							has_access = True
						except PermissionDenied:
							has_access = False
				
				if has_access:
					# Filter by business accounts
					queryset = queryset.filter(account__business=business, account__account_type='business')
				else:
					return []
					
			except Business.DoesNotExist:
				return []
		else:
			# Personal account context - filter by user's personal accounts
			queryset = queryset.filter(account__user=user, account__account_type='personal')
		
		return queryset.order_by('-is_default', '-created_at')

	def resolve_bank_info(self, info, id):
		"""Resolve specific bank info by ID"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		
		try:
			bank_info = BankInfo.objects.select_related('country', 'bank', 'account').get(
				id=id, 
				account__user=user
			)
			
			# Check permissions for business accounts
			if bank_info.account.account_type == 'business':
				business = bank_info.account.business
				if business:
					# Get JWT context to check if user is accessing as employee
					from .jwt_context import get_jwt_business_context_with_validation
					jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
					if jwt_context:
						jwt_business_id = jwt_context.get('business_id')
						if jwt_business_id and str(business.id) == str(jwt_business_id):
							# Check if user is an employee (not owner)
							from .models_employee import BusinessEmployee
							employee_record = BusinessEmployee.objects.filter(
								user=user,
								business_id=jwt_business_id,
								is_active=True,
								deleted_at__isnull=True
							).first()
							
							if employee_record and employee_record.role != 'owner':
								# Employee accessing business account - check permission
								try:
									check_employee_permission(user, business, 'manage_bank_accounts')
								except PermissionDenied:
									# Employee without permission - return None
									return None
			
			return bank_info
		except BankInfo.DoesNotExist:
			return None

	def resolve_check_users_by_phones(self, info, phone_numbers):
		"""Which of these numbers this person saved as a Confío account (link sends)."""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		results = []
		if not phone_numbers:
			return results
		# Only builds from before phone-less signup still sync address books
		# here. A day's quota fits a whole address book, not a sweep of
		# guessed numbers for names.
		from users.name_visibility import take_lookup_quota
		if not take_lookup_quota(user, 'phones', len(phone_numbers), 2000, 86400):
			from graphql import GraphQLError
			raise GraphQLError('Demasiadas búsquedas. Probá de nuevo mañana.')
			
		# Contact discovery hands the app a userId that later sends resolve
		# DIRECTLY, skipping every phone guard — so a wrong match here pays a
		# stranger. It therefore obeys the same rule as the send rails: match
		# the FULL number (calling code + subscriber digits) or not at all.
		# Guessing a split on bare digits read "3132587634" (a Colombian
		# mobile) as "31:32587634" — a Netherlands number.
		phone_to_key = {}
		keys_set = set()

		for phone in phone_numbers:
			key = phone_lookup_key(phone)
			if key:
				phone_to_key[phone] = key
				keys_set.add(key)

		from django.db.models import Prefetch
		from users.models import Account
		from send.models import SavedRecipient

		# Only numbers this person saved themselves (a link they sent was
		# opened, and they confirmed who opened it: send/link_invite.py). Any
		# other number answers "not on Confío" whether or not an account holds
		# it: matching other people's verified numbers told anyone who typed a
		# number its holder's @usuario and wallet.
		matched_users_by_key = {}
		if keys_set:
			accounts_prefetch = Prefetch(
				'recipient_user__accounts',
				queryset=Account.objects.filter(account_type='personal', account_index=0),
				to_attr='prefetched_active_accounts'
			)
			saved = SavedRecipient.objects.filter(
				sender_user=user, phone_key__in=keys_set, deleted_at__isnull=True,
				recipient_user__is_active=True,
			).select_related('recipient_user').prefetch_related(accounts_prefetch)
			for row in saved:
				matched_users_by_key[row.phone_key] = row.recipient_user

		# A number can be guessed: names only to someone who has moved money
		# with that person (users/name_visibility.py).
		from users.name_visibility import paid_each_other
		named = paid_each_other(user, [u.pk for u in matched_users_by_key.values()])

		for phone in phone_numbers:
			key = phone_to_key.get(phone)
			found_user = matched_users_by_key.get(key) if key else None

			if found_user:
				# Get the user's active account
				active_account = found_user.prefetched_active_accounts[0] if getattr(found_user, 'prefetched_active_accounts', []) else None
				
				results.append(UserByPhoneType(
					phone_number=phone,  # Return original phone number for matching
					user_id=found_user.id,
					username=found_user.username,
					first_name=found_user.first_name if found_user.pk in named else None,
					last_name=found_user.last_name if found_user.pk in named else None,
					is_on_confio=True,
					active_account_id=active_account.id if active_account else None,
					active_account_algorand_address=active_account.algorand_address if active_account else None,
					status_tier=found_user.status_tier,
					is_referral_verified=found_user.is_referral_verified,
				))
			else:
				# User not found on Confío
				results.append(UserByPhoneType(
					phone_number=phone,
					user_id=None,
					username=None,
					first_name=None,
					last_name=None,
					is_on_confio=False,
					active_account_id=None,
					active_account_algorand_address=None,
					status_tier=None,
					is_referral_verified=None,
				))
		
		return results

	def resolve_send_recipient_by_username(self, info, username):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		from users.name_visibility import take_lookup_quota
		# Per minute: looking a friend up, not enumerating usernames.
		if not take_lookup_quota(user, 'send_recipient', 1, 30, 60):
			from graphql import GraphQLError
			raise GraphQLError('Demasiadas búsquedas. Probá de nuevo en un minuto.')
		cleaned = (username or '').strip().lstrip('@')
		if not cleaned:
			return None
		target = User.objects.filter(username__iexact=cleaned, is_active=True).first()
		if target is None or getattr(target, 'is_platform_test_account', False):
			return None
		from security.identity_status import is_identity_verified
		from users.direct_receive import is_blocked
		from users.name_visibility import display_name_for
		# @usuario is public (investor profiles, Liga): it never resolves to a
		# real name for someone the person has not moved money with.
		display = display_name_for(user, target)
		return SendRecipientType(
			user_id=target.pk, username=target.username, display_name=display,
			identity_verified=is_identity_verified(target),
			receives_by_qr_only=is_blocked(target), is_self=target.pk == user.pk,
		)

	def resolve_check_users_by_usernames(self, info, usernames):
		"""Check which usernames belong to Confío users"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []

		results = []
		if not usernames:
			return results
		from users.name_visibility import paid_each_other, take_lookup_quota
		if not take_lookup_quota(user, 'usernames', len(usernames), 60, 60):
			from graphql import GraphQLError
			raise GraphQLError('Demasiadas búsquedas. Probá de nuevo en un minuto.')

		cleaned_to_raw = {}
		for raw in usernames:
			username = (raw or '').lstrip('@')
			if username:
				cleaned_to_raw[username.lower()] = raw

		if not cleaned_to_raw:
			for raw in usernames:
				results.append(UserByPhoneType(
					phone_number=None,
					user_id=None,
					username=(raw or '').lstrip('@'),
					first_name=None,
					last_name=None,
					is_on_confio=False,
					active_account_id=None,
					active_account_algorand_address=None,
					status_tier=None,
					is_referral_verified=None,
				))
			return results

		from django.db.models import Prefetch
		from django.db.models.functions import Lower
		from users.models import Account

		accounts_prefetch = Prefetch(
			'accounts',
			queryset=Account.objects.filter(account_type='personal', account_index=0),
			to_attr='prefetched_active_accounts'
		)
		
		from security.service_holds import blocked_ids
		users = User.objects.filter(is_active=True).exclude(pk__in=blocked_ids()).annotate(
			lower_username=Lower('username')
		).filter(
			lower_username__in=list(cleaned_to_raw.keys())
		).prefetch_related(accounts_prefetch)

		matched_users = {u.lower_username: u for u in users}
		# Names only between people who have moved money with each other
		# (users/name_visibility.py); the handle alone otherwise.
		named = paid_each_other(user, [u.pk for u in matched_users.values()])

		for raw in usernames:
			username = (raw or '').lstrip('@')
			if not username:
				continue
				
			lower_user = username.lower()
			found_user = matched_users.get(lower_user)
			
			if found_user:
				active_account = found_user.prefetched_active_accounts[0] if getattr(found_user, 'prefetched_active_accounts', []) else None
				results.append(UserByPhoneType(
					# NEVER the phone number here. This lookup is keyed by
					# USERNAME, which is a guessable public handle — returning
					# phone_number turned it into a username -> phone oracle, and
					# silently defeated UserType.resolve_phone_number, which
					# guards that exact field for this exact reason. The
					# phone-keyed variant above is different: the caller already
					# holds the number they are asking about (contact sync).
					phone_number=None,
					user_id=found_user.id,
					username=found_user.username,
					first_name=found_user.first_name if found_user.pk in named else None,
					last_name=found_user.last_name if found_user.pk in named else None,
					is_on_confio=True,
					active_account_id=active_account.id if active_account else None,
					active_account_algorand_address=active_account.algorand_address if active_account else None,
					status_tier=found_user.status_tier,
					is_referral_verified=found_user.is_referral_verified,
				))
			else:
				results.append(UserByPhoneType(
					phone_number=None,
					user_id=None,
					username=username,
					first_name=None,
					last_name=None,
					is_on_confio=False,
					active_account_id=None,
					active_account_algorand_address=None,
					status_tier=None,
					is_referral_verified=None,
				))
		return results
	
	# Achievement system resolvers
	def resolve_achievement_types(self, info, category=None):
		"""Get all active achievement types, optionally filtered by category"""
		queryset = AchievementType.objects.filter(is_active=True)
		if category:
			queryset = queryset.filter(category=category)
		return queryset.order_by('category', 'display_order', 'name')
	
	def resolve_user_achievements(self, info, status=None):
		"""Get achievements for the current user"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		queryset = UserAchievement.objects.filter(user=user).select_related('achievement_type')
		if status:
			queryset = queryset.filter(status=status)
		return queryset.order_by('-earned_at', '-created_at')
	
	def resolve_achievement_leaderboard(self, info, achievement_slug=None):
		"""Get leaderboard for a specific achievement or all achievements"""
		if achievement_slug:
			try:
				achievement_type = AchievementType.objects.get(slug=achievement_slug, is_active=True)
				queryset = UserAchievement.objects.filter(
					achievement_type=achievement_type,
					status='earned'
				).select_related('user', 'achievement_type')
			except AchievementType.DoesNotExist:
				return []
		else:
			# Return all earned achievements
			queryset = UserAchievement.objects.filter(
				status='earned'
			).select_related('user', 'achievement_type')
		
		return queryset.order_by('-earned_at')[:50]  # Top 50
	
	def resolve_influencer_stats(self, info, referrer_identifier):
		"""Get stats for a specific TikTok influencer"""
		stats = InfluencerReferral.get_influencer_stats(referrer_identifier)
		is_eligible = InfluencerReferral.check_ambassador_eligibility(referrer_identifier)
		
		return InfluencerStatsType(
			total_referrals=stats['total_referrals'],
			active_referrals=stats['active_referrals'],
			converted_referrals=stats['converted_referrals'],
			total_volume=float(stats['total_volume']),
			total_confio_earned=float(stats['total_confio_earned']),
			is_ambassador_eligible=is_eligible
		)
	
	def resolve_my_influencer_stats(self, info):
		"""Get influencer stats for the current user"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return InfluencerStatsType(
				total_referrals=0,
				active_referrals=0,
				converted_referrals=0,
				total_volume=0.0,
				total_confio_earned=0.0,
				is_ambassador_eligible=False
			)
		
		# Get the user's TikTok username from their referral data
		# First, check if they have created any referrals (as influencer)
		user_referral = InfluencerReferral.objects.filter(referred_user=user).first()
		if user_referral and user_referral.attribution_data:
			try:
				attribution = json.loads(user_referral.attribution_data)
				my_tiktok_username = attribution.get('my_tiktok_username')
				if my_tiktok_username:
					stats = InfluencerReferral.get_influencer_stats(my_tiktok_username)
					is_eligible = InfluencerReferral.check_ambassador_eligibility(my_tiktok_username)
					return InfluencerStatsType(
						total_referrals=stats['total_referrals'],
						active_referrals=stats['active_referrals'],
						converted_referrals=stats['converted_referrals'],
						total_volume=float(stats['total_volume']),
						total_confio_earned=float(stats['total_confio_earned']),
						is_ambassador_eligible=is_eligible
					)
			except:
				pass
		
		# Also check TikTok shares for username
		tiktok_share = TikTokViralShare.objects.filter(user=user).first()
		if tiktok_share and tiktok_share.tiktok_username:
			stats = InfluencerReferral.get_influencer_stats(tiktok_share.tiktok_username)
			is_eligible = InfluencerReferral.check_ambassador_eligibility(tiktok_share.tiktok_username)
			return InfluencerStatsType(
				total_referrals=stats['total_referrals'],
				active_referrals=stats['active_referrals'],
				converted_referrals=stats['converted_referrals'],
				total_volume=float(stats['total_volume']),
				total_confio_earned=float(stats['total_confio_earned']),
				is_ambassador_eligible=is_eligible
			)
		
		# No stats found for this user
		return InfluencerStatsType(
			total_referrals=0,
			active_referrals=0,
			converted_referrals=0,
			total_volume=0.0,
			total_confio_earned=0.0,
			is_ambassador_eligible=False
		)
	
	def resolve_user_influencer_referrals(self, info):
		"""Get influencer referrals where current user is the referred user"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		return InfluencerReferral.objects.filter(referred_user=user).order_by('-created_at')
	
	def resolve_my_ambassador_profile(self, info):
		"""Get current user's ambassador profile"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		
		try:
			ambassador = InfluencerAmbassador.objects.get(user=user)
			# Update benefits if needed
			if not ambassador.benefits:
				ambassador.update_benefits()
			# Update progress
			ambassador.next_tier_progress = ambassador.calculate_tier_progress()
			ambassador.save()
			return ambassador
		except InfluencerAmbassador.DoesNotExist:
			return None
	
	def resolve_ambassador_leaderboard(self, info, tier=None):
		"""Get ambassador leaderboard, optionally filtered by tier"""
		queryset = InfluencerAmbassador.objects.filter(
			status='active'
		).order_by('-total_viral_views')[:100]
		
		if tier:
			queryset = queryset.filter(tier=tier)
		
		return queryset
	
	def resolve_my_ambassador_activities(self, info, limit=None):
		"""Get current user's ambassador activities"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		try:
			ambassador = InfluencerAmbassador.objects.get(user=user)
			activities = ambassador.activities.all().order_by('-created_at')
			
			if limit:
				activities = activities[:limit]
			
			return activities
		except InfluencerAmbassador.DoesNotExist:
			return []
	
	def resolve_my_confio_balance(self, info):
		"""Get current user's CONFIO balance"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None
		
		# Get or create balance
		balance, created = ConfioRewardBalance.objects.get_or_create(
			user=user,
			defaults={}
		)
		return balance
	
	def resolve_my_confio_transactions(self, info, limit=50, offset=0):
		"""Get current user's CONFIO transaction history"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		queryset = ConfioRewardTransaction.objects.filter(user=user).order_by('-created_at')
		
		# Apply pagination
		if offset:
			queryset = queryset[offset:]
		if limit:
			queryset = queryset[:limit]
			
		return queryset

	def resolve_rewards_claims_unlocked(self, info):
		"""Mirror of the reward vault's one-way unlockClaims(); see settings."""
		return bool(getattr(settings, 'REWARD_CLAIMS_UNLOCKED', False))

	def resolve_my_confio_breakdown(self, info):
		"""$CONFIO split by unlock event. See ConfioBreakdownType.

		Deliberately NOT folded into myBalances: that query is Algorand-shaped
		(one account_info snapshot) and every balance surface depends on it, so
		a new field there would fail the whole document against an older server
		and take Home down with it. This one can fail alone.
		"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return None

		# This is a balance surface, so it answers to view_balance exactly like
		# myBalances does. Validating once here (rather than letting the BSC
		# address helper re-resolve with required_permission=None) is what keeps
		# an employee whose balance access was revoked from reading the
		# business wallet through a second door. No permission, no answer.
		from .jwt_context import get_jwt_business_context_with_validation
		try:
			jwt_context = get_jwt_business_context_with_validation(info, required_permission='view_balance')
		except Exception:  # pylint: disable=broad-except
			jwt_context = None
		if not jwt_context:
			return None

		zero = "0.00"

		def _fmt(value: Decimal) -> str:
			# Floor, never round up: an overstated balance is a promise we
			# would have to honor.
			return f"{value.quantize(Decimal('0.01'), rounding=ROUND_DOWN):.2f}"

		# Available: BEP-20 CONFIO for the JWT account already validated above.
		# A dead RPC shows 0 here rather than failing the whole breakdown — the
		# locked figures come from the DB and are still worth showing.
		available = Decimal('0')
		try:
			from blockchain.bsc_balance_service import BscBalanceService, to_amount
			bsc_address = _breakdown_bsc_address(jwt_context, user)
			if bsc_address:
				# The stored balance (Postgres + Redis, re-read when stale).
				raw = BscBalanceService.balances_raw(bsc_address).get('CONFIO_BSC', 0)
				available = to_amount(raw)
		except Exception:  # pylint: disable=broad-except
			logger.warning("[confio_breakdown] BEP-20 read failed for user %s", user.id)

		# Presale allocations and bonuses belong to the PERSON, not to a
		# business they operate: on a business account both are somebody
		# else's money and must not appear. Only `available` is account-scoped
		# (the JWT account's own BEP-20 wallet).
		is_personal = jwt_context.get('account_type') != 'business'

		# Presale: reuse the presale reader so this can never disagree with
		# the presale screen — it owns the on-chain read, the migration-credit
		# rule, and the last-known-good cache.
		presale_locked = Decimal('0')
		earned = Decimal('0')
		pending = Decimal('0')

		if is_personal:
			try:
				from presale.schema import presale_onchain_info
				onchain = presale_onchain_info(user)
				if onchain:
					owed = Decimal(str(onchain.purchased or 0)) - Decimal(str(onchain.claimed or 0))
					presale_locked = max(owed, Decimal('0'))
			except Exception:  # pylint: disable=broad-except
				logger.warning("[confio_breakdown] presale read failed for user %s", user.id)

			pending, earned = _referral_reward_totals(user)
			# Achievement rewards already moved into the DB ledger. Their
			# total_unlocked counterpart is deliberately excluded: that is
			# historical Algorand claims, which live in the wallet, not here.
			try:
				balance = ConfioRewardBalance.objects.filter(user=user).first()
				if balance and balance.total_locked:
					earned += Decimal(balance.total_locked)
			except Exception:  # pylint: disable=broad-except
				logger.warning("[confio_breakdown] reward balance read failed for user %s", user.id)

		return ConfioBreakdownType(
			available=_fmt(available) if available else zero,
			presale_locked=_fmt(presale_locked) if presale_locked else zero,
			earned_bonuses=_fmt(earned) if earned else zero,
			pending_bonuses=_fmt(pending) if pending else zero,
		)

	def resolve_my_referral_rewards(self, info, status=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []

		qset = ReferralRewardEvent.objects.filter(user=user).order_by('-occurred_at')
		if status:
			qset = qset.filter(reward_status__iexact=status)
		logger.info("[referral_rewards] user=%s status=%s count=%s", user.id, status, qset.count())
		return qset

	def resolve_my_referrals(self, info, status=None, first=None, offset=None):
		"""Get referrals from current user's perspective (both as referee and referrer)."""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []

		# Get referrals where user is either the referrer or the referee
		from django.db.models import Q, Case, When, Value, IntegerField
		qset = InfluencerReferral.objects.filter(
			Q(referrer_user=user) | Q(referred_user=user)
		).select_related('referred_user', 'referrer_user').annotate(
			_reward_priority=Case(
				When(Q(referrer_user=user, referrer_reward_status__iexact='eligible'), then=Value(0)),
				When(Q(referred_user=user, referee_reward_status__iexact='eligible'), then=Value(0)),
				When(Q(referrer_user=user, referrer_reward_status__iexact='pending'), then=Value(1)),
				When(Q(referred_user=user, referee_reward_status__iexact='pending'), then=Value(1)),
				default=Value(2),
				output_field=IntegerField(),
			)
		).order_by('_reward_priority', '-created_at')

		# Filter by reward status if provided
		if status:
			status_lower = status.lower()
			# Filter based on the user's role in the referral
			qset = qset.filter(
				Q(referrer_user=user, referrer_reward_status__iexact=status_lower) |
				Q(referred_user=user, referee_reward_status__iexact=status_lower)
			)

		# Apply pagination
		if offset is not None:
			qset = qset[offset:]
		if first is not None:
			qset = qset[:first]

		return qset
	
	def resolve_user_tiktok_shares(self, info, status=None):
		"""Get TikTok shares for the current user"""
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return []
		
		queryset = TikTokViralShare.objects.filter(user=user).select_related('achievement')
		if status:
			queryset = queryset.filter(status=status)
		return queryset.order_by('-created_at')

class UpdatePhoneNumber(graphene.Mutation):
	class Arguments:
		country_code = graphene.String(required=True)
		phone_number = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()

	@classmethod
	def mutate(cls, root, info, country_code, phone_number):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return UpdatePhoneNumber(success=False, error="Authentication required")

		# Validate country code and get ISO code
		iso_country_code = None
		for code in COUNTRY_CODES:
			if code[1] == country_code:  # code[1] is phone code (e.g., '+58')
				iso_country_code = code[2]  # code[2] is ISO code (e.g., 'VE')
				break

		if not iso_country_code:
			return UpdatePhoneNumber(success=False, error="Invalid country code")

		# Compatibility acknowledgement for older clients that call this after
		# verifySmsCode/verifyTelegramCode. Only those mutations may link a phone.
		phone_key = normalize_phone(phone_number, country_code)
		current = User.objects.filter(pk=user.pk).only('phone_number', 'phone_key').first()
		if current and current.phone_number and current.phone_key == phone_key:
			return UpdatePhoneNumber(success=True, error=None)
		return UpdatePhoneNumber(success=False, error="Verifica tu número de teléfono antes de actualizarlo.")

class UpdateUsername(graphene.Mutation):
	class Arguments:
		username = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	user = graphene.Field(UserType)

	@classmethod
	def mutate(cls, root, info, username):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return UpdateUsername(success=False, error="Authentication required", user=None)

		# Validate input
		raw_username = username
		username = username.strip()
		if not username:
			return UpdateUsername(success=False, error="Username is required", user=None)
		if user.username in (username, raw_username) or (user.username or '').strip() == username:
			# Unchanged (the profile screen sends it with every save): nothing to
			# check, even a legacy name today's rules or a lock would refuse.
			return UpdateUsername(success=True, error=None, user=user)

		# Before the format checks: a locked name can't change at all.
		# A tracked referral account (founder, UGC creator, official account) keeps
		# its name: its shared invite links carry it (users.TrackedReferralAccount).
		# Any change, even of case only, as on every other rename path.
		from .models_analytics import TrackedReferralAccount
		lock = TrackedReferralAccount.username_lock_reason(user.id)
		if lock:
			error = ("Tu nombre de usuario no se puede cambiar por ahora: tus enlaces de invitación lo usan." if lock == 'tracked'
			         else "No pudimos cambiar tu nombre de usuario ahora. Inténtalo de nuevo en un momento.")
			return UpdateUsername(success=False, error=error, user=None)

		# Server-side validation for username format and length
		from .validators import validate_username
		is_valid, error_message = validate_username(username)
		if not is_valid:
			return UpdateUsername(success=False, error=error_message, user=None)
		# Comunidad shows members without a chosen username as "inversor_…";
		# a new username can't take that shape (existing ones are untouched).
		if username.lower().startswith('inversor_') and username.lower() != (user.username or '').lower():
			return UpdateUsername(success=False, error="Ese nombre de usuario está reservado.", user=None)

		# Check if username is already taken (case-insensitive)
		existing_user = User.objects.filter(username__iexact=username).exclude(id=user.id).first()
		if existing_user:
			return UpdateUsername(success=False, error="Este nombre de usuario ya está en uso. Intenta con otro nombre.", user=None)

		# Update user's username (preserve case as entered)
		try:
			user.username = username
			user.save()
			return UpdateUsername(success=True, error=None, user=user)
		except Exception as e:
			return UpdateUsername(success=False, error=str(e), user=None)

class UpdateUserProfile(graphene.Mutation):
	class Arguments:
		first_name = graphene.String(required=True)
		last_name = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	user = graphene.Field(UserType)

	@classmethod
	def mutate(cls, root, info, first_name, last_name):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return UpdateUserProfile(success=False, error="Authentication required", user=None)

		# A verified person's name is the verified one: no changes after ANY
		# verified personal document (an additional ID counts too), or a member
		# could rename themselves on Comunidad bylines after verifying.
		if user.is_identity_verified:
			return UpdateUserProfile(success=False, error="No se puede modificar el nombre de un usuario verificado", user=None)

		# Validate input
		if not first_name.strip():
			return UpdateUserProfile(success=False, error="First name is required", user=None)

		# Update user's profile
		try:
			user.first_name = first_name.strip()
			user.last_name = last_name.strip()
			user.save()
			return UpdateUserProfile(success=True, error=None, user=user)
		except Exception as e:
			return UpdateUserProfile(success=False, error=str(e), user=None)

_ICP_ALLOWED_TAGS = {
	'proteger_ahorros',
	'generar_rendimiento',
	'comprar_confio',
	'enviar_recibir_pagos',
	'importacion_exportacion',
	'otra',
}


def _sanitize_freeform_text(s):
	"""Strip control characters and cap to 500 chars. None-safe."""
	if s is None:
		return None
	cleaned = ''.join(ch for ch in s if ch in ('\n', '\t') or ord(ch) >= 32)
	cleaned = cleaned.strip()
	if not cleaned:
		return None
	return cleaned[:500]


class SubmitConfioIcp(graphene.Mutation):
	"""Persist user's ICP self-report. Empty tags list == user skipped.

	Always sets confio_icp_captured_at, which flips pendingModal off.
	Single-submit per user; safe to call repeatedly (no-op after first capture).
	"""
	class Arguments:
		tags = graphene.List(graphene.NonNull(graphene.String), required=True)
		other_text = graphene.String()

	success = graphene.Boolean()
	error = graphene.String()
	user = graphene.Field(UserType)

	@classmethod
	def mutate(cls, root, info, tags, other_text=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SubmitConfioIcp(success=False, error="Authentication required", user=None)

		if user.confio_icp_captured_at is not None:
			return SubmitConfioIcp(success=True, error=None, user=user)

		# Filter to known tags only; ignore unknown values silently rather
		# than 400-ing the mutation (forward-compatible if client drifts).
		cleaned_tags = [t for t in (tags or []) if t in _ICP_ALLOWED_TAGS]
		cleaned_other = _sanitize_freeform_text(other_text) if 'otra' in cleaned_tags else None

		try:
			user.confio_icp_tags = cleaned_tags
			user.confio_icp_other_text = cleaned_other
			user.confio_icp_captured_at = timezone.now()
			user.save(update_fields=['confio_icp_tags', 'confio_icp_other_text', 'confio_icp_captured_at'])
			return SubmitConfioIcp(success=True, error=None, user=user)
		except Exception as e:
			return SubmitConfioIcp(success=False, error=str(e), user=None)


class SubmitConfioRating(graphene.Mutation):
	"""Persist user's rating + action choice. Single submit at Step 2.

	Action enum: FEEDBACK | STORE | SKIP. Stars 1-5 required regardless of action.
	Setting confio_rating_prompted_at gates the modal from re-firing.
	"""
	class Arguments:
		stars = graphene.Int(required=True)
		action = RatingActionEnum(required=True)
		feedback_text = graphene.String()

	success = graphene.Boolean()
	error = graphene.String()
	user = graphene.Field(UserType)

	@classmethod
	def mutate(cls, root, info, stars, action, feedback_text=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SubmitConfioRating(success=False, error="Authentication required", user=None)

		if user.confio_rating_prompted_at is not None:
			return SubmitConfioRating(success=True, error=None, user=user)

		if not isinstance(stars, int) or stars < 1 or stars > 5:
			return SubmitConfioRating(success=False, error="Stars must be between 1 and 5", user=None)

		action_value = action.value if hasattr(action, 'value') else action
		if action_value not in ('FEEDBACK', 'STORE', 'SKIP'):
			return SubmitConfioRating(success=False, error="Invalid action", user=None)

		cleaned_feedback = _sanitize_freeform_text(feedback_text) if action_value == 'FEEDBACK' else None

		try:
			user.confio_rating_star_count = stars
			user.confio_rating_action = action_value
			user.confio_rating_feedback_text = cleaned_feedback
			user.confio_rating_prompted_at = timezone.now()
			user.save(update_fields=[
				'confio_rating_star_count',
				'confio_rating_action',
				'confio_rating_feedback_text',
				'confio_rating_prompted_at',
			])
			return SubmitConfioRating(success=True, error=None, user=user)
		except Exception as e:
			return SubmitConfioRating(success=False, error=str(e), user=None)


class SubmitIdentityVerification(graphene.Mutation):
	class Arguments:
		verified_first_name = graphene.String(required=True)
		verified_last_name = graphene.String(required=True)
		verified_date_of_birth = graphene.Date(required=True)
		verified_nationality = graphene.String(required=True)
		verified_address = graphene.String(required=True)
		verified_city = graphene.String(required=True)
		verified_state = graphene.String(required=True)
		verified_country = graphene.String(required=True)
		verified_postal_code = graphene.String()
		document_type = graphene.String(required=True)
		document_number = graphene.String(required=True)
		document_issuing_country = graphene.String(required=True)
		document_expiry_date = graphene.Date()
		document_front_image = graphene.String(required=True)  # Base64 encoded
		document_back_image = graphene.String()  # Base64 encoded
		selfie_with_document = graphene.String(required=True)  # Base64 encoded

	success = graphene.Boolean()
	error = graphene.String()
	verification = graphene.Field(IdentityVerificationType)

	@classmethod
	def mutate(cls, root, info, **kwargs):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SubmitIdentityVerification(success=False, error="Authentication required", verification=None)

		try:
			# Create verification record
			verification = IdentityVerification.objects.create(
				user=user,
				verified_first_name=kwargs['verified_first_name'],
				verified_last_name=kwargs['verified_last_name'],
				verified_date_of_birth=kwargs['verified_date_of_birth'],
				verified_nationality=kwargs['verified_nationality'],
				verified_address=kwargs['verified_address'],
				verified_city=kwargs['verified_city'],
				verified_state=kwargs['verified_state'],
				verified_country=kwargs['verified_country'],
				verified_postal_code=kwargs.get('verified_postal_code'),
				document_type=kwargs['document_type'],
				document_number=kwargs['document_number'],
				document_issuing_country=kwargs['document_issuing_country'],
				document_expiry_date=kwargs.get('document_expiry_date'),
				# Note: File handling would need to be implemented separately
				# For now, we'll store the base64 data as text
				document_front_image=kwargs['document_front_image'],
				document_back_image=kwargs.get('document_back_image'),
				selfie_with_document=kwargs['selfie_with_document'],
			)
			
			return SubmitIdentityVerification(success=True, error=None, verification=verification)
		except Exception as e:
			return SubmitIdentityVerification(success=False, error=str(e), verification=None)


class DiditSessionInfo(graphene.ObjectType):
    session_url = graphene.String()
    session_id = graphene.String()
    session_token = graphene.String()
    status = graphene.String()
    vendor_data = graphene.JSONString()


class CreateDiditVerificationSession(graphene.Mutation):
    class Arguments:
        # Omitted = the primary, phone-country verification (unchanged).
        # 'additional_document' = a second document for a rail the primary
        # one does not satisfy; it never replaces the primary document.
        purpose = graphene.String(required=False)
        id_country = graphene.String(required=False)
        document_types = graphene.List(graphene.String, required=False)
        # Verify on Didit's hosted page in the phone's browser instead of the
        # native SDK (fallback when the SDK camera fails on a device).
        in_browser = graphene.Boolean(required=False)

    success = graphene.Boolean()
    error = graphene.String()
    session = graphene.Field(DiditSessionInfo)
    verification = graphene.Field(IdentityVerificationType)

    @classmethod
    def mutate(cls, root, info, purpose=None, id_country=None, document_types=None, in_browser=False):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return CreateDiditVerificationSession(success=False, error="Authentication required", session=None, verification=None)

        try:
            from users.jwt_context import get_jwt_business_context_with_validation

            account_ctx = get_jwt_business_context_with_validation(info, required_permission=None) or {}
            account_type = account_ctx.get('account_type') or 'personal'
            business_id = account_ctx.get('business_id')
            if account_type == 'business':
                from users.jwt_context import is_business_employee

                if not business_id or is_business_employee(user, business_id):
                    raise DiditAPIError(
                        'Only the business owner can start business verification'
                    )

            document_request = None
            if purpose == 'additional_document':
                if account_type != 'personal':
                    raise DiditAPIError('Solo una cuenta personal puede agregar otro documento.')
                from security.didit import normalize_document_request
                document_request = normalize_document_request(id_country, document_types)
            elif purpose not in (None, '', 'primary'):
                raise DiditAPIError('Unsupported verification purpose')
            if in_browser and account_type != 'personal':
                # Business KYB always opens in the browser; the flag is personal-only.
                raise DiditAPIError('La verificación en el navegador no está disponible para esta solicitud.')

            session_data = create_didit_session(
                user=user,
                account_type=account_type,
                business_id=business_id,
                # Didit sends the browser to `callback` when it finishes; the app's
                # deep link brings the user back to the Verification screen.
                callback_url=('confio://verification' if account_type == 'business' or in_browser
                              else build_didit_callback_url(info.context)),
                document_request=document_request,
                hosted=bool(in_browser),
            )
            return CreateDiditVerificationSession(
                success=True,
                error=None,
                session=DiditSessionInfo(
                    session_id=session_data['session_id'],
                    session_token=session_data['session_token'],
                    session_url=session_data.get('session_url'),
                    status=session_data['status'],
                    vendor_data=session_data['vendor_data'],
                ),
                verification=None,
            )
        except (DiditConfigurationError, DiditAPIError) as e:
            return CreateDiditVerificationSession(success=False, error=str(e), session=None, verification=None)
        except Exception:
            # Logged in full; the app shows its own message, never internal text.
            logger.exception("CreateDiditVerificationSession failed")
            return CreateDiditVerificationSession(
                success=False, error='No se pudo iniciar la verificación. Inténtalo de nuevo.',
                session=None, verification=None,
            )


class ResumeDiditVerification(graphene.Mutation):
    """Back into a session a reviewer sent back. Its own mutation: older apps
    keep starting a new session, which needs a token this path has none of."""
    class Arguments:
        verification_id = graphene.ID(required=True)

    success = graphene.Boolean()
    error = graphene.String()
    session_url = graphene.String()

    @classmethod
    def mutate(cls, root, info, verification_id):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return ResumeDiditVerification(success=False, error="Authentication required")
        try:
            from users.jwt_context import get_jwt_business_context_with_validation
            from security.didit import resume_didit_resubmission

            account_ctx = get_jwt_business_context_with_validation(info, required_permission=None) or {}
            if (account_ctx.get('account_type') or 'personal') != 'personal':
                raise DiditAPIError('Esta verificación pertenece a tu cuenta personal.')
            session_url = resume_didit_resubmission(user=user, verification_id=verification_id)
            return ResumeDiditVerification(success=True, session_url=session_url)
        except (DiditConfigurationError, DiditAPIError) as e:
            return ResumeDiditVerification(success=False, error=str(e))
        except Exception:
            logger.exception("ResumeDiditVerification failed")
            return ResumeDiditVerification(success=False, error='No se pudo abrir la verificación. Inténtalo de nuevo.')


class SyncDiditVerificationSession(graphene.Mutation):
    class Arguments:
        session_id = graphene.String(required=True)

    success = graphene.Boolean()
    error = graphene.String()
    verification = graphene.Field(IdentityVerificationType)
    verification_status = graphene.String()
    status_detail = graphene.String()
    requires_manual_review = graphene.Boolean()

    @classmethod
    def mutate(cls, root, info, session_id):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return SyncDiditVerificationSession(success=False, error="Authentication required", verification=None, verification_status=None)

        try:
            from users.jwt_context import get_jwt_business_context_with_validation, is_business_employee
            account_ctx = get_jwt_business_context_with_validation(info, required_permission=None) or {}
            account_type = account_ctx.get('account_type') or 'personal'
            business_id = account_ctx.get('business_id')
            if account_type == 'business' and (not business_id or is_business_employee(user, business_id)):
                raise DiditAPIError('Only the business owner can sync business verification')
            verification, _ = sync_didit_session(
                session_id=session_id, expected_user=user,
                expected_account_type=account_type, expected_business_id=business_id,
            )
            return SyncDiditVerificationSession(
                success=True,
                error=None,
                verification=verification,
                verification_status=verification.status,
                status_detail=verification.status_detail,
                requires_manual_review=verification.requires_manual_review,
            )
        except (DiditConfigurationError, DiditAPIError) as e:
            return SyncDiditVerificationSession(success=False, error=str(e), verification=None, verification_status=None, status_detail=None, requires_manual_review=False)
        except Exception as e:
            logger.exception("SyncDiditVerificationSession failed")
            return SyncDiditVerificationSession(success=False, error=str(e), verification=None, verification_status=None, status_detail=None, requires_manual_review=False)


class PresignedUploadInfo(graphene.ObjectType):
    url = graphene.String()
    key = graphene.String()
    method = graphene.String()
    headers = graphene.JSONString()
    expires_in = graphene.Int()
    fields = graphene.JSONString()  # For presigned POST


class RequestIdentityUpload(graphene.Mutation):
    class Arguments:
        part = graphene.String(required=True, description="One of: front, back, selfie, payout, business")
        filename = graphene.String(required=False)
        content_type = graphene.String(required=False, default_value='image/jpeg')
        sha256 = graphene.String(required=False)

    upload = graphene.Field(PresignedUploadInfo)
    success = graphene.Boolean()
    error = graphene.String()

    @classmethod
    def mutate(cls, root, info, part, filename=None, content_type='image/jpeg', sha256=None):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return RequestIdentityUpload(upload=None, success=False, error="Authentication required")

        if part not in ['front', 'back', 'selfie', 'payout', 'business']:
            return RequestIdentityUpload(upload=None, success=False, error="Invalid part")

        # Allow PDF for payout proof
        allowed = ['image/jpeg', 'image/png'] if part not in ['payout'] else ['image/jpeg', 'image/png', 'application/pdf']
        if content_type not in allowed:
            return RequestIdentityUpload(upload=None, success=False, error="Unsupported content type")

        prefix = getattr(settings, 'AWS_S3_ID_PREFIX', 'kyc/')
        subdir = 'payouts' if part == 'payout' else ('business' if part == 'business' else '')
        base = f"{prefix}{user.id}/{subdir}" if subdir else f"{prefix}{user.id}"
        key = build_s3_key(f"{base}/{part}", filename or (f"{part}.pdf" if content_type == 'application/pdf' else f"{part}.jpg"))

        metadata = {'user-id': str(user.id), 'part': part}
        if sha256:
            metadata['sha256'] = sha256

        # Prefer presigned POST for mobile-friendly FormData uploads
        try:
            presigned = generate_presigned_post(key=key, content_type=content_type, metadata=metadata)
            return RequestIdentityUpload(
                upload=PresignedUploadInfo(
                    url=presigned['url'],
                    key=presigned['key'],
                    method=presigned['method'],
                    headers=None,
                    fields=presigned.get('fields'),
                    expires_in=presigned['expires_in'],
                ),
                success=True,
                error=None,
            )
        except Exception as e:
            return RequestIdentityUpload(upload=None, success=False, error=str(e))


class SubmitIdentityVerificationS3(graphene.Mutation):
    class Arguments:
        verified_first_name = graphene.String(required=False)
        verified_last_name = graphene.String(required=False)
        verified_date_of_birth = graphene.Date(required=False)
        verified_nationality = graphene.String(required=False)
        verified_address = graphene.String(required=False)
        verified_city = graphene.String(required=False)
        verified_state = graphene.String(required=False)
        verified_country = graphene.String(required=False)
        verified_postal_code = graphene.String()
        document_type = graphene.String(required=False)
        document_number = graphene.String(required=False)
        document_issuing_country = graphene.String(required=False)
        document_expiry_date = graphene.Date(required=False)
        front_key = graphene.String(required=True)
        selfie_key = graphene.String(required=True)
        back_key = graphene.String()
        payout_method_label = graphene.String()
        payout_proof_key = graphene.String()
        business_key = graphene.String()

    success = graphene.Boolean()
    error = graphene.String()
    verification = graphene.Field(IdentityVerificationType)

    @classmethod
    def mutate(cls, root, info, **kwargs):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return SubmitIdentityVerificationS3(success=False, error="Authentication required", verification=None)

        try:
            # Provide safe defaults for MVP if fields are missing
            def or_default(v, d):
                return v if v not in [None, ''] else d

            # Determine account context (personal vs business) from JWT
            from users.jwt_context import get_jwt_business_context_with_validation
            account_ctx = get_jwt_business_context_with_validation(info, required_permission=None) or {}
            account_type = account_ctx.get('account_type')
            business_id = account_ctx.get('business_id')
            risk = {}
            if account_type == 'business' and business_id:
                risk['account_type'] = 'business'
                risk['business_id'] = str(business_id)

            # Build risk factors with optional business certificate URL
            business_key = kwargs.get('business_key')
            if business_key:
                from security.s3_utils import public_s3_url as _public
                risk['business_cert_url'] = _public(business_key)
            # Determine whether payout proof is required based on phone country
            from security.geo import country_of
            phone_country = (country_of(user) or '').upper()
            payout_label_raw = (kwargs.get('payout_method_label') or '').strip()
            payout_label_value = payout_label_raw or None
            payout_proof_key = kwargs.get('payout_proof_key')
            payout_required = phone_country == 'VE'
            if payout_required and not payout_proof_key:
                return SubmitIdentityVerificationS3(
                    success=False,
                    error="Debes subir el comprobante del método de pago para usuarios de Venezuela.",
                    verification=None
                )
            if payout_required and not payout_label_value:
                return SubmitIdentityVerificationS3(
                    success=False,
                    error="Indica el nombre del método de pago para usuarios de Venezuela.",
                    verification=None
                )

            verification = IdentityVerification.objects.create(
                user=user,
                verified_first_name=or_default(kwargs.get('verified_first_name'), user.first_name or 'Unknown'),
                verified_last_name=or_default(kwargs.get('verified_last_name'), user.last_name or 'Unknown'),
                verified_date_of_birth=kwargs.get('verified_date_of_birth') or None,
                verified_nationality=or_default(kwargs.get('verified_nationality'), 'UNK'),
                verified_address=or_default(kwargs.get('verified_address'), 'Provided via document'),
                verified_city=or_default(kwargs.get('verified_city'), 'Unknown City'),
                verified_state=or_default(kwargs.get('verified_state'), 'Unknown State'),
                verified_country=or_default(kwargs.get('verified_country'), 'UNK'),
                verified_postal_code=kwargs.get('verified_postal_code'),
                document_type=or_default(kwargs.get('document_type'), 'national_id'),
                document_number=or_default(kwargs.get('document_number'), 'submitted-via-images'),
                document_issuing_country=or_default(kwargs.get('document_issuing_country'), 'UNK'),
                document_expiry_date=kwargs.get('document_expiry_date') or None,
                # Leave FileFields empty; use URL fields for direct S3
                document_front_url=public_s3_url(kwargs['front_key']),
                document_back_url=public_s3_url(kwargs['back_key']) if kwargs.get('back_key') else None,
                selfie_url=public_s3_url(kwargs['selfie_key']),
                payout_method_label=payout_label_value if (payout_required or payout_label_value) else None,
                payout_proof_url=public_s3_url(payout_proof_key) if payout_proof_key else None,
                risk_factors=risk or {},
            )
            return SubmitIdentityVerificationS3(success=True, error=None, verification=verification)
        except Exception as e:
            return SubmitIdentityVerificationS3(success=False, error=str(e), verification=None)


# BankInfo proof uploads removed; use integrated ID verification payout proof

class ApproveIdentityVerification(graphene.Mutation):
	class Arguments:
		verification_id = graphene.ID(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	verification = graphene.Field(IdentityVerificationType)

	@classmethod
	def mutate(cls, root, info, verification_id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return ApproveIdentityVerification(success=False, error="Authentication required", verification=None)

		# Check if the current user has admin permissions
		if not user.is_staff:
			return ApproveIdentityVerification(success=False, error="Permisos insuficientes", verification=None)

		try:
			verification = IdentityVerification.objects.get(id=verification_id)
			verification.approve_verification(user)
			return ApproveIdentityVerification(success=True, error=None, verification=verification)
		except IdentityVerification.DoesNotExist:
			return ApproveIdentityVerification(success=False, error="Verificación no encontrada", verification=None)
		except Exception as e:
			return ApproveIdentityVerification(success=False, error=str(e), verification=None)

class RejectIdentityVerification(graphene.Mutation):
	class Arguments:
		verification_id = graphene.ID(required=True)
		reason = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	verification = graphene.Field(IdentityVerificationType)

	@classmethod
	def mutate(cls, root, info, verification_id, reason):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return RejectIdentityVerification(success=False, error="Authentication required", verification=None)

		# Check if the current user has admin permissions
		if not user.is_staff:
			return RejectIdentityVerification(success=False, error="Permisos insuficientes", verification=None)

		try:
			verification = IdentityVerification.objects.get(id=verification_id)
			verification.reject_verification(user, reason)
			return RejectIdentityVerification(success=True, error=None, verification=verification)
		except IdentityVerification.DoesNotExist:
			return RejectIdentityVerification(success=False, error="Verificación no encontrada", verification=None)
		except Exception as e:
			return RejectIdentityVerification(success=False, error=str(e), verification=None)

class CreateBusiness(graphene.Mutation):
	class Arguments:
		name = graphene.String(required=True)
		description = graphene.String()
		category = graphene.String(required=True)
		business_registration_number = graphene.String()
		address = graphene.String()

	success = graphene.Boolean()
	error = graphene.String()
	business = graphene.Field(BusinessType)
	account = graphene.Field(AccountType)

	@classmethod
	def mutate(cls, root, info, name, category, description=None, business_registration_number=None, address=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return CreateBusiness(success=False, error="Authentication required")

		try:
			# Validate business name
			if not name.strip():
				return CreateBusiness(success=False, error="El nombre del negocio es requerido")

			# Validate category
			valid_categories = [choice[0] for choice in Business.BUSINESS_CATEGORY_CHOICES]
			if category not in valid_categories:
				return CreateBusiness(success=False, error="Categoría de negocio inválida")

			# Rate limiting: Check if user has created a business in the last 30 seconds
			from django.utils import timezone
			from datetime import timedelta
			
			recent_business = Business.objects.filter(
				accounts__user=user,
				created_at__gte=timezone.now() - timedelta(seconds=30)
			).first()
			
			if recent_business:
				return CreateBusiness(
					success=False, 
					error="Has intentado crear un negocio muy recientemente. Por favor, espera unos segundos antes de intentar de nuevo."
				)

			# Check for duplicate business name for this user
			existing_business = Business.objects.filter(
				accounts__user=user,
				name__iexact=name.strip()
			).first()
			
			if existing_business:
				return CreateBusiness(
					success=False, 
					error=f"Ya tienes un negocio con el nombre '{name.strip()}'. Por favor, usa un nombre diferente."
				)

			# Create the business
			business = Business.objects.create(
				name=name.strip(),
				description=description.strip() if description else None,
				category=category,
				business_registration_number=business_registration_number.strip() if business_registration_number else None,
				address=address.strip() if address else None
			)

			# Get the next available business account index for this user
			# Include soft-deleted accounts to prevent index reuse
			next_index = Account.all_objects.filter(
				user=user,
				account_type='business'
			).count()

			# Create the business account
			account = Account.objects.create(
				user=user,
				account_type='business',
				account_index=next_index,
				business=business
			)

			# Automatically create BusinessEmployee record with owner role
			from .models_employee import BusinessEmployee
			owner_emp = BusinessEmployee.objects.create(
				business=business,
				user=user,
				role='owner',
				hired_by=user,  # Owner hires themselves
				is_active=True
			)

			# Auto-add owner as payroll recipient if personal account exists
			try:
				owner_personal_account = Account.objects.filter(
					user=user,
					account_type='personal',
					account_index=0,
					deleted_at__isnull=True
				).first()
				if owner_personal_account:
					from payroll.models import PayrollRecipient
					PayrollRecipient.objects.get_or_create(
						business=business,
						recipient_user=user,
						recipient_account=owner_personal_account,
						defaults={'display_name': f"{user.first_name} {user.last_name}".strip() or user.username or 'Propietario'}
					)
			except Exception:
				# Fail silently; UI can prompt to add later
				pass

			return CreateBusiness(
				success=True,
				error=None,
				business=business,
				account=account
			)

		except Exception as e:
			logger.error(f"Error creating business: {str(e)}")
			return CreateBusiness(success=False, error="Error interno del servidor")

class UpdateBusiness(graphene.Mutation):
	class Arguments:
		business_id = graphene.ID(required=True)
		name = graphene.String(required=True)
		description = graphene.String()
		category = graphene.String(required=True)
		business_registration_number = graphene.String()
		address = graphene.String()

	success = graphene.Boolean()
	error = graphene.String()
	business = graphene.Field(BusinessType)

	@classmethod
	def mutate(cls, root, info, business_id, name, category, description=None, business_registration_number=None, address=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return UpdateBusiness(success=False, error="Authentication required")

		try:
			# Get the business and verify it belongs to the user
			business = Business.objects.get(
				id=business_id,
				accounts__user=user
			)
			
			# Validate business name
			if not name.strip():
				return UpdateBusiness(success=False, error="El nombre del negocio es requerido")

			# Validate category
			valid_categories = [choice[0] for choice in Business.BUSINESS_CATEGORY_CHOICES]
			if category not in valid_categories:
				return UpdateBusiness(success=False, error="Categoría de negocio inválida")

			# Check for duplicate business name for this user (excluding current business)
			existing_business = Business.objects.filter(
				accounts__user=user,
				name__iexact=name.strip()
			).exclude(id=business_id).first()
			
			if existing_business:
				return UpdateBusiness(
					success=False, 
					error=f"Ya tienes un negocio con el nombre '{name.strip()}'. Por favor, usa un nombre diferente."
				)

			# Update the business
			business.name = name.strip()
			business.description = description.strip() if description else None
			business.category = category
			business.business_registration_number = business_registration_number.strip() if business_registration_number else None
			business.address = address.strip() if address else None
			business.save()

			return UpdateBusiness(
				success=True,
				error=None,
				business=business
			)

		except Business.DoesNotExist:
			return UpdateBusiness(success=False, error="Negocio no encontrado")
		except Exception as e:
			logger.error(f"Error updating business: {str(e)}")
			return UpdateBusiness(success=False, error="Error interno del servidor")

class UpdateAccountBscAddress(graphene.Mutation):
    """Register the account's BSC (savings chain) address — the EVM sibling
    of UpdateAccountAlgorandAddress. Client-derived (confio/evm/v1 domain);
    the server cannot derive it (non-custodial). Needed by cUSD+ ramps
    (Koywe USDT-BSC delivery) and the BSC inbound scanner."""
    class Arguments:
        bsc_address = graphene.String(required=True)

    success = graphene.Boolean()
    error = graphene.String()

    @classmethod
    def mutate(cls, root, info, bsc_address):
        import re as _re
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return UpdateAccountBscAddress(success=False, error="Authentication required")
        addr = (bsc_address or '').strip()
        if not _re.fullmatch(r'0x[0-9a-fA-F]{40}', addr):
            return UpdateAccountBscAddress(success=False, error="Invalid BSC address")
        from .jwt_context import get_jwt_business_context_with_validation
        jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
        if not jwt_context:
            return UpdateAccountBscAddress(success=False, error="Invalid account context")
        account_type = jwt_context['account_type']
        account_index = jwt_context['account_index']
        business_id = jwt_context.get('business_id')
        if account_type == 'business' and business_id:
            account = Account.objects.filter(
                business_id=business_id, account_type='business'
            ).order_by('account_index').first()
            # Only the owner derives the business key from their master
            # secret; an employee's client would derive (and register) an
            # address the owner does not control, and the immutability
            # guard would then refuse the owner's correction forever.
            if account and account.user_id != user.id:
                return UpdateAccountBscAddress(
                    success=False,
                    error="Solo el dueño del negocio puede registrar la dirección BSC.",
                )
        else:
            account = Account.objects.filter(
                user=user, account_type=account_type, account_index=account_index
            ).first()
        if not account:
            return UpdateAccountBscAddress(success=False, error="Cuenta no encontrada")
        # A legacy personal account with an Algorand anchor must transition
        # through CompleteWalletReenrollment, which proves the old wallet is
        # sponsor-only/empty and atomically swaps anchors. Generic background
        # BSC registration after a partial mobile login must never fill this
        # field first: doing so suppresses reenrollment eligibility and leaves
        # the account permanently split between V1 and V2 state.
        if (
            account.account_type == 'personal'
            and account.algorand_address
            and not account.is_keyless_migrated
        ):
            logger.info("[bsc_address] refused: wallet not migrated yet, account=%s user=%s", account.pk, user.id)
            return UpdateAccountBscAddress(
                success=False,
                error="Esta cuenta debe completar la recuperación segura de su billetera.",
            )
        # Same immutability posture as the Algorand address: once set, a
        # DIFFERENT address is refused (protects against wrong-seed clients).
        if account.bsc_address and account.bsc_address.lower() != addr.lower():
            logger.warning("[bsc_address] refused: another address is registered, account=%s user=%s",
                           account.pk, user.id)
            return UpdateAccountBscAddress(
                success=False,
                error="Esta cuenta ya tiene una dirección BSC registrada distinta.",
            )
        from .models import lock_bsc_address
        if account.bsc_address:
            # Already this account's (the app re-sends it until it hears
            # success): nothing to claim, so no claim check, only that it is
            # still the stored one (reconciliation may have moved it since).
            with db_transaction.atomic():
                lock_bsc_address(addr)
                still = Account.objects.filter(pk=account.pk, bsc_address=account.bsc_address).exists()
            if still:
                return UpdateAccountBscAddress(success=True, error=None)
            return UpdateAccountBscAddress(
                success=False,
                error="La billetera cambió. Vuelve a iniciar sesión.",
            )
        # An address belongs to exactly one account. Without this, two accounts
        # could register the same address: the inbound deposit scanner keys a
        # dict on the lowercased address and would credit deposits to whichever
        # account it happened to keep, and reward entitlements aggregated by
        # address would lose per-user attribution. The DB constraint enforces
        # this too; checking here is what turns a 500 into an answer.
        #
        # Closed (soft-deleted) accounts count too, unlike the DB constraint:
        # portfolio, ledger and activity reads find history by address, so a
        # closed business's address registered here would show its trades and
        # balances to whoever claimed it. Nothing here proves the caller holds
        # the key, so an address any row ever held is never claimable again,
        # as in CompleteWalletReconciliation and CompleteWalletReenrollment.
        # A closed account comes back only through an operator's
        # Account.restore(); a hard-deleted one's address stays retired (an
        # operator re-creating it deletes that RetiredWalletAddress row).
        from django.db.models.functions import Lower
        from .models import RetiredWalletAddress
        refused = UpdateAccountBscAddress(
            success=False,
            error="Esa dirección BSC ya está registrada en otra cuenta.",
        )
        try:
            with db_transaction.atomic():
                # One claim or retirement of this address at a time: a close
                # committing between these checks and the write cannot slip
                # past them.
                lock_bsc_address(addr)
                taken = (
                    Account.all_objects.annotate(_bsc=Lower('bsc_address'))
                    .filter(_bsc=addr.lower(), bsc_address__isnull=False).exclude(bsc_address='')
                    .exclude(pk=account.pk).exists()
                )
                # Historical ownership remains reserved after sign-in
                # reconciliation. A fresh account must not claim a former
                # wallet of another identity.
                taken = taken or RetiredWalletAddress.objects.filter(
                    chain=RetiredWalletAddress.CHAIN_BSC, address=addr.lower(),
                ).exclude(account=account).exists()
                # A Cuenta inteligente's contract, closed ones included (its
                # row may be gone): never anyone's personal wallet.
                # Any casing (stored as the chain event gave it); a small table.
                from smart_account.models import SmartAccount
                taken = taken or SmartAccount.all_objects.filter(contract_address__iexact=addr).exists()
                if taken:
                    logger.warning(
                        "[bsc_address] rejected already-registered address for account=%s user=%s",
                        account.pk,
                        user.id,
                    )
                    return refused
                # Reconciliation can replace this wallet after the checks
                # above. A background request holding the old Account must
                # not restore it.
                updated = Account.objects.filter(
                    pk=account.pk,
                    bsc_address=account.bsc_address,
                    algorand_address=account.algorand_address,
                    is_keyless_migrated=account.is_keyless_migrated,
                ).update(bsc_address=addr)
                if not updated:
                    return UpdateAccountBscAddress(
                        success=False,
                        error="La billetera cambió. Vuelve a iniciar sesión.",
                    )
        except IntegrityError:
            # Lost the race against a concurrent registration of the same
            # address by a path that does not take the lock (the signed
            # ones): uniq_account_bsc_address_ci rejected this one. Answer the
            # client the same way the pre-check would have.
            logger.warning(
                "[bsc_address] lost uniqueness race for account=%s user=%s",
                account.pk,
                user.id,
            )
            return refused
        return UpdateAccountBscAddress(success=True, error=None)


class UpdateAccountAlgorandAddress(graphene.Mutation):
    class Arguments:
        algorand_address = graphene.String(required=True)
        is_v2_wallet = graphene.Boolean(required=False, description="Set to true if client is using V2 architecture (master secret)")
        expected_current_address = graphene.String(required=False, description="Refuse unless this is the address registered now")
        expected_current_bsc_address = graphene.String(required=False, description="Refuse unless this BSC address is the registered one; empty for none")

    success = graphene.Boolean()
    error = graphene.String()
    account = graphene.Field(AccountType)
    # New: merge CheckAssetOptIns semantics for CONFIO and cUSD
    needs_opt_in = graphene.List(graphene.String)
    opt_in_transactions = graphene.JSONString()

    @classmethod
    def mutate(cls, root, info, algorand_address, is_v2_wallet=None, expected_current_address=None,
               expected_current_bsc_address=None):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return UpdateAccountAlgorandAddress(success=False, error="Authentication required")

        try:
            # Get JWT context with validation and permission check
            from .jwt_context import get_jwt_business_context_with_validation
            jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
            if not jwt_context:
                return UpdateAccountAlgorandAddress(success=False, error="Invalid account context")

            account_type = jwt_context['account_type']
            account_index = jwt_context['account_index']
            business_id = jwt_context.get('business_id')

            # The app's repair is the main personal wallet's. With a business
            # open this would land on the business, which may share the address.
            expects = expected_current_address is not None or expected_current_bsc_address is not None
            if expects and (account_type != 'personal' or account_index != 0):
                return UpdateAccountAlgorandAddress(success=False, error="Invalid account context")

            # Get the account using JWT context
            if account_type == 'business' and business_id:
                # For business accounts, find the account by business_id (ignore index to support employee JWT index)
                account = Account.objects.filter(
                    business_id=business_id,
                    account_type='business'
                ).order_by('account_index').first()
                if not account:
                    return UpdateAccountAlgorandAddress(success=False, error="Cuenta no encontrada")

                # Only business owner can update business account's address
                if not Account.objects.filter(user=user, business_id=business_id, account_type='business').exists():
                    from .models_employee import BusinessEmployee
                    employee_record = BusinessEmployee.objects.filter(
                        user=user,
                        business_id=business_id,
                        role='owner',
                        is_active=True,
                        deleted_at__isnull=True
                    ).first()
                    if not employee_record:
                        return UpdateAccountAlgorandAddress(
                            success=False,
                            error="Solo el dueño del negocio puede actualizar la dirección de Algorand. Los empleados no pueden cambiar esta configuración."
                        )
            else:
                # Personal account. If missing (first login), create it on the fly.
                try:
                    account = Account.objects.get(
                        user=user,
                        account_type=account_type,
                        account_index=account_index
                    )
                except Account.DoesNotExist:
                    # Replacing an address presupposes the account that has it.
                    if account_type == 'personal' and not expects:
                        account = Account.objects.create(
                            user=user,
                            account_type='personal',
                            account_index=account_index,
                            is_keyless_migrated=True
                        )
                    else:
                        return UpdateAccountAlgorandAddress(success=False, error="Cuenta no encontrada")

            # The app's repair replaces one address it has inspected. Another
            # phone may have registered a newer wallet since; from here on the
            # save compares this snapshot again under the row lock.
            if (expected_current_address is not None
                    and (account.algorand_address or '') != expected_current_address) or (
                    expected_current_bsc_address is not None
                    and (account.bsc_address or '').lower() != expected_current_bsc_address.lower()):
                return UpdateAccountAlgorandAddress(
                    success=False, error="La billetera cambió. Inicia sesión de nuevo.")

            if account.algorand_address and account.algorand_address != algorand_address:
                blocker = get_address_reassignment_blocker(
                    get_algod_client(),
                    account.algorand_address,
                    algorand_address,
                    account=account,
                )
                if blocker:
                    return UpdateAccountAlgorandAddress(success=False, error=blocker)

            from .models import RetiredWalletAddress
            if RetiredWalletAddress.is_retired('algorand', algorand_address):
                # To a caller that had just seen it registered, another phone
                # replaced it since the comparison above.
                return UpdateAccountAlgorandAddress(
                    success=False, error="La billetera cambió. Inicia sesión de nuevo." if expects
                    else "Esta billetera anterior ya no está activa.")
            
            # NOTE: is_keyless_migrated is NOT set here. The ONLY way to mark an account
            # as V2 migrated is via the dedicated MarkWalletMigrated mutation, which is
            # called by the frontend migration flow after a successful fund sweep.
            # Old clients may still send isV2Wallet=true but it is intentionally ignored.
            
            persist_legacy_wallet_fields(account, algorand_address=algorand_address)

            # After setting address, check/fund and prepare asset opt-ins for CONFIO and cUSD
            # Algorand deprecation: with onboarding disabled we only store the
            # address (needed for the drain migration) — no MBR funding, no opt-ins.
            needs_opt_in = []  # String IDs for GraphQL return
            needs_ids_int = []  # Int IDs for internal use
            opt_in_transactions = []
            from blockchain.algorand_account_manager import algorand_onboarding_enabled
            if not algorand_onboarding_enabled():
                return UpdateAccountAlgorandAddress(
                    success=True,
                    error=None,
                    account=account,
                    needs_opt_in=[],
                    opt_in_transactions=[]
                )
            try:
                from blockchain.algorand_account_manager import AlgorandAccountManager
                from algosdk.v2client import algod
                algod_client = algod.AlgodClient(
                    AlgorandAccountManager.ALGOD_TOKEN,
                    AlgorandAccountManager.ALGOD_ADDRESS
                )

                # Query on-chain account info (may not exist yet)
                try:
                    account_info = algod_client.account_info(algorand_address)
                    balance = account_info.get('amount', 0)
                    current_assets = account_info.get('assets', [])
                except Exception:
                    balance = 0
                    current_assets = []

                current_asset_ids = [a.get('asset-id') for a in current_assets if isinstance(a, dict)]

                # Only track CONFIO, cUSD, and USDC assets (exclude app opt-ins here)
                if AlgorandAccountManager.CONFIO_ASSET_ID and AlgorandAccountManager.CONFIO_ASSET_ID not in current_asset_ids:
                    needs_ids_int.append(AlgorandAccountManager.CONFIO_ASSET_ID)
                if AlgorandAccountManager.CUSD_ASSET_ID and AlgorandAccountManager.CUSD_ASSET_ID not in current_asset_ids:
                    needs_ids_int.append(AlgorandAccountManager.CUSD_ASSET_ID)
                if AlgorandAccountManager.USDC_ASSET_ID and AlgorandAccountManager.USDC_ASSET_ID not in current_asset_ids:
                    needs_ids_int.append(AlgorandAccountManager.USDC_ASSET_ID)
                # Prepare string list for GraphQL response
                needs_opt_in = [str(a) for a in needs_ids_int]

                # Fund to cover asset MBR only (100_000 microAlgos per asset)
                try:
                    current_min_balance = account_info.get('min-balance', 0) if 'account_info' in locals() else 0
                except Exception:
                    current_min_balance = 0
                new_min_balance = current_min_balance + (len(needs_ids_int) * 100000)
                if balance < new_min_balance and len(needs_ids_int) > 0:
                    from algosdk import mnemonic
                    from algosdk.transaction import PaymentTxn, wait_for_confirmation
                    sponsor_private_key = mnemonic.to_private_key(AlgorandAccountManager.SPONSOR_MNEMONIC)
                    params = algod_client.suggested_params()
                    fund_txn = PaymentTxn(
                        sender=AlgorandAccountManager.SPONSOR_ADDRESS,
                        sp=params,
                        receiver=algorand_address,
                        amt=new_min_balance - balance
                    )
                    signed_txn = fund_txn.sign(sponsor_private_key)
                    tx_id = algod_client.send_transaction(signed_txn)
                    wait_for_confirmation(algod_client, tx_id, 4)

                # Prepare atomic opt-in transactions for needed assets
                if len(needs_ids_int) > 0:
                    try:
                        from blockchain.mutations import GenerateOptInTransactionsMutation
                        class MockInfo:
                            class Context:
                                def __init__(self, user):
                                    self.user = user
                            def __init__(self, user):
                                self.context = self.Context(user)
                        mock_info = MockInfo(user)
                        result = GenerateOptInTransactionsMutation.mutate(
                            None, mock_info, asset_ids=needs_ids_int
                        )
                        if getattr(result, 'success', False) and getattr(result, 'transactions', None):
                            opt_in_transactions = result.transactions
                    except Exception:
                        pass
            except Exception:
                # Non-fatal; keep base mutation success
                pass

            return UpdateAccountAlgorandAddress(
                success=True,
                error=None,
                account=account,
                needs_opt_in=needs_opt_in,
                opt_in_transactions=opt_in_transactions
            )

        except Account.DoesNotExist:
            return UpdateAccountAlgorandAddress(success=False, error="Cuenta no encontrada")
        except WalletRegistrationChanged as changed:
            # Another phone got in between the read and the lock. The app ends
            # its sign-in on this answer, which "internal error" would hide.
            return UpdateAccountAlgorandAddress(success=False, error=str(changed))
        except Exception as e:
            logger.error(f"Error updating account Algorand address: {str(e)}")
            return UpdateAccountAlgorandAddress(success=False, error="Error interno del servidor")

class SwitchAccountToken(graphene.Mutation):
	"""Generate a new JWT token with updated account context"""
	class Arguments:
		account_type = graphene.String(required=True)
		account_index = graphene.Int(required=True)
		business_id = graphene.ID(required=False)  # Optional, for employee switching to business

	token = graphene.String()
	payload = graphene.JSONString()
	# Opt-in transactions if needed (for automatic background signing)
	opt_in_required = graphene.Boolean()
	opt_in_transactions = graphene.JSONString()  # Array of opt-in transaction groups to sign

	@classmethod
	def mutate(cls, root, info, account_type, account_index, business_id=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			raise Exception("Authentication required")
		
		logger.info(f"SwitchAccountToken - Received parameters: account_type={loggable(account_type)}, account_index={loggable(account_index)}, business_id={loggable(business_id)}")
		logger.info(f"SwitchAccountToken - User: id={user.id}")
		
		try:
			from .models import Account
			from .models_employee import BusinessEmployee
			
			from security.service_holds import denied
			if denied(user.pk, business_id):
				raise Exception("Account unavailable")
			# For business accounts with business_id, check if user is employee
			if account_type == 'business' and business_id:
				# Check if user has employee relation to this business
				employee_record = BusinessEmployee.objects.filter(
					user=user,
					business_id=business_id,
					is_active=True,
					deleted_at__isnull=True
				).first()
				
				if not employee_record:
					# Also check if user owns this business
					owned_account = Account.objects.filter(
						user=user,
						business_id=business_id,
						account_type='business',
						deleted_at__isnull=True
					).first()
					
					if not owned_account:
						raise Exception("You don't have access to this business account")

				# Normalize business account index to an existing one for the business
				# This prevents using an arbitrary employee index that would change the derived address
				business_accounts_qs = Account.objects.filter(
					business_id=business_id,
					account_type='business',
					deleted_at__isnull=True
				)
				if not business_accounts_qs.exists():
					raise Exception("Business account not found")

				if not business_accounts_qs.filter(account_index=account_index).exists():
					normalized_index = business_accounts_qs.order_by('account_index').values_list('account_index', flat=True).first()
					logger.info(
						f"SwitchAccountToken - Normalizing business account_index from {account_index} to {normalized_index} for business {business_id}"
					)
					account_index = normalized_index
			elif account_type == 'smart':
				# Cuenta inteligente: the caller must own that SmartAccount.
				# Index 0 is their own account, 1+ an inherited one.
				from smart_account.context import owned_smart_account
				if business_id or owned_smart_account(user, account_index) is None:
					raise Exception("You don't have access to this account")
				business_id = None
			else:
				# For personal accounts or business without business_id, find owned account
				account = Account.objects.get(
					user=user,
					account_type=account_type,
					account_index=account_index,
					deleted_at__isnull=True
				)
				
				# If it's a business account and no business_id was provided, get it from the account
				if account_type == 'business' and not business_id and hasattr(account, 'business') and account.business:
					business_id = str(account.business.id)
					logger.info(f"SwitchAccountToken - Retrieved business_id from owned account: {loggable(business_id)}")
			
			# Initialize opt-in transaction list
			opt_in_transactions = []
			opt_in_required = False
			
			# If switching to a business account, check if it needs opt-ins.
			# Skipped entirely once Algorand onboarding is disabled (BSC migration):
			# new business accounts stay off Algorand, funded ones need no opt-ins.
			from blockchain.algorand_account_manager import algorand_onboarding_enabled
			if account_type == 'business' and business_id and algorand_onboarding_enabled():
				from blockchain.algorand_account_manager import AlgorandAccountManager
				from blockchain.algorand_sponsor_service import algorand_sponsor_service
				import asyncio
				
				# Get the business's Algorand address
				business_algorand_address = Account.objects.filter(
					business_id=business_id,
					account_type='business',
					deleted_at__isnull=True
				).values_list('algorand_address', flat=True).first()
				
				if business_algorand_address:
					logger.info(f"SwitchAccountToken - Checking opt-ins for business account: {business_algorand_address}")
					
					try:
						# Check current opt-ins
						opted_in_assets = AlgorandAccountManager._check_opt_ins(business_algorand_address)
						
						# List of required assets
						required_assets = []
						asset_names = {}
						if AlgorandAccountManager.CONFIO_ASSET_ID:
							required_assets.append(AlgorandAccountManager.CONFIO_ASSET_ID)
							asset_names[AlgorandAccountManager.CONFIO_ASSET_ID] = "CONFIO"
						if AlgorandAccountManager.CUSD_ASSET_ID:
							required_assets.append(AlgorandAccountManager.CUSD_ASSET_ID)
							asset_names[AlgorandAccountManager.CUSD_ASSET_ID] = "cUSD"
						if AlgorandAccountManager.USDC_ASSET_ID:
							required_assets.append(AlgorandAccountManager.USDC_ASSET_ID)
							asset_names[AlgorandAccountManager.USDC_ASSET_ID] = "USDC"
						
						# Create sponsored opt-in transactions for missing assets
						for asset_id in required_assets:
							if asset_id not in opted_in_assets:
								logger.info(f"SwitchAccountToken - Business account needs opt-in to asset {asset_id}")
								
								# Create sponsored opt-in transaction
								loop = asyncio.new_event_loop()
								asyncio.set_event_loop(loop)
								
								try:
									result = loop.run_until_complete(
										algorand_sponsor_service.create_sponsored_opt_in(
											user_address=business_algorand_address,
											asset_id=asset_id
										)
									)
								finally:
									loop.close()
								
								if result.get('success'):
									# Add to opt-in transactions list
									opt_in_transactions.append({
										'asset_id': asset_id,
										'asset_name': asset_names.get(asset_id, 'Unknown'),
										'user_transaction': result.get('user_transaction'),
										'sponsor_transaction': result.get('sponsor_transaction'),
										'group_id': result.get('group_id')
									})
									opt_in_required = True
									logger.info(f"SwitchAccountToken - Created sponsored opt-in for asset {asset_id}")
								else:
									logger.warning(f"SwitchAccountToken - Failed to create opt-in for asset {asset_id}: {result.get('error')}")
							else:
								logger.info(f"SwitchAccountToken - Business account already opted into asset {asset_id}")
						
					except Exception as e:
						# Don't fail the switch, just log the error
						logger.error(f"SwitchAccountToken - Error checking/creating opt-ins: {e}")
				else:
					logger.info(f"SwitchAccountToken - Business account has no Algorand address yet")
			
			# Generate new token with account context
			from users.jwt import refresh_token_payload_handler
			from graphql_jwt.settings import jwt_settings
			import jwt
			
			# Use the refresh_token_payload_handler which accepts account context directly
			# but modify the expiry and type for access token
			now = datetime.utcnow()
			new_payload = {
				'user_id': user.id,
				'username': user.get_username(),
				'origIat': int(now.timestamp()),
				'auth_token_version': user.auth_token_version,
				'exp': int((now + timedelta(hours=1)).timestamp()),  # 1 hour for access token
				'type': 'access',
				# Account context fields
				'account_type': account_type,
				'account_index': account_index,
				'business_id': business_id  # Will be set for BOTH owned and employee business accounts
			}
			
			logger.info(f"SwitchAccountToken - Generated payload with: account_type={loggable(account_type)}, account_index={loggable(account_index)}, business_id={loggable(business_id)}")
			
			# Encode the token manually to ensure our payload is used
			new_token = jwt.encode(
				new_payload,
				jwt_settings.JWT_SECRET_KEY,
				jwt_settings.JWT_ALGORITHM
			)
			
			return SwitchAccountToken(
				token=new_token,
				payload=new_payload
			)
			
		except Account.DoesNotExist:
			raise Exception("Account not found")
		except Exception as e:
			logger.error(f"Error switching account token: {str(e)}")
			raise Exception(str(e))


class RefreshToken(graphene.Mutation):
	class Arguments:
		refreshToken = graphene.String(required=True)
		account_type = graphene.String(required=False)
		account_index = graphene.Int(required=False)
		business_id = graphene.ID(required=False)

	token = graphene.String()
	payload = graphene.JSONString()
	refreshExpiresIn = graphene.Int()

	def __init__(self, *args, **kwargs):
		print('RefreshToken mutation class constructed')
		super().__init__(*args, **kwargs)

	@classmethod
	def mutate(cls, root, info, refreshToken, account_type=None, account_index=None, business_id=None):
		logger.info("RefreshToken mutation called")
		try:
			# Never log the token or its decoded payload: a refresh token signs
			# in as the user for up to a year.
			logger.info("RefreshToken overrides: type=%s, idx=%s, bid=%s",
				loggable(account_type), account_index, loggable(business_id))
			# Verify the refresh token
			payload = decode_refresh_token(refreshToken)
			user_id = payload.get('user_id')
			token_version = payload.get('auth_token_version')
			
			if not user_id or not token_version:
				raise Exception("Invalid refresh token")
			
			User = get_user_model()
			try:
				user = User.objects.get(id=user_id)
			except User.DoesNotExist:
				raise Exception("User not found")

			if not user.is_active or user.deleted_at is not None:
				raise Exception("User account is inactive")
			
			# Verify token version
			if user.auth_token_version != token_version:
				raise Exception("Token version mismatch")
			
			# Determine account context (Prioritize arguments > Token Payload > Default)
			final_account_type = account_type if account_type else payload.get('account_type', 'personal')
			final_account_index = account_index if account_index is not None else payload.get('account_index', 0)
			final_business_id = business_id if business_id else payload.get('business_id')
			
			logger.info("Final Context for new token: type=%s, idx=%s, bid=%s", 
				loggable(final_account_type), final_account_index, loggable(final_business_id))

			# Create a mock context object with account info
			class MockContext:
				def __init__(self, account_type, account_index, business_id=None):
					self.active_account_type = account_type
					self.active_account_index = account_index
					# IMPORTANT: pass through business_id so jwt_payload_handler
					# can embed it for employee contexts
					self.active_business_id = business_id
			
			context = MockContext(final_account_type, final_account_index, final_business_id)
			
			# Generate new access token with account context
			from users.jwt import jwt_payload_handler
			new_payload = jwt_payload_handler(user, context)
			new_access_token = jwt_encode(new_payload)
			
			# Calculate refresh expiration
			refresh_exp = int((datetime.utcnow() + timedelta(days=365)).timestamp())
			
			return RefreshToken(
				token=new_access_token,
				payload=new_payload,
				refreshExpiresIn=refresh_exp
			)
		except Exception as e:
			logger.error(f"RefreshToken error: {str(e)}")
			raise Exception(str(e))


class CreateBankInfo(graphene.Mutation):
    class Arguments:
        payment_method_id = graphene.ID()
        ramp_payment_method_id = graphene.ID()
        account_holder_name = graphene.String(required=True)
        account_number = graphene.String()
        phone_number = graphene.String()
        email = graphene.String()
        username = graphene.String()
        account_type = graphene.String()
        identification_number = graphene.String()
        provider_metadata = graphene.JSONString()
        is_default = graphene.Boolean()

    success = graphene.Boolean()
    error = graphene.String()
    bank_info = graphene.Field(BankInfoType)

    @classmethod
    def mutate(cls, root, info, account_holder_name, payment_method_id=None, ramp_payment_method_id=None,
               account_number=None, phone_number=None, email=None, username=None,
               account_type=None, identification_number=None, provider_metadata=None, is_default=False):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return CreateBankInfo(success=False, error="Authentication required")

        try:
            # Get JWT context with validation and permission check
            from .jwt_context import get_jwt_business_context_with_validation
            jwt_context = get_jwt_business_context_with_validation(info, required_permission='manage_bank_accounts')
            if not jwt_context:
                return CreateBankInfo(success=False, error="Invalid account context or insufficient permissions")

            account_type_context = jwt_context['account_type']
            account_index = jwt_context['account_index']
            business_id = jwt_context.get('business_id')

            # Get the account using JWT context
            if account_type_context == 'business' and business_id:
                account = Account.objects.get(
                    business_id=business_id,
                    account_type='business',
                    account_index=account_index
                )
            else:
                account = Account.objects.get(
                    user=user,
                    account_type=account_type_context,
                    account_index=account_index
                )

            from p2p_exchange.models import P2PPaymentMethod
            from ramps.models import RampPaymentMethod

            if not payment_method_id and not ramp_payment_method_id:
                return CreateBankInfo(success=False, error="Método de pago no encontrado")

            ramp_payment_method = None
            payment_method = None
            if ramp_payment_method_id:
                ramp_payment_method = RampPaymentMethod.objects.get(id=ramp_payment_method_id, is_active=True)
                payment_method = ramp_payment_method.legacy_payment_method
            if payment_method_id and not payment_method:
                payment_method = P2PPaymentMethod.objects.get(id=payment_method_id, is_active=True)
                ramp_payment_method = RampPaymentMethod.objects.filter(
                    code=payment_method.name.upper().replace('_', '-'),
                    country_code=(payment_method.country_code or '').upper(),
                    is_active=True,
                ).first()

            # Validate required fields based on payment method type
            requires_account_number = (
                ramp_payment_method.requires_account_number if ramp_payment_method else payment_method.requires_account_number
            )
            requires_phone = ramp_payment_method.requires_phone if ramp_payment_method else payment_method.requires_phone
            requires_email = ramp_payment_method.requires_email if ramp_payment_method else payment_method.requires_email
            stored_email = email.strip() if email else None

            if requires_account_number and not account_number:
                return CreateBankInfo(success=False, error="Número de cuenta es requerido para este método de pago")
            if requires_phone and not phone_number:
                return CreateBankInfo(success=False, error="Número de teléfono es requerido para este método de pago")
            if requires_email and not stored_email:
                return CreateBankInfo(success=False, error="Email es requerido para este método de pago")

            effective_bank = (ramp_payment_method.bank if ramp_payment_method else None) or (payment_method.bank if payment_method else None)
            if effective_bank and effective_bank.country.requires_identification and not identification_number:
                return CreateBankInfo(
                    success=False,
                    error=f"{effective_bank.country.identification_name} es requerido para cuentas bancarias en {effective_bank.country.name}"
                )

            from ramps.breb import payout_rail, validate_saved_payout_rail
            try:
                normalized_metadata = validate_saved_payout_rail(
                    metadata=_normalize_provider_metadata(provider_metadata),
                    payment_method=ramp_payment_method or payment_method,
                    account_number=account_number, account_type=account_type,
                )
            except ValueError as exc:
                return CreateBankInfo(success=False, error=str(exc))

            # Check for duplicate payment method
            duplicate_filter = {'account': account}
            if ramp_payment_method:
                duplicate_filter['ramp_payment_method'] = ramp_payment_method
            elif payment_method:
                duplicate_filter['payment_method'] = payment_method
            if requires_account_number and account_number:
                duplicate_filter['account_number'] = account_number.strip()
            elif requires_phone and phone_number:
                duplicate_filter['phone_number'] = phone_number
            elif requires_email and stored_email:
                duplicate_filter['email'] = stored_email
            # Identical digits can name a bank account and a Bre-B key.
            # Compare rails only among destinations with the same identifier.
            existing_metadata = BankInfo.objects.filter(**duplicate_filter).values_list('provider_metadata', flat=True)
            if any(payout_rail(entry) == payout_rail(normalized_metadata) for entry in existing_metadata):
                return CreateBankInfo(success=False, error="Ya tienes registrado este método de pago")

            # Create bank info
            bank_info = BankInfo.objects.create(
                account=account,
                payment_method=payment_method,
                ramp_payment_method=ramp_payment_method,
                account_holder_name=account_holder_name.strip(),
                account_number=account_number.strip() if account_number else None,
                phone_number=phone_number.strip() if phone_number else None,
                email=stored_email,
                username=username.strip() if username else None,
                account_type=account_type,
                identification_number=identification_number.strip() if identification_number else None,
                provider_metadata=normalized_metadata,
                is_default=is_default
            )

            # Legacy fields for compatibility
            effective_bank = effective_bank or (payment_method.bank if payment_method else None)
            if effective_bank:
                bank_info.bank = effective_bank
                bank_info.country = effective_bank.country
                bank_info.save()

            return CreateBankInfo(success=True, error=None, bank_info=bank_info)

        except Account.DoesNotExist:
            return CreateBankInfo(success=False, error="Cuenta no encontrada")
        except (P2PPaymentMethod.DoesNotExist, RampPaymentMethod.DoesNotExist):
            return CreateBankInfo(success=False, error="Método de pago no encontrado")
        except Exception as e:
            logger.error(f"Error creating bank info: {str(e)}")
            return CreateBankInfo(success=False, error="Error interno del servidor")


class UpdateBankInfo(graphene.Mutation):
    class Arguments:
        bank_info_id = graphene.ID(required=True)
        payment_method_id = graphene.ID()
        ramp_payment_method_id = graphene.ID()
        account_holder_name = graphene.String(required=True)
        account_number = graphene.String()
        phone_number = graphene.String()
        email = graphene.String()
        username = graphene.String()
        account_type = graphene.String()
        identification_number = graphene.String()
        provider_metadata = graphene.JSONString()
        is_default = graphene.Boolean()

    success = graphene.Boolean()
    error = graphene.String()
    bank_info = graphene.Field(BankInfoType)

    @classmethod
    def mutate(cls, root, info, bank_info_id, account_holder_name, payment_method_id=None, ramp_payment_method_id=None,
               account_number=None, phone_number=None, email=None, username=None,
               account_type=None, identification_number=None, provider_metadata=None, is_default=False):
        user = getattr(info.context, 'user', None)
        if not (user and getattr(user, 'is_authenticated', False)):
            return UpdateBankInfo(success=False, error="Authentication required")

        try:
            # Get bank info and verify ownership
            bank_info = BankInfo.objects.select_related('country', 'bank', 'account', 'payment_method').get(
                id=bank_info_id,
                account__user=user
            )

            if payment_method_id or ramp_payment_method_id:
                from p2p_exchange.models import P2PPaymentMethod
                from ramps.models import RampPaymentMethod
                payment_method = None
                ramp_payment_method = None
                if ramp_payment_method_id:
                    ramp_payment_method = RampPaymentMethod.objects.get(id=ramp_payment_method_id, is_active=True)
                    payment_method = ramp_payment_method.legacy_payment_method
                if payment_method_id and not payment_method:
                    payment_method = P2PPaymentMethod.objects.get(id=payment_method_id, is_active=True)
                    ramp_payment_method = RampPaymentMethod.objects.filter(
                        code=payment_method.name.upper().replace('_', '-'),
                        country_code=(payment_method.country_code or '').upper(),
                        is_active=True,
                    ).first()
                bank_info.payment_method = payment_method
                bank_info.ramp_payment_method = ramp_payment_method
                effective_bank = (ramp_payment_method.bank if ramp_payment_method else None) or (payment_method.bank if payment_method else None)
                if effective_bank:
                    bank_info.bank = effective_bank
                    bank_info.country = effective_bank.country

            # Check employee permissions for business accounts
            if bank_info.account.account_type == 'business':
                business = bank_info.account.business
                if business:
                    from .jwt_context import get_jwt_business_context_with_validation
                    jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
                    if jwt_context:
                        jwt_business_id = jwt_context.get('business_id')
                        if jwt_business_id and str(business.id) == str(jwt_business_id):
                            from .models_employee import BusinessEmployee
                            employee_record = BusinessEmployee.objects.filter(
                                user=user,
                                business_id=jwt_business_id,
                                is_active=True,
                                deleted_at__isnull=True
                            ).first()
                            if employee_record and employee_record.role != 'owner':
                                try:
                                    check_employee_permission(user, business, 'manage_bank_accounts')
                                except PermissionDenied:
                                    return UpdateBankInfo(
                                        success=False,
                                        error="You don't have permission to manage bank accounts for this business"
                                    )

            # Validate identification requirement
            validation_country = None
            if bank_info.payment_method and bank_info.payment_method.bank:
                validation_country = bank_info.payment_method.bank.country
            elif bank_info.country:
                validation_country = bank_info.country

            if validation_country and validation_country.requires_identification and not identification_number:
                return UpdateBankInfo(
                    success=False,
                    error=f"{validation_country.identification_name} es requerido para cuentas bancarias en {validation_country.name}"
                )

            validation_payment_method = bank_info.ramp_payment_method or bank_info.payment_method
            requires_account_number = bool(getattr(validation_payment_method, 'requires_account_number', False))
            requires_phone = bool(getattr(validation_payment_method, 'requires_phone', False))
            requires_email = bool(getattr(validation_payment_method, 'requires_email', False))
            stored_email = email.strip() if email else None

            if requires_account_number and not account_number:
                return UpdateBankInfo(success=False, error="Número de cuenta es requerido para este método de pago")
            if requires_phone and not phone_number:
                return UpdateBankInfo(success=False, error="Número de teléfono es requerido para este método de pago")
            if requires_email and not stored_email:
                return UpdateBankInfo(success=False, error="Email es requerido para este método de pago")

            from ramps.breb import payout_rail, validate_saved_payout_rail
            # Older clients may omit metadata. Never turn a saved Bre-B key
            # into a traditional bank destination merely by editing its name.
            if provider_metadata is None and payout_rail(bank_info.provider_metadata) == 'BREB':
                provider_metadata = bank_info.provider_metadata
            try:
                normalized_metadata = validate_saved_payout_rail(
                    metadata=_normalize_provider_metadata(provider_metadata),
                    payment_method=validation_payment_method,
                    account_number=account_number, account_type=account_type,
                )
            except ValueError as exc:
                return UpdateBankInfo(success=False, error=str(exc))

            # Update bank info
            bank_info.account_holder_name = account_holder_name.strip()
            bank_info.account_number = account_number.strip() if account_number else None
            bank_info.phone_number = phone_number.strip() if phone_number else None
            bank_info.email = stored_email
            bank_info.username = username.strip() if username else None
            bank_info.account_type = account_type
            bank_info.identification_number = identification_number.strip() if identification_number else None
            bank_info.provider_metadata = normalized_metadata
            bank_info.is_default = is_default
            bank_info.save()

            return UpdateBankInfo(success=True, error=None, bank_info=bank_info)

        except BankInfo.DoesNotExist:
            return UpdateBankInfo(success=False, error="Información bancaria no encontrada")
        except Exception as e:
            logger.error(f"Error updating bank info: {str(e)}")
            return UpdateBankInfo(success=False, error="Error interno del servidor")


class DeleteBankInfo(graphene.Mutation):
	class Arguments:
		bank_info_id = graphene.ID(required=True)

	success = graphene.Boolean()
	error = graphene.String()

	@classmethod
	def mutate(cls, root, info, bank_info_id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return DeleteBankInfo(success=False, error="Authentication required")

		try:
			# Get bank info and verify ownership
			bank_info = BankInfo.objects.get(
				id=bank_info_id,
				account__user=user
			)
			
			# Check employee permissions for business accounts
			if bank_info.account.account_type == 'business':
				business = bank_info.account.business
				if business:
					# Get JWT context to check if user is accessing as employee
					from .jwt_context import get_jwt_business_context_with_validation
					jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
					if jwt_context:
						jwt_business_id = jwt_context.get('business_id')
						if jwt_business_id and str(business.id) == str(jwt_business_id):
							# Check if user is an employee (not owner)
							from .models_employee import BusinessEmployee
							employee_record = BusinessEmployee.objects.filter(
								user=user,
								business_id=jwt_business_id,
								is_active=True,
								deleted_at__isnull=True
							).first()
							
							if employee_record and employee_record.role != 'owner':
								# Employee accessing business account - check permission
								try:
									check_employee_permission(user, business, 'manage_bank_accounts')
								except PermissionDenied:
									return DeleteBankInfo(
										success=False,
										error="You don't have permission to manage bank accounts for this business"
									)

			# Soft delete the bank info
			bank_info.soft_delete()

			return DeleteBankInfo(success=True, error=None)

		except BankInfo.DoesNotExist:
			return DeleteBankInfo(success=False, error="Información bancaria no encontrada")
		except Exception as e:
			logger.error(f"Error deleting bank info: {str(e)}")
			return DeleteBankInfo(success=False, error="Error interno del servidor")


class BalancesType(graphene.ObjectType):
    """Token balances object"""
    algo = graphene.String()
    cusd = graphene.String()
    confio = graphene.String()
    confioPresaleLocked = graphene.String()
    confioLocked = graphene.String()
    pendingReferralReward = graphene.String()
    usdc = graphene.String()


class ConfioBreakdownType(graphene.ObjectType):
	"""The user's $CONFIO split by WHEN it becomes movable, not by chain.

	Before the token launches nothing a user does makes $CONFIO transferable,
	so the old locked/unlocked pair (where their own deposit flipped a bonus
	into a transferable balance) no longer describes anything real. Each field
	here names a different unlock event:

	  available      — BEP-20 in the wallet; movable today.
	  presale_locked — bought in the presale; waits on presale claims opening.
	  earned_bonuses — earned and recorded; waits on the launch.
	  pending_bonuses— NOT earned yet (the deposit condition is unmet). Never
	                   part of the balance: counting it would show the user
	                   money they do not have. Exposed only so the referral
	                   surfaces can show what is still in play.
	"""
	available = graphene.String()
	presale_locked = graphene.String()
	earned_bonuses = graphene.String()
	pending_bonuses = graphene.String()

class RefreshAccountBalance(graphene.Mutation):
	"""Force refresh balance from blockchain for the current account"""
	class Arguments:
		token_type = graphene.String(required=False, description="Specific token to refresh (optional)")
	
	success = graphene.Boolean()
	errors = graphene.String()  # Changed from 'error' to 'errors'
	balances = graphene.Field(BalancesType)
	lastSynced = graphene.DateTime()  # Changed from 'last_synced' to 'lastSynced'
	
	@classmethod
	def mutate(cls, root, info, token_type=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return RefreshAccountBalance(success=False, errors="Authentication required")
		
		# Get JWT context with validation
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission='view_balance')
		if not jwt_context:
			return RefreshAccountBalance(success=False, errors="No permission to view balance")
		
		account_type = jwt_context['account_type']
		account_index = jwt_context['account_index']
		business_id_from_context = jwt_context.get('business_id')
		
		try:
			# Get the specific account
			if account_type == 'business' and business_id_from_context:
				account = Account.objects.get(
					business_id=business_id_from_context,
					account_type='business',
					account_index=account_index
				)
			else:
				account = Account.objects.get(
					user=user,
					account_type=account_type,
					account_index=account_index
				)
			
			logger.info("[refresh_balance] account_id=%s type=%s index=%s address=%s",
				account.id, account_type, account_index, getattr(account, 'algorand_address', None))
			# Check if account has an Algorand address
			if not account.algorand_address:
				return RefreshAccountBalance(
					success=False, 
					errors="Account has no blockchain address"
				)
			
			# Use the blockchain integration to refresh balance
			from blockchain.balance_service import BalanceService
			from django.core.cache import cache
			
			# Mark that we're doing a refresh so subsequent queries get fresh data
			refresh_key = f"balance_refreshed:{account.id}"
			cache.set(refresh_key, True, 5)  # Flag for 5 seconds
			
			# Force refresh from blockchain
			if token_type:
				# Refresh specific token
				normalized_token = token_type.upper()
				
				balance_data = BalanceService.get_balance(
					account,
					normalized_token,
					force_refresh=True
				)
				
				# Get all balances for response (force refresh all since user is pulling to refresh)
				all_balances = BalanceService.get_all_balances(account, force_refresh=True)
			else:
				# Refresh all tokens
				all_balances = BalanceService.get_all_balances(
					account,
					force_refresh=True
				)
			
			# Format balances for response
			cusd_amount = Decimal(all_balances['cusd']['amount']).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
			balances = BalancesType(
				cusd=f"{cusd_amount:.2f}",
				confio=f"{all_balances['confio']['amount']:.2f}",
				confioPresaleLocked=f"{all_balances.get('confio_presale', {}).get('amount', 0):.2f}",
				usdc=f"{all_balances['usdc']['amount']:.2f}"
			)
			logger.info(
				"[refresh_balance] updated balances for account_id=%s cusd=%s confio=%s presale=%s usdc=%s",
				account.id,
				balances.cusd,
				balances.confio,
				balances.confioPresaleLocked,
				balances.usdc,
			)
			
			last_synced = max(
				b['last_synced'] for b in all_balances.values() 
				if b['last_synced']
			) if any(b['last_synced'] for b in all_balances.values()) else None
			
			return RefreshAccountBalance(
				success=True,
				balances=balances,
				lastSynced=last_synced
			)
			
		except Account.DoesNotExist:
			return RefreshAccountBalance(success=False, errors="Account not found")
		except Exception as e:
			print(f"RefreshAccountBalance error: {e}")
			return RefreshAccountBalance(success=False, errors=str(e))


# SendTokens mutation removed - all sends now go through createSendTransaction




	@classmethod
	def mutate(cls, root, info):
		# Only allow in development/testing
		from django.conf import settings
		if not settings.DEBUG:
			return DeleteTestUsers(
				success=False, 
				error="This mutation is only available in DEBUG mode",
				deleted_count=0
			)
		
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return DeleteTestUsers(success=False, error="Authentication required", deleted_count=0)
		
		# Delete all test users (username starts with 'test_')
		deleted_count = User.objects.filter(username__startswith='test_').delete()[0]
		
		return DeleteTestUsers(
			success=True,
			error=None,
			deleted_count=deleted_count
		)


# Achievement System Mutations
class ClaimAchievementReward(graphene.Mutation):
	class Arguments:
		achievement_id = graphene.ID(required=True)
	
	success = graphene.Boolean()
	error = graphene.String()
	achievement = graphene.Field(UserAchievementType)
	confio_awarded = graphene.Decimal()
	
	@classmethod
	@rate_limit('achievement_claim')
	@check_suspicious_activity('achievement_claim')
	@require_trust_score(20)
	@log_achievement_activity('reward_claim')
	def mutate(cls, root, info, achievement_id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return ClaimAchievementReward(success=False, error="Authentication required")

		# The achievement scheme is retired: the live one is invite + a first
		# deposit over the threshold, nothing else. No app surface calls this
		# any more, but the endpoint stayed reachable with only a valid token
		# while ~9.6K users still hold an unclaimed 'pionero_beta' row. Each
		# call credited ConfioRewardBalance.total_locked, which the CONFIO
		# breakdown counts as an earned bonus — so a dead scheme could still
		# mint live obligations that the reward vault would be asked to pay.
		# Already-claimed rows keep their credit; this only stops new ones.
		if not getattr(settings, 'ACHIEVEMENT_CLAIMS_ENABLED', False):
			return ClaimAchievementReward(
				success=False,
				error="Los logros ya no otorgan $CONFIO.",
			)

		# Check if user is using a business account - achievements are only for personal accounts
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
		if jwt_context and jwt_context.get('account_type') == 'business':
			return ClaimAchievementReward(
				success=False, 
				error="Los logros solo están disponibles para cuentas personales"
			)
		
		try:
			# Get the user's achievement
			achievement = UserAchievement.objects.select_related('achievement_type').get(
				id=achievement_id,
				user=user
			)
			
			# Check if reward can be claimed
			if not achievement.can_claim_reward:
				return ClaimAchievementReward(
					success=False,
					error="Esta achievement no puede ser reclamada o ya fue reclamada"
				)
			
			# Anti-abuse check: Check daily limits
			balance = ConfioRewardBalance.objects.filter(user=user).first()
			if balance:
				# Reset daily counters if it's a new day
				from django.utils import timezone
				from datetime import timedelta
				now = timezone.now()
				if balance.last_reward_at and balance.last_reward_at.date() < now.date():
					balance.daily_reward_count = 0
					balance.daily_reward_amount = 0
					balance.save()
				
				# Check daily limits (max 10 claims or 100 CONFIO per day)
				if balance.daily_reward_count >= 10:
					return ClaimAchievementReward(
						success=False,
						error="Has alcanzado el límite diario de reclamaciones (10 por día)"
					)
				
				if balance.daily_reward_amount + achievement.achievement_type.confio_reward > 100:
					return ClaimAchievementReward(
						success=False,
						error="Has alcanzado el límite diario de CONFIO (100 por día)"
					)
			
			# Claim the reward
			success = achievement.claim_reward()
			if success:
				return ClaimAchievementReward(
					success=True,
					error=None,
					achievement=achievement,
					confio_awarded=achievement.reward_amount
				)
			else:
				return ClaimAchievementReward(
					success=False,
					error="No se pudo reclamar la recompensa"
				)
		
		except UserAchievement.DoesNotExist:
			return ClaimAchievementReward(success=False, error="Achievement no encontrada")
		except Exception as e:
			logger.error(f"Error claiming achievement reward: {str(e)}")
			return ClaimAchievementReward(success=False, error="Error interno del servidor")


class PrepareReferralRewardClaim(graphene.Mutation):
	class Arguments:
		event_id = graphene.ID(required=True)
	
	success = graphene.Boolean()
	error = graphene.String()
	claim_token = graphene.String()
	unsigned_transaction = graphene.String()
	group_id = graphene.String()
	amount = graphene.Float()
	expires_at = graphene.DateTime()

	@classmethod
	def mutate(cls, root, info, event_id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return PrepareReferralRewardClaim(success=False, error="Necesitas iniciar sesión para desbloquear.")

		# Rewards live in the DB until the DEX opens claims. Refuse before
		# touching any chain state: an 'eligible' reward is earned, not payable.
		if _reward_claims_locked():
			return PrepareReferralRewardClaim(success=False, error=REWARD_CLAIMS_LOCKED_MESSAGE)

		try:
			event = ReferralRewardEvent.objects.select_related('referral').get(id=event_id, user=user)
		except ReferralRewardEvent.DoesNotExist:
			return PrepareReferralRewardClaim(success=False, error="No encontramos esa recompensa.")

		if event.reward_status != 'eligible':
			# Auto-heal: If event is claimed but referral is not, fix referral.
			if event.reward_status == 'claimed':
				referral = event.referral
				if referral:
					actor_role = (event.actor_role or '').lower()
					if actor_role == 'referrer' and referral.referrer_reward_status != 'claimed':
						referral.referrer_reward_status = 'claimed'
						referral.save(update_fields=['referrer_reward_status', 'updated_at'])
					elif actor_role != 'referrer' and referral.referee_reward_status != 'claimed':
						referral.referee_reward_status = 'claimed'
						referral.save(update_fields=['referee_reward_status', 'updated_at'])
				return PrepareReferralRewardClaim(success=False, error="Esta recompensa ya fue reclamada.")

			if event.reward_status == 'failed' and event.error:
				return PrepareReferralRewardClaim(success=False, error=event.error)

			return PrepareReferralRewardClaim(success=False, error="Esta recompensa aún no está lista para desbloquear.")

		logger.debug("[PrepareReferralRewardClaim] Processing event=%s user=%s", event.id, user.id)
		
		referral = event.referral
		# For two-sided referrals, check if this specific actor already claimed their portion
		actor_role = (event.actor_role or '').lower()
		if actor_role == 'referrer':
			referrer_claim_verification_error = get_referrer_claim_verification_error(referral)
			if referrer_claim_verification_error:
				return PrepareReferralRewardClaim(success=False, error=referrer_claim_verification_error)
		duplicate_reward_error = get_duplicate_referral_reward_error(referral, actor_role or 'referee')
		if duplicate_reward_error:
			event.refresh_from_db()
			return PrepareReferralRewardClaim(success=False, error=event.error or duplicate_reward_error)
		if referral:
			if actor_role == 'referrer' and referral.referrer_confio_awarded and referral.referrer_confio_awarded > Decimal('0'):
				if event.reward_status != 'claimed' or referral.referrer_reward_status != 'claimed':
					if referral.referrer_reward_status != 'claimed':
						referral.referrer_reward_status = 'claimed'
						referral.save(update_fields=['referrer_reward_status', 'updated_at'])
					event.reward_status = 'claimed'
					event.save(update_fields=['reward_status', 'updated_at'])
				return PrepareReferralRewardClaim(success=False, error="Esta recompensa ya fue reclamada.")
			elif actor_role != 'referrer' and referral.referee_confio_awarded and referral.referee_confio_awarded > Decimal('0'):
				if event.reward_status != 'claimed' or referral.referee_reward_status != 'claimed':
					if referral.referee_reward_status != 'claimed':
						referral.referee_reward_status = 'claimed'
						referral.save(update_fields=['referee_reward_status', 'updated_at'])
					event.reward_status = 'claimed'
					event.save(update_fields=['reward_status', 'updated_at'])
				return PrepareReferralRewardClaim(success=False, error="Esta recompensa ya fue reclamada.")

		user_address = get_primary_algorand_address(user)
		if not user_address:
			return PrepareReferralRewardClaim(success=False, error="Necesitas asociar tu billetera Algorand para desbloquear $CONFIO.")
		# Rewards accept any verified document, including one from another country.
		if not user.has_verified_identity_document:
			return PrepareReferralRewardClaim(
				success=False,
				error="Necesitas completar tu verificación de identidad para reclamar $CONFIO ganado por recompensas o referidos.",
			)

		service = ConfioRewardsService()
		claim_kind = 'referee'
		box_address = user_address
		reward_amount_value = Decimal(event.referee_confio or Decimal('0'))

		def _require_confio_opt_in(check_address: str, role_label: str):
			try:
				if not service.has_confio_opt_in(check_address):
					if role_label == 'referrer':
						return PrepareReferralRewardClaim(
							success=False,
							error="Debes aceptar el token $CONFIO en tu billetera antes de desbloquear este bono por invitar.",
						)
					return PrepareReferralRewardClaim(
						success=False,
						error="Necesitas aceptar el token $CONFIO en tu billetera para recibir esta recompensa.",
					)
			except Exception as exc:  # pragma: no cover - network call
				logger.warning(
					"Unable to verify CONFIO opt-in (address=%s role=%s user=%s): %s",
					check_address,
					role_label,
					user.id,
					exc,
				)
			return None

		try:
			group = None
			if (event.actor_role or '').lower() == 'referrer':
				if not referral or not referral.referred_user:
					return PrepareReferralRewardClaim(success=False, error="No encontramos al referido para esta recompensa.")
				referee_address = get_primary_algorand_address(referral.referred_user)
				if not referee_address:
					return PrepareReferralRewardClaim(success=False, error="Tu referido necesita asociar su billetera Algorand para reclamar este bono.")
				opt_in_error = _require_confio_opt_in(user_address, 'referrer')
				if opt_in_error:
					return opt_in_error
				claim_kind = 'referrer'
				box_address = referee_address
				logger.info(
					"[referral_claim] PREPARE referrer claim user=%s referee=%s box_address=%s",
					user.id,
					referee_address,
					box_address,
				)
				expected_referrer_confio = (
					referral.reward_referrer_confio
					or event.referrer_confio
					or Decimal('0')
				)
				try:
					referee_box = service._read_user_box(algo_encoding.decode_address(referee_address))
				except Exception:
					referee_box = None
				logger.info(
					"[referral_claim] inspecting box user=%s referee=%s box=%s",
					user.id,
					referee_address,
					referee_box,
				)
				needs_repair = (
					not referee_box
					or referee_box.get("ref_amount", 0) <= 0
					or (
						expected_referrer_confio > Decimal('0')
						and referee_box
						and referee_box.get("ref_address")
						and referee_box.get("ref_address") != user_address
					)
				)
				if needs_repair and expected_referrer_confio > Decimal('0'):
					try:
						_repair_referral_box(
							service=service,
							referral=referral,
							event=event,
							referee_address=referee_address,
							referrer_address=user_address,
						)
						referee_box = service._read_user_box(algo_encoding.decode_address(referee_address))
						logger.info(
							"[referral_claim] box after repair user=%s referee=%s box=%s",
							user.id,
							referee_address,
							referee_box,
						)
					except Exception as exc:
						logger.exception(
							"Failed to resync referral box (referral=%s user=%s): %s",
							referral.id,
							user.id,
							exc,
						)
						return PrepareReferralRewardClaim(
							success=False,
							error="No pudimos sincronizar el bono en la cadena. Intenta nuevamente en unos minutos.",
						)
				if not referee_box or referee_box.get("ref_amount", 0) <= 0:
					return PrepareReferralRewardClaim(
						success=False,
						error="Aún no hay CONFIO disponibles para este referido.",
					)
				if referee_box.get("ref_claimed_flag", 0) == 1:
					# Auto-heal: If on-chain says claimed but we are here, DB is out of sync.
					# Record it as claimed to fix the "stuck" state.
					logger.info(
						"[referral_claim] Auto-healing stuck claim: user=%s referral=%s",
						user.id,
						referral.id if referral else "None"
					)
					_record_referral_claim_payout(
						user=user,
						referral=referral,
						event=event,
						claim_amount=Decimal(referee_box.get("ref_amount", 0)) / Decimal(1_000_000),
						tx_id="already-claimed-auto-heal",
					)
					return PrepareReferralRewardClaim(
						success=False,
						error="Este bono ya fue reclamado.",
					)
				stored_ref_address = referee_box.get("ref_address")
				if expected_referrer_confio > Decimal('0') and stored_ref_address != user_address:
					logger.warning(
						"[referral_claim] referrer mismatch user=%s expected=%s box=%s",
						user.id,
						user_address,
						stored_ref_address,
					)
					return PrepareReferralRewardClaim(
						success=False,
						error="Este bono pertenece a otro referidor. Debes usar la cuenta que invitó a tu amigo.",
					)
				reward_amount_value = Decimal(referee_box["ref_amount"]) / Decimal(1_000_000)
				if not actor_role or actor_role == 'referrer':
					# Verify this is a referrer claim
					if not (referral and referral.referred_user):
						return PrepareReferralRewardClaim(success=False, error="Referencia inválida.")
					
					# Referrer claims from the REFEREE's box
					box_address = get_primary_algorand_address(referral.referred_user)
					if not box_address:
						return PrepareReferralRewardClaim(success=False, error="La cuenta del referido no tiene dirección Algorand.")

					try:
						claimable_amount = service.get_referrer_claimable_amount(box_address)
					except Exception as exc:
						logger.exception("Failed to inspect referrer claimable amount: %s", exc)
						return PrepareReferralRewardClaim(success=False, error="No pudimos verificar tu bono. Intenta más tarde.")

					if not claimable_amount or claimable_amount <= Decimal('0'):
						return PrepareReferralRewardClaim(
							success=False,
							error="Esta recompensa aún no está lista o ya fue reclamada.",
						)

					reward_amount_value = claimable_amount
					group = service.build_referrer_claim_group(
						referrer_address=user_address,
						referee_address=box_address,
					)
					claim_kind = 'referrer'
				
			else:
				# Referee claim
				box_address = user_address
				referrer_address = None
				if referral and referral.referrer_user:
					referrer_address = get_primary_algorand_address(referral.referrer_user)
				
				opt_in_error = _require_confio_opt_in(user_address, 'referee')
				if opt_in_error:
					return opt_in_error

				try:
					claimable_amount = service.get_claimable_amount(user_address)
				except Exception as exc:  # pragma: no cover - network call
					logger.exception(
						"Failed to inspect referee claimable amount (user=%s): %s",
						user.id,
						exc,
					)
					return PrepareReferralRewardClaim(
						success=False,
						error="No pudimos verificar tu bono en la cadena. Intenta nuevamente en unos minutos.",
					)
				
				if not claimable_amount or claimable_amount <= Decimal('0'):
					return PrepareReferralRewardClaim(
						success=False,
						error="Aún no hay CONFIO disponibles para desbloquear en esta recompensa.",
					)
				
				reward_amount_value = claimable_amount
				
				group = service.build_claim_group(
					user_address=user_address,
					referrer_address=referrer_address,
				)
				claim_kind = 'referee'
		except Exception as exc:
			logger.exception("Failed to build referral reward claim group: %s", exc)
			return PrepareReferralRewardClaim(success=False, error="No pudimos preparar la transacción. Intenta de nuevo en unos minutos.")

		print(f"DEBUG REF CLAIM: kind={claim_kind} amount={reward_amount_value} group={group}")

		token = secrets.token_urlsafe(32)
		expires_at = timezone.now() + timedelta(seconds=REFERRAL_CLAIM_SESSION_TTL)
		cache_payload = {
			"user_id": user.id,
			"event_id": event.id,
			"referral_id": referral.id if referral else None,
			"sponsor_signed": group["sponsor_signed"],
			"user_unsigned": group["user_unsigned"],
			"group_id": group["group_id"],
			"reward_amount": str(reward_amount_value),
			"user_address": user_address,
			"box_address": box_address,
			"claim_kind": claim_kind,
		}
		cache.set(_referral_claim_cache_key(token), cache_payload, REFERRAL_CLAIM_SESSION_TTL)

		return PrepareReferralRewardClaim(
			success=True,
			error=None,
			claim_token=token,
			unsigned_transaction=group["user_unsigned"],
			group_id=group["group_id"],
			amount=float(reward_amount_value),
			expires_at=expires_at,
		)


class SubmitReferralRewardClaim(graphene.Mutation):
	class Arguments:
		claim_token = graphene.String(required=True)
		signed_transaction = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	tx_id = graphene.String()

	@classmethod
	def mutate(cls, root, info, claim_token, signed_transaction):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SubmitReferralRewardClaim(success=False, error="Necesitas iniciar sesión para desbloquear.")

		# Same gate as prepare: a claim session minted before the flag flipped
		# must not be able to settle after it.
		if _reward_claims_locked():
			return SubmitReferralRewardClaim(success=False, error=REWARD_CLAIMS_LOCKED_MESSAGE)

		if not user.has_verified_identity_document:
			return SubmitReferralRewardClaim(
				success=False,
				error="Necesitas completar tu verificación de identidad para reclamar $CONFIO ganado por recompensas o referidos.",
			)

		# Firebase App Check Enforcement (Blocking Mode)
		from security.integrity_service import app_check_service
		ac_result = app_check_service.verify_request_header(info.context, 'reward_claim', should_enforce=True)
		if not ac_result['success']:
			return SubmitReferralRewardClaim(
				success=False, 
				error="Dispositivo no verificado (App Check failed). Por favor, usa la app oficial."
			)

		cache_key = _referral_claim_cache_key(claim_token)
		session = cache.get(cache_key)
		if not session or session.get("user_id") != user.id:
			return SubmitReferralRewardClaim(success=False, error="La sesión expiró. Prepárala nuevamente.")

		try:
			event = ReferralRewardEvent.objects.select_related('referral').get(id=session["event_id"], user=user)
		except ReferralRewardEvent.DoesNotExist:
			cache.delete(cache_key)
			return SubmitReferralRewardClaim(success=False, error="No encontramos esa recompensa.")

		if event.reward_status == 'failed' and event.error:
			cache.delete(cache_key)
			return SubmitReferralRewardClaim(success=False, error=event.error)
		if event.reward_status != 'eligible':
			cache.delete(cache_key)
			return SubmitReferralRewardClaim(success=False, error="Esta recompensa aún no está lista para desbloquear.")

		referral = event.referral
		# For two-sided referrals, check if this specific actor already claimed their portion
		actor_role = (event.actor_role or '').lower()
		if actor_role == 'referrer':
			referrer_claim_verification_error = get_referrer_claim_verification_error(referral)
			if referrer_claim_verification_error:
				cache.delete(cache_key)
				return SubmitReferralRewardClaim(success=False, error=referrer_claim_verification_error)
		duplicate_reward_error = get_duplicate_referral_reward_error(referral, actor_role or 'referee')
		if duplicate_reward_error:
			cache.delete(cache_key)
			event.refresh_from_db()
			return SubmitReferralRewardClaim(success=False, error=event.error or duplicate_reward_error)
		if referral:
			if actor_role == 'referrer' and referral.referrer_confio_awarded and referral.referrer_confio_awarded > Decimal('0'):
				cache.delete(cache_key)
				return SubmitReferralRewardClaim(success=False, error="Esta recompensa ya fue reclamada.")
			elif actor_role != 'referrer' and referral.referee_confio_awarded and referral.referee_confio_awarded > Decimal('0'):
				cache.delete(cache_key)
				return SubmitReferralRewardClaim(success=False, error="Esta recompensa ya fue reclamada.")

		session_user_address = session.get("user_address")
		box_address = session.get("box_address") or session_user_address

		logger.info(
			"[referral_claim] SUBMIT user=%s actor_role=%s session_user_address=%s box_address=%s",
			user.id,
			(event.actor_role or '').lower(),
			session_user_address,
			box_address,
		)

		def _normalize_b64(data: str) -> str:
			if not data:
				raise ValueError("empty payload")
			data = data.replace("-", "+").replace("_", "/")
			padding = (-len(data)) % 4
			if padding:
				data += "=" * padding
			return data

		claim_amount = Decimal(session.get("reward_amount") or "0")

		try:
			sponsor_b64 = _normalize_b64(session["sponsor_signed"])
			user_b64 = _normalize_b64(signed_transaction)

			# Preserve the raw bytes for submission, but also keep SignedTransaction objects
			# so we can safely call send_transactions without corrupting box references.
			sponsor_stx_bytes = base64.b64decode(sponsor_b64)
			user_stx_bytes = base64.b64decode(user_b64)
			sponsor_stx_obj = algo_encoding.msgpack_decode(sponsor_b64)
			user_stx_obj = algo_encoding.msgpack_decode(user_b64)
		except Exception as exc:
			logger.exception("Failed to decode referral claim payload: %s", exc)
			return SubmitReferralRewardClaim(success=False, error="Firma inválida. Intenta nuevamente.")

		tx_sender = getattr(getattr(user_stx_obj, "transaction", None), "sender", None)
		if session_user_address and tx_sender and tx_sender != session_user_address:
			logger.warning(
				"[referral_claim] mismatched sender user=%s expected=%s got=%s",
				user.id,
				session_user_address,
				tx_sender,
			)
			return SubmitReferralRewardClaim(
				success=False,
				error="Debes firmar con la misma billetera Algorand que registraste en Confío.",
			)

		try:
			algod = get_algod_client()
			# Send the transactions as SignedTransaction objects; the SDK handles grouping
			# without mutating boxes because we decode once using the canonical encoder.
			tx_id = algod.send_transactions([sponsor_stx_obj, user_stx_obj])
			algo_transaction.wait_for_confirmation(algod, tx_id, 6)
		except Exception as exc:
			err_str = str(exc)
			if "already in pool" in err_str.lower():
				import re
				txid_match = re.search(r'([A-Z2-7]{52})', err_str)
				tx_id = txid_match.group(1) if txid_match else tx_id
				logger.info("[referral_claim] Duplicate submission detected for user=%s. Recovered TxID: %s", user.id, tx_id)
				# Best effort: wait for confirmation if we recovered a hash
				if tx_id:
					try:
						algo_transaction.wait_for_confirmation(algod, tx_id, 4)
					except Exception:
						pass
				cache.delete(cache_key)
				return SubmitReferralRewardClaim(success=True, error=None, tx_id=tx_id)

			logger.exception("Failed to submit referral reward claim: %s", exc)
			if isinstance(exc, algo_error.AlgodHTTPError):
				if _sync_onchain_claim_if_needed(
					user=user,
					referral=referral,
					event=event,
					user_address=box_address,
					claim_amount=claim_amount,
				):
					cache.delete(cache_key)
					return SubmitReferralRewardClaim(success=True, error=None, tx_id="already-claimed")
			return SubmitReferralRewardClaim(success=False, error="No pudimos enviar la transacción. Intenta nuevamente.")

		_record_referral_claim_payout(
			user=user,
			referral=referral,
			event=event,
			claim_amount=claim_amount,
			tx_id=tx_id,
		)

		cache.delete(cache_key)

		from users.number_format import format_amount
		try:
			create_notification(
				user=user,
				notification_type=NotificationType.REFERRAL_REWARD_CLAIMED,
				title="¡Recompensa reclamada!",
				message=f"Depositamos {format_amount(claim_amount, user, trim=False)} $CONFIO en tu billetera.",
				data={
					"amount": f"{claim_amount:.2f}",
					"token_type": "CONFIO",
					"tx_id": tx_id,
				},
				action_url="confio://referrals/reward-claim",
			)
		except Exception:
			logger.debug("Failed to send referral reward claim notification", exc_info=True)

		return SubmitReferralRewardClaim(success=True, error=None, tx_id=tx_id)


def _influencer_attribution(attribution_data, info) -> dict:
	"""The app's attribution for an influencer referral, read as SetReferrer reads it
	(without the signup IP and user agent, which nothing here uses)."""
	from users.referral_mutations import _normalize_attribution_data
	data = _normalize_attribution_data(attribution_data, info)
	data.pop('signup_ip_address', None)
	data.pop('signup_user_agent', None)
	return data


class CreateInfluencerReferral(graphene.Mutation):
	class Arguments:
		referrer_identifier = graphene.String(required=True)
		attribution_data = graphene.JSONString()
	
	success = graphene.Boolean()
	error = graphene.String()
	referral = graphene.Field(InfluencerReferralType)
	
	@classmethod
	@rate_limit('referral_submit')
	@check_suspicious_activity('referral_submit')
	@check_activity_requirements('email_verified')
	@log_achievement_activity('influencer_referral')
	def mutate(cls, root, info, referrer_identifier, attribution_data=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return CreateInfluencerReferral(success=False, error="Authentication required")

		# The influencer scheme is retired along with achievements: the live one
		# is invite + a first deposit over the threshold. Left open, this
		# mutation took ANY username, wrote a UserReferral into the live ledger
		# with referee_confio_awarded=100, and created an 'earned' achievement
		# row. Two consequences, both bad: the user is left holding a referral
		# that already looks paid, which blocks them from naming a real friend
		# as referrer, and the claim path can read that stale 100 as proof a
		# later, genuine reward was already settled.
		if not getattr(settings, 'INFLUENCER_REFERRALS_ENABLED', False):
			return CreateInfluencerReferral(
				success=False,
				error="El programa de influencers está descontinuado.",
			)

		try:
			# Clean the referrer identifier (remove @ if present for TikTok usernames); a code or nothing.
			from users.funnel import referral_code
			clean_username = referral_code(referrer_identifier)
			
			if not clean_username:
				return CreateInfluencerReferral(
					success=False,
					error="Nombre de usuario de TikTok es requerido"
				)
			
			# Check if user already has a referral record
			existing_referral = InfluencerReferral.objects.filter(referred_user=user).first()
			if existing_referral:
				return CreateInfluencerReferral(
					success=False,
					error="Ya tienes un registro de referido. Solo puedes ser referido una vez."
				)
			
			# Create the referral record
			referral = InfluencerReferral.objects.create(
				referred_user=user,
				referrer_identifier=clean_username,
				status='pending',
				attribution_data=_influencer_attribution(attribution_data, info)
			)
			try:
				from users.funnel import emit_referral_signup_step
				emit_referral_signup_step(
					'signup_completed',
					user=user,
					referrer_identifier=clean_username,
					source_type='referral_link',
					channel='app',
					properties={
						'referral_type': 'influencer',
						'attach_method': 'create_influencer_referral',
					},
				)
			except Exception:
				pass
			try:
				from users.funnel import emit_referral_signup_step
				emit_referral_signup_step(
					'referral_attached',
					user=user,
					referrer_identifier=clean_username,
					source_type='referral_link',
					channel='app',
					properties={
						'referral_type': 'influencer',
						'attach_method': 'create_influencer_referral',
						'referral_id': referral.id,
					},
				)
			except Exception:
				pass
			
			# Award initial signup reward to referred user (1$ worth of CONFIO)
			referral.referee_confio_awarded = 100  # 100 CONFIO = $1 at presale price
			referral.save()
			
			# Create "Seguidor Apasionado" achievement for the user
			try:
				follower_achievement = AchievementType.objects.get(slug='passionate_follower')
				UserAchievement.objects.create(
					user=user,
					achievement_type=follower_achievement,
					status='earned',
					earned_at=timezone.now()
				)
			except AchievementType.DoesNotExist:
				logger.warning("Passionate follower achievement type not found")
			
			return CreateInfluencerReferral(
				success=True,
				error=None,
				referral=referral
			)
		
		except Exception as e:
			logger.error(f"Error creating influencer referral: {str(e)}")
			return CreateInfluencerReferral(success=False, error="Error interno del servidor")


class SubmitTikTokShare(graphene.Mutation):
	class Arguments:
		tiktok_url = graphene.String(required=True)
		tiktok_username = graphene.String(required=True)
		hashtags_used = graphene.List(graphene.String, required=True)
		share_type = graphene.String(required=True)
		achievement_id = graphene.ID()
	
	success = graphene.Boolean()
	error = graphene.String()
	share = graphene.Field(TikTokViralShareType)
	
	@classmethod
	def mutate(cls, root, info, tiktok_url, tiktok_username, hashtags_used, share_type, achievement_id=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SubmitTikTokShare(success=False, error="Authentication required")
		
		# Check if user is using a business account - achievements are only for personal accounts
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
		if jwt_context and jwt_context.get('account_type') == 'business':
			return SubmitTikTokShare(
				success=False, 
				error="Los logros solo están disponibles para cuentas personales"
			)
		
		try:
			# Validate share type
			valid_share_types = [choice[0] for choice in TikTokViralShare.SHARE_TYPE_CHOICES]
			if share_type not in valid_share_types:
				return SubmitTikTokShare(
					success=False,
					error="Tipo de contenido compartido inválido"
				)
			
			# Clean TikTok username
			clean_username = tiktok_username.lstrip('@').strip()
			
			# Validate TikTok URL
			if not ('tiktok.com' in tiktok_url or 'vm.tiktok.com' in tiktok_url):
				return SubmitTikTokShare(
					success=False,
					error="URL de TikTok inválida"
				)
			
			# Check for duplicate submission
			existing_share = TikTokViralShare.objects.filter(
				user=user,
				tiktok_url=tiktok_url
			).first()
			
			if existing_share:
				return SubmitTikTokShare(
					success=False,
					error="Ya has enviado este video de TikTok"
				)
			
			# Get achievement if provided
			achievement = None
			if achievement_id:
				try:
					achievement = UserAchievement.objects.get(
						id=achievement_id,
						user=user,
						status='earned'
					)
				except UserAchievement.DoesNotExist:
					return SubmitTikTokShare(
						success=False,
						error="Achievement no encontrada o no disponible para compartir"
					)
			
			# Create the TikTok share record
			share = TikTokViralShare.objects.create(
				user=user,
				achievement=achievement,
				tiktok_url=tiktok_url,
				tiktok_username=clean_username,
				hashtags_used=hashtags_used,
				share_type=share_type,
				status='submitted'
			)
			
			return SubmitTikTokShare(
				success=True,
				error=None,
				share=share
			)
		
		except Exception as e:
			logger.error(f"Error submitting TikTok share: {str(e)}")
			return SubmitTikTokShare(success=False, error="Error interno del servidor")


class VerifyTikTokShare(graphene.Mutation):
	"""Admin mutation to verify TikTok shares and award bonuses"""
	class Arguments:
		share_id = graphene.ID(required=True)
		view_count = graphene.Int()
		like_count = graphene.Int()
		share_count = graphene.Int()
		verification_notes = graphene.String()
	
	success = graphene.Boolean()
	error = graphene.String()
	share = graphene.Field(TikTokViralShareType)
	confio_awarded = graphene.Decimal()
	
	@classmethod
	def mutate(cls, root, info, share_id, view_count=None, like_count=None, share_count=None, verification_notes=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return VerifyTikTokShare(success=False, error="Authentication required")
		
		# Check if user is admin
		if not user.is_staff:
			return VerifyTikTokShare(
				success=False,
				error="Solo los administradores pueden verificar contenido viral"
			)
		
		try:
			share = TikTokViralShare.objects.get(id=share_id)
			
			# Verify and award rewards
			total_awarded = share.verify_and_reward(
				verified_by=user,
				view_count=view_count,
				like_count=like_count,
				share_count=share_count
			)
			
			if verification_notes:
				share.verification_notes = verification_notes
				share.save()
			
			return VerifyTikTokShare(
				success=True,
				error=None,
				share=share,
				confio_awarded=total_awarded
			)
		
		except TikTokViralShare.DoesNotExist:
			return VerifyTikTokShare(success=False, error="Contenido compartido no encontrado")
		except Exception as e:
			logger.error(f"Error verifying TikTok share: {str(e)}")
			return VerifyTikTokShare(success=False, error="Error interno del servidor")


class UpdateInfluencerStatus(graphene.Mutation):
	"""Admin mutation to update influencer status and award ambassador status"""
	class Arguments:
		referrer_identifier = graphene.String(required=True)
		new_status = graphene.String(required=True)
	
	success = graphene.Boolean()
	error = graphene.String()
	updated_count = graphene.Int()
	
	@classmethod
	def mutate(cls, root, info, referrer_identifier, new_status):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return UpdateInfluencerStatus(success=False, error="Authentication required")
		
		# Check if user is admin
		if not user.is_staff:
			return UpdateInfluencerStatus(
				success=False,
				error="Solo los administradores pueden actualizar el estado de influencers"
			)
		
		try:
			# Validate new status
			valid_statuses = [choice[0] for choice in InfluencerReferral.STATUS_CHOICES]
			if new_status not in valid_statuses:
				return UpdateInfluencerStatus(
					success=False,
					error="Estado de influencer inválido"
				)
			
			# Update all referrals for this influencer
			updated_count = InfluencerReferral.objects.filter(
				referrer_identifier__iexact=referrer_identifier
			).update(status=new_status)
			
			return UpdateInfluencerStatus(
				success=True,
				error=None,
				updated_count=updated_count
			)
		
		except Exception as e:
			logger.error(f"Error updating influencer status: {str(e)}")
			return UpdateInfluencerStatus(success=False, error="Error interno del servidor")


class TrackTikTokShare(graphene.Mutation):
	"""Track a TikTok share for an achievement"""
	class Arguments:
		achievement_id = graphene.ID(required=True)
		tiktok_url = graphene.String(required=True)
	
	success = graphene.Boolean()
	share_id = graphene.ID()
	error = graphene.String()
	
	@classmethod
	@rate_limit('tiktok_share')
	@check_suspicious_activity('tiktok_share')
	@log_achievement_activity('tiktok_share')
	def mutate(cls, root, info, achievement_id, tiktok_url):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return TrackTikTokShare(success=False, error="Authentication required")
		
		# Check if user is using a business account - achievements are only for personal accounts
		from .jwt_context import get_jwt_business_context_with_validation
		jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
		if jwt_context and jwt_context.get('account_type') == 'business':
			return TrackTikTokShare(
				success=False, 
				error="Los logros solo están disponibles para cuentas personales"
			)
		
		try:
			# Validate the achievement belongs to the user
			user_achievement = UserAchievement.objects.get(
				id=achievement_id,
				user=user
			)
			
			# Validate TikTok URL
			import re
			tiktok_pattern = re.compile(r'^https?://(www\.)?(tiktok\.com|vm\.tiktok\.com)')
			if not tiktok_pattern.match(tiktok_url):
				return TrackTikTokShare(
					success=False,
					error="URL de TikTok inválida"
				)
			
			# Check if URL was already submitted
			existing_share = TikTokViralShare.objects.filter(
				user=user,
				tiktok_url=tiktok_url
			).first()
			
			if existing_share:
				return TrackTikTokShare(
					success=False,
					error="Este video ya fue registrado anteriormente"
				)
			
			# Create the share record
			share = TikTokViralShare.objects.create(
				user=user,
				tiktok_username=user.username,  # Use their app username
				tiktok_url=tiktok_url,
				achievement=user_achievement,
				status='pending_verification'
			)
			
			# TODO: In production, trigger async task to verify URL and fetch initial views
			
			return TrackTikTokShare(
				success=True,
				share_id=share.id
			)
			
		except UserAchievement.DoesNotExist:
			return TrackTikTokShare(
				success=False,
				error="Logro no encontrado"
			)
		except Exception as e:
			return TrackTikTokShare(
				success=False,
				error=str(e)
			)


class SetDefaultBankInfo(graphene.Mutation):
	class Arguments:
		bank_info_id = graphene.ID(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	bank_info = graphene.Field(BankInfoType)

	@classmethod
	def mutate(cls, root, info, bank_info_id):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return SetDefaultBankInfo(success=False, error="Authentication required")

		try:
			# Get bank info and verify ownership
			bank_info = BankInfo.objects.get(
				id=bank_info_id,
				account__user=user
			)
			
			# Check employee permissions for business accounts
			if bank_info.account.account_type == 'business':
				business = bank_info.account.business
				if business:
					# Get JWT context to check if user is accessing as employee
					from .jwt_context import get_jwt_business_context_with_validation
					jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
					if jwt_context:
						jwt_business_id = jwt_context.get('business_id')
						if jwt_business_id and str(business.id) == str(jwt_business_id):
							# Check if user is an employee (not owner)
							from .models_employee import BusinessEmployee
							employee_record = BusinessEmployee.objects.filter(
								user=user,
								business_id=jwt_business_id,
								is_active=True,
								deleted_at__isnull=True
							).first()
							
							if employee_record and employee_record.role != 'owner':
								# Employee accessing business account - check permission
								try:
									check_employee_permission(user, business, 'manage_bank_accounts')
								except PermissionDenied:
									return SetDefaultBankInfo(
										success=False,
										error="You don't have permission to manage bank accounts for this business"
									)

			# Set as default (this will unset others automatically)
			bank_info.set_as_default()

			return SetDefaultBankInfo(success=True, error=None, bank_info=bank_info)

		except BankInfo.DoesNotExist:
			return SetDefaultBankInfo(success=False, error="Información bancaria no encontrada")
		except Exception as e:
			logger.error(f"Error setting default bank info: {str(e)}")
			return SetDefaultBankInfo(success=False, error="Error interno del servidor")

class RequestPremiumUpgrade(graphene.Mutation):
	class Arguments:
		reason = graphene.String(required=False)

	success = graphene.Boolean()
	error = graphene.String()
	verification_level = graphene.Int()

	@classmethod
	def mutate(cls, root, info, reason=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return RequestPremiumUpgrade(success=False, error="Authentication required", verification_level=0)

		try:
			# Import here to avoid circular imports at module load
			from .jwt_context import get_jwt_business_context_with_validation
			from .models import Business
			from p2p_exchange.models import P2PUserStats, PremiumUpgradeRequest

			ctx = get_jwt_business_context_with_validation(info, required_permission=None) or {}
			account_type = ctx.get('account_type')
			business_id = ctx.get('business_id')

			# Get or create stats object based on context
			if account_type == 'business' and business_id:
				biz = Business.objects.get(id=business_id)
				stats, _ = P2PUserStats.objects.get_or_create(stats_business=biz, defaults={'user': user})
			else:
				stats, _ = P2PUserStats.objects.get_or_create(stats_user=user, defaults={'user': user})


			# Guard: require verified identity (personal) or verified business when in business context
			is_allowed = False
			if account_type == 'business' and business_id:
				from security.identity_status import is_business_verified
				is_allowed = is_business_verified(business_id)
			else:
				is_allowed = user.is_identity_verified

			if not is_allowed:
				return RequestPremiumUpgrade(
					success=False,
					error="Identity verification required",
					verification_level=(stats.verification_level or 0)
				)


			# Create a pending Premium upgrade request instead of immediate upgrade
			# Prevent duplicates if a pending request already exists for this context
			existing = PremiumUpgradeRequest.objects.filter(
				user=user if (account_type != 'business') else None,
				business=Business.objects.get(id=business_id) if (account_type == 'business' and business_id) else None,
				status='pending'
			).first()
			if existing:
				return RequestPremiumUpgrade(
					success=True,
					error=None,
					verification_level=(stats.verification_level or 0)
				)

			PremiumUpgradeRequest.objects.create(
				user=user if (account_type != 'business') else None,
				business=Business.objects.get(id=business_id) if (account_type == 'business' and business_id) else None,
				reason=reason or ''
			)

			return RequestPremiumUpgrade(
				success=True,
				error=None,
				verification_level=(stats.verification_level or 0)
			)
		except Exception as e:
			return RequestPremiumUpgrade(success=False, error=str(e), verification_level=0)


class ReportWalletRecoveryDiagnostic(graphene.Mutation):
    """Record what the device saw when wallet recovery failed at sign-in.

    Diagnostics only. Never authorizes anything, and never accepts file
    contents: the client sends shapes and byte counts, and everything here
    is whitelisted again before it is stored.
    """

    success = graphene.Boolean()
    error = graphene.String()

    class Arguments:
        code = graphene.String(required=True)
        found_any = graphene.Boolean(required=False)
        found_decryptable = graphene.Boolean(required=False)
        # Plain String, not JSONString: this resolver measures the payload
        # before it decodes it, so an oversized report is refused rather than
        # parsed. No device name is accepted at all.
        inventory = graphene.String(required=False)

    CODES = {'missing', 'unreadable', 'mismatch', 'local_corrupt', 'drive_access', 'unexpected'}
    # Why the phone could not derive the account's BSC address, sent on every
    # app start until it can (a refusal is logged by UpdateAccountBscAddress). One row a day per code is all they add: more
    # would push the sign-in evidence above out of KEEP_PER_USER.
    BACKGROUND_CODES = {'bsc_no_identity', 'bsc_no_key', 'bsc_key_corrupt', 'bsc_read_error',
                        'bsc_error'}
    SHAPES = {'payload', 'legacy', 'manifest', 'revision', 'other'}
    FORMATS = {'v2_envelope', 'legacy_aes', 'header_only', 'empty', 'json', 'unknown'}
    OUTCOMES = {'decrypted', 'auth_failed', 'bad_commitment', 'bad_secret', 'not_v2', 'empty', 'parsed', 'malformed', 'download_failed', 'anchor_mismatch', 'unknown'}
    MAX_ENTRIES = 25
    KEEP_PER_USER = 20
    MAX_INVENTORY_CHARS = 8192
    RATE_LIMIT_PER_HOUR = 12

    @staticmethod
    def _pick(value, allowed, fallback):
        """A known string, or the fallback. Lists and dicts are not members
        of anything: comparing them raises, which used to discard the whole
        report including its valid entries."""
        return value if isinstance(value, str) and value in allowed else fallback

    @classmethod
    def _clean(cls, raw):
        """Keep only known keys with known values. Anything else is dropped."""
        entries = []
        if not isinstance(raw, list):
            return entries
        for item in raw[:cls.MAX_ENTRIES]:
            if not isinstance(item, dict):
                continue
            size = item.get('bytes')
            entries.append({
                'shape': cls._pick(item.get('shape'), cls.SHAPES, 'other'),
                'format': cls._pick(item.get('format'), cls.FORMATS, 'unknown'),
                'outcome': cls._pick(item.get('outcome'), cls.OUTCOMES, 'unknown'),
                'bytes': int(size) if isinstance(size, int) and not isinstance(size, bool)
                         and 0 <= size <= 10_000_000 else None,
                'trashed': bool(item.get('trashed')),
            })
        return entries

    @classmethod
    def mutate(cls, root, info, code, found_any=None, found_decryptable=None,
               inventory=None):
        user = info.context.user
        if not user or not user.is_authenticated:
            return cls(success=False, error='Authentication required')
        if code not in cls.CODES | cls.BACKGROUND_CODES:
            return cls(success=False, error='Invalid code')
        if isinstance(inventory, str) and len(inventory) > cls.MAX_INVENTORY_CHARS:
            return cls(success=False, error='Inventory too large')
        try:
            import json as _json
            from datetime import timedelta

            from django.db import transaction
            from django.utils import timezone

            from users.models import User, WalletRecoveryDiagnostic

            # A locked-out device retries on its own; bound the work it can
            # make the server do, not just the rows it leaves behind.
            parsed = inventory
            if isinstance(parsed, str):
                try:
                    parsed = _json.loads(parsed) if parsed else []
                except ValueError:
                    parsed = []
            entries = cls._clean(parsed)
            # Admission is decided in the database, under a lock on the user
            # row. A cache counter cannot do this job: the default cache is
            # per-process, so each worker would grant its own allowance, and
            # counting before inserting lets concurrent requests all pass.
            # Cheap refusal first, WITHOUT the lock. A device stuck in a
            # retry loop keeps sending after its allowance is gone, and
            # every one of those would otherwise take an exclusive lock on
            # the user row and queue behind legitimate writes to it. This
            # read decides nothing on its own: admission is still settled
            # under the lock below.
            def told_today():
                return code in cls.BACKGROUND_CODES and WalletRecoveryDiagnostic.objects.filter(
                    user=user, code=code, created_at__gte=timezone.now() - timedelta(days=1),
                ).exists()

            if told_today():
                return cls(success=True, error=None)
            window_start = timezone.now() - timedelta(hours=1)
            if WalletRecoveryDiagnostic.objects.filter(
                user=user, code__in=cls.CODES, created_at__gte=window_start,
            ).count() >= cls.RATE_LIMIT_PER_HOUR:
                return cls(success=False, error='Too many reports')
            with transaction.atomic():
                User.objects.select_for_update().filter(pk=user.pk).first()
                if told_today():  # two of the app's attempts at once
                    return cls(success=True, error=None)
                recent = WalletRecoveryDiagnostic.objects.filter(
                    user=user, code__in=cls.CODES, created_at__gte=timezone.now() - timedelta(hours=1),
                ).count()
                if recent >= cls.RATE_LIMIT_PER_HOUR:
                    return cls(success=False, error='Too many reports')
                WalletRecoveryDiagnostic.objects.create(
                    user=user,
                    code=code,
                    found_any=bool(found_any),
                    found_decryptable=bool(found_decryptable),
                    candidate_count=len(entries),
                    inventory=entries,
                )
                # A locked-out user retries in a loop (2785 signed in 24 times
                # in three days), so cap the history instead of letting it grow.
                stale = list(
                    WalletRecoveryDiagnostic.objects
                    .filter(user=user, **(
                        {'code__in': cls.BACKGROUND_CODES} if code in cls.BACKGROUND_CODES
                        else {'code__in': cls.CODES}))
                    .order_by('-created_at')
                    .values_list('id', flat=True)[cls.KEEP_PER_USER:]
                )
                if stale:
                    WalletRecoveryDiagnostic.objects.filter(id__in=stale).delete()
            logger.warning(
                'Wallet recovery failed for user %s: code=%s found_any=%s decryptable=%s candidates=%s',
                user.id, code, bool(found_any), bool(found_decryptable), len(entries),
            )
            return cls(success=True, error=None)
        except Exception as e:
            logger.error('ReportWalletRecoveryDiagnostic failed for user %s: %s', user.id, e)
            return cls(success=False, error='Could not store diagnostic')


class ReportCloudKitBackup(graphene.Mutation):
    """
    Records what the app learned about its CloudKit copy. Separate from
    ReportBackupStatus: this never touches backup_provider or backup_verified_at,
    and it gates nothing. 'proven' must name the registered wallet, so a replaced
    wallet cannot inherit a previous proof.
    """
    success = graphene.Boolean()
    error = graphene.String()

    class Arguments:
        state = graphene.String(required=True)
        wallet_hashes = graphene.List(graphene.NonNull(graphene.String))
        error_code = graphene.String(required=False)

    CLIENT_STATES = ('proven', 'no_icloud_account', 'icloud_restricted', 'icloud_full',
                     'failed', 'unavailable', 'skipped')
    # Momentary or device-local: they only fill an empty or equally vague
    # state, never one that says something (proven, full, signed out, ...).
    PASSING_STATES = ('unavailable', 'skipped')

    def mutate(self, info, state, wallet_hashes=None, error_code=None):
        user = info.context.user
        if not user.is_authenticated:
            return ReportCloudKitBackup(success=False, error="Authentication required")
        if state not in ReportCloudKitBackup.CLIENT_STATES:
            return ReportCloudKitBackup(success=False, error="Invalid state")
        passing = state in ReportCloudKitBackup.PASSING_STATES
        if state != 'proven':
            # Logged, not stored: device text, so only a plain code gets through.
            # A skip repeats at every open (V1 wallets have nothing to copy), so INFO.
            code = error_code if re.fullmatch(r'[A-Za-z0-9_-]{1,40}', error_code or '') else 'unknown'
            logger.log(logging.INFO if passing else logging.WARNING,
                       'CloudKit backup not stored for user %s: state=%s code=%s', user.id, state, code)
        if passing and user.cloudkit_backup_state not in ('',) + ReportCloudKitBackup.PASSING_STATES:
            return ReportCloudKitBackup(success=True)

        update_fields = ['cloudkit_backup_state']
        if state == 'proven':
            from users.models import Account
            account = Account.objects.filter(
                user=user, account_type='personal', account_index=0
            ).first()
            addresses = [account.bsc_address, account.algorand_address] if account else []
            registered = [
                hashlib.sha256(address.lower().encode()).hexdigest()
                for address in addresses if address
            ]
            # Every registered address: restore checks them all, so a copy that
            # only matches one of them would be refused when it is needed.
            if not registered or any(h not in (wallet_hashes or []) for h in registered):
                # Stored and read back, but not the registered wallet: the
                # device holds another key. Recorded, never proof, and never
                # over a proof another device already made of the real one.
                if registered and user.cloudkit_backup_state != 'proven':
                    logger.warning('CloudKit backup of another wallet for user %s', user.id)
                    if user.cloudkit_backup_state != 'wallet_mismatch':
                        user.cloudkit_backup_state = 'wallet_mismatch'
                        user.save(update_fields=['cloudkit_backup_state'])
                return ReportCloudKitBackup(success=False, error="Wallet mismatch")
            user.cloudkit_backup_wallet_hash = registered[0]
            user.cloudkit_backup_verified_at = timezone.now()
            update_fields += ['cloudkit_backup_wallet_hash', 'cloudkit_backup_verified_at']
        user.cloudkit_backup_state = state
        user.save(update_fields=update_fields)
        return ReportCloudKitBackup(success=True)


class ReportBackupStatus(graphene.Mutation):
    """
    Report the status of a wallet backup to the server for safety tracking.
    Called when:
    1. iOS user logs in (Provider='icloud') [Implicit, proves nothing; see ReportCloudKitBackup]
    2. Any user successfully uploads to Drive (Provider='google_drive') [Explicit]
    """
    success = graphene.Boolean()
    error = graphene.String()

    class Arguments:
        provider = graphene.String(required=True)  # 'google_drive' | 'icloud'
        device_name = graphene.String(required=False)
        is_verified = graphene.Boolean(required=True)

    def mutate(self, info, provider, is_verified, device_name=None):
        user = info.context.user
        if not user.is_authenticated:
            return ReportBackupStatus(success=False, error="Authentication required")

        try:
            # Validate provider
            if provider not in ['google_drive', 'icloud']:
                return ReportBackupStatus(success=False, error="Invalid provider")

            update_fields = []
            had_no_backup_before = not user.backup_provider

            # Logic: We overwrite provider only if it's newor if switching to Drive (explicit > implicit)
            # But the user requirements say just track status.
            # Simple logic: Always update last verification.

            if is_verified:
                # PRIORITY: google_drive (explicit user action) > icloud (implicit)
                # - google_drive can overwrite icloud or null
                # - icloud can only set if currently null/empty
                should_update_provider = False
                if not user.backup_provider:
                    # No provider set, allow any
                    should_update_provider = True
                elif provider == 'google_drive' and user.backup_provider == 'icloud':
                    # Explicit Drive backup overwrites implicit iCloud
                    should_update_provider = True
                # iCloud cannot overwrite google_drive (implicit cannot replace explicit)

                if should_update_provider:
                    user.backup_provider = provider
                    update_fields.append('backup_provider')
                    logger.info(u"Backup provider set for user %s: %s", user.id, provider)

                # Always update the last verification timestamp and device name
                user.backup_verified_at = timezone.now()
                update_fields.append('backup_verified_at')

                if device_name:
                    user.backup_device_name = device_name
                    update_fields.append('backup_device_name')

                if update_fields:
                    user.save(update_fields=update_fields)

                # MBR backstop: when a user's backup transitions from "none"
                # to a real provider, make sure their personal account has
                # the required minimum balance funded. This covers the case
                # where the user signed in without Drive (so the initial
                # UpdateAccountAlgorandAddress ran with no needed opt-ins
                # and skipped funding), then later activated Drive backup
                # via BackupCompletion. Without this, the user lands on
                # PhoneVerification with an unfunded address and Home
                # screen actions fail.
                if had_no_backup_before:
                    try:
                        _ensure_personal_account_mbr_funded(user)
                    except Exception as fund_err:
                        # Non-fatal: backup state is already recorded. The
                        # next interaction that needs MBR will surface this
                        # again and the user can retry.
                        logger.warning(
                            "ReportBackupStatus MBR backstop failed for user %s: %s",
                            user.id, fund_err,
                        )

            return ReportBackupStatus(success=True)
        except Exception as e:
            logger.error(u"Error reporting backup status: %s", str(e))
            return ReportBackupStatus(success=False, error=str(e))


def _ensure_personal_account_mbr_funded(user) -> bool:
    """
    Ensure the user's personal Algorand account has at least the MBR needed
    to cover its currently-required minimum balance plus opt-ins for the
    three core assets (CONFIO, cUSD, USDC). Funds the delta from the
    sponsor account when on-chain balance is short.

    Returns True if no action was needed or the funding tx confirmed,
    False if a funding attempt failed.

    Idempotent — when on-chain balance already covers the required MBR
    this is a no-op (one read against algod).
    """
    from blockchain.algorand_account_manager import algorand_onboarding_enabled
    if not algorand_onboarding_enabled():
        return True  # Algorand deprecated: sponsor no longer funds MBR.

    account = (
        Account.objects.filter(
            user=user,
            account_type='personal',
            account_index=0,
        )
        .order_by('account_index')
        .first()
    )
    if not account or not account.algorand_address:
        return True  # Nothing to fund yet.

    algorand_address = account.algorand_address

    from blockchain.algorand_account_manager import AlgorandAccountManager
    from algosdk.v2client import algod
    from algosdk.transaction import PaymentTxn, wait_for_confirmation

    algod_client = algod.AlgodClient(
        AlgorandAccountManager.ALGOD_TOKEN,
        AlgorandAccountManager.ALGOD_ADDRESS,
    )

    try:
        account_info = algod_client.account_info(algorand_address)
        balance = int(account_info.get('amount', 0) or 0)
        current_assets = account_info.get('assets', []) or []
        current_min_balance = int(account_info.get('min-balance', 0) or 0)
    except Exception:
        # Account doesn't exist on chain yet — needs full MBR for opt-ins.
        balance = 0
        current_assets = []
        current_min_balance = 0

    current_asset_ids = {
        a.get('asset-id') for a in current_assets if isinstance(a, dict)
    }
    needed_asset_ids = []
    for aid in (
        AlgorandAccountManager.CONFIO_ASSET_ID,
        AlgorandAccountManager.CUSD_ASSET_ID,
        AlgorandAccountManager.USDC_ASSET_ID,
    ):
        if aid and aid not in current_asset_ids:
            needed_asset_ids.append(aid)

    # 100_000 microAlgos per asset opt-in MBR.
    new_min_balance = current_min_balance + (len(needed_asset_ids) * 100_000)

    if balance >= new_min_balance:
        return True  # Already funded.

    funding_amount = new_min_balance - balance
    logger.info(
        "Backup MBR backstop: funding %s with %s microAlgos (balance=%s, needed=%s)",
        algorand_address, funding_amount, balance, new_min_balance,
    )

    # Production signs sponsor transactions via KMS — `SPONSOR_MNEMONIC` is
    # only populated in dev. Use the shared SIGNER so this path works in
    # both environments.
    signer = AlgorandAccountManager.SIGNER
    if signer is None:
        logger.warning(
            "Backup MBR backstop: no sponsor signer configured; skipping fund for %s",
            algorand_address,
        )
        return False

    params = algod_client.suggested_params()
    fund_txn = PaymentTxn(
        sender=AlgorandAccountManager.SPONSOR_ADDRESS,
        sp=params,
        receiver=algorand_address,
        amt=funding_amount,
    )
    signed_txn = signer.sign_transaction(fund_txn)
    tx_id = algod_client.send_transaction(signed_txn)
    wait_for_confirmation(algod_client, tx_id, 4)
    logger.info(
        "Backup MBR backstop: funded %s with %s microAlgos. TX: %s",
        algorand_address, funding_amount, tx_id,
    )
    return True

class MarkWalletMigrated(graphene.Mutation):
    """
    Mark the user's wallet as migrated to the V2 architecture (Manifest + UUID).
    This indicates the user has successfully created or imported a wallet using the new system.
    """
    success = graphene.Boolean()
    error = graphene.String()

    class Arguments:
        migrated_from_address = graphene.String(required=False)
        registered_address = graphene.String(required=False, description="Refuse unless this is the address registered now")

    @login_required
    def mutate(self, info, migrated_from_address=None, registered_address=None):
        user = info.context.user
        try:
            from users.models import Account
            # Always the personal wallet, whichever account is active: the app's
            # check derives and heals that one, also with a business open.
            account = Account.objects.filter(
                user=user,
                account_type='personal',
                account_index=0,
            ).first()
            
            if not account:
                logger.error("No personal account found for user %s", user.id)
                return MarkWalletMigrated(success=False, error="Account not found")

            # Another phone may have registered another wallet since the app looked.
            if registered_address is not None and (account.algorand_address or '') != registered_address:
                logger.warning("Refusing to mark account %s as migrated: another address is registered", account.id)
                return MarkWalletMigrated(
                    success=False,
                    error="La direccion de tu billetera cambio. Intentalo de nuevo.",
                )

            # The app registers the new address first. Marked before that, money
            # reaching the old one could no longer be swept.
            if migrated_from_address and account.algorand_address == migrated_from_address:
                logger.warning("Refusing to mark account %s as migrated: its old address is still registered", account.id)
                return MarkWalletMigrated(
                    success=False,
                    error="La migracion aun no termino. La direccion nueva todavia no esta registrada.",
                )

            address_to_verify = migrated_from_address or account.algorand_address
            if address_to_verify:
                risk = inspect_address_migration_risk(get_algod_client(), address_to_verify)
                if risk['has_material_risk']:
                    logger.warning(
                        "Refusing to mark account %s as migrated while %s still holds value: assets=%s spendable_algo=%s",
                        account.id,
                        address_to_verify,
                        risk['relevant_assets'],
                        risk['spendable_algo'],
                    )
                    return MarkWalletMigrated(
                        success=False,
                        error=(
                            "La migracion aun no termino. "
                            "La direccion anterior todavia tiene fondos o activos pendientes."
                        ),
                    )
            
            # The chain check is slow: mark only the address it was judged with.
            with db_transaction.atomic():
                current = Account.objects.select_for_update().filter(
                    pk=account.pk, algorand_address=account.algorand_address).first()
                if not current:
                    logger.warning("Refusing to mark account %s as migrated: its address changed meanwhile", account.id)
                    return MarkWalletMigrated(
                        success=False,
                        error="La direccion de tu billetera cambio. Intentalo de nuevo.",
                    )
                current.is_keyless_migrated = True
                current.save(update_fields=['is_keyless_migrated'])
            
            logger.info("Account %s (user %s) marked as migrated to V2 architecture", account.id, user.id)
            return MarkWalletMigrated(success=True)
        except Exception as e:
            logger.error("Error marking wallet migrated: %s", str(e))
            return MarkWalletMigrated(success=False, error=str(e))

from notifications.schema import UpdateNotificationPreferences

from users.funnel_schema import FunnelMutations
from users.rail_waitlist_schema import LocalRailWaitlistMutations
from users.product_waitlist_schema import PaidOfferMutations


class RecordLocation(graphene.Mutation):
	"""A device location for residence (security/location.py): sent by the app
	at most daily, only when location permission was already granted. Stored
	with its coordinates; the country is derived on the server."""

	class Arguments:
		latitude = graphene.Float(required=True)
		longitude = graphene.Float(required=True)
		accuracy = graphene.Float()
		timestamp = graphene.Float(description='Device time of the fix, ms since epoch')
		mocked = graphene.Boolean()
		provider = graphene.String()
		platform = graphene.String()

	success = graphene.Boolean()
	error = graphene.String()

	@classmethod
	def mutate(cls, root, info, latitude, longitude, accuracy=None, timestamp=None, mocked=None,
			   provider=None, platform=None):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return cls(success=False, error='Inicia sesión para continuar')
		from django.core.cache import cache
		# One residence reading per user per ten minutes is plenty.
		if not cache.add(f'location_reading:{user.pk}', 1, 600):
			return cls(success=True)
		from security.location import record_reading
		reading = record_reading(
			user, purpose='residence', latitude=latitude, longitude=longitude, accuracy_m=accuracy,
			mocked=mocked, platform=platform or '', provider=provider or '', reading_at_ms=timestamp,
			meta=getattr(info.context, 'META', None))
		return cls(success=reading is not None, error=None if reading is not None else 'invalid_reading')


class MarkOnboarded(graphene.Mutation):
	"""Phone-less builds call this on first arrival at Home: the end of signup
	(User.onboarded_at). Counts only once the account has its BSC wallet, the
	same point the phone step used to mark. Idempotent."""

	success = graphene.Boolean()
	error = graphene.String()

	@classmethod
	def mutate(cls, root, info):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return cls(success=False, error='Inicia sesión para continuar')
		from django.utils import timezone as dj_timezone
		has_wallet = Account.objects.filter(
			user=user, account_type='personal', account_index=0, deleted_at__isnull=True,
		).exclude(bsc_address__isnull=True).exclude(bsc_address='').exists()
		if not has_wallet:
			return cls(success=False, error='wallet_not_ready')
		User.objects.filter(pk=user.pk, onboarded_at__isnull=True).update(onboarded_at=dj_timezone.now())
		return cls(success=True)


class ApplyReviewAccess(graphene.Mutation):
	"""The store-review deep link (users/review_access.py). The account comes
	from the JWT; the link carries only the country and the token."""

	class Arguments:
		country = graphene.String(required=True)
		token = graphene.String(required=True)

	success = graphene.Boolean()
	error = graphene.String()
	country = graphene.String()

	@classmethod
	def mutate(cls, root, info, country, token):
		user = getattr(info.context, 'user', None)
		if not (user and getattr(user, 'is_authenticated', False)):
			return cls(success=False, error='Inicia sesión para continuar')
		from users.review_access import apply_review_access
		ok, error = apply_review_access(user, country, token, getattr(info.context, 'META', None))
		return cls(success=ok, error=error, country=(country or '').strip().upper() if ok else None)


class Mutation(EmployeeMutations, FunnelMutations, LocalRailWaitlistMutations, PaidOfferMutations, graphene.ObjectType):
    report_backup_status = ReportBackupStatus.Field()
    report_cloudkit_backup = ReportCloudKitBackup.Field()
    report_wallet_recovery_diagnostic = ReportWalletRecoveryDiagnostic.Field()

    update_phone_number = UpdatePhoneNumber.Field()
    confirm_phone_relink = ConfirmPhoneRelink.Field()
    update_username = UpdateUsername.Field()
    update_user_profile = UpdateUserProfile.Field()
    submit_confio_icp = SubmitConfioIcp.Field()
    submit_confio_rating = SubmitConfioRating.Field()
    invalidate_auth_tokens = InvalidateAuthTokens.Field()
    refresh_token = RefreshToken.Field()
    switch_account_token = SwitchAccountToken.Field()
    submit_identity_verification = SubmitIdentityVerification.Field()
    create_didit_verification_session = CreateDiditVerificationSession.Field()
    resume_didit_verification = ResumeDiditVerification.Field()
    sync_didit_verification_session = SyncDiditVerificationSession.Field()
    request_identity_upload = RequestIdentityUpload.Field()
    submit_identity_verification_s3 = SubmitIdentityVerificationS3.Field()
    # BankInfo proof uploads removed; use integrated payout proof in ID verification
    approve_identity_verification = ApproveIdentityVerification.Field()
    reject_identity_verification = RejectIdentityVerification.Field()
    create_business = CreateBusiness.Field()
    update_business = UpdateBusiness.Field()
    update_account_algorand_address = UpdateAccountAlgorandAddress.Field()
    update_account_bsc_address = UpdateAccountBscAddress.Field()
    
    # Bank info mutations
    create_bank_info = CreateBankInfo.Field()
    update_bank_info = UpdateBankInfo.Field()
    delete_bank_info = DeleteBankInfo.Field()
    set_default_bank_info = SetDefaultBankInfo.Field()

    mark_wallet_migrated = MarkWalletMigrated.Field()
    
    # Unified send transaction (supports both internal and blockchain sends)
    # send_transaction = SendTransaction.Field()
    
    # Notification preferences
    update_notification_preferences = UpdateNotificationPreferences.Field()
    
    # Referral rewards
    # claim_referral_reward = ClaimReferralReward.Field() # Deprecated/Removed for auto-claim
    
    # Business Employee Management
    # create_employee_invitation = CreateEmployeeInvitation.Field()
    # cancel_employee_invitation = CancelEmployeeInvitation.Field()
    # accept_employee_invitation = AcceptEmployeeInvitation.Field() # Public endpoint
    # update_employee_role = UpdateEmployeeRole.Field()
    # deactivate_employee = DeactivateEmployee.Field()
    # reactivate_employee = ReactivateEmployee.Field()
    # leave_business = LeaveBusiness.Field()
    
    # Phone Verification
    # verify_phone_code = VerifyPhoneCode.Field()
    
    # Blockchain mutations
    refresh_account_balance = graphene.Field(
        lambda: RefreshAccountBalance,
        description="Force refresh balance from blockchain"
    )
    # Removed send_tokens - all sends now go through createSendTransaction
    
    # Test mutations (only in DEBUG mode)
    # Test user mutations removed
    
    # Achievement system mutations
    claim_achievement_reward = ClaimAchievementReward.Field()
    track_tiktok_share = TrackTikTokShare.Field()
    create_influencer_referral = CreateInfluencerReferral.Field()
    submit_tiktok_share = SubmitTikTokShare.Field()
    verify_tiktok_share = VerifyTikTokShare.Field()
    update_influencer_status = UpdateInfluencerStatus.Field()
    
    # Unified referral system mutations
    set_referrer = SetReferrer.Field()
    apply_review_access = ApplyReviewAccess.Field()
    mark_onboarded = MarkOnboarded.Field()
    record_location = RecordLocation.Field()
    check_referral_status = CheckReferralStatus.Field()
    prepare_referral_reward_claim = PrepareReferralRewardClaim.Field()
    submit_referral_reward_claim = SubmitReferralRewardClaim.Field()

    # Trader Premium upgrade (verification level 2) — camelCase only
    requestPremiumUpgrade = RequestPremiumUpgrade.Field()
