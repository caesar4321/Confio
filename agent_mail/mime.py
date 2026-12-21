"""A raw mail (RFC 5322 bytes, as Mail Manager wrote it) in the shapes the rest needs.

All of it is hostile input. The bodies go through assistant/gmail/text.py, which caps sizes and keeps every pattern
linear; here only headers and the part tree are walked, both capped.
"""
import base64
import email
import email.policy
import hashlib
import re
import time
from datetime import datetime, timezone

from assistant.gmail import text

MAX_HEADERS = 200
MAX_PARTS = 60
MAX_DEPTH = 10
MAX_SIGNATURES = 3   # DKIM signatures checked per mail
_DOMAIN = re.compile(r'[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+')
_FOR = re.compile(r'\bfor\s+<?([^\s<>;]{3,320})>?\s*;', re.IGNORECASE)


def message(raw: bytes):
    try:
        return email.message_from_bytes(raw, policy=email.policy.compat32)
    except RecursionError as exc:   # parts nested thousands deep: refused, never filed (ingest drops it)
        raise ValueError('mail nested too deep') from exc


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _header_items(msg):
    return [(str(name).lower(), str(value)) for name, value in list(msg.items())[:MAX_HEADERS]]


def _parts(msg):
    """[(part, depth)], breadth first, capped."""
    out, queue = [], [(msg, 0)]
    while queue and len(out) < MAX_PARTS:
        part, depth = queue.pop(0)
        out.append((part, depth))
        if part.is_multipart() and depth < MAX_DEPTH:
            payload = part.get_payload()
            if isinstance(payload, list):
                queue.extend((child, depth + 1) for child in payload[:MAX_PARTS])
    return out


def _filename(part) -> str:
    try:
        name = part.get_filename() or ''
    except Exception:  # noqa: BLE001 - a malformed parameter is no name
        name = ''
    name = text.one_line(str(name), 120)
    disposition = str(part.get('content-disposition') or '').lower()
    if not name and disposition.startswith('attachment'):
        name = 'adjunto'
    return name


def _gmail_part(part, depth):
    data = None
    if not part.is_multipart():
        try:
            raw = part.get_payload(decode=True) or b''
        except Exception:  # noqa: BLE001
            raw = b''
        data = base64.urlsafe_b64encode(raw).decode()
    return {'mimeType': part.get_content_type(), 'filename': _filename(part),
            'headers': [{'name': name, 'value': value} for name, value in _header_items(part)[:30]],
            'body': {'data': data} if data else {}, 'parts': []}


def as_gmail(raw: bytes, received_at=None) -> dict:
    """The shape assistant/gmail/text.parse reads (Gmail's API JSON), so every defence there applies here."""
    msg = message(raw)
    built = {}
    walked = _parts(msg)
    for part, depth in walked:
        built[id(part)] = _gmail_part(part, depth)
    for part, depth in walked:
        if part.is_multipart() and depth < MAX_DEPTH:
            payload = part.get_payload()
            if isinstance(payload, list):
                # Only the parts the capped walk took.
                built[id(part)]['parts'] = [built[id(child)] for child in payload[:MAX_PARTS] if id(child) in built]
    root = built[id(msg)]
    root['headers'] = [{'name': name, 'value': value} for name, value in _header_items(msg)]
    when = received_at or datetime.now(timezone.utc)
    return {'id': digest(raw)[:24], 'threadId': '', 'internalDate': str(int(when.timestamp() * 1000)),
            'labelIds': [], 'payload': root}


def parse(raw: bytes, received_at=None):
    """text.Mail: sender, subject, body (plain, unmasked), for_model() (masked)."""
    return text.parse(as_gmail(raw, received_at))


def readable_body(raw: bytes) -> str:
    """The text she reads in the app: her own mail, so codes and links stay. Plain text, HTML reduced to text: no
    remote images, scripts or tracking pixels ever load."""
    found = text._bodies(as_gmail(raw)['payload'])   # noqa: SLF001 - the same capped walk as Gmail's
    plain = text._tidy('\n'.join(body for mime, body in found if mime == 'text/plain'))   # noqa: SLF001
    rich = text._tidy('\n'.join(text.html_to_text(_with_hrefs(body))   # noqa: SLF001
                                 for mime, body in found if mime == 'text/html'))
    return text._best_body(plain, rich)   # noqa: SLF001


_ANCHOR = re.compile(r'<a\b[^>]{0,2000}?\bhref\s*=\s*["\']?(https?://[^"\'\s>]{1,2000})[^>]{0,2000}>(.{0,500}?)</a\s*>',
                     re.IGNORECASE | re.DOTALL)


def _with_hrefs(html: str) -> str:
    """A button's address written after its words ("Confirmar (https://…)"): an HTML-only mail (Google's forwarding
    confirmation) keeps the link she must open. The app asks before opening any."""
    def keep(match):
        url, words = match.group(1), match.group(2)
        return f'{words} ({url})' if url not in words else words
    return _ANCHOR.sub(keep, html[:2_000_000])


