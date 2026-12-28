import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='assistant.enforce_voice_sessions')
def enforce_voice_sessions():
    """Cut realtime calls that stopped heartbeating or ran out of minutes."""
    from .voice import enforce_sessions
    return enforce_sessions()


# Queued on the analytics worker by assistant/memory.py: never on the money queue.
@shared_task(name='assistant.summarize_context', soft_time_limit=60, time_limit=90, ignore_result=True)
def summarize_context(conversation_id):
    """Pick which older messages of a thread stay as context."""
    from .memory import summarize
    return summarize(conversation_id)


# A payment asked for before it could be made: the next step, once one ended (assistant/pay_later.py).
@shared_task(name='assistant.resume_payment', bind=True, max_retries=6, soft_time_limit=60, time_limit=90,
             ignore_result=True)
def resume_payment(self, user_id, step, at=None, waits=0):
    from .pay_later import BALANCE_RETRY_SECONDS, BALANCE_RETRIES, WAIT_SECONDS, WAITS, resume
    patient = waits < WAITS         # after that it is said anyway: late, never lost
    done = resume(user_id, step, at=at, patient=patient)
    if done == 'later':
        if self.request.retries < BALANCE_RETRIES:
            raise self.retry(countdown=BALANCE_RETRY_SECONDS)
        # Still short after the top-up landed: it was less than the step needs, and that is said.
        step = 'short'
        done = resume(user_id, step, at=at, patient=patient)
    if done == 'wait':
        # They are being answered: its own count, apart from the balance's retries.
        resume_payment.apply_async(args=[user_id, step, at, waits + 1], countdown=WAIT_SECONDS, queue='analytics',
                                   retry=False)
    return done


# Whether an answer that left a step's card was about a payment they asked for (assistant/pay_later.py).
@shared_task(name='assistant.read_payment_request', soft_time_limit=60, time_limit=90, ignore_result=True)
def read_payment_request(reply_id, meta, waits=0):
    from .pay_later import READ_EXPIRES, WAIT_SECONDS, WAITS, read_request, reading_done
    done = ''
    try:
        done = read_request(reply_id, meta, patient=waits < WAITS)
        if done == 'wait':
            # Something they wrote since is being answered: read after it, a bounded number of times.
            read_payment_request.apply_async(args=[reply_id, meta, waits + 1], countdown=WAIT_SECONDS,
                                             queue='analytics', retry=False, expires=READ_EXPIRES)
    except Exception as exc:  # noqa: BLE001 - the answer stands; nothing is kept
        logger.warning('payment request not read: %s', type(exc).__name__)
    finally:
        if done != 'wait':
            reading_done(reply_id)


# What the least top-up leaves in dollars, for "con eso te quedarían unos US$23" (assistant/pay_rails.py).
@shared_task(name='assistant.least_topup', soft_time_limit=60, time_limit=90, ignore_result=True)
def least_topup(fiat, minimum):
    from .pay_rails import quote_least_topup
    try:
        quote_least_topup(fiat, minimum)
    except Exception as exc:  # noqa: BLE001 - the least amount is said alone until a later try
        logger.warning('least top-up quote for %s failed: %s', fiat, type(exc).__name__)


@shared_task(name='assistant.tag_needs')
def tag_needs():
    """Nightly: tag what people asked for (product evidence), and empty the
    memory of deleted accounts (assistant/memory.py)."""
    import logging

    from .needs import tag_recent
    try:
        from .memory import sweep
        sweep()
    except Exception as exc:  # noqa: BLE001 - the tagger still runs
        logging.getLogger(__name__).warning('assistant memory sweep failed (%s)', type(exc).__name__)
    try:
        from .fio_metrics import activation
        logging.getLogger(__name__).info('Fio activation %s', activation())
    except Exception as exc:
        logging.getLogger(__name__).warning('Fio report unavailable: %s', type(exc).__name__)
    return tag_recent()


# Both run on the analytics worker (CELERY_TASK_ROUTES): mail must never hold the money queue.
@shared_task(name='assistant.daily_brief', soft_time_limit=1700, time_limit=1750, ignore_result=True)
def daily_brief():
    """«Tu día»: each person's brief in their morning (assistant/daily_brief.py). One run at a time."""
    from django.core.cache import cache
    from . import daily_brief as brief
    if not cache.add('assistant-daily-brief-run', 1, 1750):
        return None
    try:
        return brief.run()
    finally:
        cache.delete('assistant-daily-brief-run')


@shared_task(name='assistant.gmail_sweep', soft_time_limit=240, time_limit=280, ignore_result=True)
def gmail_sweep():
    """Gmail pilot: erase what must not stay, then (pilot on) nudge and queue due syncs."""
    from .gmail import sync
    sync.cleanup()
    sync.nudge()
    ids = sync.due_connection_ids()
    for connection_id in ids:
        # Not started by the next sweep: dropped, and that sweep queues it again.
        gmail_sync.apply_async((connection_id,), expires=14 * 60)
    return len(ids)


@shared_task(name='assistant.gmail_sync', soft_time_limit=90, time_limit=120, ignore_result=True)
def gmail_sync(connection_id):
    from .gmail import sync
    sync.sync(connection_id)


@shared_task(name='assistant.gmail_first_look', soft_time_limit=150, time_limit=180, ignore_result=True)
def gmail_first_look(connection_id, grant):
    """Right after a Gmail connect: what Confío IA found in her mail and calendar (gmail.first_look)."""
    from .gmail import first_look
    try:
        return first_look.run(connection_id, grant)
    except Exception as exc:  # noqa: BLE001 - by type only: a message can quote mail
        logger.warning('Gmail first look failed: %s', type(exc).__name__)
        try:
            first_look.failed(connection_id, grant)
        except Exception as again:  # noqa: BLE001
            logger.warning('Gmail first look failure not told: %s', type(again).__name__)
        return 'failed'


@shared_task(name='assistant.price_checks', ignore_result=True, soft_time_limit=90, time_limit=105)
def price_checks():
    from .fio_prices import sweep
    return sweep()


@shared_task(name='assistant.cancel_help', ignore_result=True, soft_time_limit=45, time_limit=60)
def cancel_help():
    from .fio_help import scan_cancellations
    return scan_cancellations()


@shared_task(name='assistant.fio_alerts', soft_time_limit=200, time_limit=225, ignore_result=True)
def fio_alerts():
    from .fio_alerts import sweep
    sweep()
