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
from email.header import decode_header, make_header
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
    if '=?' in name:   # written the old way: «=?utf-8?q?reporte.pdf?=» is «reporte.pdf», as it would leave
        try:
            name = str(make_header(decode_header(name)))
        except Exception:  # noqa: BLE001 - as it came, then
            pass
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
    """The first words of it, for the list (what she opens is shown_body)."""
    found = text._bodies(as_gmail(raw)['payload'])   # noqa: SLF001 - the same capped walk as Gmail's
    plain = text._tidy('\n'.join(body for mime, body in found if mime == 'text/plain'))   # noqa: SLF001
    rich = text._tidy('\n'.join(text.html_to_text(_with_hrefs(body))   # noqa: SLF001
                                 for mime, body in found if mime == 'text/html'))
    return text._best_body(plain, rich)   # noqa: SLF001


MAX_TEXT_PARTS = 200    # parts whole_body looks at


def bare_link(word) -> str:
    """Without what stands around it. A closing parenthesis the link itself opened is part of it: «…/Plan_(A)»."""
    around = text._EDGE_PUNCTUATION + '<>'   # noqa: SLF001
    word = word.lstrip(around)
    while word and word[-1] in around and not (word[-1] == ')' and word.count('(') >= word.count(')')):
        word = word[:-1]
    return word


def bare_address(word) -> str:
    """An address without what stands around it. «!ana@…», «'ana@…» and «_ana@…» are other mailboxes than «ana@…»: a sign
    one can begin with goes only as half of a pair."""
    around = '.,;:()[]<>"«»“”¿¡…|•'
    word = word.lstrip(around)
    word = word.rstrip(around + '!?' + ('' if word[:1] in "'*_`{‘" else "'*_`{}="))
    for left, right in ("''", '‘’', '``', '**', '__', '{}'):
        if word[:1] == left:
            word = word[1:-1] if word[-1:] == right else word.rstrip("'*_`{}=’")
            break
    return word.strip(around)


_LABEL = re.compile(r'ref(?:er[eê]ncia|erence)?|c[oó]digo|code|clave|chave|key|id|folio|localizador|locator|pnr|pedido|orden|order|reserva|booking'
                    r'|ticket|gu[ií]a|tracking|cup[oó]n|cupom|coupon', re.IGNORECASE)
_COIN_WORD = r'(?:d[oó]lares|d[oó]lar|soles|pesos|euros|reais|bol[ií]vares|bolivianos)'
_YES_NO = re.compile(r'no|n[ãa]o|not|never|nunca|jam[áa]s|s[íi]|sim|yes|don.t', re.IGNORECASE)


def _rows(text_) -> list:
    """[(line, _words)]: a label at the end of a line («Referencia:») is of the next one's value."""
    out, before = [], ()
    lines = text_.split('\n')
    ahead, following = [()] * len(lines), ()   # the first words of the next line that says something: «-», then «150 USD»
    for at in range(len(lines) - 1, -1, -1):
        ahead[at] = following
        following = tuple(lines[at].split()[:2]) or following
    for line, after in zip(lines, ahead):
        row = _words(line, before, after)
        out.append((line, row))
        before = (*before, *row)[-2:]
    return out


# «hotel.example?ref=Abc»: a link with no slash; its case is part of it.
_QUERY = re.compile(r'\w\.[^\W\d_]{2,}(?::\d+)?[?#][^\s?#]*\w')


# «(150 USD)» in an account is what is owed, never «150 USD»; «foto(1).jpg» and «(555) 123-4567» are not amounts.
_OWED = re.compile(r"(?<!\S)\(\s*((?:[^\d\s()]{1,10}\s*)?\d[\d.,']*(?:\s*[^\d\s()]{1,10})?)\s*\)(?!\s?\d|\S*\w)")


