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
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Optional

from django.db import transaction
from security.geo import country_of

logger = logging.getLogger(__name__)


# Referral codes Confío itself drives (the founder, UGC creators, official
# brand accounts) live in users.TrackedReferralAccount, managed in the admin.
# Each has its own funnel cohort so the brand's own acquisition never counts
# as user-driven (peer) referrals.
_TRACKED_CACHE_SECONDS = 60
# A relabel waits until every process's cached list has expired.
TRACKED_RELABEL_DELAY_SECONDS = _TRACKED_CACHE_SECONDS + 60
_tracked_cache: dict = {'at': 0.0, 'accounts': None}
# Kept for one release: processes still running the previous code import it.
# TODO: remove with the first release after the tracked-referral-accounts deploy (2026-12).
CREATOR_REFERRAL_CODE = 'JULIANMOONLUNA'
# Hosts' clocks may differ by a little: an end date this close ahead is an
# ordinary end date, not a raw-written future one.
CLOCK_SKEW = timedelta(minutes=5)

# 'Never tracked' spans start here (before any referral or event).
START_OF_TIME = datetime(2000, 1, 1, tzinfo=dt_timezone.utc)


def _code(value) -> str:
    return str(value or '').strip().lstrip('@').strip().upper()


# The shared rule, for other apps: surrounding spaces and leading '@'s don't count.
normalize_referral_code = _code


def code_iregex(code: str) -> str:
    """A Postgres iregex matching what _code reads as this code: surrounding
    spaces and leading '@'s don't count (ASCII, as usernames are: validators
    allow [A-Za-z0-9_]); code_iregex('') matches a value with no code.
    [[:space:]\\x1c-\\x1f] is what str.strip() drops in ASCII. Outside
    ASCII (ñ, a non-breaking space) case and spaces follow the database's
    collation, not Python's."""
    space = r'[[:space:]\x1c-\x1f]*'
    return '^' + space + '@*' + space + re.escape(code) + space + '$'


def referral_attribution(referrer_identifier, attribution_data):
    """(data, code) of a UserReferral: its attribution_data as a dict ({}
    for a legacy non-dict value) and its referral code: the referrer's
    identifier first, else the data's code (top level, then 'properties').
    The one rule for UserReferral._derive_cohort and the funnel."""
    data = attribution_data if isinstance(attribution_data, dict) else {}
    nested = data.get('properties') if isinstance(data.get('properties'), dict) else {}
    code = _code(referrer_identifier) or _code(data.get('referral_code')) or _code(nested.get('referral_code'))
    return data, code


def parse_period_moment(value) -> datetime:
    """An aware datetime from an ISO timestamp ('Z' accepted)."""
    moment = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise ValueError('no timezone')
    return moment


_reported_rows = set()

# Labels the rules give themselves: never a tracked account's.
BUILTIN_COHORTS = frozenset({'paid_ads', 'user_driven', 'unknown', 'organic', 'send_invite'})


def _report_once(key, message, *args):
    """Log a broken tracked row once per process (the list is re-read every minute)."""
    if key not in _reported_rows:
        _reported_rows.add(key)
        logger.error(message, *args)


