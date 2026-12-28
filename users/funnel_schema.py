"""GraphQL mutation for client-originated funnel events.

Allowed event names are whitelisted — clients can only emit events we've
declared as safe to accept from untrusted input. Server-emitted events
(invite_submitted, invite_claimed, first_deposit) MUST NOT be in this list
so they cannot be forged from the client.
"""

from __future__ import annotations

import logging
import json
import ipaddress
import re

import graphene
from security.geo import country_of

logger = logging.getLogger(__name__)


# Client-emittable events. Keep this tight.
CLIENT_EMITTABLE_EVENTS = frozenset({
    'whatsapp_share_tapped',
    'referral_whatsapp_share_tapped',
    'invite_share_dismissed',
    'claim_entry_viewed',
    'signup_completed',
    'financiera_whatsapp_tapped',
    'receive_rail_interest',
    'local_rail_interest',
    'local_rail_blocked_interest',
    # "Tu mes" month summary + category chips (design R15)
    'tu_mes_opened',
    'hero_cashflow_tapped',
    'category_chip_shown',
    'category_chip_answered',
    'category_chip_skipped',
    'category_chip_dismissed',
    # Paid-offer probes (Confío IA+, Cuenta inteligente); `stage` in properties.
    # Kept for history; the paid Cuenta inteligente funnel is the event below.
    'paid_offer_interest',
    # Paid Cuenta inteligente funnel (spec 7.9); `stage` and `plan` in properties.
    'smart_account_funnel',
    # Which doors of Inicio people use, five tabs vs the conversation home
    # (docs/designs/ai-assistant-first-redesign.md 9); slugs only, see below.
    'home_nav_tapped',
    'fio_community',
    # Where a verification attempt ended inside Didit's SDK; `outcome` only.
    'verification_sdk_result',
    # Linking WhatsApp: what the screen saw (`stage` only). The steps that matter
    # (code asked, linked, cancelled, expired) are written by whatsapp_link/service.py.
    'whatsapp_link_funnel',
})

WHATSAPP_LINK_CLIENT_STAGES = frozenset({'start_tapped', 'returned', 'code_visible', 'sheet_opened', 'code_copied', 'whatsapp_opened', 'open_failed', 'code_rotated', 'retry_timeout'})

VERIFICATION_SDK_OUTCOMES = frozenset({'launched', 'completed', 'cancelled', 'failed', 'not_launched'})

# home_nav_tapped keeps three short slugs and nothing else a client sends.
HOME_NAV_SURFACES = frozenset({'tabs', 'home', 'header', 'drawer', 'composer', 'floating'})
_HOME_NAV_TARGET = re.compile(r'^[a-z][a-z0-9_]{0,23}$')

# smart_account_funnel stages a client may emit. Everything the chain proves
# (subscribed, first_deposit, rule_created, beneficiary_set, cancelled) is
# written by the server from the event it reconciled, never on a client's word.
SMART_ACCOUNT_CLIENT_STAGES = frozenset({'subscribe_opened', 'subscribe_signed'})


def _cached_ip_country(meta):
    """Best-effort country enrichment; analytics must not make network calls."""
    from security.geo import normalize_country
    from security.models import IPAddress
    from security.request_utils import extract_client_ip_from_meta

    meta = meta or {}
    country = normalize_country(meta.get('HTTP_CF_IPCOUNTRY'))
    if country:
        return country
    client_ip = extract_client_ip_from_meta(meta)
    if not client_ip:
        return ''
    try:
        if not ipaddress.ip_address(client_ip).is_global:
            return ''
    except ValueError:
        return ''
    country = IPAddress.objects.filter(ip_address=client_ip).values_list(
        'country_code', flat=True).first()
    return normalize_country(country) or ''


def _client_paid_offer_stage(properties):
    stage = properties.get('stage')
    if stage == 'door_shown':
        return properties.get('door') in ('billeteras', 'assistant_header')
    return stage in ('detail_opened', 'solo_miraba')


