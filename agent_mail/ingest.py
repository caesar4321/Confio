"""Mail in: from Mail Manager's in/ prefix to the person's mailbox, within her quota, then what the agent does with it.

Runs every 20 seconds (tasks.poll), one run at a time. A mail is deleted from in/ only once it is kept (or refused):
a run cut short reads it again, and the digest keeps it once.
"""
import email.errors
import logging
import time
from datetime import timezone as dt_timezone

from celery.exceptions import SoftTimeLimitExceeded

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import addresses, conf, crypto, mime, store
from .models import Deleted, Leftover, Mail, Mailbox

logger = logging.getLogger(__name__)

LOCK = 'agent-mail:poll'
LOCK_SECONDS = 120
PER_RUN = 500
BUDGET_SECONDS = 60   # then it stops between mails; beat starts the next run (soft limit 100 s)
PREVIEW = 160
TRIES = 3   # a mail that fails this many runs is dropped: one bad mail must never stand before the others
TRIES_SECONDS = 24 * 3600
DELETED_DAYS = 30   # how long a mail she deleted is remembered (by digest) so a late copy never files it again
# A mail runs that died on keep going last, and is deleted only after this long: a slow S3 or database stops every
# mail in turn, and must never delete them.
STOPPING_SECONDS = 6 * 3600
DNS_BUDGET_SECONDS = 20   # DKIM lookups per run: a sender's silent DNS never holds the others back
# What reading a mail can raise because of the mail itself, in take's parsing step only (then MailFault).
MAIL_FAULTS = (ValueError, LookupError, UnicodeError, RecursionError, email.errors.MessageError)


class MailFault(Exception):
    """This mail cannot be read as a mail: its own fault, never an outage's."""


def poll():
    if not conf.configured() or not cache.add(LOCK, 1, LOCK_SECONDS):
        return 0
    done = 0
    started = time.monotonic()
    try:
        # First: codes that came before their task asked (never behind a mail that stops the run).
        _recheck()
        dns_until = time.monotonic() + DNS_BUDGET_SECONDS
        listed = store.inbound(PER_RUN)
        # Marked before it is read and cleared after: one still marked is a mail a run died on (time limit, killed
        # worker). Those go last, so none of them ever stands before the others.
        stopping = [item for item in listed if _peek(f'killed:{item[0]}')]
        for item in [item for item in listed if item not in stopping] + stopping:
            key, size = item[0], item[1]
            arrived = item[2] if len(item) > 2 else None
            if time.monotonic() - started > BUDGET_SECONDS:
                break
            if _count(f'killed:{key}') > TRIES:
                cache.add(f'agent-mail:killed-at:{key}', time.time(), TRIES_SECONDS)
                if time.time() - float(_peek(f'killed-at:{key}') or time.time()) > STOPPING_SECONDS:
                    _hold(key)
                    continue
            try:
                take(key, size, dns_until, arrived)
                done += 1
            except SoftTimeLimitExceeded:
                raise   # out of time: the rest waits for the next run; this one stays marked
            except MailFault:
                logger.warning('Agent mail cannot be read')
                if _count(f'failed:{key}') >= TRIES:
                    _drop(key, 'unreadable')
            except Exception as exc:  # noqa: BLE001 - an outage, or ours: kept, and tried again next run
                logger.warning('Agent mail not taken: %s', type(exc).__name__)
            _forget(f'killed:{key}')
    finally:
        cache.delete(LOCK)
    return done


def _count(name) -> int:
    """One more for this in/ mail. With no cache to count in: 0, so nothing is ever dropped for want of one."""
    counter = f'agent-mail:{name}'
    try:
        cache.add(counter, 0, TRIES_SECONDS)
        return int(cache.incr(counter))
    except Exception:  # noqa: BLE001
        return 0


def _recheck():
    try:
        from . import codes
        codes.recheck()
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail code recheck failed: %s', type(exc).__name__)


def _peek(name):
    try:
        return cache.get(f'agent-mail:{name}')
    except Exception:  # noqa: BLE001
        return None


def _forget(name):
    try:
        cache.delete(f'agent-mail:{name}')
    except Exception:  # noqa: BLE001
        pass


def _hold(key):
    """Never deleted for stopping runs (a slow S3 or database stops every mail in turn): set aside unread."""
    try:
        store.hold(key)
        for name in ('killed', 'killed-at', 'failed'):
            _forget(f'{name}:{key}')
        logger.warning('Agent mail set aside: it stopped every run')
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail not set aside: %s', type(exc).__name__)


