"""Spanish → Brazilian Portuguese for server-written notification copy.

Push titles and bodies are written in Spanish in the code. Each phone's
FCMDeviceToken records the app language it registered with (the app sends
X-Confio-Language), and the push sender translates per language here.

The catalog (notifications/i18n/pt_BR.json, refreshed with
`python -m notifications.i18n_extract --missing`) maps each Spanish string to
its Portuguese one: `exact` for whole texts, `patterns` for texts with values
('Recibiste {0} en tu Confío Dollar.'). Text the catalog does not know goes
out as written: Spanish, never blank.
"""
import json
import logging
import re
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

LANGUAGES = ('es', 'pt')
CATALOG_PATH = Path(__file__).resolve().parent / 'i18n' / 'pt_BR.json'
LANGUAGE_HEADER = 'HTTP_X_CONFIO_LANGUAGE'
# Channels whose pushes carry people's own words (Comunidad, direct messages,
# support and assistant replies): never translated, so nothing a person wrote
# is rewritten on the way.
VERBATIM_CHANNELS = frozenset({'community', 'messages'})


def normalize_language(value) -> str:
    """'pt' for any Portuguese tag (pt, pt-BR, pt_BR), else 'es'."""
    return 'pt' if re.match(r'^pt([-_]|$)', str(value or '').strip(), re.IGNORECASE) else 'es'


def request_language(meta) -> str:
    """The app language a request was sent with; '' when the app did not say (older builds)."""
    raw = str((meta or {}).get(LANGUAGE_HEADER, '') or '').strip()
    return normalize_language(raw) if raw else ''


def _collapse(text: str) -> str:
    return ' '.join(str(text).split())


@lru_cache(maxsize=1)
def _catalog():
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - no catalog: Spanish, as before
        logger.warning('notifications.i18n: pt-BR catalog unreadable', exc_info=True)
        return {}, []
    patterns = []
    for source, target in (data.get('patterns') or {}).items():
        slots = [int(n) for n in re.findall(r'\{(\d+)\}', source)]
        used = sorted(int(n) for n in re.findall(r'\{(\d+)\}', target))
        if not isinstance(target, str) or not target.strip() or not slots or sorted(slots) != used:
            continue
        body = ''.join('(.+?)' if re.fullmatch(r'\{\d+\}', part) else re.escape(part)
                       for part in re.split(r'(\{\d+\})', source))
        patterns.append((re.compile(f'^{body}$'), target, slots))
    exact = {k: v for k, v in (data.get('exact') or {}).items() if isinstance(v, str) and v.strip()}
    return exact, patterns


def translate(text, language) -> str:
    """The text in `language`. Spanish is returned as is."""
    if normalize_language(language) != 'pt' or not isinstance(text, str) or not re.search(r'[A-Za-zÀ-ÿ]', text):
        return text
    exact, patterns = _catalog()
    key = _collapse(text)
    found = exact.get(key)
    # Long text is someone's writing: only exact copy, never a pattern scan.
    if found is None and len(key) <= 300:
        for regex, target, slots in patterns:
            match = regex.match(key)
            if not match:
                continue
            # Values (names, amounts, a person's words) go out exactly as they are.
            values = {slot: match.group(i + 1) for i, slot in enumerate(slots)}
            found = re.sub(r'\{(\d+)\}', lambda m: values.get(int(m.group(1)), ''), target)
            break
    if found is None:
        return text
    lead = text[:len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    return lead + found + trail
