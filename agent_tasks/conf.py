"""Settings of the cloud-browser tasks, read lazily so tests can override them.

Open to everyone (founder, 2026-11-22: no tester list). AGENT_TASKS_ENABLED
is the kill switch; the build floor keeps tasks away from apps that cannot
show the live view.
"""
import functools
import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULTS = {
    'AGENT_TASKS_ENABLED': True,
    # The first build with the task and live-view screens.
    'AGENT_TASKS_MIN_APP_VERSION': '5.4.0',
    # Open to everyone whose build has those screens: it says so itself (the
    # X-Confio-Face-Capable pattern), because a version number alone cannot.
    'AGENT_TASKS_CAPABLE_HEADER': 'HTTP_X_CONFIO_BROWSER_TASKS',
    # The build has the store's screen, where the person passes a CAPTCHA. Without it they are told, never asked.
    'AGENT_TASKS_SCREEN_HEADER': 'HTTP_X_CONFIO_STORE_SCREEN',
    # A build that draws a government document's card and opens its PDF (documents.py).
    'AGENT_TASKS_DOCUMENT_HEADER': 'HTTP_X_CONFIO_DOCUMENTS',
    'AGENT_TASKS_DOCUMENTS_ENABLED': True,
    'AGENT_TASKS_DOCUMENT_BUCKET': '',
    # Where a checkout may be paid today: the country's code rail.
    'AGENT_TASKS_COUNTRIES': ('BR', 'BO', 'MX', 'VE'),
    # Stores where Confío pays nothing yet: the agent buys and the person pays it from their bank.
    # None until its reading of the order's data is bound to the store's own labels (a marketplace's
    # seller writes on the order page too): countries.ManualRail.
    'AGENT_TASKS_MANUAL_COUNTRIES': (),

    # One Google Shopping search across stores when no store is named (offers.py). Its cost guard: a few
    # searches per person per hour; the same search within the cache window is not searched again.
    'AGENT_OFFERS_ENABLED': True,
    'AGENT_OFFERS_PER_HOUR': 4,
    'AGENT_OFFERS_CACHE_SECONDS': 600,
    'AGENT_OFFERS_MAX': 5,
    'AGENT_OFFERS_TIMEOUT_SECONDS': 10,

    'AGENT_TASKS_BROWSER': 'browserbase',
    'BROWSERBASE_API_URL': 'https://api.browserbase.com/v1',
    'BROWSERBASE_REGION': 'us-east-1',
    # Location only (prices, delivery), never a way around a site's block: a
    # blocked task stops. Needs a paid Browserbase plan (free answers 402).
    'AGENT_TASKS_GEO_PROXY': False,

    'AGENT_TASKS_QUEUE': 'browser',
    'AGENT_TASKS_MODEL': 'gpt-6.1-terra',
    'AGENT_TASKS_MODEL_TIMEOUT_SECONDS': 40,
    # The click judge (agent.judge): '' is the agent's own model.
    'AGENT_TASKS_JUDGE_MODEL': '',
    # The click judge's first reader: Google's Decisions API, another model family than the one that drives,
    # so a page that fools the driver is less likely to fool the judge. '' turns it off. Below the confidence,
    # or on any failure, the judge model above reads the click (Google: keep a second check on high stakes).
    'AGENT_TASKS_DECISION_MODEL': 'gemini-decision-1',
    'AGENT_TASKS_DECISION_CONFIDENCE': 0.90,   # 11-24 recorded pages: every answer at or above it was right
    'AGENT_TASKS_DECISION_TIMEOUT_SECONDS': 10,
    # USD per 1M tokens: (input, cached input, output).
    'AGENT_TASKS_PRICES': {
        'gpt-6.1-terra': ('1.00', '0.05', '5.00'),
        'gpt-6-luna': ('0.10', '0.01', '0.50'),
        'gpt-6.1-sol': ('2.00', '0.10', '10.00'),
        'gpt-6.2-sol': ('2.00', '0.10', '10.00'),
        'gemini-decision-1': ('0.10', '0.10', '0'),
    },

    # Ceilings, enforced here and never by the model.
    'AGENT_TASKS_MAX_STEPS': 45,
    'AGENT_TASKS_STEPS_PER_EXTRA_PRODUCT': 8,   # a cart of several products: open, add, set its quantity
    'AGENT_TASKS_MAX_COST_USD': '1.00',
    # A reservation: a calendar, guest counters and a guest form take more steps than a cart.
    'AGENT_TASKS_RESERVE_MAX_STEPS': 70,
    'AGENT_TASKS_RESERVE_MAX_COST_USD': '1.50',
    'AGENT_TASKS_SESSION_SECONDS': 1500,
    # Long enough to search, ask the person and still outlast a Venezuelan payout (pagomovil.pay_window).
    'AGENT_TASKS_RESERVE_SESSION_SECONDS': 14400,
    # One guarded connection works this long: a late redirect is still checked.
    'AGENT_TASKS_HOLD_SECONDS': 50,
    'AGENT_TASKS_PERSON_WAIT_SECONDS': 300,
    'AGENT_TASKS_CHECKOUT_WAIT_SECONDS': 900,  # the person's checkout
    'AGENT_TASKS_PER_DAY': 5,
    # "Elegir" approves a purchase up to a top total (spec decision 42): the price plus this share for shipping
    # and taxes, and at least the country's floor in its own currency (Amazon México: $44 shipping on $85).
    'AGENT_TASKS_CAP_MARGIN': '0.6',
    'AGENT_TASKS_CAP_MIN_EXTRA': {'MX': '80', 'BR': '30', 'BO': '50', 'VE': '1000'},
    # A Venezuelan purchase paid before its order exists (pagomovil.py): fresh browser sessions to type the
    # reference into the store's form, and the steps each may take, before the person is given it to report.
    'AGENT_TASKS_MAX_REPORT_TRIES': 3,
    'AGENT_TASKS_REPORT_STEPS': 30,
    # Cuenta inteligente / IA+ (assistant.billing.has_plus): the shopping assistant is part of what they pay for.
    'AGENT_TASKS_PER_DAY_PLUS': 20,
    # A purchase the Cuenta inteligente cannot pay yet waits this long for the person (account_pay.wait), and is
    # asked again this often meanwhile (the sweep). Never paid from the personal wallet.
    'AGENT_TASKS_ACCOUNT_WAIT_HOURS': 48,
    # A one-time CLABE (a store's or Mercado Pago's order account) may lapse: its hold is never longer than this.
    'AGENT_TASKS_ACCOUNT_WAIT_CLABE_HOURS': 24,
    # A Venezuelan store is paid before its order exists: its checkout waits minutes, not a day.
    'AGENT_TASKS_ACCOUNT_WAIT_PAY_FIRST_MINUTES': 15,
    'AGENT_TASKS_ACCOUNT_RECHECK_SECONDS': 300,
    'AGENT_TASKS_MAX_CONCURRENT': 3,
    'AGENT_TASKS_ALL_PER_DAY': 300,
    'AGENT_TASKS_KEEP_DAYS': 30,
    'AGENT_TASKS_PROFILE_IDLE_DAYS': 90,
}