def _drop(key, why):
    """Listed first, a mail that always fails would keep the ones behind it from ever being read."""
    try:
        store.delete([key])
        for name in ('killed', 'killed-at', 'failed'):
            _forget(f'{name}:{key}')
        logger.warning('Agent mail dropped: %s', why)
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail not dropped: %s', type(exc).__name__)


def take(key, size, dns_until=None, arrived=None):
    """`arrived`: when S3 got it. A mail older than the mailbox it names is not hers: sent to that name before she
    picked it (and read late: an outage, a retry), it is dropped."""
    limit = int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES'))
    if size > limit:
        store.delete([key])
        return
    raw = store.read(key, limit)
    if len(raw) > limit:
        store.delete([key])
        return
    try:
        recipients = mime.recipients(raw, conf.domain())
        # The earliest we know: S3's date is reset when a held mail goes back in/; our Received line is not.
        arrived = min([when for when in (arrived, mime.delivered_at(raw)) if when is not None], default=None)
    except MAIL_FAULTS as exc:
        raise MailFault() from exc
    if not recipients:
        logger.warning('Agent mail with no envelope recipient of ours: not filed')
    boxes = []
    for recipient in recipients:
        box = addresses.owner_of(recipient)
        if box is not None and arrived is not None and arrived < box.created_at.replace(microsecond=0):   # Date headers have whole seconds: that second is hers
            logger.warning('Agent mail older than its mailbox: not filed')
            continue
        if box is not None and box not in boxes:
            boxes.append(box)
    # Read and verified once, and only for someone's mailbox (a mail can name up to 10 of ours, or none).
    try:
        indexed = index(raw, (arrived or timezone.now()).astimezone(dt_timezone.utc), dns_until) if boxes else None
    except MAIL_FAULTS as exc:
        raise MailFault() from exc
    for box in boxes:
        kept = file(box, raw, indexed, arrived)
        if kept is not None:
            from . import react
            react.arrived(kept, raw)
    store.delete([key])   # kept, a copy, or nobody's: in/ is never a store (one she deletes stays out: Deleted)


def index(raw: bytes, received_at, dns_until=None) -> dict:
    """What the list shows. The sender's chosen name is dropped when it imitates an address or a site (text.Mail)."""
    parsed = mime.parse(raw, received_at)
    body = mime.readable_body(raw)
    return {'from': parsed.sender, 'subject': parsed.subject or '', 'preview': ' '.join(body.split())[:PREVIEW],
            **mime.dkim_check(raw, dns_until),
            'attachments': [{'index': item['index'], 'name': item['name'], 'size': item['size'], 'type': item['type']}
                            for item in mime.attachments(raw)[:20]]}


def file(box, raw: bytes, indexed=None, arrived=None):
    """The new Mail, or None (already kept, or the mailbox stopped meanwhile). Oldest mails go when it would pass the
    quota: rows in this transaction, their objects after it commits. `arrived`: when it came (a code read late
    is still as old as it is: codes.py matches it only to tasks that were waiting then)."""
    now = min(timezone.now(), arrived) if arrived is not None else timezone.now()
    digest = mime.digest(raw)
    if Mail.objects.filter(mailbox=box, digest=digest).exists() \
            or Deleted.objects.filter(mailbox=box, digest=digest).exists():
        return None   # kept already, or one she deleted coming in again
    sealed = crypto.seal(indexed or index(raw, now.astimezone(dt_timezone.utc)))
    forwarded = mime.forwarded_from_own_mail(raw, addresses.address(box))
    key = store.keep(box.pk, raw)
    quota = int(conf.get('AGENT_MAIL_QUOTA_BYTES'))
    if len(raw) > quota:
        _discard(key)   # bigger than the whole mailbox: it would push out every mail and still not fit
        logger.warning('Agent mail larger than the quota: not filed')
        return None
    gone = []
    committed = lost = False
    try:
        with transaction.atomic():
            current = Mailbox.objects.select_for_update().filter(
                pk=box.pk, status=Mailbox.Status.ACTIVE, user__isnull=False, user__deleted_at__isnull=True).first()
            if current is None:
                gone.append(key)
                return None
            mail = Mail.objects.create(mailbox=current, key=key, digest=digest, size=len(raw), received_at=now,
                                       sealed=sealed, forwarded=forwarded)
            used = current.used_bytes + len(raw)
            if used > quota:
                # Oldest first, this one included: a late copy of an old mail never pushes out newer ones.
                for old in Mail.objects.filter(mailbox=current).order_by('received_at', 'pk') \
                        .only('pk', 'key', 'size').iterator():
                    if used <= quota:
                        break
                    used -= old.size
                    gone.append(old.key)
                    lost = lost or old.pk == mail.pk
                    old.delete()
            Mailbox.objects.filter(pk=current.pk).update(used_bytes=max(used, 0))
        committed = True
    except IntegrityError:
        _discard(key)   # the same mail, kept by a run beside this one
        return None
    except BaseException:
        # No row names this copy: it must not outlive the failure (also a time limit). But a commit can succeed and
        # its answer still be lost: the copy goes only when the database says no row has it.
        if not committed and not _filed(key):
            _discard(key)
        raise
    finally:
        if gone and key in gone:
            _discard(key)
    # Committed: the evicted objects go now; a failure is kept for the sweep, never a row without its mail.
    remove([old for old in gone if old != key])
    return None if lost else mail   # lost: the oldest of all, not kept and never announced