def attachments(raw: bytes) -> list:
    """[{index, name, size, type}] for parts that are files."""
    out = []
    for index, (part, _depth) in enumerate(_parts(message(raw))):
        if part.is_multipart():
            continue
        name = _filename(part)
        if not name:
            continue
        try:
            size = len(part.get_payload(decode=True) or b'')
        except Exception:  # noqa: BLE001
            size = 0
        out.append({'index': index, 'name': name, 'size': size, 'type': part.get_content_type()})
    return out


def attachment(raw: bytes, index: int):
    """(name, type, bytes) of the file at that index, or None."""
    for at, (part, _depth) in enumerate(_parts(message(raw))):
        if at == index and not part.is_multipart() and _filename(part):
            return _filename(part), part.get_content_type(), part.get_payload(decode=True) or b''
    return None


def recipients(raw: bytes, domain: str) -> list:
    """The address at our domain this mail was delivered for, from the receiving server's own Received line (the
    topmost: it holds the envelope recipient, Bcc and forwarding included). [] when that line names none: the To and
    Cc a sender writes never decide whose mailbox a mail goes into (a forwarded mail can name someone else's)."""
    received = message(raw).get_all('received') or []
    if received:
        match = _FOR.search(str(received[0])[:2000])
        if match and match.group(1).strip().lower().endswith('@' + domain.lower()):
            return [match.group(1).strip().lower()]
    return []


def delivered_at(raw: bytes):
    """When our receiving server took it, from its own (topmost) Received line: it survives a hold and a release,
    which give the S3 copy a new date. None when that line has no readable date."""
    from email.utils import parsedate_to_datetime
    received = message(raw).get_all('received') or []
    if not received:
        return None
    try:
        found = parsedate_to_datetime(str(received[0])[:2000].rpartition(';')[2].strip())
    except (TypeError, ValueError, IndexError):
        return None
    return found if found is not None and found.tzinfo is not None else None


def recipient_count(raw: bytes) -> int:
    """How many addresses its To and Cc name together."""
    msg = message(raw)
    return sum(len(text.addresses(str(value))) for name in ('to', 'cc') for value in (msg.get_all(name) or [])[:5])


def written_to(raw: bytes, address: str) -> bool:
    """Its own To or Cc names this address (a +tag allowed): a store's code mail is written to whoever asked; one
    re-sent here from someone else's inbox is not. Those headers are what the sender's DKIM signature covers."""
    local, _, host = str(address or '').lower().rpartition('@')
    msg = message(raw)
    for name in ('to', 'cc'):
        for value in (msg.get_all(name) or [])[:5]:
            for found in text.addresses(str(value)):
                their_local, _, their_host = found.strip().lower().rpartition('@')
                if their_host == host and their_local.split('+', 1)[0] == local:
                    return True
    return False


_FORWARDING_HOSTS = {'gmail.com', 'googlemail.com', 'icloud.com', 'me.com', 'mac.com'}


def forwarded_from_own_mail(raw: bytes, address: str) -> bool:
    """Forwarded here from her own Gmail or iCloud (counts only): not written to this address, and Gmail's forwarding
    headers or a To/Cc at those providers say so. A store's Bcc or a list mail is neither."""
    if written_to(raw, address):
        return False
    msg = message(raw)
    names = {str(name).lower() for name in list(msg.keys())[:MAX_HEADERS]}
    if names & {'x-forwarded-to', 'x-forwarded-for', 'x-gm-original-to'}:
        return True
    for name in ('to', 'cc', 'delivered-to'):
        for value in (msg.get_all(name) or [])[:5]:
            for found in text.addresses(str(value)):
                if found.strip().lower().rpartition('@')[2] in _FORWARDING_HOSTS:
                    return True
    return False


def sent_at(raw: bytes):
    """Its Date header as an aware datetime, or None."""
    from email.utils import parsedate_to_datetime
    try:
        value = parsedate_to_datetime(str(message(raw).get('date') or ''))
    except (TypeError, ValueError, IndexError):
        return None
    return value if value is not None and value.tzinfo is not None else None


DNS_SECONDS = 2   # per lookup; MAX_SIGNATURES of them at most per mail
# What a code mail must have once, each covered by the verified signature: a header added above a signed one is what
# a reader sees first, and DKIM verifies the one below.
_CODE_HEADERS = ('from', 'to', 'date', 'subject')   # each exactly once
_CODE_SIGNED = ('from', 'to', 'subject')   # covered by the signature (many senders leave Date out of h=)
# The signature's own time (t=, signed) must be this recent for a code; one without t= must sign Date instead.
SIGNED_WITHIN = 600
# Which body text we read: each at most once, and signed when there (an added one above the signed one would choose
# the part, the encoding, or hide the body).
_CONTENT_HEADERS = ('content-type', 'content-transfer-encoding', 'content-disposition', 'mime-version')


