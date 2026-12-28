"""Confío service restrictions only. Never close wallets or mutate transaction history."""
import logging
from django.db import transaction
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

log = logging.getLogger(__name__)


def permanent():
    from .models import UserBan
    return UserBan.objects.filter(ban_type='permanent', deleted_at=None).filter(
        Q(expires_at=None) | Q(expires_at__gt=timezone.now())).order_by()


def blocked_ids():
    return permanent().values('user_id')


def denied(user_id=None, business_id=None, address=None):
    from users.models import Account, Business, User
    if isinstance(user_id, str) and user_id.isdecimal():
        user_id = int(user_id)
    if isinstance(user_id, int) and User.all_objects.filter(pk=user_id).filter(
            Q(pk__in=blocked_ids()) | Q(is_active=False) | Q(deleted_at__isnull=False)).exists():
        return True
    if business_id:
        if Business.all_objects.filter(pk=business_id, owner_ban_suspended_at__isnull=False).exists():
            return True
        if Account.objects.filter(business_id=business_id, account_type='business').filter(
                Q(owner_ban_suspended_at__isnull=False) | Q(user_id__in=blocked_ids()) |
                Q(user__is_active=False) | Q(user__deleted_at__isnull=False)).exists():
            return True
    if isinstance(address, str) and address and Account.objects.filter(
            bsc_address__iexact=address).filter(Q(user_id__in=blocked_ids()) |
            Q(owner_ban_suspended_at__isnull=False)).exists():
        return True
    return False


def merchant_denied(invoice):
    account = getattr(invoice, 'merchant_account', None)
    return denied(getattr(account, 'user_id', None), getattr(invoice, 'merchant_business_id', None))


def targets(ids):
    from users.models import User, Business, Account
    from users.models_employee import BusinessEmployee
    from financieras.models import Financiera
    from marketplace.models import Store
    from agent_mail.models import Mailbox
    from whatsapp_link.models import WhatsAppLink
    from agent_api.models import AgentApiKey
    owned = Account.objects.filter(account_type='business', user_id__in=ids)
    return {
        'users': User.objects.filter(pk__in=ids,is_active=True),
        'financieras': Financiera.objects.filter(owner_id__in=ids,deleted_at=None,is_active=True),
        'businesses': Business.objects.filter(pk__in=owned.values('business_id'),owner_ban_suspended_at=None),
        'accounts': owned.filter(owner_ban_suspended_at=None),
        'memberships': BusinessEmployee.objects.filter(user_id__in=ids,is_active=True),
        'stores': Store.objects.filter(Q(owner_id__in=ids)|Q(owner_account__user_id__in=ids)).exclude(status='suspended'),
        'mail': Mailbox.objects.filter(user_id__in=ids,status=Mailbox.Status.ACTIVE),
        'keys': AgentApiKey.objects.filter(user_id__in=ids,revoked_at=None),
        'whatsapp': WhatsAppLink.objects.filter(user_id__in=ids,state__in=['linked','pairing']).exclude(reason='unlinking'),
    }


def audit():
    ids = set(permanent().values_list('user_id',flat=True))
    return {k:q.count() for k,q in targets(ids).items()}


def unlink(uid, grant):
    from whatsapp_link.service import unlink as disconnect
    from users.models import User
    if permanent().filter(user_id=uid).exists():
        user = User.objects.filter(pk=uid).first()
        if user:
            disconnect(user,grant=grant)


@transaction.atomic
def reconcile(uid=None):
    bans = permanent()
    if uid is not None:
        bans = bans.filter(user_id=uid)
    ids = set(bans.select_for_update().order_by('pk').values_list('user_id',flat=True))
    if not ids:
        return {}
    rows = targets(ids)
    now = timezone.now()
    updates = dict(users=dict(is_active=False,auth_token_version=F('auth_token_version')+1),
        financieras=dict(is_active=False,updated_at=now), businesses=dict(owner_ban_suspended_at=now),
        accounts=dict(owner_ban_suspended_at=now),memberships=dict(is_active=False,updated_at=now),
        stores=dict(status='suspended',suspended_reason='Permanent owner restriction'),
        mail=dict(status='paused',pause_reason='account'),keys=dict(revoked_at=now,revoked_reason='admin'))
    changes = {key:rows[key].update(**values) for key,values in updates.items()}
    links = list(rows['whatsapp'].values_list('user_id','grant'))
    for user_id,grant in links:
        transaction.on_commit(lambda u=user_id,g=grant: unlink(u,g),robust=True)
    changes['whatsapp'] = len(links)
    if any(changes.values()):
        log.info('Permanent service restrictions: %s', changes)
    return changes


def review_matches():
    """Return only IDs for manual review. Shared contacts do not prove identity."""
    from users.models import Account
    from financieras.models import Financiera
    from django.db.models.functions import Trim
    from django.db.models import Func, Value
    ids = blocked_ids()
    wallets = Account.objects.exclude(bsc_address__isnull=True).exclude(bsc_address='').exclude(
        bsc_address__iexact='0x'+'0'*40).annotate(addr=Lower('bsc_address'))
    other = wallets.filter(user__is_active=True,addr__in=wallets.filter(user_id__in=ids).values('addr')).exclude(user_id__in=ids)
    legacy = Account.objects.exclude(algorand_address__isnull=True).exclude(algorand_address='')
    legacy_matches = legacy.filter(user__is_active=True,
        algorand_address__in=legacy.filter(user_id__in=ids).values('algorand_address')).exclude(user_id__in=ids)
    listings = Financiera.objects.filter(deleted_at=None).annotate(number=Func(Trim('whatsapp'),
        Value('[^0-9]'),Value(''),Value('g'),function='REGEXP_REPLACE'))
    matches = listings.visible().filter(number__regex=r'^[0-9]{7,}$',
        number__in=listings.filter(owner_id__in=ids).values('number'))
    return {'wallet_users': sorted(set(other.values_list('user_id',flat=True)) | set(legacy_matches.values_list('user_id',flat=True))),
            'contact_listings': sorted(set(matches.values_list('pk',flat=True)))}
