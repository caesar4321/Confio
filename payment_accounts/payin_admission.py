"""Fail-closed fiat admission. Provider capability is not a Confío user grant."""
import unicodedata
from decimal import Decimal

from django.conf import settings
from django.db.models import Q

from .models import AccountCapability, MoneyOperation, PayinAdmission, ThirdPartyPayinSwitch
from .providers.common import iso_alpha2, same_country


# The owner's own money, admitted either way: Tu mes and activity shares count
# these as top-ups, every other admitted reason as money from someone else.
SAME_OWNER_VIA_THIRD_PARTY = 'same_owner_via_third_party'
OWN_MONEY_REASONS = frozenset({'same_owner', SAME_OWNER_VIA_THIRD_PARTY})


def normalized_name(value):
    """Preserve complete name components, ignoring formatting and their order."""
    if not isinstance(value, str):
        return ''
    value = ''.join(c for c in unicodedata.normalize('NFKD', value).upper()
                    if not unicodedata.combining(c))
    # Punctuation separates components; never collapse "Ann A" into "Anna".
    value = ''.join(c if c.isalnum() else ' ' for c in value)
    return ' '.join(sorted(value.split()))


def sender_matches(sender, identity):
    """Match verified full names; provider document fields are not comparable.

    This is name-based admission, not proof of bank-account ownership. Require
    all name components (including repetitions); no initials or fuzzy matching.
    """
    if not isinstance(sender, dict) or sender.get('type') != 'FIAT' or not isinstance(identity, dict):
        return False
    return (bool(normalized_name(sender.get('full_name')))
            and normalized_name(sender.get('full_name')) == normalized_name(identity.get('full_name')))


def is_external_fiat_credit(entry):
    # Only authenticated movements of known fiat accounts. Unknown credit kinds
    # are conservatively screened, while internal conversions/refunds are not payins.
    if entry.provider != 'infinia' or entry.direction != 'credit' or Decimal(str(entry.amount)) <= 0:
        return False
    if same_country(entry.financial_account.country, 'XX') and entry.financial_account.asset not in {
            'ARS', 'BOB', 'BRL', 'CLP', 'COP', 'MXN', 'PEN', 'PYG', 'UYU', 'USD', 'EUR', 'GBP', 'SGD'}:
        return False
    payload = entry.provider_data if isinstance(entry.provider_data, dict) else {}
    operation = payload.get('operation') or {}
    kind = operation.get('type') if isinstance(operation, dict) else None
    operation_id = operation.get('operation_id') if isinstance(operation, dict) else None
    # Fiat conversion proceeds may use vouchers instead of operation_id. Reuse
    # the full settlement proof; a voucher string alone is not an exemption.
    third_party = payload.get('third_party') or {}
    voucher = third_party.get('voucher_id') if isinstance(third_party, dict) else None
    if not operation and isinstance(voucher, str) and voucher.strip():
        from .infinia_journeys import _credit_for_operation
        owner_id = entry.financial_account.provider_profile.confio_account_id
        candidates = MoneyOperation.objects.filter(provider='infinia',
            operation_type__in=['conversion', 'internal_transfer'],
            destination_account=entry.financial_account,
            money_flow__confio_account_id=owner_id,
            source_account__provider_profile__confio_account_id=owner_id,
            provider_data__voucher_ids__contains=[voucher])
        if any(_credit_for_operation(op, entry.financial_account, voucher_entry=entry) > 0 for op in candidates):
            return False
    if kind not in {'INTERNAL_TRANSFER', 'CREDIT', 'PAYOUT_REFUND', 'INTERNAL_TRANSFER_REFUND'} or not operation_id:
        return True
    # A provider label is not ownership evidence: another user's internal
    # transfer is still a third-party receipt. Only our correlated operations
    # returning to the same owner are exempt.
    operations = MoneyOperation.objects.filter(provider='infinia', provider_operation_id=operation_id,
        money_flow__confio_account_id=entry.financial_account.provider_profile.confio_account_id)
    if kind in {'INTERNAL_TRANSFER', 'CREDIT'}:
        return not operations.filter(operation_type__in=['conversion', 'internal_transfer'],
            destination_account=entry.financial_account,
            source_account__provider_profile__confio_account_id=entry.financial_account.provider_profile.confio_account_id).exists()
    expected_type = ['payout'] if kind == 'PAYOUT_REFUND' else ['conversion', 'internal_transfer']
    return not operations.filter(operation_type__in=expected_type, source_account=entry.financial_account).exists()


