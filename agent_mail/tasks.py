from celery import shared_task

from . import ingest, sweep as sweeper


@shared_task(name='agent_mail.poll', ignore_result=True, soft_time_limit=100, time_limit=115)
def poll():
    return ingest.poll()


@shared_task(name='agent_mail.tell', ignore_result=True, soft_time_limit=90, time_limit=110)
def tell(mail_id):
    from . import react
    return react.tell_later(mail_id)


@shared_task(name='agent_mail.sweep', ignore_result=True, soft_time_limit=240, time_limit=280)
def sweep():
    sweeper.sweep()
