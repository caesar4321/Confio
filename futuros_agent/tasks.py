"""Celery: one round's next step right away, and the beat reconciler for everything live."""
import logging

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)
LOCK = 'futuros_agent_reconcile_lock'


@shared_task(name='futuros_agent.advance_round', ignore_result=True)
def advance_round(round_id: int) -> None:
    from . import flow
    from .models import FuturosRound
    row = FuturosRound.objects.select_related('account', 'agent_key', 'user').filter(pk=round_id).first()
    if row is None:
        return
    try:
        before = row.state
        after = flow.advance(row)
    except Exception:  # noqa: BLE001 — the beat reconciler tries again
        logger.warning('futuros round %s step failed', round_id, exc_info=True)
        return
    if after != before and after in flow.FuturosRound.LIVE:
        flow._schedule(round_id, countdown=5)


@shared_task(name='futuros_agent.advance_signature', ignore_result=True)
def advance_signature(signature_id: int) -> None:
    from . import flow
    from .models import FuturosAgentSignature
    row = FuturosAgentSignature.objects.select_related('account').filter(pk=signature_id).first()
    if row is None:
        return
    try:
        flow.advance_signature_row(row)
    except Exception:  # noqa: BLE001
        logger.warning('futuros signature %s step failed', signature_id, exc_info=True)


@shared_task(name='futuros_agent.reconcile', ignore_result=True)
def reconcile() -> dict:
    from . import flow
    if not cache.add(LOCK, 1, timeout=170):
        return {'skipped': True}
    try:
        return flow.reconcile()
    finally:
        cache.delete(LOCK)