class TrackedAccounts:
    """Tracked referral accounts (users.TrackedReferralAccount) as read once:
    by user id, and by referral code (the user's current username).

    Accepted limit: a click carries only a code, so clicks on links a
    former holder of the same name shared count for the tracked account
    (their signups, matched by user, stay user-driven), like the rename case."""

    def __init__(self, rows=()):
        # rows: (user_id, username, user_deleted_at, cohort, is_active, deactivated_at, inactive_periods)
        from django.utils.timezone import now as timezone_now

        self.by_user = {}
        self.by_code = {}
        self.by_cohort = {}
        self.unreadable = set()  # cohorts of rows not tracked because their periods can't be read
        for user_id, username, user_deleted_at, cohort, is_active, deactivated_at, periods in rows:
            if not cohort or cohort in BUILTIN_COHORTS:
                # A raw write gave it a built-in (or no) label: it would count twice.
                _report_once(('builtin', user_id), 'tracked referral account of user %s labelled %r is ignored',
                             user_id, cohort)
                continue
            try:
                inactive = [(parse_period_moment(start), parse_period_moment(end)) for start, end in (periods or [])]
            except (TypeError, ValueError):
                # A bad value written outside the admin: this account isn't
                # tracked (rather than stopping every funnel's rollup).
                _report_once(('periods', cohort), 'tracked referral account %s has unreadable inactive_periods', cohort)
                inactive = [(START_OF_TIME, None)]
                self.unreadable.add(cohort)
            if deactivated_at is not None and is_active:
                # Ticked on by a raw update that left the date: active is what the row says.
                _report_once(('stale-date', cohort), 'tracked referral account %s is active with an end date', cohort)
            elif deactivated_at is not None and deactivated_at > timezone_now() + CLOCK_SKEW:
                # Inactive with a future end date (a raw write; the admin refuses
                # one): inactive is what the row says, so not tracked at all.
                _report_once(('future-date', cohort), 'tracked referral account %s is inactive with a future end date', cohort)
                inactive.append((START_OF_TIME, None))
            elif deactivated_at is not None:
                inactive.append((deactivated_at, None))
            elif not is_active:
                # Unticked without an end date (a queryset update): not
                # tracked at all rather than tracked forever.
                _report_once(('dateless', cohort), 'tracked referral account %s is inactive with no end date', cohort)
                inactive = [(START_OF_TIME, None)]
            self.by_user[user_id] = (cohort, inactive)
            self.by_cohort[cohort] = inactive
            # A deleted user's name can be taken again (in another case): its
            # clicks are not the account's.
            if user_deleted_at is None and _code(username):
                self.by_code[_code(username)] = (cohort, inactive)

    def cohorts(self) -> set:
        return {cohort for cohort, _ in self.by_user.values()}

    def tracked_at(self, cohort: str, at) -> bool:
        """Whether this cohort's account was tracked at that moment."""
        inactive = self.by_cohort.get(cohort)
        if inactive is None or at is None:
            return False
        return not any(start <= at and (end is None or at < end) for start, end in inactive)

    def code_reaches(self, code: str, cohort: str) -> bool:
        """Whether a referral with this code (and no known referrer) can still
        be matched to this cohort's account by name."""
        entry = self.by_code.get(_code(code))
        return bool(entry) and entry[0] == cohort

    def cohort_for(self, code: str = '', user_id=None, at=None) -> str:
        """The account's cohort for a referrer at a moment (default now): by
        user when the referrer is known (a known referrer that isn't tracked
        is never matched by name), else by code; '' if not tracked or
        inactive at that moment."""
        from django.utils import timezone

        entry = self.by_user.get(user_id) if user_id else self.by_code.get(_code(code))
        if not entry:
            return ''
        cohort, inactive = entry
        at = at or timezone.now()
        if any(start <= at and (end is None or at < end) for start, end in inactive):
            return ''
        return cohort


def keep_name_matched_label(derived: str, stored: str, referrer_user_id, code: str,
                            accounts: 'TrackedAccounts', at=None) -> str:
    """A referral matched by name (no known referrer) to a tracked account
    keeps that label once the name no longer leads there (the user renamed
    after the partnership, or was deleted), if the account was tracked when
    the referral was made (at). Paid ads still win. Used by UserReferral and
    the funnel alike."""
    if (derived and derived != stored and derived != 'paid_ads' and not referrer_user_id
            and stored in accounts.cohorts() and not accounts.code_reaches(code, stored)
            and accounts.tracked_at(stored, at)):
        return stored
    return derived


