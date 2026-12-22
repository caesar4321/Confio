"""The mailbox's own key: a leak of the wallet master key or Gmail's must not open it, nor the reverse."""
import hashlib
import hmac
import json

from cryptography.fernet import Fernet

from . import conf


def _fernet():
    key = conf.text('AGENT_MAIL_KEY')
    if not key:
        raise RuntimeError('AGENT_MAIL_KEY is not configured')
    return Fernet(key.encode())


def seal(data) -> str:
    return _fernet().encrypt(json.dumps(data, ensure_ascii=False).encode()).decode()


def unseal(blob):
    return json.loads(_fernet().decrypt(blob.encode()))


def keyed(value) -> str:
    """A value found by equality without storing it: useless to who has the database and not the key."""
    key = conf.text('AGENT_MAIL_KEY')
    if not key:
        raise RuntimeError('AGENT_MAIL_KEY is not configured')
    return hmac.new(key.encode(), b'party:' + str(value).encode(), hashlib.sha256).hexdigest()
