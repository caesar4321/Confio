"""Funnel event emission helper.

Design:
- Fire-and-forget: failures here MUST NOT break the caller (financial paths).
- on_commit semantics: when called inside a transaction, the event is only
  inserted if the transaction commits. This prevents phantom events from
  rolled-back mutations (e.g. a failed SubmitInviteForPhone that would
  otherwise log `invite_submitted` despite no on-chain submission).
- The helper accepts a ready-made dict of fields. No ORM fetches inside the
  hot path; callers pass values they already have in scope.

Usage:
    from users.funnel import emit_event

    emit_event(
        'invite_submitted',
        user=sender_user,
        country=sender_country,
        platform=None,  # server-side event, platform unknown
        properties={'amount': str(amount), 'token': token_type},
    )

If called outside a transaction, inserts immediately. If inside, defers to
on_commit. Either way, exceptions are swallowed and logged.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Optional

from django.db import transaction
from security.geo import country_of

logger = logging.getLogger(__name__)


CREATOR_REFERRAL_CODE = 'JULIANMOONLUNA'

# Where a referral/invite click came from. The Worker takes it from the link's
# utm_source or source (anyone can type anything there) or the Referer; only
# these values are stored, anything else becomes 'other' (the given value is
# kept beside it: channel_given in a click event's properties,
# click_channel_given in a referral's attribution).
PAID_REFERRAL_CHANNELS = frozenset({'tiktok_ads', 'instagram_ads', 'facebook_ads', 'meta_ads'})
REFERRAL_CLICK_CHANNELS = frozenset({
    # Inferred by the Worker from the Referer.
    'direct', 'instagram', 'youtube', 'tiktok', 'whatsapp', 'facebook', 'x', 'google',
    # Tagged on the app's and website's own links (?source= / utm_source=).
    'send', 'receive', 'financieras', 'share', 'team', 'system', 'image', 'web',
    'twitter', 'telegram', 'email', 'sms', 'app', 'confio', 'chatgpt',
}) | PAID_REFERRAL_CHANNELS
# Other spellings of a known channel (ig: Instagram's own link-in-bio tag).
_CHANNEL_ALIASES = {'confio.lat': 'web', 'www.confio.lat': 'web', 'ig': 'instagram', 'fb': 'facebook',
                    'yt': 'youtube', 'chatgpt.com': 'chatgpt'}
# A click's Referer host, for a click whose typed source is unknown.
_REFERER_HOSTS = (('instagram.com', 'instagram'), ('youtube.com', 'youtube'), ('youtu.be', 'youtube'),
                  ('tiktok.com', 'tiktok'), ('whatsapp.com', 'whatsapp'), ('wa.me', 'whatsapp'),
                  ('facebook.com', 'facebook'), ('fb.com', 'facebook'), ('twitter.com', 'x'), ('x.com', 'x'),
                  ('t.co', 'x'))


# An app's Referer (android-app://<package>/) names its package.
_REFERER_PACKAGES = {
    'com.instagram.android': 'instagram', 'com.whatsapp': 'whatsapp', 'com.whatsapp.w4b': 'whatsapp',
    'com.facebook.katana': 'facebook', 'com.facebook.orca': 'facebook', 'com.twitter.android': 'x',
    'com.google.android.youtube': 'youtube', 'com.zhiliaoapp.musically': 'tiktok', 'com.ss.android.ugc.trill': 'tiktok',
    'com.google.android.googlequicksearchbox': 'google', 'com.google.android.gm': 'email',
}


def referer_channel(referer: Any) -> str:
    """The channel a click's Referer host (or app package) names ('' when none)."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(str(referer or '').strip())
        host = (parts.hostname or '').lower()
    except ValueError:
        return ''
    if parts.scheme.lower() == 'android-app':
        return _REFERER_PACKAGES.get(host, '')
    if not host:
        return ''
    for domain, channel in _REFERER_HOSTS:
        if host == domain or host.endswith('.' + domain):
            return channel
    labels = host.split('.')
    if len(labels) >= 2 and (labels[-2] == 'google'  # google.com, www.google.es
                             or (len(labels) >= 3 and labels[-3] == 'google' and labels[-2] in ('com', 'co'))):
        return 'google'  # google.com.ve, google.co.uk
    return ''

