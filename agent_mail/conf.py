"""Settings of the agent mailbox, read lazily so tests can override them.

Live for everyone once configured (no tester list): AGENT_MAIL_ENABLED is the kill switch, and nothing is received
or shown until the domain, the bucket and the key are set.
"""
from django.conf import settings

DEFAULTS = {
    'AGENT_MAIL_ENABLED': True,
    # Its own subdomain: its reputation never drags confio.lat's login and support mail.
    'AGENT_MAIL_DOMAIN': '',
    # Where Mail Manager writes each mail (prefix INBOUND_PREFIX) and where kept mail lives (box/). eu-central-2 only.
    'AGENT_MAIL_BUCKET': '',
    'AGENT_MAIL_REGION': 'eu-central-2',
    # A Fernet key of its own: the wallet master key or Gmail's never open it, nor the reverse.
    'AGENT_MAIL_KEY': '',
    # Per person. When a new mail would pass it, the oldest mails go first (founder 2026-12-20).
    'AGENT_MAIL_QUOTA_BYTES': 1024 ** 3,
    # Refused at the door by the traffic policy as well; checked again here.
    'AGENT_MAIL_MAX_MAIL_BYTES': 25 * 1024 ** 2,
    # The build has the mailbox screen: it says so itself, as X-Confio-Mailbox: 1.
    'AGENT_MAIL_CAPABLE_HEADER': 'HTTP_X_CONFIO_MAILBOX',
    # Told in the conversation at most this many a day.
    'AGENT_MAIL_TELLS_PER_DAY': 6,
}

INBOUND_PREFIX = 'in/'
BOX_PREFIX = 'box/'


def get(name):
    return getattr(settings, name, DEFAULTS[name])


def text(name) -> str:
    return str(get(name) or '').strip()


def configured() -> bool:
    return bool(get('AGENT_MAIL_ENABLED')) and all(
        text(name) for name in ('AGENT_MAIL_DOMAIN', 'AGENT_MAIL_BUCKET', 'AGENT_MAIL_KEY'))


def domain() -> str:
    return text('AGENT_MAIL_DOMAIN').lower().strip('.')


def capable(meta) -> bool:
    """This build shows the mailbox (apps/src/assistant/mailbox): it says so itself."""
    return str((meta or {}).get(get('AGENT_MAIL_CAPABLE_HEADER')) or '') == '1'