class TrackFunnelEvent(graphene.Mutation):
    """Record a client-originated funnel event.

    Safe for unauthenticated callers (session_id carries pre-signup identity).
    Returns success even on validation failure so analytics never breaks UX;
    the `recorded` flag tells the client whether the event was actually
    persisted.
    """

    class Arguments:
        event_name = graphene.String(required=True)
        session_id = graphene.String(required=False)
        platform = graphene.String(required=False)
        country = graphene.String(required=False)
        source_type = graphene.String(required=False)
        channel = graphene.String(required=False)
        properties = graphene.JSONString(required=False)

    success = graphene.Boolean()
    recorded = graphene.Boolean()

    @classmethod
    def mutate(
        cls,
        root,
        info,
        event_name: str,
        session_id: str = '',
        platform: str = '',
        country: str = '',
        source_type: str = '',
        channel: str = '',
        properties=None,
    ):
        # Reject unknown events silently — success=True, recorded=False.
        # Keeps analytics reliable: we never want a legitimate mutation
        # failure to bubble to the user because of a typo in an event name.
        if event_name not in CLIENT_EMITTABLE_EVENTS:
            logger.info('[funnel] rejected client event %r', event_name)
            return cls(success=True, recorded=False)

        # Bound property payload size to avoid abuse.
        if isinstance(properties, str):
            try:
                properties = json.loads(properties)
            except Exception:
                properties = {}

        from users.funnel import REFERRAL_CLIENT_EVENTS, REFERRAL_SOURCE_TYPES, plain_token
        # Referral events are bounded after their check, keeping their ids (bounded_properties).
        is_referral = plain_token(source_type) in REFERRAL_SOURCE_TYPES or event_name in REFERRAL_CLIENT_EVENTS
        if isinstance(properties, dict):
            try:
                if not is_referral and len(json.dumps(properties)) > 2048:
                    properties = {'_truncated': True}
            except Exception:
                properties = {}
        elif properties is None:
            properties = {}
        else:
            properties = {}

        if event_name == 'paid_offer_interest' and not _client_paid_offer_stage(properties):
            # Joins, answers and chip impressions are written by the server
            # (with the waitlist row as the authority); a client can't add them.
            logger.info('[funnel] rejected client paid_offer_interest stage %r', properties.get('stage'))
            return cls(success=True, recorded=False)

        if event_name == 'smart_account_funnel':
            if properties.get('stage') not in SMART_ACCOUNT_CLIENT_STAGES:
                logger.info('[funnel] rejected client smart_account_funnel stage %r', properties.get('stage'))
                return cls(success=True, recorded=False)
            plan = properties.get('plan')
            properties = {'stage': properties['stage'],
                          'plan': plan if plan in ('annual', 'monthly') else ''}
            from users.paid_offers import app_version
            properties['app_version'] = app_version(getattr(info.context, 'META', {}))

        if event_name == 'fio_community':
            action = properties.get('action')
            if not isinstance(action, str) or action not in (
                'visit', 'ideas', 'stories', 'stats', 'story_open', 'compose', 'submitted',
                'try_split', 'try_reply', 'try_trip', 'done_split', 'done_reply', 'done_trip',
            ):
                return cls(success=True, recorded=False)
            properties = {'action': action}

        if event_name == 'home_nav_tapped':
            surface, target = properties.get('surface'), properties.get('target')
            if (surface not in HOME_NAV_SURFACES or not isinstance(target, str)
                    or not _HOME_NAV_TARGET.match(target)):
                # Not logged: an invalid value is whatever a client typed.
                logger.info('[funnel] rejected client home_nav_tapped')
                return cls(success=True, recorded=False)
            from users.paid_offers import app_version
            properties = {'surface': surface, 'target': target,
                          'home': 'conversation' if properties.get('home') == 'conversation' else 'tabs',
                          'app_version': app_version(getattr(info.context, 'META', {}))}

        if event_name == 'verification_sdk_result':
            outcome = properties.get('outcome') if isinstance(properties, dict) else None
            if not isinstance(outcome, str) or outcome not in VERIFICATION_SDK_OUTCOMES:
                logger.info('[funnel] rejected client verification_sdk_result')
                return cls(success=True, recorded=False)
            from users.paid_offers import app_version
            properties = {'outcome': outcome, 'app_version': app_version(getattr(info.context, 'META', {}))}

        if event_name == 'whatsapp_link_funnel':
            stage = properties.get('stage') if isinstance(properties, dict) else None
            if not isinstance(stage, str) or stage not in WHATSAPP_LINK_CLIENT_STAGES:
                logger.info('[funnel] rejected client whatsapp_link_funnel')
                return cls(success=True, recorded=False)
            from users.paid_offers import app_version
            properties = {'stage': stage, 'app_version': app_version(getattr(info.context, 'META', {}))}
            source_type = 'whatsapp_link'

        if event_name == 'paid_offer_interest':
            # Server-stamped (never the client's word): which pitch the build had.
            from users.paid_offers import app_version
            properties['app_version'] = app_version(getattr(info.context, 'META', {}))

        from users.funnel import (bounded_properties, clean_referral_properties, country_code, opaque_id,
                                  referral_click_channel)
        # What a client typed is kept under *_given only by the server, never sent in.
        properties = {key: value for key, value in properties.items() if not str(key).endswith('_given')}
        if is_referral:
            # A referral's channel, as the Worker's clicks: allowlisted, an unknown one kept beside 'other'.
            given_channel = str(channel or '').strip()
            channel = referral_click_channel(given_channel)
            properties = clean_referral_properties(properties)
            if channel == 'other':
                properties = {**properties, 'channel_given': given_channel[:64]}
            properties = bounded_properties(properties)
        else:
            channel = plain_token(channel)
        country = country_code(country)
        session_id = opaque_id(session_id)
        source_type = plain_token(source_type)
        platform = plain_token(platform, 16)

        user = getattr(info.context, 'user', None)
        if user is not None and not getattr(user, 'is_authenticated', False):
            user = None

        if (event_name == 'paid_offer_interest' and user is not None and properties.get('door') == 'chip'
                and not properties.get('trigger')):
            # The app doesn't carry a chip's reason; the server logged it when
            # it showed the chip ('' = chip, reason unknown).
            try:
                from users.product_waitlist_schema import _last_chip_trigger
                properties['trigger'] = _last_chip_trigger(
                    user, str(source_type or properties.get('offer', '')).lower())
            except Exception:  # noqa: BLE001 - analytics never fail the request
                logger.warning('[funnel] paid offer chip trigger lookup failed', exc_info=True)
                properties['trigger'] = ''

        # If authenticated and country not provided, fall back to user's phone_country.
        if not country and user is not None:
            country = country_of(user) or ''

        # Estimated request country for demand analytics; VPNs/proxies can
        # differ from physical location. Store only the country, never the IP.
        try:
            ip_country = _cached_ip_country(getattr(info.context, 'META', {}))
        except Exception:
            logger.warning('[funnel] ip country lookup failed')
            ip_country = ''

        try:
            from users.funnel import emit_event, emit_once
            dedupe_key = str(properties.get('dedupe_key') or '') if isinstance(properties, dict) else ''
            if dedupe_key:
                emit_once(
                    event_name,
                    user=user,
                    session_id=session_id or '',
                    country=country or '',
                    ip_country=ip_country,
                    platform=platform or '',
                    source_type=source_type or '',
                    channel=channel or '',
                    properties=properties,
                    dedupe_key=dedupe_key,
                )
            else:
                emit_event(
                    event_name,
                    user=user,
                    session_id=session_id or '',
                    country=country or '',
                    ip_country=ip_country,
                    platform=platform or '',
                    source_type=source_type or '',
                    channel=channel or '',
                    properties=properties,
                )
        except Exception:
            logger.exception('[funnel] TrackFunnelEvent dispatch failed')
            return cls(success=True, recorded=False)

        return cls(success=True, recorded=True)


class FunnelMutations(graphene.ObjectType):
    track_funnel_event = TrackFunnelEvent.Field()