_TOKEN_SHAPE = re.compile(r'^[a-z0-9_]{1,32}$')


def referral_click_channel(value: Any) -> str:
    """The allowlisted channel of a referral click ('' when none was given)."""
    channel = str(value or '').strip().lower()
    if not channel:
        return ''
    channel = _CHANNEL_ALIASES.get(channel, channel)
    return channel if channel in REFERRAL_CLICK_CHANNELS else 'other'


_COUNTRY_SHAPE = re.compile(r'[A-Za-z0-9]{2}')  # ISO codes and Cloudflare's T1/XX
_CURRENCY_SHAPE = re.compile(r'[A-Za-z0-9_+.]{1,16}')


def country_code(value: Any) -> str:
    """A two-character country code, uppercased, if the whole value is one, else ''."""
    code = str(value or '').strip()
    return code.upper() if _COUNTRY_SHAPE.fullmatch(code) else ''


def plain_token(value: Any, max_len: int = 32) -> str:
    """A client-sent label (channel, source_type, platform) if it is a plain
    token (a-z, 0-9, _) once cut to max_len, else ''."""
    token = str(value or '').strip().lower()[:max_len]
    return token if _TOKEN_SHAPE.fullmatch(token) else ''


_OPAQUE_ID_SHAPE = re.compile(r'[A-Za-z0-9_.:-]+')
# Ad click ids (ttclid, fbclid, gclid) up to 256 characters; base64 characters
# allowed, since the networks don't publish theirs.
_AD_ID_SHAPE = re.compile(r'[A-Za-z0-9_.:+/=-]+')
AD_CLICK_ID_KEYS = ('ttclid', 'fbclid', 'gclid')
# An invite link's code: a username or team~<token> (the Worker's path segment).
REFERRAL_CODE_SHAPE = re.compile(r'[A-Za-z0-9_~.-]{1,64}')
# The only kinds of click a referral link makes (the Worker's source_type).
REFERRAL_SOURCE_TYPES = frozenset({'referral_link', 'send_invite'})
# The app's referral events: their properties are checked whatever source_type
# the client sends.
REFERRAL_CLIENT_EVENTS = frozenset({'whatsapp_share_tapped', 'referral_whatsapp_share_tapped',
                                    'invite_share_dismissed', 'claim_entry_viewed', 'signup_completed'})


def opaque_id(value: Any, max_len: int = 64, shape=_OPAQUE_ID_SHAPE) -> str:
    """A client-sent id (session, click, invitation) if it is letters, digits
    and _.:- only once cut to max_len, else ''."""
    text = str(value or '').strip()[:max_len]
    return text if shape.fullmatch(text) else ''


# Invitation ids: Algorand 'ph:' + 56 hex, BSC '0x' + 64 hex.
INVITATION_ID_MAX_LEN = 80
# What the app sends as invitation_id when a BSC invite's id never arrived.
LOCAL_INVITE_KEY_PREFIXES = ('bscinvite_',)


def _id_checks(*keys):
    return ([(key, INVITATION_ID_MAX_LEN if key == 'invitation_id' else 64, _OPAQUE_ID_SHAPE) for key in keys]
            + [(key, 256, _AD_ID_SHAPE) for key in AD_CLICK_ID_KEYS])


def checked_ids(data: dict, checks) -> dict:
    """data with each listed id checked (opaque_id); a failing one is dropped and
    kept under <key>_given."""
    data = dict(data)
    for key, max_len, shape in checks:
        if key in data:
            raw = str(data[key] or '')
            given = raw.strip()
            candidate = given
            if shape is _AD_ID_SHAPE and given:
                candidate = raw.replace(' ', '+').strip()  # a '+' read back as a space by a query-string parse
            if key == 'invitation_id' and given.startswith(LOCAL_INVITE_KEY_PREFIXES):
                del data[key]  # the app's own retry key (it holds the friend's number), not an invitation
                continue
            data[key] = opaque_id(candidate, max_len, shape)
            if given and not data[key]:
                del data[key]
                data[f'{key}_given'] = given[:64]
    return data


