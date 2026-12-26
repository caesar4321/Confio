"""Explicit, temporary price watches. No ordering or arbitrary URL requests."""
from datetime import timedelta
import hashlib
import json
import logging
import re

from django.db import transaction
from django.utils import timezone
from graphql import GraphQLError

from agent_tasks import offers
from .models import FioPriceWatch as Watch

log = logging.getLogger(__name__)
DAY = timedelta(days=1)


def product_key(item, country):
    # Same seller, exact variant title and currency notation. Never match by price alone.
    fields = [country, item['site'], item['store'], item['title'], re.sub(r'[0-9.,\s]', '', item['price'])]
    return hashlib.sha256(json.dumps([' '.join(s.casefold().split()) for s in fields]).encode()).hexdigest()


def original(row):
    try:
        data = (row.source.metadata or {})[offers.TAG]
        item = data['offers'][row.position]
        if data['query'] and product_key(item, data['country']) == row.product:
            return data, item
    except (IndexError, KeyError, TypeError, AttributeError):
        pass
    return None, None


@transaction.atomic
def follow(user, account, offers_id, index, pt):
    now = timezone.now()
    if account.account_index != 0 or not user.is_active or not offers.available():
        raise GraphQLError('WATCH_UNAVAILABLE')
    type(account).objects.select_for_update().get(pk=account.pk)
    source = offers._message(user, offers_id)
    if not source or source.conversation.account_id != account.pk or source.created_at < now - offers.KEEP:
        raise GraphQLError('WATCH_EXPIRED')
    data = source.metadata.get(offers.TAG) or {}
    if index < 0 or index >= len(data.get('offers', [])):
        raise GraphQLError('WATCH_INVALID')
    item = data['offers'][index]
    value = offers._price(item['price'], data['country'])
    if not value or value >= 10**16:
        raise GraphQLError('WATCH_PRICE')
    key = product_key(item, data['country'])
    rows = Watch.objects.filter(account=account)
    rows.filter(expires__lte=now).delete()
    existing = rows.filter(product=key).first()
    if existing:
        return existing
    if rows.count() >= 3:
        raise GraphQLError('WATCH_LIMIT')
    return rows.create(account=account, source=source, product=key, position=index, pt=pt, best=value,
                       last_price=item['price'], next_check=now+DAY, expires=now+30*DAY)


def notify(user, account, pt):
    from notifications.models import NotificationType
    from notifications.utils import create_notification
    create_notification(user=user, account=account, notification_type=NotificationType.SYSTEM,
                        title='Fío · Confío', message=('Um preço caiu. Confira no chat.' if pt else
                                                      'Bajó un precio. Revisa el chat.'),
                        data={'type': 'fio_price', 'screen': 'AssistantThread'},
                        action_url='confio://messages/soporte')


def check(row, now):
    from .service import post_system_note
    from . import conf
    user = row.account.user
    if (not user.is_active or row.account.deleted_at or row.source.conversation.user_id != user.pk
            or row.source.conversation.account_id != row.account_id):
        row.delete()
        return
    if not conf.get('CONFIO_ASSISTANT_ENABLED'):
        return
    # Claim before the network call, never hold a DB transaction across it.
    if not Watch.objects.filter(pk=row.pk, next_check__lte=now, expires__gt=now).update(next_check=now+DAY):
        return
    data, item = original(row)
    if not item:
        return
    country = data['country']

    def matches(candidate):
        return (product_key(candidate, country) == row.product and
                (not item.get('href') or item['href'] == candidate.get('href')))

    # Filter before ranking collapses different products from the same store.
    fresh = offers.search(user, data['query'], country, match=matches)
    match = next((o for o in fresh if matches(o)), None)
    if not match:
        return
    value = offers._price(match['price'], country)
    if not value:
        return
    with transaction.atomic():
        current = Watch.objects.select_for_update().filter(pk=row.pk, expires__gt=timezone.now()).first()
        if not current:
            return
        current.last_price, current.checked = match['price'], now
        if value < current.best:
            lead = 'Encontrei um preço menor' if row.pt else 'Encontré un precio más bajo'
            note = ('Confira a oferta e o frete na loja. Não comprei nada.' if row.pt else
                    'Verifica la oferta y el envío en la tienda. No compré nada.')
            body = f"{lead} · {match['store']}\n{match['title']}\n{item['price']} → {match['price']}\n{note}"
            message, created = post_system_note(user, body, f'fio_price:{row.pk}:{value}')
            if message:
                current.best = value
            if created:
                transaction.on_commit(lambda: notify(user, row.account, row.pt), robust=True)
        current.save(update_fields=['last_price', 'checked', 'best'])


def sweep():
    now = timezone.now()
    Watch.objects.filter(expires__lte=now).delete()
    if not offers.available():
        return
    due = Watch.objects.filter(next_check__lte=now).select_related(
        'account__user', 'source__conversation').order_by('next_check')[:5]
    for row in due:
        try:
            check(row, now)
        except Exception:
            log.warning('Fío price check unavailable for watch %s', row.pk)
