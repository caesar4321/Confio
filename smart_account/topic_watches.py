"""Topic alerts ("avísame si hay novedades sobre la OPEP"): a Cuenta inteligente alert that follows a topic in the
owner's own words instead of a price.

- Once a day, in the owner's morning (8–11 h their time), one web search for what was published since the last
  look (assistant.market.topic_news). Only a source not told before counts as new; nothing new, nothing said.
- What was found is told as a push and a note in their assistant thread, with its sources. It is web text: the note
  is information, never an instruction, and nothing is bought, paid or sent because of it.
- Only while they have Confío IA+ through a current Cuenta inteligente, like the price alerts.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

from .models import SmartAccountWatch

logger = logging.getLogger(__name__)

MORNING = range(8, 12)
FIRST_LOOK = timedelta(days=1)
PER_RUN = 200   # one paid search each
RUN_SECONDS = 25 * 60   # under the hourly beat and the task's lock
LANGUAGE_NAMES = {'es': 'español', 'pt': 'português', 'en': 'English'}
_HEAD = {'es': 'Novedades sobre «{t}»', 'pt': 'Novidades sobre «{t}»', 'en': 'News about «{t}»'}
_PUSH = {'es': 'Encontré algo nuevo. Ábrelo en Confío IA.', 'pt': 'Encontrei algo novo. Abra no Confío IA.',
         'en': 'I found something new. Open it in Confío IA.'}
_SOURCES = {'es': 'Fuentes', 'pt': 'Fontes', 'en': 'Sources'}


def _key(url):
    return hashlib.sha256(str(url or '').strip().lower().encode()).hexdigest()[:16]


def _local_now(user, now):
    from assistant.service import _resolve_tz
    from security.geo import country_of
    try:
        return now.astimezone(_resolve_tz(None, country_of(user)))
    except Exception:  # noqa: BLE001 - an unknown zone is UTC
        return now


def due(watch, now) -> bool:
    """Their morning, and not looked at yet on this day of theirs."""
    local = _local_now(watch.user, now)
    if local.hour not in MORNING:
        return False
    if watch.last_checked_at is None:
        return True
    return _local_now(watch.user, watch.last_checked_at).date() < local.date()


def _site(url):
    host = urlsplit(url).hostname or ''
    return host[4:] if host.startswith('www.') else host


def _note(watch, found, fresh):
    lang = watch.language if watch.language in _HEAD else 'es'
    lines = [_HEAD[lang].format(t=watch.topic) + ':', str(found.get('resumen_no_verificado') or '').strip()]
    lines.append(f'{_SOURCES[lang]}: ' + '; '.join(
        f"{' '.join(str(s.get('titulo') or '').split())[:80]} ({_site(s['url'])})" for s in fresh))
    return '\n\n'.join(line for line in lines if line), lang


def check(watch, now):
    """Look once for this watch. Returns 'told', 'nothing' or 'lost' (another worker had it)."""
    from assistant import market
    from assistant.service import post_system_note
    from . import notifications, watches

    # Compare-and-set on the last look: one search per watch per day, whatever runs at once.
    won = SmartAccountWatch.objects.filter(pk=watch.pk, active=True, last_checked_at=watch.last_checked_at).update(
        last_checked_at=now, updated_at=now)
    if not won:
        return 'lost'
    since = watch.last_checked_at or (now - FIRST_LOOK)
    try:
        found = market.topic_news(watch.topic, since=since,
                                  language=LANGUAGE_NAMES.get(watch.language, LANGUAGE_NAMES['es']))
    except Exception:
        # The search did not happen: free the day again, so a later hour of their morning tries once more.
        SmartAccountWatch.objects.filter(pk=watch.pk, last_checked_at=now).update(
            last_checked_at=watch.last_checked_at)
        raise
    cost = market.search_cost(found.get('_search_calls') or 0)
    logger.info('topic watch %s searched (cost %s)', watch.pk, cost)
    if not found.get('encontrado'):
        return 'nothing'
    seen = list(watch.seen or [])
    fresh = [s for s in found.get('fuentes') or [] if _key(s.get('url')) not in seen]
    if not fresh:
        return 'nothing'   # the same sources as before: not news to them
    body, lang = _note(watch, found, fresh)
    message, _created = post_system_note(watch.user, body, f'smart_account_topic:{watch.pk}:{now:%Y%m%d}',
                                         extra={'web_note': True})
    if message is None:
        return 'nothing'   # no thread to tell it in: nothing is marked as told
    # Told only once it is in the conversation.
    seen = (seen + [_key(s['url']) for s in fresh])[-watches.SEEN_KEPT:]
    SmartAccountWatch.objects.filter(pk=watch.pk).update(seen=seen, last_triggered_at=now, updated_at=now)
    notifications.safe(_push, watch.user, _HEAD[lang].format(t=watch.topic), _PUSH[lang])
    return 'told'


def _push(user, title, message):
    # Opens Confío IA, where the note is, as the Gmail notices do.
    from notifications.models import NotificationType
    from notifications.utils import create_notification
    create_notification(user=user, notification_type=NotificationType.SYSTEM, title=title, message=message,
                        data={'type': 'assistant_topic'})


def run(now=None) -> dict:
    from assistant.billing import has_plus
    now = now or timezone.now()
    out = {'checked': 0, 'told': 0, 'errors': 0}
    watches = (SmartAccountWatch.objects.filter(active=True, kind='topic',
                                                smart_account__status__in=('active', 'cancel_pending'))
               .select_related('smart_account', 'user').order_by('last_checked_at', 'id'))
    plus: dict = {}
    import time
    started = time.monotonic()
    for watch in watches:
        if out['checked'] >= PER_RUN or time.monotonic() - started > RUN_SECONDS:
            break   # the rest are still due: the next hour of their morning takes them
        try:
            if not due(watch, now):
                continue
            if watch.user_id not in plus:
                plus[watch.user_id] = has_plus(watch.user)
            if not plus[watch.user_id]:
                continue
            outcome = check(watch, now)
            if outcome != 'lost':
                out['checked'] += 1
            out['told'] += outcome == 'told'
        except Exception:  # noqa: BLE001 - one topic never blocks the rest; counted
            logger.exception('topic watch %s failed', watch.pk)
            out['errors'] += 1
    return out