def referral_code(value: Any) -> str:
    """An invite link's code as register_referrer reads it (no '@', no chat
    *bold*/~strike~ marks around it) if it looks like a code, else ''."""
    from urllib.parse import unquote
    code = unquote(str(value or '')).strip().strip('*~ ').lstrip('@').strip('*~ ')
    return code if REFERRAL_CODE_SHAPE.fullmatch(code) else ''


def clean_referral_properties(properties: dict) -> dict:
    """A referral event's properties with the labels and ids it carries checked
    as the event's own columns are: a channel from the allowlist, ids opaque,
    the code a code; a failing value is kept under <key>_given."""
    data = checked_ids(properties, _id_checks('invitation_id', 'click_id', 'click_dedupe_key', 'session_id'))
    if 'dedupe_key' in data:
        # Still a key when it is not an id: its hash, so retries stay one event.
        given = str(data['dedupe_key'] or '').strip()
        data['dedupe_key'] = opaque_id(given, 128) or (
            'h:' + hashlib.sha256(given.encode()).hexdigest()[:32] if given else '')
    if 'currency' in data:  # a token label as the app shows it: cUSD, cUSD+, USDC
        given = str(data['currency'] or '').strip()
        data['currency'] = given if _CURRENCY_SHAPE.fullmatch(given) else ''
        if given and not data['currency']:
            del data['currency']
            data['currency_given'] = given[:64]
    for key in ('channel', 'click_channel'):
        if key in data:
            given = str(data[key] or '').strip()
            data[key] = referral_click_channel(given)
            if data[key] == 'other':
                data[_given_key(key)] = given[:64]
    if 'referral_code' in data:
        given = str(data['referral_code'] or '').strip()
        data['referral_code'] = referral_code(given)
        if given and not data['referral_code']:
            del data['referral_code']
            data['referral_code_given'] = given[:64]
    for key, max_len in _PROPERTY_LABELS:
        if key in data:
            given = str(data[key] or '').strip()
            data[key] = country_code(given) if max_len == 2 else plain_token(given, max_len)
            if given and not data[key]:
                del data[key]
                data[_given_key(key)] = given[:64]
    return data


def _given_key(key: str) -> str:
    # 'channel' and 'source_type' are also the event's columns, whose given
    # values the callers keep as channel_given / source_type_given.
    return f'property_{key}_given' if key in ('channel', 'source_type') else f'{key}_given'


# Labels a referral event's properties may carry, checked as plain tokens
# (2 = a country code). Kept, cut short, by bounded_properties' last trim.
_PROPERTY_LABELS = (('source_type', 32), ('platform', 16), ('click_platform', 16), ('attach_method', 32),
                    ('surface', 32), ('country', 2), ('click_country', 2))

# Dropped first when a click's properties are too big, so the attribution
# fields (utm_*, referral_code, channel_given) survive whole.
_BULKY_PROPERTIES = ('referer', 'user_agent', 'path')
# Kept when even that is too big: ids whole (already checked, at most 256),
# the rest cut short; given values, then labels, go if it still does not fit.
_KEY_IDS = ('referral_code', 'invitation_id', 'click_id', 'click_dedupe_key', 'dedupe_key', 'ttclid', 'fbclid', 'gclid')
_KEY_LABELS = ('utm_source', 'utm_medium', 'utm_campaign', 'channel', 'click_channel', 'currency',
               *(key for key, _ in _PROPERTY_LABELS))
MAX_PROPERTIES_BYTES = 2048


