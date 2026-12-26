"""Fío's private work history. No generated prose or public client claims as evidence."""
import logging
import re
import uuid
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import FioWork, FioShare

log = logging.getLogger(__name__)
TOOLS = {'get_month_summary': 'month', 'get_exchange_rate': 'rate',
         'summarize_whatsapp_groups': 'group', 'search_whatsapp_messages': 'search'}
INTERNAL = ('julianmoonluna', 'confio4world', 'confio4brasil')


def real_people():
    from django.db.models.functions import Lower
    from users.analytics import get_real_users_queryset
    from users.models import TrackedReferralAccount
    reserved = TrackedReferralAccount.objects.filter(cohort__in=(
        'official_confio4world', 'official_confio4brasil', 'creator_julianmoonluna')).values('user_id')
    return (get_real_users_queryset().annotate(fio_handle=Lower('username'))
            .exclude(Q(is_staff=True) | Q(is_superuser=True) | Q(fio_handle__in=INTERNAL) |
                     Q(pk__in=reserved)).filter(is_active=True, deleted_at__isnull=True))


def notice_kind(meta):
    if not meta.get('ai') or meta.get('lead_part'):
        return
    tag = str(meta.get('notice') or '')
    if meta.get('daily_brief') is True and re.fullmatch(r'daily-brief:\d{4}-\d\d-\d\d', tag):
        return 'brief'
    if meta.get('fio_offer') is True and re.fullmatch(r'whatsapp-errand:\d+', tag):
        return 'deal' if meta.get('fio_discount') is True else 'quote'
    if meta.get('fio_mail_result') is True and re.fullmatch(r'agent-mail-errand:\d+', tag):
        return 'mail'


def capture(sender, instance, created, raw=False, **kwargs):
    """Analytics failure cannot roll back a chat or a task completion."""
    if raw or (not created and not getattr(instance, "reply_message_id", None)):
        return
    try:
        from .models import AssistantTurn
        if isinstance(instance, AssistantTurn):
            if instance.error or not instance.reply_message_id:
                return
            kinds = [TOOLS[t['name']] for t in instance.tools or []
                     if isinstance(t, dict) and t.get('ok') is True and t.get('name') in TOOLS
                     and (TOOLS[t['name']] in ('search', 'group') or t.get('fio_result') == TOOLS[t['name']])]
            if not kinds:
                return
            kind, message = kinds[0], instance.reply_message
            meta = message.metadata or {}
            if kind in ('search', 'group') and not meta.get('whatsapp_read'):
                return
            if instance.conversation_id != message.conversation_id or instance.user_id != message.conversation.user_id:
                return
            key = f'turn:{instance.pk}'
        else:
            message = instance
            meta = message.metadata or {}
            kind = notice_kind(meta)
            if not kind:
                return
            key = meta['notice']
        if (message.sender_type != 'AGENT' or message.sender_user_id or not meta.get('ai')
                or meta.get('asked') or meta.get('payment_intent') or not message.body.strip()):
            return
        conversation = message.conversation
        account = conversation.account
        if (not account or account.account_type != 'personal' or conversation.business_id
                or account.user_id != conversation.user_id):
            return
        with transaction.atomic():
            FioWork.objects.get_or_create(account=account, dedupe=key, defaults={
                'user_id': conversation.user_id, 'kind': kind, 'message': message})
    except Exception as exc:
        log.warning('Fío activity unavailable (%s)', type(exc).__name__)


def works(user, account):
    return FioWork.objects.filter(user=user, account=account).filter(
        ~Q(kind__in=['search', 'group']) | Q(message__metadata__whatsapp_read=True)
    ).order_by('-created_at', '-pk')


def attribution(user):
    from achievements.models import UserReferral
    referral = UserReferral.objects.filter(referred_user=user, deleted_at__isnull=True,
        attribution_data__utm_medium='fio', created_at__lte=user.date_joined + timedelta(days=7)).first()
    if not referral or not referral.referrer_user_id or referral.referrer_user_id == user.pk:
        return
    data = referral.attribution_data
    return FioShare.objects.filter(user_id=referral.referrer_user_id, token=data.get('utm_term'),
        kind=data.get('utm_campaign'), tapped_at__lte=user.date_joined,
        tapped_at__gte=user.date_joined - timedelta(days=30)).first()


def split(total, people, excluded=0):
    """Integer minor units, optional surcharge shared by all except person 1."""
    if not (2 <= people <= 30 and people <= total <= 100000000 and 0 <= excluded <= total):
        raise ValueError('split')
    base, rem = divmod(total - excluded, people)
    extra, more = divmod(excluded, people - 1)
    return [base + int(i < rem) + (extra + int(i <= more) if i else 0) for i in range(people)]


def create_split(user, account, nonce, total, people, excluded):
    parts = split(total, people, excluded)
    key = 'split:' + uuid.UUID(nonce).hex
    work, _ = FioWork.objects.get_or_create(account=account, user=user, dedupe=key,
                                             defaults={'kind': 'split'})
    return work, parts


def week(user, account):
    from django.db.models import Count
    return dict(works(user, account).filter(created_at__gte=timezone.now()-timedelta(days=7))
                .order_by().values_list('kind').annotate(n=Count('id')))


def issue(user, account, work_id):
    if not user.username:
        raise ValueError('username')
    if work_id == 'week':
        if sum(week(user, account).values()) < 3:
            raise ValueError('week')
        work, kind = None, 'week'
    else:
        work = works(user, account).get(pk=int(work_id))
        kind = work.kind
    return FioShare.objects.create(user=user, work=work, kind=kind, token=uuid.uuid4().hex)


def erase_owner(sender, instance, **kwargs):
    if not instance.deleted_at:
        return
    if instance._meta.model_name == 'user':
        from .models import FioEntry
        FioEntry.objects.filter(user=instance).update(user=None)
        FioShare.objects.filter(user=instance).delete()
        FioWork.objects.filter(user=instance).delete()
    elif instance.account_type == 'personal':
        FioShare.objects.filter(user_id=instance.user_id, work=None).delete()
        FioWork.objects.filter(account=instance).delete()