def _words(line, before=(), ahead=()) -> tuple:
    """Coins, signs, addresses and links count («$80» is not «€80»; a page's case too); a sentence's own marks and
    spacing do not. `before`: the last two words of the lines above."""
    edges = '.,;:!()[]{}*_"\'«»“”¡¿|=•'   # not «?»: a question is not its statement

    def bare(word):
        if '/' in word or _QUERY.search(word):   # a link is whole: «/order_» is not «/order»; only what stands around it goes
            return bare_link(word)
        if '@' in word:
            return bare_address(word)
        if re.match(r'[<>]=|=[<>]|!=', word) or word.endswith('!='):   # «<= 100» is not «< 100», nor «!=100» «100»
            return word.rstrip('.,;:)') or word
        # «_ana@tienda.com» is not «ana@tienda.com», nor «_a1» «a1».
        exact = re.search(r'\d', word)
        whole, word = word, word.strip(edges.replace('_', '') if exact else edges).lstrip('?')
        if word[:1].isdigit() and whole[:whole.index(word)][-1:] in ('.', ','):
            word = f'.{word}'   # «.50» is not «50»
        # <https://...> is that link; «<100» and «>100» are not the same.
        return word[1:-1].strip(edges) if word[:1] == '<' and word[-1:] == '>' else word
    if re.match(r'\s*>+(?!\s*(?:\D{0,5}|' + _COIN_WORD + r'\s*)\d)', line, re.IGNORECASE):   # a quote's mark, not «> USD 150»
        line = line.lstrip('> \t')
    line = _OWED.sub(r'¬\1', line)
    line = re.sub(r'(?<=\S)\s+\?', '?', line)   # «¿la reserva ?» is a question too
    pairs, last = [], list(before)
    for raw in line.split():
        word = bare(raw)
        if word and any(_LABEL.fullmatch(one) for one in last[-2:]) and '/' not in word and '@' not in word:
            word = raw.strip(re.sub('[_=*]', '', edges)) or word   # a code's own signs: «_ABC» is not «ABC»
        pairs.append((word, raw))
        last += [word] if word else []
    pairs = [(word, raw) for word, raw in pairs if word]
    # The comma beside a yes or a no turns it round: «No, acepto» is not «No acepto».
    turns = [bool(_YES_NO.fullmatch(word)) for word, _raw in pairs]
    words = [f'{word},' if re.search(r'[,;:.!]$', raw) and (turns[at] or any(turns[at + 1:at + 2])) else word
             for at, (word, raw) in enumerate(pairs)]
    # A dash alone is a bullet or a pause, unless a number follows («- 100 USD»).
    # A code keeps its case («Código VIP» is not «Código vip», nor «aBcD» «abcd»); a heading all in capitals does not count.
    said = [word for word in words if any(ch.isalpha() for ch in word)]
    loud = len(said) > 1 and all(word.isupper() for word in said) and any(len(word) > 3 for word in said)   # «80 USD», «ABCD»: no heading
    named = lambda word: (len(word) > 1 and word.isupper() and not loud) or re.search(r'[a-zà-ÿ][A-Z]', word)   # noqa: E731
    folds = lambda word: '/' not in word and not _QUERY.search(word) and ('@' in word or not re.search(r'\d', word)) and ('@' in word or not named(word))   # noqa: E731
    # What follows «Referencia» or «código» is one, whatever it looks like.
    led = [*before, *words]
    coded = [any(_LABEL.fullmatch(one) for one in led[max(0, at - 2):at]) for at in range(len(before), len(led))]
    kept = tuple(word.casefold() if folds(word) and not code else word for word, after, code in zip(words, [' '.join([*words[at + 1:at + 3], *ahead][:2]) for at in range(len(words))], coded)
                 if word not in ('-', '–', '—') or re.match(r'(?:\D{0,4}|' + _COIN_WORD + r')\s?\d', after, re.IGNORECASE))
    # «1 200 USD» is one number: never the same words as «Habitación 1» over «200 USD».
    return tuple(f'·{word}' if at and re.search(r'(?:^|\D)\d{1,3}$', kept[at - 1]) and re.match(r'\d{3}(?!\d)', word) else word
                 for at, word in enumerate(kept))