def bounded_properties(properties: dict) -> dict:
    """properties within MAX_PROPERTIES_BYTES of JSON, keeping what attribution needs."""
    import json

    def fits(value):
        return len(json.dumps(value)) <= MAX_PROPERTIES_BYTES
    try:
        if fits(properties):
            return properties
        trimmed = {key: value for key, value in properties.items() if key not in _BULKY_PROPERTIES}
        trimmed['_truncated'] = True
        if fits(trimmed):
            return trimmed
        given_keys = tuple(key for key in properties if str(key).endswith('_given'))
        present = [key for key in _KEY_IDS + _KEY_LABELS + given_keys if properties.get(key) not in (None, '')]
        kept = {key: str(properties[key]) if key in _KEY_IDS else str(properties[key])[:64] for key in present}
        for drop in (given_keys, _KEY_LABELS, _KEY_IDS):
            kept['_truncated'] = True
            if fits(kept):
                return kept
            kept = {key: value for key, value in kept.items() if key not in drop}
        return {'_truncated': True}
    except Exception:
        return {}


# What a referral's attribution passes on to the events the server writes
# from it (achievements.UserReferral, ramps first_deposit).
REFERRAL_EVENT_ATTRIBUTION_KEYS = frozenset({
    'click_id', 'session_id', 'click_channel', 'click_platform', 'click_country', 'source_type',
    'invitation_id', 'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term',
    *AD_CLICK_ID_KEYS, 'signup_ip_address', 'signup_user_agent',
    'click_channel_given', 'source_type_given', 'click_id_given', 'session_id_given', 'invitation_id_given',
    *(f'{key}_given' for key in AD_CLICK_ID_KEYS),
})


def clean_click_attribution(meta: dict) -> dict:
    """A referral's click attribution (_normalize_attribution_data's click_*
    keys) with its labels checked: an unknown channel becomes 'other' and an
    unknown source_type is dropped, each keeping the given value under
    <key>_given; platform, country and attach_method must be plain tokens,
    ids opaque ids."""
    data = dict(meta)
    if 'click_channel' in data:
        given = str(data['click_channel'] or '').strip()
        data['click_channel'] = referral_click_channel(given)
        if data['click_channel'] == 'other':
            data['click_channel_given'] = given[:64]
    if 'source_type' in data:
        given = str(data['source_type'] or '').strip()
        data['source_type'] = given.lower() if given.lower() in REFERRAL_SOURCE_TYPES else ''
        if given and not data['source_type']:
            data['source_type_given'] = given[:64]
    if 'click_platform' in data:
        data['click_platform'] = plain_token(data['click_platform'], 16)
    if 'attach_method' in data:  # the app's own word for how it attached ('deferred_link')
        data['attach_method'] = plain_token(data['attach_method'])
    if 'click_country' in data:
        data['click_country'] = country_code(data['click_country'])
    data = checked_ids(data, _id_checks('session_id', 'click_id', 'invitation_id'))
    return {key: value for key, value in data.items() if value not in ('', None)}


def is_paid_referral_properties(properties: Optional[dict] = None) -> bool:
    """Return True when referral metadata represents paid acquisition."""
    props = properties or {}
    utm_medium = str(props.get('utm_medium') or '').strip().lower()
    utm_source = str(props.get('utm_source') or '').strip().lower()
    channel = str(props.get('channel') or props.get('click_channel') or '').strip().lower()

    if utm_medium in {'paid', 'cpc', 'ppc', 'paid_social'}:
        return True
    if utm_source in {'tiktok_ads', 'instagram_ads', 'facebook_ads', 'meta_ads'}:
        return True
    if channel in PAID_REFERRAL_CHANNELS:
        return True
    return False


def derive_rollup_cohort(event_name: str, source_type: str, properties: Optional[dict] = None) -> str:
    """Return the durable low-cardinality cohort for funnel rollups."""
    source = (source_type or '').lower()
    props = properties or {}

    if source == 'send_invite':
        return 'send_invite'

    if source == 'referral_link':
        if is_paid_referral_properties(props):
            return 'paid_ads'
        referral_code = str(props.get('referral_code') or '').strip().upper()
        if referral_code == CREATOR_REFERRAL_CODE:
            return 'creator_julianmoonluna'
        if referral_code:
            return 'user_driven'
        return 'unknown'

    if source:
        return source[:32]

    return 'unknown'


