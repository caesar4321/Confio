from celery import shared_task
from django.core.cache import cache

from . import ingest, sweep as sweeper


@shared_task(name='agent_mail.poll', ignore_result=True, soft_time_limit=100, time_limit=115)
def poll():
    return ingest.poll()


@shared_task(name='agent_mail.tell', ignore_result=True, soft_time_limit=90, time_limit=110)
def tell(mail_id):
    from . import react
    from .models import Mail
    if not Mail.objects.filter(pk=mail_id, tell_owed=True).exists():
        return False   # looked at already: queued twice (the sweep, with a slow queue), and each look is paid
    key = f'agent-mail:telling:{mail_id}'
    try:
        if not cache.add(key, 1, 300):
            return None   # another worker is at it; if it stopped, the sweep asks again once this is over
    except Exception:  # noqa: BLE001 - the cache: looked at all the same
        pass
    told = react.tell_later(mail_id)
    if told is not None:
        Mail.objects.filter(pk=mail_id, tell_owed=True).update(tell_owed=False)
    try:
        cache.delete(key)   # after it is no longer owed
    except Exception:  # noqa: BLE001 - it ends by itself
        pass
    return told


@shared_task(name='agent_mail.sweep', ignore_result=True, soft_time_limit=240, time_limit=280)
def sweep():
    sweeper.sweep()


@shared_task(name='agent_mail.send', ignore_result=True, soft_time_limit=60, time_limit=75)
def send(outgoing_id):
    from . import outbound
    return outbound.send(outgoing_id)


@shared_task(name='agent_mail.errand_step', ignore_result=True, soft_time_limit=120, time_limit=140)
def errand_step(errand_id, party, nudge=False):
    from . import errands
    errands.step(errand_id, party, nudge=nudge)


@shared_task(name='agent_mail.errand_sweep', ignore_result=True, soft_time_limit=240, time_limit=280)
def errand_sweep():
    from . import errands
    errands.sweep()


@shared_task(name='agent_mail.events', ignore_result=True, soft_time_limit=50, time_limit=58)
def events():
    from . import events as feedback
    feedback.poll()