def _middle(lines, rows, few) -> list:
    """The lines of one form where the two part, without the start and the end they share (a long footer), and two above
    for what they are about. Nothing when they are longer than `few`."""
    lines = [(line, row) for line, row in lines if row]
    start = end = 0
    while start < min(len(lines), len(rows)) and lines[start][1] == rows[start]:
        start += 1
    while end < min(len(lines), len(rows)) - start and lines[-1 - end][1] == rows[-1 - end]:
        end += 1
    apart = [line for line, _row in lines[start:len(lines) - end]]
    return [line for line, _row in lines[max(0, start - 2):start] if len(line) <= 200] + apart if sum(map(len, apart)) <= few else []


def _only_in(other, best, few=None) -> list:
    """The two forms of one text should say the same. What only the other one says, line by line, is read as well; two
    short ones that differ («hay», «no hay») are both read whole. A line is in `best` only as a whole line of it, or with
    its neighbours as whole lines (each form wraps where it likes): «Hay lugar» is not in «No hay lugar».
    `few`: nothing when what differs is longer than that."""
    lines, rows = _rows(other), [row for _line, row in _rows(best)]
    whole, theirs = [word for row in rows for word in row], [word for _line, row in lines for word in row]
    if not theirs or theirs == whole:
        return []
    if max(sum(map(len, whole)), sum(map(len, theirs))) <= 500 and (few is None or len(other) <= few):
        return [other]
    starts, ends, at = {}, set(), 0
    for row in rows:
        if row:
            found = starts.setdefault(row[0], [])
            if len(found) < 50:   # hostile repetition: past that a line is read twice, never lost
                found.append(at)
            at += len(row)
            ends.add(at)
    covered, open_at = set(), {}   # open_at: {where a run of lines has got to in `best`: its first line}
    for number, (_line, row) in enumerate(lines):
        if not row:
            covered.add(number)
            continue
        # The runs already going first; a hundred at most, as above.
        going, following = {**open_at, **{start: number for start in starts.get(row[0], ()) if start not in open_at}}, {}
        for start, first in going.items():
            end = start + len(row)
            if tuple(whole[start:end]) != row:
                continue
            if end in ends:
                covered.update(range(first, number + 1))
                first = number + 1
            if len(following) < 100:
                following[end] = min(first, following.get(end, first))
        open_at = following
    # The same lines in another order are other news: whose price each one is («Doble», «80», «Simple», «60»).
    rest = iter(whole)
    if not all(word in rest for number, (_line, row) in enumerate(lines) if number in covered for word in row):
        return [other] if few is None else _middle(lines, [row for row in rows if row], few)
    # Two lines together here and apart there: the price may be another's («Doble», «60 USD» beside «Doble», «80 USD»,
    # «Simple», «60 USD»).
    joined = {tuple(whole[at:at + size]) for size in (2, 3, 4) for at in range(len(whole) - size + 1)}
    said, loose = [number for number, (_line, row) in enumerate(lines) if row], set()
    for one, after in zip(said, said[1:]):
        first, second = lines[one][1], lines[after][1]
        if one in covered and after in covered and first[-2:] + second[:2] not in joined:
            loose |= {one, after}
    # A «No» on a line of its own beside this one, which only `best` has: «Hay disponibilidad» alone says the opposite.
    spoken, turned = {tuple(theirs[at:at + size]) for size in (2, 3) for at in range(len(theirs) - size + 1)}, set()
    full = [row for row in rows if row]
    heads, tails, opens, closes = {}, {}, set(), set()
    for number in covered:
        if lines[number][1]:
            heads.setdefault(lines[number][1][:2], set()).add(number)
            tails.setdefault(lines[number][1][-2:], set()).add(number)
    for at, row in enumerate(full):
        # A sign alone is one too: «-», then «100 USD».
        sign = len(row) == 1 and row[0] in ('-', '–', '—', '−', '+')
        if sign and at + 1 < len(full) and (row + full[at + 1][:2]) not in spoken:
            opens.add(full[at + 1][:2])
        if len(row) == 1 and _YES_NO.fullmatch(row[0].rstrip(',')):
            if at + 1 < len(full) and (row + full[at + 1][:2]) not in spoken:
                opens.add(full[at + 1][:2])
            if at and (full[at - 1][-2:] + row) not in spoken:
                closes.add(full[at - 1][-2:])
    turned.update(*(heads.get(one, ()) for one in opens), *(tails.get(one, ()) for one in closes))
    loose |= turned
    # Any words may be such a pair («Desayuno», «Extra»). Where that is too much to show, those with a number, a yes or a no.
    sure = {number for number in loose if any(re.search(r'\d', word) or _YES_NO.fullmatch(word.rstrip(',')) for at in (
        number - 1, number, number + 1) if at in loose for word in lines[at][1])} | turned
    size = lambda left: sum(len(line) for number, (line, _row) in enumerate(lines) if number not in left)   # noqa: E731
    covered = next((left for left in (covered - loose, covered - sure) if few is None or size(left) <= few), None)
    if covered is None:
        return []
    # With the short lines around it: «90 USD» alone does not say of which room.
    near = {at for number in range(len(lines)) if number not in covered for at in range(number - 3, number + 3)}
    return [line for number, (line, row) in enumerate(lines) if number not in covered or (row and number in near and len(line) <= 200)]