def emit_once(
    event_name: str,
    *,
    user: Optional[Any] = None,
    session_id: str = '',
    country: str = '',
    ip_country: str = '',
    platform: str = '',
    source_type: str = '',
    channel: str = '',
    properties: Optional[dict] = None,
    dedupe_key: str = '',
) -> None:
    """Emit an analytics event once per dedupe key.

    Used for server-side funnel milestones that can be retried by the app
    after signup, such as referral attachment.
    """
    props = properties or {}
    key = (dedupe_key or '').strip()
    if not key:
        emit_event(
            event_name,
            user=user,
            session_id=session_id,
            country=country,
            ip_country=ip_country,
            platform=platform,
            source_type=source_type,
            channel=channel,
            properties=props,
        )
        return

    user_id = getattr(user, 'id', None) if user is not None else None

    def _insert_once():
        try:
            from users.models_analytics import FunnelEvent
            exists = FunnelEvent.objects.filter(
                event_name=(event_name or '')[:64],
                user_id=user_id,
                source_type=(source_type or '').lower()[:32],
                properties__dedupe_key=key[:128],
            ).exists()
            if exists:
                return
            FunnelEvent.objects.create(
                event_name=(event_name or '')[:64],
                user_id=user_id,
                session_id=(session_id or '')[:64],
                country=(country or '').upper()[:2],
                ip_country=(ip_country or '').upper()[:2],
                platform=(platform or '').lower()[:16],
                source_type=(source_type or '').lower()[:32],
                channel=(channel or '').lower()[:32],
                properties={**props, 'dedupe_key': key[:128]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning('[funnel] emit_once(%s) failed: %s', event_name, exc)

    try:
        conn = transaction.get_connection()
        if conn.in_atomic_block:
            transaction.on_commit(_insert_once)
        else:
            _insert_once()
    except Exception as exc:  # noqa: BLE001
        logger.warning('[funnel] emit_once(%s) dispatch failed: %s', event_name, exc)


def emit_referral_signup_step(
    event_name: str,
    *,
    user: Any,
    referrer_identifier: str,
    source_type: str = 'referral_link',
    channel: str = 'app',
    session_id: str = '',
    properties: Optional[dict] = None,
) -> None:
    """Emit an idempotent referral signup/attach milestone."""
    identifier = (referrer_identifier or '').lstrip('@').strip().upper()
    if not identifier:
        return
    emit_once(
        event_name,
        user=user,
        session_id=session_id,
        country=country_of(user) or '',
        source_type=source_type,
        channel=channel,
        properties={
            **(properties or {}),
            'referral_code': identifier,
        },
        dedupe_key=f'{event_name}:{source_type}:{identifier}',
    )


def emit_event(
    event_name: str,
    *,
    user: Optional[Any] = None,
    session_id: str = '',
    country: str = '',
    ip_country: str = '',
    platform: str = '',
    source_type: str = '',
    channel: str = '',
    properties: Optional[dict] = None,
) -> None:
    """Emit a funnel event. Safe to call from any context.

    Never raises. Defers to on_commit when inside an atomic block.
    """

    # Snapshot values now so a later fetch doesn't fail (e.g. user gc'd
    # before the on_commit fires — unlikely but cheap to guard).
    user_id = getattr(user, 'id', None) if user is not None else None
    payload = {
        'event_name': (event_name or '')[:64],
        'user_id': user_id,
        'session_id': (session_id or '')[:64],
        'country': (country or '').upper()[:2],
        # Estimated request country, never the IP itself.
        'ip_country': (ip_country or '').upper()[:2],
        'platform': (platform or '').lower()[:16],
        'source_type': (source_type or '').lower()[:32],
        'channel': (channel or '').lower()[:32],
        'properties': properties or {},
    }

    def _insert():
        try:
            # Late import to avoid circulars during app boot.
            from users.models_analytics import FunnelEvent
            FunnelEvent.objects.create(**payload)
        except Exception as exc:  # noqa: BLE001 — never let analytics break callers
            logger.warning('[funnel] emit_event(%s) failed: %s', event_name, exc)

    try:
        conn = transaction.get_connection()
        if conn.in_atomic_block:
            transaction.on_commit(_insert)
        else:
            _insert()
    except Exception as exc:  # noqa: BLE001
        logger.warning('[funnel] emit_event(%s) dispatch failed: %s', event_name, exc)
