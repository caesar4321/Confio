"""Funnel event ingest endpoint for trusted external sources.

Currently used by the Cloudflare Worker at workers/link-shortener/src/index.ts
to forward `/invite/{USERNAME}` click events into Postgres.

Authentication: shared-secret header (FUNNEL_INGEST_SECRET). Keep the secret
in env/SSM, not settings.py. If the secret is absent the endpoint refuses
every request so misconfiguration fails closed.
"""

from __future__ import annotations

import json
import logging

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger(__name__)


# Events that trusted external sources (Worker) are allowed to emit.
EXTERNAL_INGEST_EVENTS = frozenset({
    'referral_link_clicked',
    'invite_link_clicked',
})


@csrf_exempt
@require_POST
def funnel_ingest(request):
    """Ingest funnel events from trusted external sources."""

    expected_secret = getattr(settings, 'FUNNEL_INGEST_SECRET', None)
    if not expected_secret:
        logger.error('[funnel_ingest] FUNNEL_INGEST_SECRET not configured')
        return JsonResponse({'error': 'not configured'}, status=503)

    provided = request.headers.get('X-Funnel-Secret', '')
    # Constant-time compare
    import hmac
    previous_secret = getattr(settings, 'FUNNEL_INGEST_PREVIOUS_SECRET', '')
    valid_current = hmac.compare_digest(provided, expected_secret)
    valid_previous = bool(previous_secret) and hmac.compare_digest(provided, previous_secret)
    if not (valid_current or valid_previous):
        return JsonResponse({'error': 'unauthorized'}, status=401)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'invalid json'}, status=400)

    event_name = (payload.get('event_name') or '').strip()
    if event_name not in EXTERNAL_INGEST_EVENTS:
        return JsonResponse({'error': 'event not allowed'}, status=400)

    from users.funnel import (bounded_properties, clean_referral_properties, country_code, opaque_id, plain_token,
                              referer_channel, referral_click_channel)
    session_id = opaque_id(payload.get('session_id'))
    country = country_code(payload.get('country'))
    platform = plain_token(payload.get('platform'), 16)
    # What kind of click it was follows from the event itself.
    source_type = 'send_invite' if event_name == 'invite_link_clicked' else 'referral_link'
    given_source_type = str(payload.get('source_type') or '').strip()
    given_channel = str(payload.get('channel') or '').strip()
    channel = referral_click_channel(given_channel)
    properties = payload.get('properties') or {}
    if not isinstance(properties, dict):
        properties = {}
    # The properties' own labels first: the columns' given values below are the ones kept.
    properties = clean_referral_properties(properties)
    if channel == 'other':
        # Unknown source: the column says 'other' (or what the Referer names),
        # the value itself stays here.
        properties = {**properties, 'channel_given': given_channel[:64]}
        channel = referer_channel(properties.get('referer')) or 'other'
    if given_source_type and given_source_type.lower() != source_type:
        properties = {**properties, 'source_type_given': given_source_type[:64]}
    properties = bounded_properties(properties)

    try:
        from users.funnel import emit_event
        emit_event(
            event_name,
            user=None,
            session_id=session_id,
            country=country,
            platform=platform,
            source_type=source_type,
            channel=channel,
            properties=properties,
        )
    except Exception:
        logger.exception('[funnel_ingest] emit failed')
        return JsonResponse({'error': 'emit failed'}, status=500)

    return JsonResponse({'ok': True})