def _filed(key) -> bool:
    """A row names this copy, or the database cannot say (then it is kept: a stray copy, never a lost mail)."""
    try:
        from django.db import connection
        if connection.in_atomic_block and connection.needs_rollback:
            return True   # inside a broken transaction (tests, callers): cannot ask
        return Mail.objects.filter(key=key).exists()
    except Exception:  # noqa: BLE001
        return True


def _discard(key):
    """A copy no row names, during cleanup: what S3 refuses is kept for the sweep, and the failure being handled
    stays the one raised. Only a time limit goes on up (one arriving here must still stop the run)."""
    try:
        store.delete([key])
    except BaseException as exc:  # noqa: BLE001
        logger.warning('Agent mail copy not deleted, kept for the sweep: %s', type(exc).__name__)
        try:
            Leftover.objects.bulk_create([Leftover(key=key)], ignore_conflicts=True)
        except Exception:  # noqa: BLE001
            logger.warning('Agent mail leftover not recorded')
        if isinstance(exc, SoftTimeLimitExceeded):
            raise


def remove(keys):
    """Objects whose rows are gone. What S3 refuses now is recorded and deleted by the sweep."""
    keys = list(keys)
    if not keys:
        return
    try:
        store.delete(keys)
    except SoftTimeLimitExceeded:
        Leftover.objects.bulk_create([Leftover(key=key) for key in keys], ignore_conflicts=True)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail objects not deleted, kept for the sweep: %s', type(exc).__name__)
        Leftover.objects.bulk_create([Leftover(key=key) for key in keys], ignore_conflicts=True)


def remove_leftovers(limit=500) -> int:
    rows = list(Leftover.objects.order_by('pk').values_list('pk', 'key')[:limit])
    if not rows:
        return 0
    try:
        store.delete([key for _pk, key in rows])
        done = [pk for pk, _key in rows]
    except Exception:  # noqa: BLE001 - one refused key must not keep the others: one at a time
        done = []
        for pk, key in rows:
            try:
                store.delete([key])
                done.append(pk)
            except Exception as exc:  # noqa: BLE001
                logger.warning('Agent mail leftover not deleted: %s', type(exc).__name__)
    Leftover.objects.filter(pk__in=done).delete()
    return len(done)


def retire(box):
    """A closed account: retired first, under the lock (so no mail is filed after), then every mail and every object
    under its prefix deleted. The address is never given to anyone else."""
    with transaction.atomic():
        current = Mailbox.objects.select_for_update().filter(pk=box.pk).first()
        if current is None:
            return
        Mailbox.objects.filter(pk=current.pk).update(status=Mailbox.Status.RETIRED, retired_at=timezone.now(),
                                                     user=None, used_bytes=0, pause_reason='')
        Mail.objects.filter(mailbox=current).delete()
    purge(current.pk)


def purge(mailbox_id):
    """Every object of a retired mailbox; marked done only when S3 said so (the sweep retries otherwise)."""
    store.delete_prefix(f'{conf.BOX_PREFIX}{int(mailbox_id)}/')
    Mailbox.objects.filter(pk=mailbox_id).update(purged_at=timezone.now())


def delete(box, mail_ids=None):
    """Hers to delete: some or all. Returns how many."""
    with transaction.atomic():
        current = Mailbox.objects.select_for_update().filter(pk=box.pk).first()
        if current is None:
            return 0
        rows = Mail.objects.filter(mailbox=current)
        if mail_ids is not None:
            rows = rows.filter(pk__in=list(mail_ids))
        found = list(rows.values_list('pk', 'key', 'size', 'digest'))
        Deleted.objects.bulk_create([Deleted(mailbox=current, digest=digest) for _pk, _key, _size, digest in found])
        Mail.objects.filter(pk__in=[pk for pk, _key, _size, _digest in found]).delete()
        Mailbox.objects.filter(pk=current.pk).update(
            used_bytes=F('used_bytes') - sum(size for _p, _k, size, _d in found))
        keys = [key for _pk, key, _size, _digest in found]
        transaction.on_commit(lambda: remove(keys))
    return len(found)