def decision(entry):
    account = entry.financial_account
    profile = account.provider_profile
    try:
        country = iso_alpha2(account.country)
    except ValueError:
        return False, 'unknown_country', '', ''
    if country == 'XX':
        return False, 'unknown_country', '', ''
    rail = account.payin_rail.strip().upper()
    if account.status != 'active':
        return False, 'account_not_active', country, rail
    if entry.asset != account.asset:
        return False, 'asset_mismatch', country, rail
    identity = profile.identity_verification
    if not identity or identity.status != 'verified' or profile.status != 'active':
        return False, 'identity_not_verified', country, rail
    payload = entry.provider_data if isinstance(entry.provider_data, dict) else {}
    sender = payload.get('third_party')
    # Snapshot identifies the actual provisioned owner. Do not compare a business
    # bank sender against the personal identity of its representative.
    def capability_enabled(name):
        return AccountCapability.objects.filter(financial_account=account,
            capability=name, status='enabled').exists()
    if profile.owner_type == 'individual' and rail not in {'', '*'} and sender_matches(
            sender, profile.identity_snapshot or {}):
        same_name = AccountCapability.objects.filter(financial_account=account,
            capability='receive_same_name').values_list('status', flat=True).first()
        if same_name == 'enabled':
            return True, 'same_owner', country, rail
        # Same-name receipt does not exist on some accounts ('not_applicable':
        # Infinia reports it, or services.py defaults it when the owner is not
        # domiciled in the account's country). There the owner's own payment is
        # admitted only where a stranger's would be, through the same checks in
        # the same order: every Confío grant open, then receipt from anyone
        # enabled. Admitted, it is still the owner's money (OWN_MONEY_REASONS:
        # Tu mes and activity shares count it as a top-up) under its own reason,
        # which keeps which permission let it in; held, its reason is the
        # stranger's with an 'own_name_' prefix. A same-name capability that is
        # pending or disabled (a provider hold or an operator's revocation)
        # still stops the owner's payments.
        if same_name != 'not_applicable':
            return False, 'provider_same_name_not_enabled', country, rail
        grant_reason = third_party_grant_reason(profile, country, rail)
        if grant_reason:
            return False, f'own_name_{grant_reason}', country, rail
        if not capability_enabled('receive_third_party'):
            return False, 'own_name_provider_third_party_not_enabled', country, rail
        return True, SAME_OWNER_VIA_THIRD_PARTY, country, rail
    if rail in {'', '*'}:
        return False, 'unverified_rail', country, rail
    grant_reason = third_party_grant_reason(profile, country, rail)
    if grant_reason:
        return False, grant_reason, country, rail
    # Missing/ambiguous sender evidence never becomes an implied match or a
    # blanket bypass, even for an approved third-party recipient.
    if not isinstance(sender, dict) or sender.get('type') != 'FIAT' or not normalized_name(sender.get('full_name')):
        return False, 'sender_identity_missing', country, rail
    permitted = capability_enabled('receive_third_party')
    return permitted, 'third_party_enabled' if permitted else 'provider_third_party_not_enabled', country, rail


def explicit_grant_countries():
    """Countries whose recipients stay closed until a user switch grants them.

    Elsewhere a recipient without a user switch inherits the rollout default.
    A Django setting of the same name wins (tests override it); otherwise the
    env list applies, so a country can be added without a code change.
    """
    countries = getattr(settings, 'INFINIA_THIRD_PARTY_EXPLICIT_GRANT_COUNTRIES', None)
    if countries is None:
        from decouple import Csv, config
        countries = config('INFINIA_THIRD_PARTY_EXPLICIT_GRANT_COUNTRIES', default='BR,CO', cast=Csv())
    return {str(c).strip().upper() for c in countries if str(c).strip()}


def third_party_grant_reason(profile, country, rail):
    """Shared country/rail/recipient permission for admission and receive UI."""
    default_allowed = (profile.provider == 'infinia' and country not in explicit_grant_countries()
        and getattr(settings, 'INFINIA_THIRD_PARTY_PAYIN_DEFAULT_ENABLED', True))
    # One SQL snapshot: independent EXISTS calls could combine approvals that
    # were never enabled simultaneously while an operator changes the rollout.
    switches = {(row.rail, row.confio_account_id): row.enabled and bool(row.evidence.strip())
        for row in ThirdPartyPayinSwitch.objects.filter(
        Q(confio_account__isnull=True) | Q(confio_account_id=profile.confio_account_id),
        provider=profile.provider, country=country, rail__in=['', '*', rail])}
    # An explicit rail decision (including a stop) wins over an all-rails
    # grant. Wildcards never fill in missing/ambiguous account rail evidence.
    def allows(rail_code, owner):
        exact = (rail_code, owner)
        if exact in switches:
            return switches[exact]
        if rail_code and ('*', owner) in switches:
            return switches[('*', owner)]
        return default_allowed
    scopes = (
        ('country_not_enabled', ('', None)),
        ('rail_not_enabled', (rail, None)),
        ('user_not_enabled', (rail, profile.confio_account_id)),
    )
    for reason, filters in scopes:
        if not allows(*filters):
            return reason
    return ''


def receiving_capabilities(account):
    """Effective permissions, never raw provider support advertised as approval."""
    result = {'receive_same_name': 'disabled', 'receive_third_party': 'disabled'}
    profile = account.provider_profile
    identity = profile.identity_verification
    rail = account.payin_rail.strip().upper()
    try:
        country = iso_alpha2(account.country)
    except ValueError:
        return result
    if (country == 'XX' or account.status != 'active' or profile.status != 'active'
            or not identity or identity.status != 'verified' or rail in {'', '*'}):
        return result
    capabilities = {row.capability: row.status for row in account.capabilities.all()}
    snapshot = profile.identity_snapshot
    if (profile.owner_type == 'individual' and isinstance(snapshot, dict)
            and normalized_name(snapshot.get('full_name'))
            and capabilities.get('receive_same_name') == 'enabled'):
        result['receive_same_name'] = 'enabled'
    if (capabilities.get('receive_third_party') == 'enabled'
            and not third_party_grant_reason(profile, country, rail)):
        result['receive_third_party'] = 'enabled'
    return result


def assess(entry):
    if not is_external_fiat_credit(entry):
        return None
    allowed, reason, country, rail = decision(entry)
    admission, _ = PayinAdmission.objects.update_or_create(entry=entry,
        defaults=dict(allowed=allowed, reason=reason, country=country, rail=rail))
    return admission


def require_admitted(entry):
    from .services import PaymentAccountError
    admission = assess(entry)
    if admission and not admission.allowed:
        raise PaymentAccountError(f'Pay-in requires review: {admission.reason}')


def require_source_admitted(account):
    """Prevent generic operations from bypassing a held deposit via pooled balance."""
    for entry in account.ledger_entries.filter(provider='infinia', direction='credit').exclude(
            funded_journey__stage='completed').select_related('financial_account__provider_profile__identity_verification'):
        require_admitted(entry)