FEW = 500   # characters
READ_BYTES = 2_000_000   # what the app shows of one mail: the tarea sends her there for what it could not read whole


def shown_body(raw: bytes):
    """(text, whether some is missing): all she reads in the app, each part once. Her own mail, so codes and links stay.
    Plain text, HTML reduced to text: no remote images, scripts or tracking pixels ever load."""
    return whole_body(raw, READ_BYTES, both=False)


def whole_body(raw: bytes, limit=text.MAX_TOTAL_BYTES, both=True):
    """(text, whether some of it is missing), for a tarea's turn: an answer may be at the very end, or in any part (a
    phone's text after each photo, a footer added as its own HTML). Only the forms of one same text
    (multipart/alternative) are chosen between; everything else is read, in order. Files are not text; an attached mail
    is. Up to 200 KB of text in 200 parts: past that, it says so. `both`: also what only the other form says, however
    much; else only a little of it («Son 80 USD» beside a page's footer), never a newsletter twice."""
    left = {'bytes': limit, 'parts': MAX_TEXT_PARTS}
    missing = []

    def read(part, depth):
        if left['parts'] <= 0 or depth > MAX_DEPTH:
            missing.append(part)
            return ''
        left['parts'] -= 1
        kind = part.get_content_type()
        if part.is_multipart():
            children = part.get_payload()
            children = children if isinstance(children, list) else []
            if kind != 'multipart/alternative':
                return together(read(child, depth + 1) for child in children)
            plain, rich = [], []
            for child in children:
                (plain if child.get_content_type() == 'text/plain' else rich).append(read(child, depth + 1))
            forms = together(plain), together(rich)
            best = text._best_body(*forms)   # noqa: SLF001
            other = forms[1] if best == forms[0] else forms[0]
            return together([best, *_only_in(other, best, None if both else FEW)])
        if kind not in ('text/plain', 'text/html') or _filename(part):
            return ''
        try:
            data = part.get_payload(decode=True) or b''
        except Exception:  # noqa: BLE001
            missing.append(part)
            return ''
        if len(data) > left['bytes']:
            missing.append(part)
            data = data[:max(left['bytes'], 0)]
        left['bytes'] -= len(data)
        body = text._decode(data, _gmail_part(part, depth))   # noqa: SLF001
        body = text.html_to_text(_with_hrefs(body)) if kind == 'text/html' else body
        # A blank line stays: what they put apart is never read as one wrapped sentence (errands._without_quotes).
        return re.sub(r'\n{3,}', '\n\n', '\n'.join(' '.join(line.split()) for line in text.visible(body).split('\n'))).strip()

    def together(pieces):
        return '\n'.join(piece for piece in pieces if piece)
    return read(message(raw), 0), bool(missing)


