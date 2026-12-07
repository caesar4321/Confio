"""A reply sent the way people chat: a few short messages, not one block.

The model separates its pieces with a blank line and puts a value to copy (a
number, a key, a link, a code) alone on its own line (prompts.py, "Largo").
Code only follows that layout: it never reads the words to decide where a
message ends. The one thing it looks at is shape: a line that is a single
token with a digit, or a link, goes out on its own so it can be copied whole.

Replies that carry a card, a question to answer or a chip stay one message
(service.ask decides): everything that binds to "the reply" binds to one row.
"""
import re

MAX_PIECES = 4
# A list stays with the line that introduces it, and with its own items.
_ITEM = re.compile(r'^\s*(?:[-•*·]|\d{1,2}[.)])\s+')
# A value to copy: one token of 8+ characters, nearly all letters and digits, with a digit (a CLABE, an order
# number, a key, a phone), a link, or spaced digit groups ("0121 8000 0118"). Amounts, dates and percentages stay
# with their words ("US$1.250,00", "12/12/2026", "0,5%").
_LINK = re.compile(r'^(?:https?://|www\.)\S+$', re.IGNORECASE)
_GROUPED = re.compile(r'^\d{2,6}(?: \d{2,6}){2,}$')
_WRAP = '*`«»"\'“”'


def _value(line):
    value = line.strip().rstrip('.,;').strip().strip(_WRAP).strip().rstrip('.,;')
    if not _LINK.match(value):
        return value
    value = value.rstrip('.,;')
    while value.endswith(')') and value.count(')') > value.count('('):   # «(ver https://x.co)»: its own ")" stays
        value = value[:-1].rstrip('.,;')
    return value


def _introduces(text):
    """Words that lead into what follows: they end in a colon («**Pasos:**») or are a heading («### Opciones»)."""
    last = (text or '').rstrip().split('\n')[-1].strip()
    return last.startswith('#') or last.strip('*_ ').endswith(':')


def _copyable(line):
    value = _value(line)
    if not value or len(value) > 200:
        return False
    if _LINK.match(value) or _GROUPED.match(value):
        return True
    if len(value) < 8 or any(ch.isspace() for ch in value) or not any(ch.isdigit() for ch in value):
        return False
    plain = sum(ch.isalnum() for ch in value)
    return plain / len(value) >= 0.85


def _stands_alone(line, before):
    """A value line leaves its paragraph only where it is plainly set apart: digit groups, or after
    words that introduce it ("Tu CLABE es:"). Elsewhere, a link too, it is part of a sentence that wraps."""
    value = _value(line)
    return _copyable(line) and (_GROUPED.match(value) or (before is not None and _introduces(before)))


def _paragraphs(body):
    return [p.strip('\n') for p in re.split(r'\n[ \t]*\n', body or '') if p.strip()]


def _is_list(paragraph):
    return bool(_ITEM.match(paragraph))


def pieces(body):
    """The reply as the messages it goes out in, in order. One piece = send it as it is."""
    if not (body or '').strip():
        return []
    if '```' in body:
        return [body]   # a code block is never cut
    paragraphs = _paragraphs(body)
    # A paragraph's own lines: a value to copy on a line of its own (after or before words) leaves it.
    split = []
    for paragraph in paragraphs:
        lines = paragraph.split('\n')
        if len(lines) == 1 and _copyable(paragraph):
            split.append(('value', _value(paragraph)))
            continue
        text = []
        for i, line in enumerate(lines):
            if not _is_list(paragraph) and _stands_alone(line, lines[i - 1] if i else None):
                if text:
                    split.append(('text', '\n'.join(text)))
                    text = []
                split.append(('value', _value(line)))
            elif line.strip():
                text.append(line)
        if text:
            split.append(('text', '\n'.join(text)))
    # A list goes with the rest of its items, and words that end in a colon with what they introduce (a value
    # to copy excepted: it goes alone).
    joined = []
    for kind, text in split:
        if joined and kind == 'text' and joined[-1][0] == 'text' and (
                _introduces(joined[-1][1])
                or (_is_list(text) and _is_list(joined[-1][1].rstrip().split('\n')[-1]))):
            joined[-1] = ('text', f'{joined[-1][1]}\n{text}')
        else:
            joined.append((kind, text))
    # Too many: the last text pieces fold together (values stay alone, the start stays as it is).
    while len(joined) > MAX_PIECES:
        for i in range(len(joined) - 1, 0, -1):
            if joined[i][0] == 'text' and joined[i - 1][0] == 'text':
                joined[i - 1:i + 1] = [('text', f'{joined[i - 1][1]}\n\n{joined[i][1]}')]
                break
        else:
            # Values in between everywhere: what is past the limit goes as one last message.
            tail = '\n\n'.join(text for _, text in joined[MAX_PIECES - 1:])
            joined = joined[:MAX_PIECES - 1] + [('text', tail)]
    return [text for _, text in joined]
