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
    'AGENT_MAIL_QUOTA_BYTES': 100 * 1024 ** 3,
    # Refused at the door by the traffic policy as well; checked again here.
    'AGENT_MAIL_MAX_MAIL_BYTES': 25 * 1024 ** 2,
    # The build has the mailbox screen: it says so itself, as X-Confio-Mailbox: 1.
    'AGENT_MAIL_CAPABLE_HEADER': 'HTTP_X_CONFIO_MAILBOX',
    # Told in the conversation at most this many a day.
    'AGENT_MAIL_TELLS_PER_DAY': 6,
    # ── Sending (agent_mail/outbound.py, errands.py; docs/designs/agent-mailbox-send.md) ──
    # The SES configuration set whose events (bounces, complaints) reach AGENT_MAIL_EVENTS_QUEUE. Sending is on once
    # this is set: SES needs the domain identity, its DKIM records and production access first.
    'AGENT_MAIL_CONFIGURATION_SET': '',
    # The SQS queue (eu-central-2) the configuration set's SNS topic writes to; polled by agent_mail.events.
    'AGENT_MAIL_EVENTS_QUEUE': '',
    'AGENT_MAIL_SEND_ENABLED': True,
    'AGENT_MAIL_ERRAND_MAILS': 10,          # per tarea, every recipient together
    'AGENT_MAIL_ERRAND_DAYS': 14,
    'AGENT_MAIL_NUDGE_HOURS': 48,           # silence before a follow-up
    'AGENT_MAIL_NUDGES': 2,                 # follow-ups per recipient
    'AGENT_MAIL_SENDS_PER_DAY': 20,         # per person, every tarea together
    'AGENT_MAIL_NEW_RECIPIENTS_PER_DAY': 10,
    'AGENT_MAIL_OPEN_ERRANDS': 3,
    # Encoded (x1.37) it stays under MAX_MAIL_BYTES: her copy in the mailbox is read with that limit. SES takes 40 MB.
    'AGENT_MAIL_ATTACH_BYTES': 18 * 1024 ** 2,
}

INBOUND_PREFIX = 'in/'
BOX_PREFIX = 'box/'


def get(name):
    return getattr(settings, name, DEFAULTS[name])


def text(name) -> str:
    return str(get(name) or '').strip()


def size_words(size) -> str:
    """A size as the mailbox screen writes it (apps/src/assistant/mailbox/rules.ts sizeWords), without a bare ",0"."""
    size = max(0, int(size or 0))
    for unit, name in ((1024 ** 3, 'GB'), (1024 ** 2, 'MB')):
        if size >= unit:
            return f'{size / unit:.1f}'.replace('.', ',').removesuffix(',0') + f' {name}'
    return f'{round(size / 1024)} KB' if size >= 1024 else f'{size} B'


def configured() -> bool:
    return bool(get('AGENT_MAIL_ENABLED')) and all(
        text(name) for name in ('AGENT_MAIL_DOMAIN', 'AGENT_MAIL_BUCKET', 'AGENT_MAIL_KEY'))


def domain() -> str:
    return text('AGENT_MAIL_DOMAIN').lower().strip('.')


def capable(meta) -> bool:
    """This build shows the mailbox (apps/src/assistant/mailbox): it says so itself."""
    return str((meta or {}).get(get('AGENT_MAIL_CAPABLE_HEADER')) or '') == '1'


def sending() -> bool:
    """Mail may leave: the mailbox works and SES is set up (identity, DKIM, production access, the configuration
    set and its events queue)."""
    # The events queue too: without it a bounce or a complaint would never stop that address.
    return configured() and bool(get('AGENT_MAIL_SEND_ENABLED')) and bool(text('AGENT_MAIL_CONFIGURATION_SET')) \
        and bool(text('AGENT_MAIL_EVENTS_QUEUE'))