# Each step stops at the next «<» or after so many characters: a mail of nothing but «<a href=…» is read in one pass.
_ANCHOR = re.compile(r'<a\b[^<>]{0,4000}>', re.IGNORECASE)
_HREF = re.compile(r'\bhref\s{0,20}=\s{0,20}["\']?(https?://[^"\'\s<>]{1,2000})', re.IGNORECASE)
_ANCHOR_END = re.compile(r'</a\s{0,20}>', re.IGNORECASE)


def _with_hrefs(html: str) -> str:
    """A button's address written after its words ("Confirmar (https://…)"): an HTML-only mail (Google's forwarding
    confirmation) keeps the link she must open. The app asks before opening any."""
    html, out, at = html[:2_000_000], [], 0
    for opened in _ANCHOR.finditer(html):
        if opened.start() < at:
            continue   # inside the words of the one before
        href = _HREF.search(opened.group(0))
        closed = _ANCHOR_END.search(html, opened.end(), opened.end() + 540) if href else None
        if closed is None:
            continue
        url, words = href.group(1), html[opened.end():closed.start()]
        out += [html[at:opened.start()], f'{words} ({url})' if url not in words else words]
        at = closed.end()
    return ''.join([*out, html[at:]])


def many_parts(raw: bytes) -> bool:
    """More parts than are looked at: some of its files may not be listed."""
    return len(_parts(message(raw))) >= MAX_PARTS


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
    headers, iCloud's (a domain of hers there too) or a To/Cc at those providers say so. A store's Bcc or a list mail is neither."""
    if written_to(raw, address):
        return False
    msg = message(raw)
    names = {str(name).lower() for name in list(msg.keys())[:MAX_HEADERS]}
    if names & {'x-forwarded-to', 'x-forwarded-for', 'x-gm-original-to'}:
        return True
    if any(_other_address(value, address) for value in (msg.get_all('original-recipient') or [])[:3]):
        return True
    for name in ('to', 'cc', 'delivered-to'):
        for value in (msg.get_all(name) or [])[:5]:
            for found in text.addresses(str(value)):
                if found.strip().lower().rpartition('@')[2] in _FORWARDING_HOSTS:
                    return True
    return False


def _other_address(value, address: str) -> str:
    """The first address in a forwarding header when it is not this mailbox's own (a +tag of it is its own), else ''."""
    # «rfc822;ana@...» is how the standard writes an Original-Recipient.
    words = str(value)[:1000].rpartition(';')[2].replace(',', ' ').split()
    found = text.addresses(words[0].strip('<>').lower()) if words else []
    if len(found) != 1 or found[0].count('@') != 1:
        return ''
    local, _, host = found[0].partition('@')
    return '' if f"{local.split('+', 1)[0]}@{host}" == address.lower() else found[0]


def came_through(raw: bytes, address: str) -> str:
    """Which of her other addresses it was sent to before it was forwarded here («para julian@tienda.example»), or ''.
    Only what a forwarding provider writes: Gmail's X-Forwarded-For (her account, then this one), iCloud's
    Original-Recipient (a domain of hers there too). Never To, Cc or Delivered-To: they can name a list.
    For showing only: whoever writes the mail can write these headers too."""
    msg = message(raw)
    for value in (msg.get_all('x-forwarded-for') or [])[:3]:
        # «hers this-one»: one that names another destination is an earlier forward, between other people's mail.
        words = str(value)[:1000].replace(',', ' ').split()
        if len(words) == 2 and '@' in words[1] and not _other_address(words[1], address):
            return _other_address(words[0], address)
    for value in (msg.get_all('original-recipient') or [])[:3]:
        other = _other_address(value, address)
        if other:
            return other
    return ''


