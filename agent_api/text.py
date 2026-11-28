"""Text and address helpers for the agent API's trail and logs: finding a
key in a URL or a header (at every percent-decoding round), redacting it,
keeping stored text free of control characters, and validating addresses.
No Django imports: used by keys.py (the GraphQL side) and views.py (REST)."""
import re


def valid_ip(value) -> str | None:
    """The address only if it parses (it goes into inet columns: header
    text that is not an address must not break the trail row)."""
    import ipaddress

    try:
        address = ipaddress.ip_address(str(value or '').strip()) if value else None
    except ValueError:
        return None
    if address is None or getattr(address, 'scope_id', None):
        # fe80::1%eth0 parses but Postgres inet refuses it.
        return None
    return str(address)


# Also percent-encoded (cfa%5F…): looked for in the raw text and after every
# decoding round (_scan); what is stored is the decoded text, or a placeholder.
# A secret part of at least 20 characters (real ones have 43): the hint
# Perfil and admin show (cfa_<prefix>_…) is no key and no leak.
_KEY_IN_TEXT = re.compile(r'cfa(?:_|%5f)(?P<prefix>[0-9a-f]{16})(?:_|%5f)[^&\s/…]{20,}', re.IGNORECASE)


DECODE_ROUNDS = 10


def _scan(text: str, *, query: bool = True):
    """(key match, decoded text) of a URL part. The key is looked for in the
    raw text and after every decoding round (a key hidden as %30… or
    %2530…, or one whose own marker a decoding would eat, as in %cfa_…).
    decoded is None when a key was seen or the text still changes after
    DECODE_ROUNDS (no honest client). '+' is a space only in a query."""
    from urllib.parse import unquote, unquote_plus

    decode = unquote_plus if query else unquote
    for _ in range(DECODE_ROUNDS + 1):
        found = _KEY_IN_TEXT.search(text)
        if found:
            return found, None
        decoded = decode(text)
        if decoded == text:
            return None, text
        text = decoded
    return None, None


def _key_in(text: str, *, query: bool = True):
    """The key match in this URL part; True when there is none and the text
    never settles; None when clean."""
    found, decoded = _scan(text, query=query)
    if found:
        return found
    return True if decoded is None else None


_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def clean_text(text: str) -> str:
    """Control characters out: Postgres text cannot hold NUL, and a row that
    fails to save would take the call out of the trail."""
    return _CONTROL.sub('\ufffd', text or '')


def _redact(text: str, *, query: bool = True) -> str:
    """A URL part for the trail and the log: the whole part is replaced when
    a key shows at any decoding round (nothing around it is kept: no
    decoding can bring a secret back). Otherwise a query string is stored
    decoded and a path as the server gave it (already decoded once: decoding
    it again would record %2541 as A); control characters replaced."""
    found, decoded = _scan(text, query=query)
    if found:
        return '[redacted: key]'
    if decoded is None:
        return '[redacted: undecodable]'
    return clean_text(decoded if query else text)


def redact_value(text: str) -> str:
    """A header value for the trail (User-Agent): the whole value replaced
    when a key shows in it, else stored as sent, control characters out."""
    found, decoded = _scan(str(text or ''), query=False)
    if found:
        return '[redacted: key]'
    if decoded is None:
        return '[redacted: undecodable]'
    return clean_text(str(text or ''))