def get(name):
    return getattr(settings, name, DEFAULTS[name])


_failed_until = 0.0


@functools.lru_cache(maxsize=1)
def _stored_key():
    from config.secrets import get_secret
    value = get_secret('browserbase-api-key')
    if not isinstance(value, str) or not value.strip():
        raise ValueError('browserbase-api-key is empty')
    return value.strip()


_serper_failed_until = 0.0


@functools.lru_cache(maxsize=1)
def _stored_serper_key():
    from config.secrets import get_secret
    value = get_secret('prod/serper-api-key')
    if not isinstance(value, str) or not value.strip():
        raise ValueError('serper-api-key is empty')
    return value.strip()


def serper_api_key():
    """/confio/secrets/prod/serper-api-key, or '' (then no search across stores). Never logged; a failed
    read is remembered for a minute only."""
    configured = getattr(settings, 'SERPER_API_KEY', None)
    if configured is not None:
        return configured
    global _serper_failed_until
    if time.monotonic() < _serper_failed_until:
        return ''
    try:
        return _stored_serper_key()
    except Exception as exc:  # noqa: BLE001 - no key means no search across stores
        _serper_failed_until = time.monotonic() + 60
        logger.warning('Serper key unavailable: %s', type(exc).__name__)
        return ''


def browserbase_api_key():
    """/confio/secrets/browserbase-api-key, or '' (then nothing starts). A
    failed read is remembered for a minute only."""
    configured = getattr(settings, 'BROWSERBASE_API_KEY', None)
    if configured is not None:
        return configured
    global _failed_until
    if time.monotonic() < _failed_until:
        return ''
    try:
        return _stored_key()
    except Exception:  # noqa: BLE001 - no key means the feature is unavailable
        _failed_until = time.monotonic() + 60
        logger.warning('Browserbase key unavailable', exc_info=True)
        return ''