def to_address(raw: bytes, address: str) -> str:
    """Which address of hers it was sent to: another one that forwards here, this one when its To or Cc names it, or ''
    when nothing says."""
    return came_through(raw, address) or (address.lower() if written_to(raw, address) else '')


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
    dkim_thread: those whose signature also covers the one Subject and the Content-Type (and the disposition
    that makes it a file): a mail that can join a tarea's
    thread (errands.on_mail). Not the To, which Microsoft 365 never signs; another unsigned header can only garble it.
    dkim_retry: the signers whose DNS did not answer (or the run's DNS time ran out), so they may yet verify: codes
    checks again only for a store among them.

    Our own reading (written_to, sent_at, the_code) and dkimpy's must see the same headers: where they differ (a
    bare CR, a header past what we count) the one we read need not be the one it verified, so never a code.
    """
    import dkim
    out = {'dkim': [], 'dkim_codes': [], 'dkim_thread': [], 'dkim_retry': []}
    names = _header_names(raw)
    if not names or names.count('from') != 1:
        return out   # whose is it? A second From is the one a reader may see
    ours = [str(name).lower() for name in message(raw).keys()]
    same = ours == names and len(names) <= MAX_HEADERS and not re.search(rb'\r(?!\n)', _head(raw))
    single = (same and all(names.count(name) == 1 for name in _CODE_HEADERS) and names.count('cc') <= 1
              and all(names.count(name) <= 1 for name in _CONTENT_HEADERS))
    once = (same and names.count('subject') == 1 and names.count('date') <= 1
            and all(names.count(name) <= 1 for name in _CONTENT_HEADERS))
    present = {name for name in names if name in _CONTENT_HEADERS or name == 'cc'}
    # What says how its text is read. An unsigned disposition that makes the whole mail a file would hide its words and
    # put a stranger's (the file's name) in their place.
    shape = {'subject', *({'content-type'} & present)}
    if 'content-disposition' in present and _filename(message(raw)):
        shape.add('content-disposition')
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
        if once and shape <= signed and domain not in out['dkim_thread']:
            out['dkim_thread'].append(domain)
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


def shown_address(sender) -> str:
    """The address in a sender as the index keeps it (text.Mail.sender: «Name <address>», or the address alone),
    lowercase, or ''. The name is not quoted there, so parseaddr loses it at a comma («Perez, Ana <ana@…>»); it never
    holds a '<', so the last <…> is the address."""
    shown = str(sender or '').strip()
    found = re.search(r'<([^<>\s]{3,254})>$', shown)
    address = found.group(1) if found else shown
    return address.lower() if text.ADDRESS.fullmatch(address) else ''


def reply_to(raw: bytes) -> str:
    """The one Reply-To address, or '' (none, several, or not a plain address: a reply goes to From then)."""
    values = message(raw).get_all('reply-to') or []
    found = text.addresses(str(values[0])) if len(values) == 1 else []   # capped and checked: it is hostile input
    return found[0].strip().lower() if len(found) == 1 else ''


def thread_ids(raw: bytes) -> dict:
    """{message_id, in_reply_to, references: [...]} of a mail, each a <...> id."""
    import re as _re
    msg = message(raw)
    # Capped, and no < inside an id: the header is hostile input and may be megabytes long. The last ones count.
    ids = lambda value: _re.findall(r'<[!-;=?-~]{1,250}>', str(value or '')[-8000:])   # noqa: E731
    own = ids(msg.get('message-id'))
    return {'message_id': own[0] if own else '', 'in_reply_to': (ids(msg.get('in-reply-to')) or [''])[0],
            'references': ids(msg.get('references'))[-20:]}
