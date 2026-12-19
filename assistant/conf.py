"""Confio Assistant settings, read lazily so tests can override them."""
from decimal import Decimal

from django.conf import settings

DEFAULTS = {
    'CONFIO_ASSISTANT_ENABLED': True,
    'ASSISTANT_GUIDE_ENABLED': True,
    # Off until Guardarian reopens: the guide and prompt say no date.
    'ASSISTANT_INTERNATIONAL_TOPUP_ENABLED': False,
    # Test accounts (BO, VE, GT): funded, so they need a way to see every step.
    'ASSISTANT_GUIDE_PREVIEW_USER_IDS': (4, 5, 21),
    # Everyday turns (support, navigation, quick questions).
    'CONFIO_ASSISTANT_MODEL': 'gemini-helium',  # replaced gemini-4-hydrogen 2026-12-19; Google Cloud credit; Privacy names Google
    'CONFIO_ASSISTANT_REASONING_EFFORT': 'low',
    # A gemini-* model answers through assistant/gemini.py (paid tier, Google Cloud credit). Past this many
    # seconds, or on any Gemini failure, the fallback model answers the rest of the turn.
    'CONFIO_ASSISTANT_GEMINI_TIMEOUT_SECONDS': 20,
    'CONFIO_ASSISTANT_FALLBACK_MODEL': 'gpt-6-luna',  # also answers JSON-schema calls and hosted web searches
    # Screen cards beside a Gemini answer: one short pass whose only tool is navigate.
    'CONFIO_ASSISTANT_CARD_MODEL': 'gpt-6-luna',
    # A plain answer goes out as a few short messages, a value to copy alone (assistant/split.py). The floor is the
    # first build that shows them all at once (it reads the thread again after a reply); '' = every build.
    'CONFIO_ASSISTANT_SPLIT_REPLIES': True,
    'CONFIO_ASSISTANT_SPLIT_MIN_APP_VERSION': '5.4.8',   # 5.4.7 shipped before the re-read (2026-12-07)
    # Only the analyze_finances tool reaches the frontier model.
    'CONFIO_ASSISTANT_ANALYSIS_MODEL': 'gpt-6.2-sol',
    'CONFIO_ASSISTANT_ANALYSIS_REASONING_EFFORT': 'medium',
    'CONFIO_ASSISTANT_TRANSCRIBE_MODEL': 'gpt-transcribe',
    'CONFIO_ASSISTANT_MAX_TOOL_STEPS': 4,
    'CONFIO_ASSISTANT_HISTORY_MESSAGES': 16,
    'CONFIO_ASSISTANT_MAX_INPUT_CHARS': 2000,
    'CONFIO_ASSISTANT_MAX_AUDIO_SECONDS': 120,
    # 2 minutes at the app's 32 kbps plus container overhead: bounds what a
    # forged low-bitrate file can cost even if its headers lie.
    'CONFIO_ASSISTANT_MAX_AUDIO_BYTES': 640 * 1024,
    # Fair use on the free tier, counted per user per rolling 24h.
    'CONFIO_ASSISTANT_DAILY_TURNS': 40,
    'CONFIO_ASSISTANT_DAILY_ANALYSES': 3,
    # Cited news lookups ("¿por qué bajó Apple?"): one hosted web search each.
    'CONFIO_ASSISTANT_DAILY_NEWS_SEARCHES': 5,
    # General web lookups (search_web): current facts outside Confío.
    'CONFIO_ASSISTANT_DAILY_WEB_SEARCHES': 5,
    # USD per hosted web_search call (billed by the provider outside tokens).
    'CONFIO_ASSISTANT_WEB_SEARCH_PRICE': Decimal('0.01'),
    # 0 = the assistant always answers: nothing (a past handoff, a staff reply)
    # silences it (2026-11-22). The team reads the threads and writes into them.
    'CONFIO_ASSISTANT_HUMAN_MODE_HOURS': 0,
    'CONFIO_ASSISTANT_REQUEST_TIMEOUT_SECONDS': 25,

    # ---- Context and memory (docs/designs/assistant-memory.md): all off ----
    # Each list: '' = nobody, '*' = everyone, or '12,34'.
    # (a) wider window within a budget, bounded tool results, one smaller retry.
    'CONFIO_ASSISTANT_CONTEXT_ALLOWED_USER_IDS': '',
    # (b) rolling summary of the person's own older messages (ids only).
    'CONFIO_ASSISTANT_SUMMARY_ALLOWED_USER_IDS': '',
    # (c) typed preferences saved when the person asks.
    'CONFIO_ASSISTANT_MEMORY_ALLOWED_USER_IDS': '',
    # For someone who never chose: on (founder, 2026-11-22). The Memoria screen switches each off.
    'CONFIO_ASSISTANT_MEMORY_DEFAULT_ON': True,
    'CONFIO_ASSISTANT_SUMMARY_DEFAULT_ON': True,
    'CONFIO_ASSISTANT_CONTEXT_MESSAGES': 40,
    'CONFIO_ASSISTANT_CONTEXT_TOKENS': 6000,
    'CONFIO_ASSISTANT_TOOL_RESULT_CHARS': 120_000,  # all of one turn's results
    # OpenAI only, like the need tagger: the Privacy Policy names it.
    'CONFIO_ASSISTANT_MEMORY_MODEL': 'gpt-6-luna',
    'CONFIO_ASSISTANT_MEMORY_TIMEOUT_SECONDS': 8,

    # USD per 1M tokens: (input, cached input, output); transcription per minute.
    'CONFIO_ASSISTANT_PRICES': {
        'gpt-6-luna': ('0.10', '0.01', '0.50'),
        'gemini-helium': ('1.50', '0.075', '7.50'),
        'gemini-4-hydrogen': ('1.50', '0.075', '7.50'),
        'gpt-6.1-sol': ('2.00', '0.10', '10.00'),
        'gpt-6.2-sol': ('2.00', '0.10', '10.00'),
        'claude-haiku-5-5': ('0.10', '0.01', '0.50'),
    },
    'CONFIO_ASSISTANT_TRANSCRIBE_PRICE_PER_MINUTE': '0.0045',

    # ---- Phone calendar (assistant/calendar_context.py) ----
    # '*' = everyone (2026-11-24), '' = nobody, or '12,34'. OpenAI only: the consent copy names it.
    'ASSISTANT_CALENDAR_ALLOWED_USER_IDS': '*',
    'ASSISTANT_CALENDAR_MODEL': 'gpt-6-luna',

    # ---- Gmail pilot (assistant/gmail/) ----
    # OpenAI only: the consent copy names it. Who gets it: GMAIL_PILOT_USER_IDS (settings).
    'GMAIL_PILOT_MODEL': 'gpt-6-luna',

    # ---- «Tu día» (assistant/daily_brief.py, 2026-12-03): everyone with a linked WhatsApp or Gmail ----
    # The model reads mail summaries: it stays the Gmail model (OpenAI) unless the consent copy changes.
    'DAILY_BRIEF_ENABLED': True,
    'DAILY_BRIEF_MODEL': '',

    # ---- Launch switches (2026-10-04: free launch) ----
    # Confio Assistant ships free: text, voice notes, analysis, pets. Realtime voice
    # (and the wake word, which opens a call) stay built but dark: realtime is
    # the only cost that matters (see assistant_economics).
    'CONFIO_ASSISTANT_REALTIME_ENABLED': False,

    # ---- Assistant+ (no store purchases since 2026-10-07: Confío grants and
    # bills AssistantSubscription rows itself) ----
    'CONFIO_ASSISTANT_PLUS_DAILY_TURNS': 300,
    'CONFIO_ASSISTANT_PLUS_DAILY_ANALYSES': 30,
    'CONFIO_ASSISTANT_PLUS_DAILY_NEWS_SEARCHES': 30,
    'CONFIO_ASSISTANT_PLUS_DAILY_WEB_SEARCHES': 30,
    'CONFIO_ASSISTANT_PLUS_VOICE_MINUTES': 100,  # realtime minutes per calendar month

    # ---- Realtime voice (Assistant+) ----
    # mini: ~1/3 of the full model's audio price, so 100 min/month fits US$9.99.
    'CONFIO_ASSISTANT_REALTIME_MODEL': 'gpt-realtime-2.1-mini',
    'CONFIO_ASSISTANT_REALTIME_VOICE': 'marin',
    'CONFIO_ASSISTANT_REALTIME_TRANSCRIBE_MODEL': 'gpt-transcribe',
    # USD per 1M tokens: audio in, audio out, text in, text out, cached in.
    'CONFIO_ASSISTANT_REALTIME_PRICES': {
        'gpt-realtime-2.1': ('32.00', '64.00', '4.00', '24.00', '0.40'),
        # Text prices for mini are an estimate; the audio side dominates.
        'gpt-realtime-2.1-mini': ('10.00', '20.00', '0.60', '2.40', '0.30'),
    },
    # A call with no heartbeat for this long counts as ended.
    'CONFIO_ASSISTANT_VOICE_IDLE_SECONDS': 90,

    # ---- User-created pets (gpt-image-2 low ≈ US$0.01 per image) ----
    'CONFIO_ASSISTANT_PET_IMAGE_MODEL': 'gpt-image-2',
    'CONFIO_ASSISTANT_PET_IMAGE_QUALITY': 'low',
    # USD per 1M image output tokens, for cost reporting.
    'CONFIO_ASSISTANT_PET_IMAGE_OUTPUT_PRICE': '40.00',
    'CONFIO_ASSISTANT_PET_FREE_PER_WEEK': 3,
    'CONFIO_ASSISTANT_PET_PLUS_PER_DAY': 10,
    'CONFIO_ASSISTANT_PET_PREFIX': 'assistant/pets/',
    'CONFIO_ASSISTANT_PET_URL_SECONDS': 6 * 3600,

    # ---- "Confío" wake word (Assistant+, on-device Porcupine) ----
    'CONFIO_ASSISTANT_PICOVOICE_ACCESS_KEY': None,
}


def get(name):
    return getattr(settings, name, DEFAULTS[name])


def provider_of(model):
    """Who bills a model: 'google' (gemini-*, on the Google Cloud credit), 'anthropic', or 'openai'."""
    model = str(model or '')
    return 'google' if model.startswith('gemini-') else 'anthropic' if model.startswith('claude-') else 'openai'


def openai_model():
    """The assistant model for a caller that only speaks to OpenAI."""
    model = get('CONFIO_ASSISTANT_MODEL')
    return get('CONFIO_ASSISTANT_FALLBACK_MODEL') if str(model).startswith('gemini-') else model


def price_for(model):
    prices = get('CONFIO_ASSISTANT_PRICES') or {}
    entry = prices.get(model)
    if not entry:
        return None
    return tuple(Decimal(str(value)) for value in entry)
