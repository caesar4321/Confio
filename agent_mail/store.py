"""The bucket (eu-central-2). Mail Manager writes each mail under in/; a kept mail lives under box/<mailbox>/."""
import uuid

import boto3
from botocore.config import Config

from . import conf

_client = None


def client():
    global _client
    if _client is None:
        _client = boto3.client('s3', region_name=conf.text('AGENT_MAIL_REGION') or 'eu-central-2',
                               config=Config(retries={'max_attempts': 3, 'mode': 'standard'},
                                             connect_timeout=5, read_timeout=20))
    return _client


def bucket() -> str:
    return conf.text('AGENT_MAIL_BUCKET')


def inbound(limit=500, look=5000) -> list:
    """[(key, size, arrived)] waiting under in/, oldest first by arrival (S3 lists by key, which says nothing of time): of
    the first `look` listed, so a flood cannot hide the mail a waiting task needs for long."""
    waiting = []
    paginator = client().get_paginator('list_objects_v2')
    for page in paginator.paginate(Bucket=bucket(), Prefix=conf.INBOUND_PREFIX, PaginationConfig={'MaxItems': look}):
        waiting.extend(item for item in page.get('Contents') or [] if not item['Key'].endswith('/'))
    waiting.sort(key=lambda item: item.get('LastModified') or 0)
    return [(item['Key'], int(item.get('Size') or 0), item.get('LastModified')) for item in waiting[:limit]]


def read(key, limit) -> bytes:
    body = client().get_object(Bucket=bucket(), Key=key)['Body']
    try:
        return body.read(limit + 1)
    finally:
        body.close()


def new_key(mailbox_id) -> str:
    return f'{conf.BOX_PREFIX}{int(mailbox_id)}/{uuid.uuid4().hex}.eml'


def keep(mailbox_id, raw: bytes, key=None) -> str:
    key = key or new_key(mailbox_id)
    client().put_object(Bucket=bucket(), Key=key, Body=raw, ContentType='message/rfc822')
    return key


HELD_PREFIX = 'held/'


RELEASES = 3   # times a held mail goes back to in/ (a day apart) before it is deleted


def _move(source, target):
    try:
        client().copy_object(Bucket=bucket(), Key=target, CopySource={'Bucket': bucket(), 'Key': source})
    except BaseException:
        if exists(source) and exists(target):
            delete([target])   # copied after all (its answer was lost): one copy, the source, stays
        raise
    try:
        delete([source])
    except BaseException:
        # Never two copies (a mail she deletes must not come back from the other), and never none: the target goes
        # only when S3 says the source is still there (a delete can succeed and still time out).
        if exists(source):
            delete([target])
        raise


def exists(key) -> bool:
    try:
        client().head_object(Bucket=bucket(), Key=key)
        return True
    except client().exceptions.ClientError as exc:
        if exc.response.get('Error', {}).get('Code') in ('404', 'NoSuchKey', 'NotFound'):
            return False
        raise


def hold(key):
    """An in/ mail every run stopped on, set aside unread instead of deleted (a slow outage stops every mail in
    turn). The sweep puts it back in/ a day later, RELEASES times, then deletes it."""
    _move(key, HELD_PREFIX + key.removeprefix(conf.INBOUND_PREFIX))


def releases(key) -> int:
    """How many times this mail went back in/ (its name says: ~r1, ~r2...)."""
    _stem, mark, count = key.rpartition('~r')
    return int(count) if mark and count.isdigit() else 0


def release(held_key):
    """Back to in/ for another try, its name counting the tries."""
    name = held_key.removeprefix(HELD_PREFIX)
    stem = name.rpartition('~r')[0] if releases(name) else name
    _move(held_key, f'{conf.INBOUND_PREFIX}{stem}~r{releases(name) + 1}')


def held_before(when) -> list:
    out = []
    paginator = client().get_paginator('list_objects_v2')
    for page in paginator.paginate(Bucket=bucket(), Prefix=HELD_PREFIX, PaginationConfig={'MaxItems': 5000}):
        out.extend(item['Key'] for item in page.get('Contents') or []
                   if item.get('LastModified') is not None and item['LastModified'] < when)
    return out


def delete_prefix(prefix):
    """Every object under a prefix (a retired mailbox's box/<id>/), also copies no row ever named."""
    paginator = client().get_paginator('list_objects_v2')
    for page in paginator.paginate(Bucket=bucket(), Prefix=prefix):
        delete([item['Key'] for item in page.get('Contents') or []])


def delete(keys):
    keys = [key for key in keys if key]
    for start in range(0, len(keys), 1000):
        answer = client().delete_objects(
            Bucket=bucket(), Delete={'Objects': [{'Key': key} for key in keys[start:start + 1000]], 'Quiet': True})
        # A refused key comes back in Errors, not as an exception: still there, so not done.
        if (answer or {}).get('Errors'):
            raise RuntimeError(f"S3 kept {len(answer['Errors'])} objects")
