"""Text and address helpers for the agent API's trail and logs: decoding a
URL part for the trail, keeping stored text free of control characters, and
validating IP addresses. (A key is a public address and a request carries
only a signature: nothing in a URL or a header can be a secret of ours.)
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


DECODE_ROUNDS = 10


def _decoded(text: str, *, query: bool = True):
    """The URL part decoded until it settles, None when it still changes
    after DECODE_ROUNDS (no honest client). '+' is a space only in a query."""
    from urllib.parse import unquote, unquote_plus

    decode = unquote_plus if query else unquote
    for _ in range(DECODE_ROUNDS + 1):
        decoded = decode(text)
        if decoded == text:
            return text
        text = decoded
    return None


_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def clean_text(text: str) -> str:
    """Control characters out: Postgres text cannot hold NUL, and a row that
    fails to save would take the call out of the trail."""
    return _CONTROL.sub('\ufffd', text or '')


def _redact(text: str, *, query: bool = True) -> str:
    """A URL part for the trail and the log: a query string stored decoded,
    a path as the server gave it (already decoded once: decoding it again
    would record %2541 as A); control characters replaced."""
    if query:
        decoded = _decoded(text, query=True)
        return '[redacted: undecodable]' if decoded is None else clean_text(decoded)
    return clean_text(text)


def redact_value(text: str) -> str:
    """A header value for the trail (User-Agent), control characters out."""
    return clean_text(str(text or ''))
