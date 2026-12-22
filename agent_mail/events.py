"""What SES says after a mail left: a permanent bounce or a complaint stops that address for good, for everyone
(Suppressed), and its tarea tells her. A mail returned for another reason (too large, a full mailbox, SES's own
rejection) blocks nobody, but the tarea says it may not have arrived. The configuration set publishes to an SNS topic
whose SQS queue (AGENT_MAIL_EVENTS_QUEUE, eu-central-2) this polls: no public endpoint to sign and verify.

Only the SES message id, the event type and our own envelope are read. The address inside a bounce is written by the
other side's server: it could name anyone, so it never decides who is stopped.
"""
import json
import logging
from datetime import datetime, timedelta

import boto3
from botocore.config import Config
from django.db import transaction
from django.utils import timezone

from . import conf
from .models import Outgoing, Suppressed
from .outbound import lock_address, party_key

logger = logging.getLogger(__name__)

BATCHES = 5
EARLY = timedelta(minutes=15)   # an event may come before its mail is recorded: it stays in the queue this long
_client = None


class TooEarly(Exception):
    """Its mail is not recorded yet: SQS shows the event again."""


def client():
    global _client
    if _client is None:
        _client = boto3.client('sqs', region_name=conf.text('AGENT_MAIL_REGION') or 'eu-central-2',
                               config=Config(retries={'max_attempts': 2, 'mode': 'standard'}, read_timeout=25))
    return _client


def poll():
    queue = conf.text('AGENT_MAIL_EVENTS_QUEUE')
    if not queue or not conf.configured():
        return 0
    handled = 0
    for _ in range(BATCHES):
        answer = client().receive_message(QueueUrl=queue, MaxNumberOfMessages=10, WaitTimeSeconds=1)
        messages = answer.get('Messages') or []
        if not messages:
            break
        for message in messages:
            try:
                take(message.get('Body') or '')
                handled += 1
            except TooEarly:
                continue
            except (ValueError, KeyError, TypeError) as exc:
                # Not an event we can ever read: dropped (a retry would fail the same way).
                logger.warning('Agent mail event malformed: %s', type(exc).__name__)
            except Exception as exc:  # noqa: BLE001 - the database or the network: kept, SQS shows it again
                logger.warning('Agent mail event not handled, kept for a retry: %s', type(exc).__name__)
                continue
            client().delete_message(QueueUrl=queue, ReceiptHandle=message['ReceiptHandle'])
    return handled


def take(body):
    """One SNS-wrapped SES event."""
    outer = json.loads(body or '{}')
    event = json.loads(outer['Message']) if isinstance(outer.get('Message'), str) else outer
    if not isinstance(event, dict):
        raise ValueError('not an event')
    kind = str(event.get('eventType') or event.get('notificationType') or '').lower()
    mail = event.get('mail') or {}
    early = _is_early(mail)
    if kind == 'bounce':
        bounce = event.get('bounce') or {}
        if str(bounce.get('bounceType') or '') == 'Permanent':
            stop(mail.get('messageId'), mail.get('destination'), 'bounce', early)
        elif str(bounce.get('bounceSubType') or '') != 'AutoReply':   # an automatic answer did arrive
            returned(mail.get('messageId'), early)
    elif kind == 'complaint':
        stop(mail.get('messageId'), mail.get('destination'), 'complaint', early)
    elif kind == 'reject':
        returned(mail.get('messageId'), early)


def _is_early(mail) -> bool:
    try:
        return timezone.now() - datetime.fromisoformat(str(mail.get('timestamp')).replace('Z', '+00:00')) < EARLY
    except (ValueError, TypeError):
        return False


def _row(ses_id):
    return Outgoing.objects.filter(ses_id=str(ses_id or '')[:120]).first() if ses_id else None


def _wait(row, early):
    # Before after_send has run, the tarea would take the send that follows for the latest news.
    if early and (row is None or not row.recorded):
        raise TooEarly()
    if row is not None and not row.recorded:
        from . import errands
        errands.after_send(row.pk)   # late, and its tarea never learned it left: that first, then this


def stop(ses_id, destination, kind, early=False):
    """`destination`: our envelope, for a mail whose outcome we never learned (no ses_id kept)."""
    from . import errands
    row = _row(ses_id)
    parties = [row.party] if row is not None else [party_key(a) for a in destination or () if isinstance(a, str) and a]
    for party in parties:
        with transaction.atomic():
            lock_address(party)   # after a mail's last check, or seen by it (outbound._claim)
            Suppressed.objects.get_or_create(party=party, defaults={'kind': kind})
    _wait(row, early)   # the address is stopped already
    if row is not None:
        errands.bounced(row, kind)


def returned(ses_id, early=False):
    from . import errands
    row = _row(ses_id)
    _wait(row, early)
    if row is not None:
        errands.returned(row)