def _dns(name, timeout=DNS_SECONDS):
    """The TXT record dkimpy asks for (bytes in, bytes out). None only when DNS says there is none (no such name,
    no TXT); a server failure or timeout raises, so the signer is looked at again (dkimpy's own adapter turns
    SERVFAIL into None, a definite no)."""
    import dns.exception
    import dns.resolver
    try:
        answer = dns.resolver.resolve(name.decode('utf-8') if isinstance(name, bytes) else name, 'TXT',
                                      lifetime=timeout, search=False)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return None
    except (dns.resolver.NoNameservers, dns.exception.Timeout, dns.resolver.LifetimeTimeout) as exc:
        raise TimeoutError(type(exc).__name__) from None
    for record in answer:
        return b''.join(record.strings)
    return None


def _header_names(raw: bytes):
    """The header names as dkimpy reads them (what it verifies), or None when it cannot."""
    import dkim
    try:
        headers, _body = dkim.rfc822_parse(raw)
    except Exception:  # noqa: BLE001
        return None
    return [name.decode('ascii', 'replace').strip().lower() for name, _value in headers]


def _head(raw: bytes) -> bytes:
    ends = [at for at in (raw.find(b'\r\n\r\n'), raw.find(b'\n\n')) if at >= 0]
    return raw[:min(ends)] if ends else raw


def dkim_check(raw: bytes, dns_until=None) -> dict:
    """The DKIM signatures on this mail that we verified ourselves (the key from the signer's DNS, over the bytes we
    hold): no header a server or the sender wrote is believed (SES copies the sender's HELO and MAIL FROM into its
    Authentication-Results).

    dkim: domains whose verified signature covers the one From (what the list shows as verified).
    dkim_codes: those whose signature also covers the one To and Subject, and the Cc and content headers when there
    (each at most once; one Date): a mail that can be a sign-in code. A signature with l= (part of the body: text could follow) never counts.
    dkim_retry: the signers whose DNS did not answer (or the run's DNS time ran out), so they may yet verify: codes
    checks again only for a store among them.

    Our own reading (written_to, sent_at, the_code) and dkimpy's must see the same headers: where they differ (a
    bare CR, a header past what we count) the one we read need not be the one it verified, so never a code.
    """
    import dkim
    out = {'dkim': [], 'dkim_codes': [], 'dkim_retry': []}
    names = _header_names(raw)
    if not names or names.count('from') != 1:
        return out   # whose is it? A second From is the one a reader may see
    ours = [str(name).lower() for name in message(raw).keys()]
    same = ours == names and len(names) <= MAX_HEADERS and not re.search(rb'\r(?!\n)', _head(raw))
    single = (same and all(names.count(name) == 1 for name in _CODE_HEADERS) and names.count('cc') <= 1
              and all(names.count(name) <= 1 for name in _CONTENT_HEADERS))
    present = {name for name in names if name in _CONTENT_HEADERS or name == 'cc'}
    count = names.count('dkim-signature')
    answers = {}

    def lookup(name, timeout=DNS_SECONDS):
        # dkimpy hands bytes and its DNS adapter decodes them itself: passed on as they came.
        text_name = name.decode('ascii', 'replace') if isinstance(name, bytes) else str(name)
        if text_name not in answers:
            signer = text_name.rpartition('._domainkey.')[2].strip('.').lower()
            if dns_until is not None and time.monotonic() > dns_until:
                answers[text_name] = None   # this run's DNS time is spent: looked at again when a code needs it
                if signer not in out['dkim_retry']:
                    out['dkim_retry'].append(signer)
                return None
            try:
                answers[text_name] = _dns(name, timeout=timeout)
            except Exception:  # noqa: BLE001 - unknown, not "no key": kept for a second look
                answers[text_name] = None
                if signer not in out['dkim_retry']:
                    out['dkim_retry'].append(signer)
        return answers[text_name]
    try:
        checker = dkim.DKIM(raw, minkey=1024, timeout=DNS_SECONDS)
    except Exception:  # noqa: BLE001 - a mail it cannot parse is simply not verified
        return out
    for idx in range(min(count, MAX_SIGNATURES)):
        try:
            if not checker.verify(idx=idx, dnsfunc=lookup):
                continue
            fields = checker.signature_fields or {}
            if b'l' in fields:
                continue
            domain = checker.domain.decode('ascii').lower().strip('.')
            signed = {part.strip().lower() for part in fields.get(b'h', b'').decode('ascii', 'replace').split(':')}
        except Exception:  # noqa: BLE001 - a broken or unknown signature verifies nothing
            continue
        if not _DOMAIN.fullmatch(domain) or 'from' not in signed:
            continue
        if domain not in out['dkim']:
            out['dkim'].append(domain)
        needed = set(_CODE_SIGNED) | present
        stamp = fields.get(b't')
        if stamp is not None:
            try:
                fresh = abs(time.time() - int(stamp)) <= SIGNED_WITHIN
            except ValueError:
                fresh = False
        else:
            fresh = 'date' in signed   # then sent_at's Date check is a signed one
        if single and fresh and needed <= signed and domain not in out['dkim_codes']:
            out['dkim_codes'].append(domain)
    return out


def dkim_domains(raw: bytes) -> list:
    return dkim_check(raw)['dkim']