def tracked_referral_accounts() -> TrackedAccounts:
    """Every tracked account (founder, UGC creators, official accounts).
    Cached per process for a minute; saving an account clears this
    process's copy. Raises if the list can't be read: nothing may file an
    event under a partial list (UserReferral leaves its cohort as it was).
    """
    import time

    now = time.monotonic()
    cached = _tracked_cache['accounts']
    if cached is not None and now - _tracked_cache['at'] < _TRACKED_CACHE_SECONDS:
        return cached
    from users.models_analytics import TrackedReferralAccount

    # A savepoint: a failed read must not abort the caller's transaction
    # (UserReferral.save runs inside the referral mutation's atomic block).
    with transaction.atomic():
        accounts = TrackedAccounts(
            TrackedReferralAccount.objects.values_list(
                'user_id', 'user__username', 'user__deleted_at', 'cohort', 'is_active', 'deactivated_at',
                'inactive_periods')
        )
    _tracked_cache.update(at=now, accounts=accounts)
    return accounts


def clear_tracked_referral_cache(*args, reset_reports=True, **kwargs) -> None:
    """Drop this process's copy of the list (reset_reports: also report
    broken rows again, after the list was edited)."""
    _tracked_cache.update(at=0.0, accounts=None)
    if reset_reports:
        _reported_rows.clear()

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
    *bold*/~strike~ marks around it) if it looks like a code, else ''.

    Not the matching rule: referrals and funnel rows are matched to accounts
    with normalize_referral_code / referral_attribution."""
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
    props = properties if isinstance(properties, dict) else {}  # a legacy non-dict value counts as empty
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


def derive_rollup_cohort(
    event_name: str,
    source_type: str,
    properties: Optional[dict] = None,
    at=None,
    accounts: Optional[TrackedAccounts] = None,
    referrer_user_id=None,
) -> str:
    """Return the durable low-cardinality cohort for funnel rollups.

    at: when the event (or referral) happened, default now, for tracked
    accounts that were deactivated; accounts: a tracked_referral_accounts()
    result to reuse; referrer_user_id: the referrer when known (a tracked
    account matches by user even after a rename).
    """
    source = (source_type or '').lower()
    props = properties if isinstance(properties, dict) else {}  # a legacy non-dict value counts as empty

    if source == 'send_invite':
        return 'send_invite'

    if source == 'referral_link':
        if is_paid_referral_properties(props):
            return 'paid_ads'
        referral_code = _code(props.get('referral_code'))
        if referral_code or referrer_user_id:
            accounts = tracked_referral_accounts() if accounts is None else accounts
            cohort = accounts.cohort_for(referral_code, referrer_user_id, at)
            if cohort:
                return cohort
        if referral_code:
            return 'user_driven'
        return 'unknown'

    if source:
        return source[:32]

    return 'unknown'


# Referral-link events about the referred user (their user_id is the referred
# user), and the sharer's own events (their user_id is the signed-in sharer:
# they match by that user, so a code typed into the event can't move them).
REFERRED_USER_EVENTS = frozenset({'referral_attached', 'signup_completed', 'first_deposit'})
SHARER_EVENTS = frozenset({'referral_whatsapp_share_tapped', 'whatsapp_share_tapped', 'invite_share_dismissed'})


def classify_funnel_events(rows, accounts: Optional[TrackedAccounts] = None) -> list:
    """The cohort of each raw FunnelEvent row (dicts with event_name,
    source_type, channel, properties, user_id, created_at), in order: the one
    rule both the nightly rollup and the dashboard's not-yet-rolled-up days use.

    The row's channel column counts like a 'channel' property (the link
    Worker stores ?source=tiktok_ads there, not in properties), so paid
    links stay paid. A referred user's attach, signup and first_deposit rows
    all take one cohort, from their live UserReferral as of when it was made
    (paid ads first, then a tracked account, matched by the referrer user
    when known, so a name someone else held then is not the tracked
    account's): the three always land in the same row. A
    sharer's own rows (share taps) go by the signed-in sharer alone. Every
    other row (clicks) goes by its own code and channel.
    """
    from achievements.models import UserReferral

    if accounts is None:
        # Only referral rows need the list: other funnels roll up without it.
        if not any(row.get('source_type') == 'referral_link' for row in rows):
            return [derive_rollup_cohort(row.get('event_name') or '', row.get('source_type') or '',
                                         row.get('properties') or {}, accounts=TrackedAccounts())
                    for row in rows]
        accounts = tracked_referral_accounts()
    tracked_cohorts = accounts.cohorts()
    referred_user_ids = {
        row.get('user_id') for row in rows
        if row.get('source_type') == 'referral_link'
        and row.get('event_name') in REFERRED_USER_EVENTS
        and row.get('user_id')
    }
    # One cohort per referred user, from their live referral (paid, then
    # tracked, then the first one), for all their rows: attach, signup and
    # deposit always land in the same row.
    referred_cohorts = {}
    withdrawn = set()  # only inactive or deleted referrals: their rows count as unknown
    if referred_user_ids:
        for referral in UserReferral.all_objects.filter(
            referred_user_id__in=referred_user_ids,
        ).order_by('created_at').values(
            'referred_user_id', 'referrer_user_id', 'referrer_identifier', 'attribution_data', 'created_at',
            'status', 'deleted_at', 'cohort',
        ):
            user_id = referral['referred_user_id']
            if referral['status'] == 'inactive' or referral['deleted_at'] is not None:
                withdrawn.add(user_id)
                continue
            data, code = referral_attribution(referral['referrer_identifier'], referral.get('attribution_data'))
            cohort = derive_rollup_cohort(
                event_name='first_deposit',
                # In the referral-link funnel, as its attach row is (paid first).
                source_type='referral_link',
                properties={**data, 'referral_code': code},
                at=referral['created_at'],
                accounts=accounts,
                referrer_user_id=referral['referrer_user_id'],
            )
            cohort = keep_name_matched_label(cohort, referral['cohort'], referral['referrer_user_id'], code, accounts,
                                             at=referral['created_at'])
            # Prefer paid, then tracked-account attribution if inconsistent historical rows exist.
            if (
                user_id not in referred_cohorts
                or cohort == 'paid_ads'
                or (cohort in tracked_cohorts and referred_cohorts[user_id] != 'paid_ads')
            ):
                referred_cohorts[user_id] = cohort
        withdrawn -= set(referred_cohorts)

    cohorts = []
    for row in rows:
        if row.get('source_type') == 'referral_link' and row.get('event_name') in REFERRED_USER_EVENTS:
            user_id = row.get('user_id')
            if user_id in referred_cohorts:
                cohorts.append(referred_cohorts[user_id])
                continue
            if user_id in withdrawn:
                cohorts.append('unknown')
                continue
            # No referral (yet, or its user was deleted): all three by the
            # row's own code (a deposit row is stamped with its referral's).
        if row.get('event_name') in SHARER_EVENTS and row.get('source_type') == 'referral_link':
            # The signed-in sharer's own row: who shared decides, not a code or
            # channel the client typed (a share tap is no ad click). Sharing
            # needs a signed-in user: an anonymous one is not a real share.
            if not row.get('user_id'):
                cohorts.append('unknown')
            else:
                cohorts.append(accounts.cohort_for(user_id=row['user_id'], at=row.get('created_at'))
                               or 'user_driven')
            continue
        props = row.get('properties')
        props = props if isinstance(props, dict) else {}  # a legacy non-dict value counts as empty
        if row.get('channel') and not (props.get('channel') or props.get('click_channel')):
            props = {**props, 'channel': row['channel']}
        elif row.get('source_type') == 'referral_link' and (
                str(row.get('channel') or '').strip().lower() in PAID_REFERRAL_CHANNELS):
            cohorts.append('paid_ads')  # a paid link's column wins over a property channel
            continue
        cohorts.append(derive_rollup_cohort(
            row.get('event_name') or '', row.get('source_type') or '', props,
            at=row.get('created_at'), accounts=accounts,
        ))
    return cohorts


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
    identifier = _code(referrer_identifier)
    if not identifier:
        return
    # The dedupe key is spelled as the backfill builds it (from the stored
    # identifier), so the two never write the same milestone twice.
    key_code = str(referrer_identifier or '').lstrip('@').strip().upper() or identifier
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
        dedupe_key=f'{event_name}:{source_type}:{key_code}',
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
