"""Retention. Everything holding an address or a user agent ends:
- the request trail (AgentApiRequest): AGENT_API_REQUEST_RETENTION_DAYS
  (at least 30); rows that name no key (docs, wrong paths, unknown keys)
  only KEYLESS_RETENTION_DAYS, except guesses at or leaks of a real key's
  prefix (claimed_prefix), kept the full time;
- refusal events: deleted with the trail;
- the other key events (issued, revealed, rotated, revoked) are the key's
  history and stay, but lose their address and user agent at the same age.
AgentApiKey.last_used_ip is the latest one only; emptied once the key has
not been used for the retention time."""
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

BATCH = 5000
KEYLESS_RETENTION_DAYS = 30


@shared_task(name='agent_api.purge_requests')
def purge_requests() -> int:
    from .models import AgentApiKey, AgentApiKeyEvent, AgentApiRequest

    days = max(30, int(getattr(settings, 'AGENT_API_REQUEST_RETENTION_DAYS', 365)))
    cutoff = timezone.now() - timedelta(days=days)
    deleted = 0
    keyless_cutoff = timezone.now() - timedelta(days=min(days, KEYLESS_RETENTION_DAYS))
    for rows in (AgentApiRequest.objects.filter(created_at__lt=cutoff),
                 # Guesses at (or leaks of) a real key's prefix stay the full time.
                 AgentApiRequest.objects.filter(key__isnull=True, created_at__lt=keyless_cutoff)
                 .exclude(claimed_prefix__in=AgentApiKey.objects.values('prefix')),
                 AgentApiKeyEvent.objects.filter(action='refused', created_at__lt=cutoff)):
        last = 0
        while True:
            # A cursor: rows kept by an exclusion are never walked twice.
            ids = list(rows.filter(pk__gt=last).order_by('pk').values_list('pk', flat=True)[:BATCH])
            if not ids:
                break
            last = ids[-1]
            deleted += rows.model.objects.filter(pk__in=ids).delete()[0]
    AgentApiKeyEvent.objects.filter(created_at__lt=cutoff).exclude(ip__isnull=True, user_agent='').update(
        ip=None, user_agent='')
    AgentApiKey.objects.filter(last_used_at__lt=cutoff, last_used_ip__isnull=False).update(last_used_ip=None)
    return deleted
