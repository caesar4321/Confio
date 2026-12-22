"""Mailboxes of people who left: a closed account's mail is deleted and its address retired for ever (never given to
anyone else). A banned or deactivated person's mailbox is paused: mail to it is refused, nothing is deleted."""
import logging

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from . import conf, ingest, store
from .models import Mailbox

logger = logging.getLogger(__name__)


def _banned_ids():
    from security.models import UserBan
    now = timezone.now()
    return UserBan.objects.filter(deleted_at__isnull=True).exclude(
        ban_type='temporary', expires_at__lt=now).values('user_id')


def sweep():
    try:
        from .models import Deleted
        ingest.delete_rows(Deleted.objects.filter(created_at__lt=timezone.now() - timedelta(days=ingest.DELETED_DAYS)))
    except Exception as exc:  # noqa: BLE001 - the next sweep tries again
        logger.warning('Agent mail deleted digests not pruned: %s', type(exc).__name__)
    closed = Mailbox.objects.exclude(status=Mailbox.Status.RETIRED).filter(
        Q(user__isnull=True) | Q(user__deleted_at__isnull=False))
    for box in closed[:100]:
        try:
            ingest.retire(box)
        except Exception as exc:  # noqa: BLE001 - the next sweep tries again
            logger.warning('Agent mailbox not retired: %s', type(exc).__name__)
    # Retired, but S3 failed while its objects were deleted: again until it says done.
    for mailbox_id in Mailbox.objects.filter(status=Mailbox.Status.RETIRED, purged_at__isnull=True) \
            .values_list('pk', flat=True)[:100]:
        try:
            ingest.purge(mailbox_id)
        except Exception as exc:  # noqa: BLE001 - the next sweep tries again
            logger.warning('Agent mailbox not purged: %s', type(exc).__name__)
    # Once more for a day: a worker that was copying a mail when it closed may have left its object after the purge.
    for mailbox_id in Mailbox.objects.filter(status=Mailbox.Status.RETIRED, purged_at__gt=timezone.now() - timedelta(days=1)) \
            .values_list('pk', flat=True)[:500]:
        try:
            store.delete_prefix(f'{conf.BOX_PREFIX}{int(mailbox_id)}/')
        except Exception as exc:  # noqa: BLE001 - the next sweep tries again
            logger.warning('Agent mailbox not cleaned again: %s', type(exc).__name__)
    try:
        # Held a day: back in/ for another try (the outage that stopped it may be over), then deleted.
        for key in store.held_before(timezone.now() - timedelta(days=1))[:500]:
            if store.releases(key) < store.RELEASES:
                store.release(key)
            else:
                store.delete([key])
                logger.warning('Agent mail deleted unread after %s tries', store.RELEASES)
    except Exception as exc:  # noqa: BLE001 - the next sweep tries again
        logger.warning('Agent mail held mail not handled: %s', type(exc).__name__)
    try:
        ingest.remove_all_leftovers()
    except Exception as exc:  # noqa: BLE001 - the next sweep tries again
        logger.warning('Agent mail leftovers not deleted: %s', type(exc).__name__)
    away = Q(user__is_active=False) | Q(user_id__in=_banned_ids())
    Mailbox.objects.filter(status=Mailbox.Status.ACTIVE).filter(away).update(
        status=Mailbox.Status.PAUSED, pause_reason='account')
    Mailbox.objects.filter(status=Mailbox.Status.PAUSED, pause_reason='account', user__deleted_at__isnull=True) \
        .exclude(away).update(status=Mailbox.Status.ACTIVE, pause_reason='')
