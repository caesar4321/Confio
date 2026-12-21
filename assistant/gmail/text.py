"""A Gmail message reduced to the little text a model may see.

All of it is hostile input. Sizes are capped before any pattern runs and every
pattern here is linear on what it gets: one crafted mail must not hold a worker.
(html.parser is not used: on Python 3.10 it is quadratic on unclosed tags.)

Secrets have two separate defences, so neither has to be perfect:
- codes are MASKED in every mail, whatever it is (a false hit costs a number);
- a mail is DROPPED only when delivering a code or a reset is what it does
  (a false hit here would cost the bill, so this one is narrow).
"""
import base64
import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.utils import getaddresses

from assistant.calendar_context import _HIDDEN

from . import config

MAX_PARTS = 20
MAX_TOTAL_BYTES = 200_000  # decoded, all parts together
MAX_DEPTH = 10
MAX_HEADER = 2000
MAX_BODY = 20_000
CODE = '[código]'

ADDRESS = re.compile(
    r"[A-Za-z0-9._%+'=&-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}", re.ASCII)
_ADDRESS_IN_TEXT = re.compile(r'(?<![\w.+-])[\w.+-]{1,64}@[\w.-]{1,255}')
_URL = re.compile(r'(?<![\w+.-])[a-z][a-z0-9+.-]{0,15}://\S+|(?<!\w)www\.\S+', re.IGNORECASE)
# Searched inside one word at a time. The label after the dot is letters, so amounts and dates stay.
_SITE = re.compile(r'[^\W_]\.(?:xn--|[^\W\d_]{2})', re.IGNORECASE)
_NOT_SITES = {'ee.uu', 'ee.uu.', 'ee.uu,', '(ee.uu.)', '(ee.uu)'}
_EDGE_PUNCTUATION = '()[]¿?¡!,;:."\'«»“”'
_DOTS = str.maketrans({chr(0x3002): '.', chr(0x2024): '.', chr(0xFF0E): '.', chr(0xFF61): '.'})

# Emoji joiner and presentation selector: kept, one at a time, so emoji and
# reply subjects survive. A run of them is a hidden channel and is dropped.
_JOINERS = {chr(0x200D), chr(0xFE0F)}
_MAX_MARKS = 4


def visible(value) -> str:
    out, marks, joiner = [], 0, False
    for char in str(value or ''):
        if char in _JOINERS:
            if not joiner and out:
                out.append(char)
                joiner = True
            continue
        category = unicodedata.category(char)
        if category in ('Cf', 'Cs') or _HIDDEN.match(char):
            continue
        if category[0] == 'M':
            marks += 1
            if marks > _MAX_MARKS:
                continue  # also keeps normalisation linear
        else:
            marks = 0
        joiner = False
        out.append(' ' if category == 'Cc' and char != '\n' else char)
    return unicodedata.normalize('NFC', ''.join(out))


def one_line(value, limit=200) -> str:
    return ' '.join(visible(str(value or '')[:MAX_HEADER * 2]).split())[:limit]


def _folded(value) -> str:
    return unicodedata.normalize('NFKC', value).translate(_DOTS)


def _is_site(word) -> bool:
    plain = _folded(word)
    # "EE.UU.," and "(EE.UU.):" too: «Tu día» said "los ETF de [enlace] Bitcoin" (Alexander, 2026-12-13).
    return (bool(_SITE.search(plain)) and plain.lower() not in _NOT_SITES
            and plain.lower().strip(_EDGE_PUNCTUATION) not in _NOT_SITES)


def redact_links(value) -> str:
    parts = re.split(r'(\s+)', _URL.sub('[enlace]', value))
    return ''.join('[enlace]' if part and not part.isspace() and _is_site(part) else part for part in parts)


# More dots that render as one: only for text we show beside our own words.
_MORE_DOTS = str.maketrans({chr(code): '.' for code in (0x06D4, 0x00B7, 0xA4F8, 0x2027, 0x30FB, 0x0701, 0x0702)})
# Five digits with anything but a letter between them: a dash of any kind does not save a phone.
_LONG_NUMBER = re.compile(r'\d(?:[\W_]*\d){4,}')
# A title with this many digits in all is carrying a number in pieces.
_MANY_DIGITS = 8
_HANDLE = re.compile(r'(?<!\w)@\w{3,}')


def strict_line(value, limit, numbers=False) -> str:
    """A stranger's words shown in the app: one line, no link or address, and no phone, account or code.

    Stricter than an answer: joiners go (they hide a dot from the site rule), compatibility forms are folded,
    and every number is dropped unless `numbers`, which keeps short ones ("Sala 3", "15:00").
    """
    clean = ''.join(char for char in visible(str(value or '')[:MAX_HEADER]) if char not in _JOINERS)
    clean = unicodedata.normalize('NFKC', clean).translate(_DOTS).translate(_MORE_DOTS)
    # Circled, superscript and Roman digits are numbers to a reader and not to \d. A mark NFKC could not
    # compose (Spanish accents are composed by now) only hides a dot or a digit from the rules below.
    clean = ''.join(char for char in clean if unicodedata.category(char) not in ('No', 'Nl', 'Mn', 'Me'))
    clean = _HANDLE.sub(' ', redact_for_answer(clean))
    if numbers and sum(char.isdigit() for char in clean) < _MANY_DIGITS:
        clean = _LONG_NUMBER.sub(' ', clean)
    else:
        clean = re.sub(r'\d[\d\s.,:/()+-]*', ' ', clean)
    clean = ' '.join(clean.split())
    if len(clean) > limit:
        clean = clean[:limit].rsplit(' ', 1)[0] + '…'
    return clean


def redact_for_answer(value) -> str:
    """An answer must not carry an address or a site planted in a mail."""
    folded = _folded(value) if '@' in _folded(value) else value
    return redact_links(_ADDRESS_IN_TEXT.sub('[correo]', folded))


# ---------------------------------------------------------------------- HTML

# html.unescape raises on references of thousands of digits.
_HUGE_REFERENCE = re.compile(r'&#(?:x[0-9a-f]{8,}|[0-9]{8,});?', re.IGNORECASE)
_TAG_NAME = re.compile(r'(/?)([a-z][a-z0-9]{0,15})', re.IGNORECASE)
_TAG_MARK = re.compile(r'[>"\']')
_QUOTED = re.compile(r'"[^"]*"|\'[^\']*\'')
_HIDDEN_ATTR = re.compile(r'(?<![\w-])hidden(?![\w-])', re.IGNORECASE)
_HIDDEN_STYLE = re.compile(
    r'(?<![\w-])(?:display\s{0,5}:\s{0,5}none|visibility\s{0,5}:\s{0,5}hidden'
    r'|opacity\s{0,5}:\s{0,5}0(?![\w.%])|max-height\s{0,5}:\s{0,5}0(?:px)?(?![\w.%]))', re.IGNORECASE)
_FONT_SIZE = re.compile(r'(?<![\w-])font-size\s{0,5}:\s{0,5}([0-9.]{1,6}|[a-z-]{1,12})', re.IGNORECASE)
_RAW = {name: re.compile(f'</{name}', re.IGNORECASE) for name in ('script', 'style', 'template', 'title')}
_FONT_SHORTHAND = re.compile(r'(?<![\w-])font\s{0,3}:[^;"\']{0,40}?(?<![\d.])([1-9]\d{0,2})(?:\.\d{1,2})?(?:px|pt|em|rem)', re.IGNORECASE)
# Opening one of these closes an open one of the same name.
_SELF_CLOSING = {'p', 'li', 'tr', 'td', 'th'}
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}
_BREAK = {'br', 'p', 'div', 'tr', 'li', 'table', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
_SPACE = {'td', 'th'}
_CLOSE_SEARCH = 256
_MAX_ATTRIBUTES = 8000


def _unescaped(value) -> str:
    return html.unescape(_HUGE_REFERENCE.sub('', value))


def _tag_end(markup, i) -> int:
    """The '>' that ends a tag, skipping quoted values. -1 when the tag never ends."""
    while True:
        mark = _TAG_MARK.search(markup, i)
        if not mark:
            return -1
        char = mark.group()
        if char == '>':
            return mark.start()
        # A quote opens a value only right after '='.
        before = markup[max(i, mark.start() - 6):mark.start()].rstrip()
        if not before.endswith('='):
            i = mark.end()
            continue
        closing = markup.find(char, mark.end())
        if closing < 0:
            return -1
        i = closing + 1


def html_to_text(markup) -> str:
    """Linear scan: every step moves forward, every search is a plain find.

    font-size:0 hides only until a descendant sets a size (MJML wraps every
    section that way). When that leaves nothing at all, the sizes came from a
    stylesheet we don't read: then font-size is ignored.
    """
    strict, loose = _scan(markup)
    return strict if strict.strip() else loose


def _scan(markup):
    strict, loose, open_tags = [], [], []
    hidden, i, end = 0, 0, len(markup)

    def zero():
        return bool(open_tags) and open_tags[-1][2]

    def emit(value, structural=False):
        if hidden:
            return
        loose.append(value)
        if structural or not zero():
            strict.append(value)

    while i < end:
        start = markup.find('<', i)
        if start < 0:
            start = end
        if not hidden and start > i:
            emit(_unescaped(markup[i:start]))
        if start >= end:
            break
        if markup.startswith('<!--', start):
            close = markup.find('-->', start + 4)
            if close < 0:
                break
            i = close + 3
            continue
        following = markup[start + 1:start + 2]
        if not (following.isalpha() or following in ('/', '!', '?')):
            emit('<')
            i = start + 1
            continue
        close = _tag_end(markup, start + 1)
        if close < 0:
            break  # an unfinished tag: nothing after it is text
        inside, i = markup[start + 1:min(close, start + 1 + _MAX_ATTRIBUTES)], close + 1
        match = _TAG_NAME.match(inside)
        if not match:
            continue
        closing, name = match.group(1), match.group(2).lower()
        if name in _BREAK:
            emit('\n', True)
        elif name in _SPACE:
            emit(' ', True)
        elif name == 'sup' and not closing and strict and strict[-1][-1:].isdigit():
            emit(',')  # 1.234<sup>56</sup> is 1.234,56
        if closing:
            lowest = max(len(open_tags) - _CLOSE_SEARCH, 0)
            for index in range(len(open_tags) - 1, lowest - 1, -1):
                if open_tags[index][0] == name:
                    hidden -= sum(1 for tag in open_tags[index:] if tag[1])
                    del open_tags[index:]
                    break
            continue
        if name in _RAW:
            found = _RAW[name].search(markup, i)
            if not found:
                break
            after = markup.find('>', found.end())
            if after < 0:
                break
            i = after + 1
        elif name not in _VOID:
            # HTML ignores '/>' on these: <div hidden/> opens a div.
            attributes = _unescaped(inside[match.end():])
            is_hidden = bool(_HIDDEN_STYLE.search(attributes) or _HIDDEN_ATTR.search(_QUOTED.sub('', attributes)))
            if name in _SELF_CLOSING and open_tags and open_tags[-1][0] == name:
                hidden -= open_tags.pop()[1]
            size = _FONT_SIZE.search(attributes) or _FONT_SHORTHAND.search(attributes)
            no_size = not size.group(1).strip('0.') if size else zero()
            open_tags.append((name, is_hidden, no_size))
            hidden += is_hidden
    return ''.join(strict), ''.join(loose)


# -------------------------------------------------------------------- secrets

# "clave" as a password, unless an ordinary noun comes right before it ("Fecha clave:", "Contactos clave:"). A
# denylist on purpose: an unknown word before it masks too much rather than too little ("Te paso clave: 482913").
_CLAVE = r'(?<!\bfecha )(?<!\bfechas )(?<!\bpunto )(?<!\bpuntos )(?<!\bdato )(?<!\bdatos )(?<!\bidea )(?<!\bideas )(?<!\btema )(?<!\btemas )(?<!\bmomento )(?<!\bmomentos )(?<!\baspecto )(?<!\baspectos )(?<!\bpregunta )(?<!\bpreguntas )(?<!\bcifra )(?<!\bcifras )(?<!\bfactor )(?<!\bfactores )(?<!\bpieza )(?<!\bpiezas )(?<!\bjugador )(?<!\bjugadores )(?<!\bpapel )(?<!\brol )(?<!\belemento )(?<!\belementos )(?<!\bmensaje )(?<!\bmensajes )(?<!\bindicador )(?<!\bindicadores )(?<!\bpasos )(?<!\binformación )(?<!\binformacion )(?<!\binformaciones )(?<!\bconcepto )(?<!\bconceptos )(?<!\bdetalle )(?<!\bdetalles )(?<!\bhito )(?<!\bhitos )(?<!\bsocio )(?<!\bsocios )(?<!\bzona )(?<!\bzonas )(?<!\bmercado )(?<!\bmercados )(?<!\bcliente )(?<!\bclientes )(?<!\bpersona )(?<!\bpersonas )(?<!\bárea )(?<!\barea )(?<!\báreas )(?<!\bareas )(?<!\bdecisión )(?<!\bdecision )(?<!\bdecisiones )(?<!\breunión )(?<!\breunion )(?<!\bevento )(?<!\beventos )(?<!\bdía )(?<!\bdia )(?<!\bdías )(?<!\bdias )(?<!\baño )(?<!\bano )(?<!\bobjetivo )(?<!\bobjetivos )(?<!\bmeta )(?<!\bmetas )(?<!\bprioridad )(?<!\bprioridades )(?<!\bresultado )(?<!\bresultados )(?<!\btarea )(?<!\btareas )(?<!\bcontacto )(?<!\bcontactos )(?<!\bproveedor )(?<!\bproveedores )(?<!\bdocumento )(?<!\bdocumentos )(?<!\bactor )(?<!\bactores )(?<!\bsector )(?<!\bsectores )(?<!\bcuenta )(?<!\bcuentas )(?<!\bproyecto )(?<!\bproyectos )(?<!\bproducto )(?<!\bproductos )(?<!\bacuerdo )(?<!\bacuerdos )(?<!\bcambio )(?<!\bcambios )(?<!\bpilar )(?<!\bpilares )(?<!\betapa )(?<!\betapas )clave'
_WORD = (r'(?:c[oó]digo|code|' + _CLAVE + r'|pin|nip|otp|senha|contrase[ñn]a|password|passcode|token|n[uú]mero de verifica\w{1,8}'
         r'|palabra\s+(?:de\s+seguridad|secreta|clave|de\s+entrega|de\s+retiro|de\s+recogida|de\s+verificaci[oó]n|de\s+confirmaci[oó]n)|safe\s*word|security\s+word)')   # "dile al repartidor la palabra de\s+seguridad\"
_CODE_WORD = re.compile(rf'\b{_WORD}\b', re.IGNORECASE)
# What a code looks like: 4–8 digits, 123-456, 4 8 2 9 1 3, or letters and digits mixed.
_TOKEN = re.compile(
    r'(?<![\w.,/$])(?<!\d[ -])(?:'
    r'(?!(?:19|20)\d\d(?!\d))\d{4,8}'
    r'|\d{3}[ -]\d{3}'
    r'|\d(?: \d){3,7}'
    r'|(?=[A-Z-]{0,11}\d)(?=[0-9-]{0,11}[A-Z])[A-Z0-9-]{5,12}'
    r')(?![\w/]|[.,]\d| \d)')
_MONEY_BEFORE = re.compile(   # a currency right after a number is that number's ("de 50 soles: 482913")
    r'(?<!\d)(?<!\d[ \t])(?<!\ben )(?<!\bin )(?<!\bem )(?:[$€]|\b(?:bs\.?|clp|cop|ars|usd|pyg|mxn|pen|brl|ves|uyu|eur|bob|gs\.?|s/|r\$|pesos|soles|reales|reais'
    r'|d[oó]lares|monto|total|valor|importe|amount'
    r'|cuota de|cuota|pagar|pague|saldo|pago de|m[ií]nimo|abono|deuda|l[ií]mite disponible|precio|pre[çc]o))[ \t:]{0,4}\Z', re.IGNORECASE)   # same line only (\Z: $ would pass a final newline)
_CURRENCIES = r'usd|mxn|cop|clp|ars|pen|brl|ves|bs|bob|uyu|pyg|eur|gs|pesos|soles|reales|reais|d[oó]lares|bol[ií]vares|guaran[ií]es'
_MONEY_AFTER = re.compile(
    rf'[ \t]{{0,2}}(?:{_CURRENCIES})\b(?![ \t]*:?[ \t]*[\d$])', re.IGNORECASE)
# Same line only ("482913\nPEN 1500" is no amount); whole words ("Copia" is not COP); and not a currency that opens
# the next amount ("Código de retiro: 482913 PEN 1500": PEN belongs to 1500).
_GIVEN_BEFORE = re.compile(r'\s{0,3}(?:es|is|é|e o|é o|como|as)\b', re.IGNORECASE)
_SIGN_IN = re.compile(
    r'iniciar sesi[oó]n|inicio de sesi[oó]n|\bsign[ -]in\b|\blog[ -]in\b|\blogin\b|para autorizar|to authorize'
    r'|fazer login|para entrar', re.IGNORECASE)
# Told to type it, with no code word ("Para continuar, introduce 482913"): masked (Codex, 2026-12-21), but never
# what makes a number a code to type in for her (agent_mail.codes: code words only).
_TYPE_IT = re.compile(
    r'\bintroduc[eií]\b|\bingres[aeá]\b|\btecle[aá]\b|\bescrib[aeí](?=[ \t]*:?[ \t]*\n?[ \t]*(?:(?:en|in)[ \t]+(?:la|the|tu|su|your|nuestra|our)[ \t]+(?:app|aplicaci[oó]n|web|p[aá]gina|pantalla|screen)[ \t]*:?[ \t]*\n?[ \t]*)?(?:(?:el|tu|este|the)[ \t]+)?(?:c[oó]digo|pin|clave|[A-Za-z]{0,6}\d))|\bdigit[ae]\b|\bteclea\b|\binsira\b|\bdigite\b|\bpara continuar\b'
    r'|\benter\b|(?:(?:^|(?<=[.!?:,;\n])|(?<=[.!?:,;\n] )|(?<=please )|(?<=then )|(?<=and )|(?<=to )|(?<=now )|(?<=next )|(?<=first )|(?<=just )|(?<=prompted )|(?<=asked ))type(?![ \t]+in[ \t]*:|[ \t]*:)(?: in)?\b)|\bto continue\b'   # "type" the verb, not "Room type"/"Type:\"
    r'|\bverifi(?:car|ca|ce|que|qu[eé]|cá)\b|\bverify\b|\bvalid(?:ar|a|e|ate)\b|\bconfirm(?:ar|a|e)?\b(?![ \t]*\n?[ \t]*(?:(?:your|tu|su|la|el|the)[ \t]*\n?[ \t]*)?(?:attendance|asistencia|rsvp|presence|presencia|reservation|reserva|booking|cita|appointment|turno)\b)|\bautentica\w{0,4}\b',
    re.IGNORECASE)
# The number right after such a verb, year-like ones too ("Ingresa 2026 en la app").
_NOT_AN_AMOUNT = rf'(?!\d)(?![.,]\d)(?!\s?(?:{_CURRENCIES})\b(?![ \t]*:?[ \t]*[\d$]))'   # the whole number, never part of an amount
# A code as typed: digits, or letters and digits mixed in either case ("ab1234", "1234ab"), always the whole token.
_ANY_CODE = rf'((?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{{4,12}}(?!\w)|\d{{4,8}}(?![a-z]){_NOT_AN_AMOUNT})'
_TYPED_NUMBER = re.compile(
    r'\b(?:introduc[eií]|ingres[aeá]|escrib[aeí]|digit[aeá]|tecle[aá]|digite|teclea|insira|enter|(?:^|(?<=[.!?:,;\n])|(?<=[.!?:,;\n] )|(?<=please )|(?<=then )|(?<=and )|(?<=to )|(?<=now )|(?<=next )|(?<=first )|(?<=just )|(?<=prompted )|(?<=asked ))type(?![ \t]+in[ \t]*:|[ \t]*:)(?: in)?\b)'
    r'\s*:?\s*(?:(?:en|in)[ \t]+(?:la|the|tu|su|your|nuestra|our)[ \t]+(?:app|aplicaci[oó]n|web|p[aá]gina|pantalla|screen)[ \t]*:?[ \t]*\n?[ \t]*)?(?:el |the |o |a )?'
    rf'(?:{_WORD}(?:\s+(?:de|do|da|of)\s+\w{{1,20}})?\s*:?\s*)?{_ANY_CODE}',
    re.IGNORECASE)
# Near any word about a code, typing it or verifying, anything shaped like a code is masked, whole: digits of any
# length from 4 (years too: "Use 1984 to verify"), letters and digits mixed in either case, and groups ("1234-5678",
# "12 34 56", "ab12-cd34"). Never an amount. Over-cautious on purpose: it only hides a number from a model.
_GROUP = r'(?=[a-z]*\d)[a-z0-9]{1,12}'
# A group's other parts may be letters only when joined by a hyphen ("123-abc"); a colon may touch it ("correo:ab12").
_NEAR_CODE = re.compile(rf'(?<![\w.@/-])(?:[a-z]{{1,12}}[ \t]?-[ \t]?)?{_GROUP}(?:(?:(?:[ \t]?-[ \t]?|[ ]|[ \t]*\n[ \t]*){_GROUP})|(?:[ \t]?-[ \t]?[a-z]{{1,12}})){{0,3}}'
                        r'(?![\w@/-])(?![.,]\d)', re.IGNORECASE)   # "abc-123" too
NEAR_CODE = 60
_SPACED_DIGITS = re.compile(r'(?<![\d.,])\d(?:[ \t]{1,3}\d|\s*\n\s*\d){3,7}(?!\d)(?![.,]\d)')
# Any word about a code, signing in, verifying or typing something, by its stem (every conjugation): in a mail that
# has one, every code-shaped token anywhere is masked for models.
# A statement or a PDF locked with her ID number ("Para abrir la boleta, use su número de DNI 12345678", "RUT
# 12.345.678-9", an 18-character CURP): the whole ID goes, dots, dashes and letters included.
_OPEN_DOCUMENT = re.compile(
    r'\b(?:abr(?:ir|e|a|es|as)|open(?:ing)?)\b[^\n]{0,40}?(?:\n[^\n]{0,40}?)?\b(?:pdfs?|archivos?|documentos?|adjuntos?|extractos?|'
    r'estados?\s+de\s+cuenta|facturas?|boletas?|comprobantes?|recibos?|files?|documents?|attachments?|statements?)\b'
    r'|\b(?:contrase[ñn]a|clave|password)\s+(?:del?|of\s+the|for\s+the)\s+(?:pdf|archivo|documento|adjunto|file|document)\b',
    re.IGNORECASE)
_DOCUMENT_ID = re.compile(
    # "documento" and "cliente" only as hers ("tu número de documento"): an invoice's "Número de documento" stays.
    r'\b(?:(?:tu|su|your)\s+(?:(?:n[uú]mero|nro\.?|n\.?[º°]\.?)\s+de\s+)?(?:documento|cliente|socio)|(?:your\s+)?(?:customer|client|member)\s+(?:number|id)'
    r'|d\.?o\.?b\.?(?![A-Za-z])(?:\s+in\s+(?:the\s+)?format[ \t]*:?[ \t]*\(?[ \t]*[A-Za-z]{2,8}(?:[ \t]*[/.\- ][ \t]*[A-Za-z]{2,4}){0,2}[ \t]*\)?|\s+in\s+\(?[A-Za-z]{2,8}(?:[ \t]*[/.\- ][ \t]*[A-Za-z]{2,4}){0,2}\)?\s+format)?|fecha\s+de\s+nacimiento(?:\s+(?:en|con)\s+(?:el\s+)?formato[ \t]*:?[ \t]*\(?[ \t]*[A-Za-z]{2,8}(?:[ \t]*[/.\- ][ \t]*[A-Za-z]{2,4}){0,2}[ \t]*\)?)?|date\s+of\s+birth(?:\s+in\s+(?:the\s+)?format[ \t]*:?[ \t]*\(?[ \t]*[A-Za-z]{2,8}(?:[ \t]*[/.\- ][ \t]*[A-Za-z]{2,4}){0,2}[ \t]*\)?|\s+in\s+\(?[A-Za-z]{2,8}(?:[ \t]*[/.\- ][ \t]*[A-Za-z]{2,4}){0,2}\)?\s+format)?|(?:(?:n[uú]mero|nro\.?|n\.?[º°]\.?)\s+de\s+)?(?:dni|rut|ruc|c[eé]dula(?:\s+de\s+(?:identidad|ciudadan[ií]a|extranjer[ií]a))?|ci|nit|cuit|cuil|cpf|curp|rfc|'
    r'pasaporte|passport|documento\s+de\s+identidad|identificaci[oó]n(?:\s+(?:personal|oficial|fiscal|tributaria))?|id\s+number))(?![A-Za-z0-9])(?:[ \t]*(?:n\.?[º°]\.?|nro\.?|n[uú]mero|no\.|number|#))?'
    r'(?:[ \t]*\([^()\n]{1,40}\)|[ \t]+(?:sin|con|without|with)\b[^:()\n]{1,40}(?=[:(]))?[ \t]*(?:(?:es|is|ser[aá])\b[ \t]*)?:?\s*\(?["“«\']?((?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}(?![A-Za-z0-9])|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?,?\s+\d{4}(?![A-Za-z0-9])|\d{1,2}\s+(?:de\s+)?(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|sep?tiembre|octubre|noviembre|diciembre|(?:ene|feb|mar|abr|may|jun|jul|ago|sept?|set|oct|nov|dic)(?:\.|(?![A-Za-z])))(?:\s+(?:(?:de|del)\s+)?\d{4})?(?![A-Za-z0-9])|\d{1,4}(?:[ \t]?[ /.\-][ \t]?\d{1,4}){1,5}(?![A-Za-z0-9])|(?=[A-Za-z0-9.\-/]*\d)[A-Za-z0-9][A-Za-z0-9.\-/]{3,24}[A-Za-z0-9])',
    re.IGNORECASE)

_SECRET_TALK = re.compile(
    r'c[oó]dig\w*|\bescrib[aeí](?=[ \t]*:?[ \t]*\n?[ \t]*(?:(?:en|in)[ \t]+(?:la|the|tu|su|your|nuestra|our)[ \t]+(?:app|aplicaci[oó]n|web|p[aá]gina|pantalla|screen)[ \t]*:?[ \t]*\n?[ \t]*)?(?:(?:el|tu|este|the)[ \t]+)?(?:c[oó]digo|pin|clave|[A-Za-z]{0,6}\d))|\bcode\w*|\b' + _CLAVE + r's?\b|\bpin\b|\bnip\b|\botp\b|\btoken\w*|\bsenha\w*|contrase[ñn]a\w*|password\w*'
    r'|passcode\w*|\blog[ -]?in\w*|\bsign[ -]?in\b|iniciar sesi|inicio de sesi|\bacce(?:so|ss)\b(?=[ \t]*:|\s+(?:(?:a|al|to|de|del|code|c[oó]digo)\b\s*)?(?:(?:tu|su|la|el|mi|my|your|the)\s+)?(?:(?:online|en\s+l[ií]nea|personal|digital|web)\s+)?(?:cuenta|account|app\b|aplicaci|portal|sesi|session|banca|plataforma|sistema|web|sitio|c[oó]digo|code))|\bacce(?:ssing|ssed)\b|\bacesso\w*'
    r'|verifi\w*|\bvalid(?:a|á|e|o|ó|ar|ate|ated|ating|ation|aci[oó]n|ando|amos|en|ás)\b|\bconfirm(?:a|e|ar|á|en|ás)?\b(?![ \t]*\n?[ \t]*(?:(?:your|tu|su|la|el|the)[ \t]*\n?[ \t]*)?(?:attendance|asistencia|rsvp|presence|presencia|reservation|reserva|booking|cita|appointment|turno)\b)|autentic\w*|authenticat\w*|\bingres(?:a|e|á|ar|en|es|ás|ando)\b|introduc(?:e|es|en|ir|í|i|iendo)\b|introduzca\w*|\b(?:us[aeá]|use|utiliz[aeá]|ingres[aeá])\b[ \t]*(?::\s*)?(?:(?:el|la|este|esta|the|this|tu|your|su)\s+)?(?:(?:siguiente|following)\s+)?(?:(?:n[uú]mero|c[oó]digo|clave|contrase[ñn]a|number|code|password|dni|rut|ruc|c[eé]dula|ci|nit|cuit|cpf|curp)(?:[ \t]*:\s*|\s+))?:?[ \t]*(?:["“«\']?[A-Za-z0-9-]*\d[A-Za-z0-9-]*["”»\']?\s+){1,8}(?:para|to)\s+(?:acced\w*|access|entrar|ingresar|log\s*in|sign\s*in|abrir\s+(?:el|la|tu|tus|su|sus|los|las)\s+(?:pdfs?|archivos?|documentos?|adjuntos?|extractos?|estados?|facturas?|boletas?|comprobantes?|recibos?)|open\s+(?:the|your)\s+(?:pdf|file|document|attachment|statement))|\b(?:para|to)\s+(?:acced\w*|access|entrar|ingresar|abrir\s+(?:el|la|tu|tus|su|sus|los|las)\s+(?:pdfs?|archivos?|documentos?|adjuntos?|extractos?|estados?|facturas?|boletas?|comprobantes?|recibos?)|open\s+(?:the|your)\s+(?:pdf|file|document|attachment|statement))\b[^.\n]{0,40}?,?\s+(?:us[aeá]|use|utiliz[aeá]|ingres[aeá])\b[ \t]*(?::\s*)?(?:(?:el|la|este|esta|the|this|tu|your|su)\s+)?(?:(?:siguiente|following)\s+)?(?:(?:n[uú]mero|c[oó]digo|clave|contrase[ñn]a|number|code|password|dni|rut|ruc|c[eé]dula|ci|nit|cuit|cpf|curp)(?:[ \t]*:\s*|\s+))?:?[ \t]*["“«\']?[A-Za-z0-9-]*\d|\bacced\w*(?:(?=[^.]{0,30}\b(?:(?<!de\s)cuenta|account|portal|plataforma|perfil|app|aplicaci[oó]n|banca|sistema|sesi[oó]n)\b)|(?![^.]{0,30}\b(?:facturas?|recibos?|boletas?|comprobantes?|documentos?|estados?\s+de\s+cuenta|invoices?|receipts?|pedidos?|compras?|[oó]rdenes|orden)\b))'
    r'|\bdigit(?:a|á|e|ar|en|ás|ando|ado)\b'   # typing it, never "digital"
    r'|\benter\b|(?:(?:^|(?<=[.!?:,;\n])|(?<=[.!?:,;\n] )|(?<=please )|(?<=then )|(?<=and )|(?<=to )|(?<=now )|(?<=next )|(?<=first )|(?<=just )|(?<=prompted )|(?<=asked ))type(?![ \t]+in[ \t]*:|[ \t]*:)(?: in)?\b)|teclea\w*|insira\w*|one[ -]time|un solo uso|uso [uú]nico', re.IGNORECASE)


def _code_shaped(token) -> bool:
    digits = sum(char.isdigit() for char in token)
    letters = sum(char.isalpha() for char in token)
    return digits >= 4 or (digits and letters and len(token.replace(' ', '').replace('-', '')) >= 4)
# A code word and the number right after it, year-like ones too ("Tu código: 2026", "code 2026").
_WORD_NUMBER = re.compile(
    rf'\b{_WORD}(?:\s+(?:de|do|da|of|para|for|to)\s+\w{{1,20}})?\s*(?:(?:es|is|é|was)\b)?\s*:?\s*{_ANY_CODE}',
    re.IGNORECASE)   # "Código para pagar: 482913" is the code, whatever the word money nearby
# A code label, a colon, then capital letters only ("Código de acceso: ABCDEF"): the code too.
_WORD_LETTERS = re.compile(rf'(?i:\b{_WORD}(?:\s+(?:de|do|da|of|para|for|to)\s+\w{{1,20}}(?:[ \t]+(?!(?:es|is|é)\b)\w{{1,20}}){{0,3}}?)?[ \t]*(?::|[ \t]-|\b(?:es|is|é|will be|ser[aá])\b(?:[^\n:.!?]{{0,30}}:)?|(?=\n)|(?=[ \t]+[«"\'“‘]?[A-Z0-9]{{2,12}}(?:[ \t]?-[ \t]?|[ ])?[A-Z0-9]{{2}})))\s*[«"\'“‘]?'
                           rf'(?=[A-Z0-9][A-Z0-9 \t-]{{3}})([A-Z0-9]{{2,12}}(?:(?:[ \t]?-[ \t]?|[ ])[A-Z0-9]{{2,12}}){{0,3}})\b')
# (capitals and digits in groups too: "Código de retiro: 123 ABC", "ABC 123")
# A code label, a colon, then one word whose case changes inside ("Código de retiro: SolAzul"): made up, the code.
_WORD_MIXED = re.compile(rf'(?i:\b{_WORD}(?:\s+(?:de|do|da|of|para|for|to)\s+\w{{1,20}})?'
                         rf'[ \t]*(?::|\b(?:es|is|é|will be|ser[aá])\b:?|(?=\n))[ \t]*\n?[ \t]*)[«"\'“‘]?'   # also "es", next line
                         r'([A-Za-z0-9]*[a-z][A-Z0-9][A-Za-z0-9]*)\b')
_CODE_VALUE = r'(?=[A-Z0-9][A-Z0-9 \t-]{3})([A-Z0-9]{2,12}(?:(?:[ \t]?-[ \t]?|[ ])[A-Z0-9]{2,12}){0,3})\b'
_CODE_IS = re.compile(   # "ABCDEF es tu código de retiro": the value before the label ("SolAzul" too)
    r'(?<![\w-])((?=[A-Z0-9][A-Z0-9 \t-]{3})[A-Z0-9]{2,12}(?:(?:[ \t]?-[ \t]?|[ ])[A-Z0-9]{2,12}){0,3}'
    r'|[A-Za-z0-9]*[a-z][A-Z0-9][A-Za-z0-9]*)[»"”\']?(?:[ \t]+|[ \t]*\n[ \t]*)'
    rf'(?i:(?:es|is|é|ser[aá]|will be)(?:[ \t]+|[ \t]*\n[ \t]*)(?:(?:tu|su|el|la|your|the|o|a|seu|sua)(?:[ \t]+|[ \t]*\n[ \t]*))?'
    rf'(?:(?:(?:pick(?:[ -]|\s+)?up|delivery|access|order|booking|temporary|temporal|locker|door|gate|front|back|side|garage|building|apartment|unit|entry|casillero|puerta|port[oó]n|verification|verificaci[oó]n|login|log[ -]?in|sign[ -]?in|security|seguridad|one[ -]time|(?:e-?mail|sms|phone|account)\s+verification|(?:(?:two|multi)[ -]factor\s+|2fa\s+)?authentication|mfa|2fa)(?:[ \t]+|[ \t]*\n[ \t]*)){{1,3}})?{_WORD})\b')   # "ABCDEF is your pickup code"
# "XYJKLP is your confirmation code. It expires in 10 minutes.": a confirmation code is a booking's reference, kept,
# unless the mail says it expires or must not be shared, as a sign-in code's mail does.
_CONFIRM_CODE_IS = re.compile(_CODE_IS.pattern.replace('|2fa)(?:', '|2fa|confirmation|confirmaci[oó]n)(?:', 1))
assert _CONFIRM_CODE_IS.pattern != _CODE_IS.pattern
_SHORT_LIVED = re.compile(
    r'(?:\b|(?<=\d))(?:expir\w*|caduc\w*|vence\w*|v[aá]lid[oa]\s+(?:por|durante)|valid\s+for|minut(?:o|e)s?\b|mins?\b|no\s+(?:lo\s+)?compartas|'
    r'nunca\s+(?:lo\s+)?compartas|(?:do\s+not|don.t|never)\s+share|sign\s*in|log\s*in|iniciar\s+sesi[oó]n|verif\w*)', re.IGNORECASE)
# "Girasol es tu código de acceso", "Sunflower is your back door code": a word handed over as the way in, any case.
_WORD_IS_ENTRY_CODE = re.compile(
    r'(?<![\w-])((?:«[^»\n]{2,40}»|"[^"\n]{2,40}"|“[^”\n]{2,40}”|‘[^’\n]{2,40}’|\'[^\'\n]{2,40}\')'
    r'|[A-Za-zÁÉÍÓÚÑáéíóúñ][\wÁÉÍÓÚÑáéíóúñ-]{1,30}(?:[ \t]+[A-Za-zÁÉÍÓÚÑáéíóúñ][\wÁÉÍÓÚÑáéíóúñ-]{0,30}){0,2}?)\s+(?i:(?:es|is|ser[aá]|will\s+be)\s+(?:tu|su|el|la|your|the)\s+'
    r'(?:c[oó]digo\s+(?:(?:de\s+(?:la\s+|el\s+)?|del\s+)(?:acceso|entrada|ingreso|puerta|port[oó]n|casillero|edificio|departamento|garaje|reja|cerradura|candado|caja\s+de\s+llaves|llavero)|cerradura|para\s+(?:entrar|ingresar|abrir|acceder))'
    r'|(?:(?:front|back|side|garage|building|apartment|unit|main|temporary)\s+){0,2}(?:door|gate|access|entry|locker|garage|lock|lockbox|key\s*box|key\s+safe)\s+code))\b')
# A pickup or delivery code's label and a colon: the value, whatever it looks like ("Código de retiro: luna-azul").
# The words that go with a value ("Luna Azul", "luna de miel", "sol y luna"): up to three, never a preposition that
# starts the sentence's next part.
_MORE_WORDS = (r'(?:(?:[ \t]+|[ \t]*\n[ \t]*(?=(?i:de|del|y|e|and)[ \t]))(?:(?:(?i:de|y|e|and)[ \t]*\n?[ \t]*(?i:la|las|los|el|the)|(?i:del))(?:[ \t]+|[ \t]*\n[ \t]*))?(?!(?:para|for|en|in|a|al|desde|hasta|antes|despu[eé]s|o|or|el|la|tu|su|como|as)\b)'
               r'[A-Za-zÁÉÍÓÚÑáéíóúñ0-9]{1,20}(?![\w@/\-])){0,3}')
# A value wrapped onto the next line: one lone word there ("luna\nazul", "Luna\nAzul para retirar").
_NEXT_LINE_WORD = r'(?:[ \t]*\n[ \t]*[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,20}(?=[ \t]*(?:\n|$|[.!?,;()\]}|]|[^\x00-\x7F\w\s]|[ \t]+(?i:para|for|y|and|no|to|antes|before|en|al|a|at|in|on|cuando|when|junto|con|with|v[aá]lid[oa]|valid|hasta|until|o|or|expires?|expira|vence|is[ \t]+valid|es[ \t]+v[aá]lid[oa]|ser[aá][ \t]+v[aá]lid[oa]|will[ \t]+(?:expire|be[ \t]+valid)|caduca|caducar[aá]|vencer[aá]|expirar[aá])\b|[ \t]*[-–—])))?'
_PICKUP_VALUE = re.compile(rf'(?i:\b(?:(?:{_WORD}|palabra)\s+(?:de|para)\s+(?:retiro|entrega|recogida|retirada|retirar|recoger|recibir)'
                           r'(?:\s+(?:tu|su|el|la|your)\s+(?:pedido|paquete|compra|env[ií]o|orden))?'
                           r'(?:\s+(?:en|at|in)\s+(?:(?:la|el|the)\s+)?\w{2,20})?'   # "para recoger tu compra en tienda"
                           r'|pick(?:[ -]|\s+)?up code|delivery code|collection code)'
                           r'[ \t]*(?::|=|[—–-](?=[ \t])|\b(?:es|is|é|ser[aá]|will be)\b(?:[^\n:.!?]{0,30}:)?|(?=\n)))'   # "es el siguiente:", " — ", a bare line end
                           r'[ \t]*\n?[ \t]*(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\''   # quoted
                           r'|[^\s«»"“”‘’.,;]+(?:[.,;][^\s«»"“”‘’.,;]+)*' + _MORE_WORDS + r'(?:[ \t]+[^\s.!?;«»"“”‘’]{1,20}){0,4}'
                           + _NEXT_LINE_WORD + ')')   # "luna en invierno", "luna\nazul"
# Told (or telling) to use, type, put or set a value: one list for every pattern below, so they never drift apart.
_SET_VERBS = r'(?:us[aeá]|utiliz[aeá]|ingres[aeá]|introduc[eií]|digit[aeá]|tecle[aá]|escrib[aeí]|enter|type|use|p[oó]n|pon[eé]|poner|ponga|put|puse|pusimos|pusiste|us[eé]|usamos|utilic[eé]|ingres[eé]|ingresamos|eleg[ií]|elegimos|configur[eé]|cambi[eé]|cambiamos|used|set|chose|changed|entered|typed)'
_SET_COMPOUND = r'(?:he|hemos|has|ha|han)[ \t]+(?:usado|utilizado|puesto|elegido|cambiado|configurado|escrito|dejado|creado|asignado)'   # "he utilizado", "hemos elegido"
_USE_CODE = re.compile(   # "Usa el código ABCDEF para retirar tu pedido": no colon, told to use or show it
    rf'(?i:\b(?:{_SET_VERBS}|presenta|presentá|muestra|mostrá|show|dile|decile|d[ií]gale|dale|d[aá]le)\b[ \t]+'
    rf'(?:(?:el|la|tu|su|este|esta|the|your|this|o|a|seu|sua)[ \t]+)?'
    rf'(?:(?:pick(?:[ -]|\s+)?up|access|order|booking|delivery|retiro|entrega)[ \t]+)?{_WORD}'   # "Use pickup code ABCDEF"
    rf'(?:[ \t]+(?:de|del|do|da|of)[ \t]+\w{{1,20}})?[ \t]+)'
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|(?=[A-Z0-9][A-Z0-9 \t-]{3})[A-Z0-9]{2,12}(?:(?:[ \t]?-[ \t]?|[ ])[A-Z0-9]{2,12}){0,3}\b)')   # quoted too
# A pickup code named, then the value, whatever it looks like ("Usa el código SolAzul para retirar", "Código de
# retiro solazul").
_PICKUP_WORD = re.compile(
    rf'(?i:\b{_WORD}[ \t]+)(?!(?:es|is|para|for|de|del|en|in|a|al|que|y)\b)([^\s.,;:!?«»"“”‘’]{{3,64}})'
    r'(?=[ \t]+(?:para|to)[ \t]+(?:retir|recog|pick|collect)\w*)'
    rf'|(?i:\b(?:pick(?:[ -]|\s+)?up code|c[oó]digo de (?:retiro|entrega|recogida|retirada))[ \t]+)'
    r'(?!(?:es|is|para|for|de|del|en|in|a|al|que|y)\b)([^\s.,;:!?«»"“”‘’]{3,64})')
# In a mail about a pickup or a delivery: whatever comes right after a code word is the code ("Para retirar tu
# pedido usa el código luna-azul", "Usa el código: luna-azul", "Código de retiro «luna azul»").
_PICKUP_TALK = re.compile(r'\b(?:(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?|env[ií]os?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:se\s+(?:envi[oó]|enviaron|despach[oó]|despacharon|acaban?\s+de\s+(?:enviar|despachar|empacar|preparar))|(?:ha|han)\s+salido|sali[oó]|salieron)\b|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?|env[ií]os?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:est[aá]n?|se\s+encuentran?|va|van|sigue|siguen)\s+(?:actualmente\s+|ahora\s+)?en\s+(?:tr[aá]nsito|camino)\b|(?:orders?|packages?|parcels?|shipments?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:has|have)\s+(?:now\s+|just\s+|already\s+)?(?:been\s+)?(?:shipped|dispatched|sent\s+out)|(?:orders?|packages?|parcels?|shipments?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:just\s+|already\s+)?(?:shipped|was\s+shipped|were\s+shipped|was\s+dispatched|(?:is|are)\s+(?:now\s+|currently\s+|still\s+)?in\s+transit)|we(?:\s+have|[\'’]ve)?\s+(?:just\s+|already\s+)?(?:shipped|dispatched|sent(?:\s+out)?)\s+(?:your|the)\s+(?:orders?|packages?|parcels?|shipments?)|(?:ya\s+)?(?:(?:hemos|he)\s+(?:enviado|mandado|despachado|empacado|empaquetado|preparado)|enviamos|mandamos|despachamos)\s+(?:tus?|sus?|el|la|los|las)\s+(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)\b|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?|env[ií]os?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:fue|fueron|ha\s+sido|han\s+sido|se\s+ha|se\s+han|acaban?\s+de\s+ser|est[aá]n?|est[aá]n?\s+siendo)\s+(?:despachad|enviad|empaquetad|embalad|preparad|empacad|armad)[oa]s?\b|(?:ya\s+)?(?:empacamos|empaquetamos|embalamos|preparamos|armamos|alistamos|despachamos)\s+(?:tus?|sus?|el|la|los|las)\s+(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)\b|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:(?:ha|han|fue|fueron)\s+(?:sido\s+)?|acaban?\s+de\s+ser\s+|est[aá]n?\s+)(?:preparad|empacad|empaquetad|armad|alistad|embalad)[oa]s?\b|(?:orders?|packages?|parcels?|shipments?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:(?:has|have)\s+(?:just\s+|now\s+)?been|(?:is|are)(?:\s+now)?)\s+(?:packed|prepared|packaged)|(?:orders?|packages?|parcels?|shipments?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:was|were)\s+(?:packed|prepared|packaged)|(?:orders?|packages?|parcels?|shipments?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:is|are)\s+(?:now\s+|currently\s+|still\s+)?being\s+(?:prepared|packed|made|picked)|we(?:\s+have|[\'’]ve)?\s+(?:just\s+|already\s+)?(?:packed|prepared|packaged)\s+(?:up\s+)?(?:your|the)\s+(?:orders?|packages?|parcels?|shipments?)|we(?:\s+are|[\'’]re)\s+(?:now\s+|currently\s+|still\s+)?(?:preparing|packing(?:\s+up)?|making|getting)\s+(?:up\s+)?(?:your|the)\s+(?:orders?|packages?|parcels?|shipments?)|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:est[aá]n?|se\s+encuentran?)\s+en\s+(?:preparaci[oó]n|proceso\s+de\s+preparaci[oó]n|armado|alistamiento)|(?:estamos|est[aá]n?|ya\s+est[aá]n?)\s+(?:preparando|armando|empacando|empaquetando|embalando|alistando)\s+(?:tus?|sus?|el|la|los|las)\s+(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)\b|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at|with|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:se\s+)?est[aá]n?\s+(?:siendo\s+)?(?:preparando|prepar[aá]ndose|preparad[oa]s?|armando|arm[aá]ndose|armad[oa]s?|empacando|empac[aá]ndose|empacad[oa]s?|alistando|alist[aá]ndose|alistad[oa]s?|embalad[oa]s?)\b|(?:pedidos?|paquetes?|repartidor(?:es)?|env[ií]os?|orden(?:es)?|[oó]rdenes|compras?|drivers?|couriers?|riders?|orders?|packages?|parcels?|shipments?|deliver(?:y|ies))(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:lleg[oó]|llegaron|ha[n]?\s+llegado|(?:just\s+)?arrived|ha(?:s|ve)\s+(?:just\s+)?arrived|(?:is|are)\s+(?:(?:almost|nearly|now)\s+)?(?:here|outside|nearby|close\s+by|downstairs|at\s+(?:the\s+|your\s+)?(?:front\s+|main\s+)?(?:door|gate|lobby|reception|entrance|front\s+desk))|(?:is|are)\s+(?:now\s+)?waiting(?:\s+for\s+you)?)\b|(?:pedidos?|paquetes?|repartidor(?:es)?|env[ií]os?|orden(?:es)?|[oó]rdenes|compras?|drivers?|couriers?|riders?|orders?|packages?|parcels?|shipments?|deliver(?:y|ies))(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:est[aá]n?|se\s+encuentran?|lleg[oó]|llegaron)\s+(?:aqu[ií]|afuera|abajo|fuera\s+de\s+(?:tu|su|la|el)\s+\w+|(?:te\s+)?esper[aá]ndo(?:te)?\s+(?:afuera|abajo|en\s+\w+)|frente\s+a\s+(?:tu|su|la|el)\s+\w+|en\s+(?:la\s+|el\s+|tu\s+|su\s+)?(?:ubicaci[oó]n|punto\s+de\s+(?:encuentro|entrega)|puerta|porter[ií]a|recepci[oó]n|entrada|casa|domicilio|direcci[oó]n|edificio|lobby|hall|conserjer[ií]a|garita|port[oó]n|ingreso|reja|caseta|vigilancia))\b|(?:ya\s+)?casi\s+(?:llega|llegan|est[aá]n?\s+(?:aqu[ií]|ah[ií]|llegando))\b|cada\s+vez\s+m[aá]s\s+cerca\b|(?:repartidor|courier|driver|rider|mensajero|pedido|paquete|env[ií]o|orden|[oó]rdenes|compra)\w*(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:te\s+est[aá]n?\s+esperando|est[aá]n?\s+esperando\s+por\s+(?:ti|vos|usted)|est[aá]n?\s+esper[aá]ndote|te\s+esperan?)\b|(?:pedidos?|paquetes?|repartidor(?:es)?|env[ií]os?|orden(?:es)?|[oó]rdenes|compras?|drivers?|couriers?|riders?|orders?|packages?|parcels?|shipments?|deliver(?:y|ies))(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?(?:\s+(?:de|en|from|at)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?)?\s+(?:ya\s+)?(?:est[aá]n?|se\s+encuentran?)\s+(?:muy\s+)?cerca\b|(?:est[aá]n?|se\s+encuentran?)\s+(?:a\s+(?:(?:tan\s+)?s[oó]lo\s+)?(?:menos\s+de\s+)?(?:aproximadamente\s+|aprox\.?\s+|unos\s+|unas\s+)?(?:(?:un[oa]s|poc[oa]s)\s+)?(?:\d{1,4}\s*(?:[-–—]|\s+a\s+|\s+o\s+)\s*\d{1,4}|\d{1,3}(?:[., \u00a0\u202f]\d{3})+|\d{1,4}(?:[.,]\d{1,2})?|un[oa]?|un[oa]s|poc[oa]s|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|quince|veinte|treinta)\s*(?:min(?:uto)?s?|cuadras?|calles?|metros?|m|km|kil[oó]metros?|horas?)|pr[oó]xim[oa]s?\s+a\s+llegar)\b|(?:llega|llegan|llegar[aá]n?|van?\s+a\s+llegar|estar[aá]n?\s+llegando|arrives?|will\s+arrive|arriving|(?:will\s+be|is\s+being|being)\s+delivered|(?:ser[aá]n?|va\s+a\s+ser)\s+entregad[oa]s?)\s+(?:muy\s+pronto|pronto|en\s+breve|enseguida|hoy|pasado\s+ma[nñ]ana|ma[nñ]ana|(?:en|dentro\s+de|(?=entre\s))\s*(?:un\s+plazo\s+(?:m[aá]ximo\s+)?de\s+)?(?:(?:los|las)\s+pr[oó]xim[oa]s\s+)?(?:un\s+d[ií]a(?:\s+h[aá]bil)?|(?:un[oa]s?\s+)?(?:entre\s+)?(?:uno|un|\d{1,2}|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)(?:\s*[-–]\s*|\s+(?:a|y|o)\s+)?(?:\d{1,2}|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)?\s+d[ií]as?(?:\s+h[aá]biles)?)(?:\s+h[aá]biles)?|el\s+\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|sep?tiembre|octubre|noviembre|diciembre)|(?:in|within)\s+(?:the\s+next\s+)?(?:(?:a|one)\s+(?:business\s+|working\s+)?day|(?:one|\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)(?:\s*[-–]\s*|\s+(?:to|or)\s+)?(?:\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)?\s+(?:business\s+|working\s+)?days?)|on\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}|esta\s+(?:ma[nñ]ana|tarde|noche)|(?:este|el)\s+(?:pr[oó]ximo\s+)?(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)|shortly|soon|today|tomorrow|tonight)\b|(?:in|within)\s+the\s+next\s+hour\b|(?:llega|llegan|llegar[aá]n?|van?\s+a\s+llegar|estar[aá]n?\s+llegando)\s+(?:en|dentro\s+de)\s+la\s+pr[oó]xima\s+hora\b|est[aá]n?\s+(?:por\s+llegar|a\s+punto\s+de\s+llegar|llegando)|(?:sali[oó]|va|est[aá])\s+(?:a|en|de)\s+(?:reparto|camino|ruta)|out\s+for\s+delivery|(?:(?:tus?|sus?|el|la|los|las)\s+)?(?:pedidos?|paquetes?|compras?|orden(?:es)?|[oó]rdenes|env[ií]os?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?\s+(?:ya\s+)?(?:lleg[oó]|llegaron|ha\s+llegado|han\s+llegado)\b|(?:ya\s+)?(?:lleg[oó]|llegaron|ha\s+llegado|han\s+llegado)\s+(?:tus?|sus?|el|la|los|las)\s+(?:pedidos?|paquetes?|compras?|orden(?:es)?|[oó]rdenes|env[ií]os?)\b|orders\s+are(?:\s+now)?\s+ready|(?:order|package|parcel|delivery|shipment)s?(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?\s+(?:(?:will|(?:is|are)\s+(?:scheduled|expected|due)\s+to)\s+(?:arrive|be\s+delivered)\s+(?:(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?(?:an?|one)\s+(?:hour|minute)|(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?half\s+an\s+hour|(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?\d{1,3}(?:\s*[-–—]\s*\d{1,3}|\s+to\s+\d{1,3})?\s*(?:min(?:ute)?s?|hours?|hrs?|h)\b|(?:today|tomorrow|tonight|this\s+(?:morning|afternoon|evening)|(?:by|between|before|at)\s+\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)))|(?:arrives|is\s+arriving|are\s+arriving)\s+(?:(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?(?:an?|one)\s+(?:hour|minute)|(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?half\s+an\s+hour|(?:in|within)\s+(?:less\s+than\s+|under\s+)?(?:the\s+next\s+)?(?:about\s+|around\s+|approx(?:imately|\.)?\s+|roughly\s+|~\s*)?\d{1,3}(?:\s*[-–—]\s*\d{1,3}|\s+to\s+\d{1,3})?\s*(?:min(?:ute)?s?|hours?|hrs?|h)\b|today|tomorrow|tonight|this\s+(?:morning|afternoon|evening)|(?:by|between|before|at)\s+\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))|(?:has|have)\s+(?:now\s+)?arrived)|(?:(?:tus?|sus?|el|la|los|las)\s+)?(?:pedidos?|paquetes?|compras?|orden(?:es)?|[oó]rdenes|env[ií]os?)(?:\s+(?:#|n\.?[º°]\.?|nro\.?|n[uú]m(?:ero|\.)?|no\.?|number|id)?\s*:?\s*#?\s*[A-Za-z]{0,4}-?\d[\w-]{0,20})?\s+(?:llega|llegan|llegar[aá]n?|van?\s+a\s+llegar|estar[aá]n?\s+llegando)\s+(?:aproximadamente\s+|aprox\.?\s+|como\s+)?(?:(?:en|dentro\s+de)\s+(?:un\s+plazo\s+(?:m[aá]ximo\s+)?de\s+)?(?:(?:los|las)\s+pr[oó]xim[oa]s\s+)?(?:menos\s+de\s+|m[aá]x(?:imo)?\.?\s+)?(?:aproximadamente\s+|aprox\.?\s+|un[oa]s?\s+|casi\s+|~\s*)?(?:una\s+hora|un\s+minuto|media\s+hora|poc[oa]s\s+(?:minutos|horas)|un\s+par\s+de\s+(?:minutos|horas|d[ií]as)|(?:unos\s+)?minutos|(?:unas\s+)?horas)|(?:en|dentro\s+de|(?=entre\s))\s*(?:un\s+plazo\s+(?:m[aá]ximo\s+)?de\s+)?(?:(?:los|las)\s+pr[oó]xim[oa]s\s+)?(?:menos\s+de\s+|m[aá]x(?:imo)?\.?\s+)?(?:entre\s+)?(?:aproximadamente\s+|aprox\.?\s+|un[oa]s?\s+|casi\s+|~\s*)?(?:\d{1,3}|una?|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|doce|quince|veinte|treinta|cuarenta)(?:\s*[-–—]\s*(?:\d{1,3}|una?|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|doce|quince|veinte|treinta|cuarenta)|\s+(?:a|o|y)\s+(?:\d{1,3}|una?|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|doce|quince|veinte|treinta|cuarenta))?\s*(?:min(?:uto)?s?|horas?|hrs?|hs?)\b|hoy|ma[ñn]ana|esta\s+(?:tarde|noche)|el\s+(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)|entre\s+(?:las\s+)?\d{1,2}|entre\s+las|antes\s+de\s+las|a\s+las|hasta\s+las)|(?:te\s+esperan?|se\s+encuentran?(?:\s+ya)?)\s+en\s+(?:la\s+|el\s+|nuestra\s+|nuestro\s+|tu\s+|su\s+)?(?:tienda|sucursal|local)|(?:(?:ya\s+)?(?:puedes|pod[eé]s|podr[aá]s|puede|pueden|podr[aá]n?)\s+)?(?:pasar|venir|buscar)\s+(?:a\s+(?:buscar|recoger|retirar)\s+)?(?:por\s+)?(?:tu|su|el|la)\s+(?:pedido|compra|paquete|orden)|(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?|env[ií]os?)\b(?:[^.\n]|\.(?=[ \t]*:?[ \t]*#?[ \t]*(?:[º°]|[A-Za-z]{0,4}-?\d))){0,30}?\b(?:se\s+encuentran?\s+(?:ya\s+)?(?:list[oa]s?|preparad[oa]s?|disponibles?)|est[aá]n?\s+(?:ya\s+)?(?:preparad[oa]s?|disponibles?|list[oa]s?))|word\s+for\s+(?:your\s+|the\s+)?order|palabra\s+(?:(?:para|de)\s+(?:el|tu|su|la)|del)\s+(?:pedido|orden|compra|paquete|env[ií]o)|(?:secret|safe|magic|security|validation|pickup|pick[- ]?up|collection|delivery)\s+word|recibir\s+(?:tu|su|el)\s+(?:paquete|pedido|env[ií]o|compra)|palabra\s+(?:de\s+(?:validaci[oó]n|verificaci[oó]n|seguridad|entrega|retiro|recogida)|m[aá]gica|secreta|clave)|retir\w*|recog\w*|recoj\w*|entregu\w*|pick(?:[ -]|\s+)?up|delivery|entrega\w*|collect\w*|repartidor\w*'
                          r'|mensajer[oa]s?|motorizad[oa]s?|courier|driver|rider|en\s+camino|on\s+(?:its|the)\s+way|cajer[oa]s?'
                          r'|cashier|recepci[oó]n|front\s+desk|en\s+(?:la\s+)?caja|en\s+reparto|out\s+for\s+delivery|conductor[ae]?s?|ch[oó]fer(?:es)?|mostrador|counter|ventanilla|(?:pedido|compra|orden|paquete|env[ií]o)(?:\s+(?:n\.?\s*[º°o]\.?[ \t]*:?\s*#?\s*|n[uú]mero[ \t]*:?\s*#?\s*|(?:nro|n[uú]m|no)\.?[ \t]*:?\s*#?\s*|#\s*)?[\w-]{1,20})?\s+(?:ya\s+)?est[aá]\s+list[oa]|(?:ya\s+)?est[aá]n?\s+(?:ya\s+)?(?:list[oa]s?|preparad[oa]s?|disponibles?)\s+(?:tus?|sus?|el|la|los|las)\s+(?:pedidos?|compras?|orden(?:es)?|[oó]rdenes|paquetes?|env[ií]os?)|(?:orders?|packages?|parcels?|shipments?|deliver(?:y|ies)|pick[- ]?ups?)(?:\s+(?:no\.?|number|n[º°]|id)?[ \t]*:?\s*#?\s*[\w-]{1,20})?(?:\s+(?:from|at|with|de|en|con)\s+(?:[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{1,30}\s+){0,3}[\wÁÉÍÓÚÑáéíóúñ&.\'’-]{2,30}(?:\s+(?:no\.?|number|n[º°]|id)?[ \t]*:?\s*#\s*[\w-]{1,20})?)?(?:\s+(?:is|are)(?:\s+now)?(?:\s+(?:expected|estimated|scheduled|going|due|set|likely)\s+to\s+be|\s+getting)?|\s+(?:will|should|would)(?:\s+(?:soon|finally|now|shortly))?\s+be|[\'’]s|[ \t]*[:\-–—])?(?:\s+(?:just\s+about|almost|nearly|all|now|finally|soon))?\s+ready|(?:pedido|compra|orden)(?:\s+(?:n\.?\s*[º°o]\.?[ \t]*:?\s*#?\s*|n[uú]mero[ \t]*:?\s*#?\s*|(?:nro|n[uú]m|no)\.?[ \t]*:?\s*#?\s*|#\s*)?[\w-]{1,20})?(?:[ \t]*[:\-–—])?\s+[¡!]?list[oa]|est[aá]n?\s+(?:ya\s+)?en\s+(?:la\s+|el\s+|nuestra\s+|nuestro\s+|tu\s+|su\s+)?(?:tienda|sucursal|local)|(?:ya\s+)?(?:lleg[oó]|llegaron|ha\s+llegado|han\s+llegado)\s+(?:a\s+(?:la\s+|el\s+|nuestra\s+|nuestro\s+|tu\s+|su\s+)?|al\s+)(?:tienda|sucursal|local)|disponible\s+(?:para\s+(?:retir|recog)\w*|en\s+(?:la\s+)?tienda)|available\s+(?:for\s+pick(?:[ -]|\s+)?up|in\s+store)|order\s+is\s+(?:now\s+)?ready)\b', re.IGNORECASE)
_AFTER_CODE_WORD = re.compile(
    # The qualifier form; _CODE_LABEL_VALUE below takes a whole label up to a colon, both run.
    rf'(?i:\b{_WORD}\b(?![ \t]+(?:de[ \t]+)?(?:seguimiento|rastreo|tracking|env[ií]o|pedido|orden|order|reserva|booking|factura|invoice|cliente|customer|producto|product|postal|zip)\b(?![^\n:.!?]{{0,30}}\b(?:retir\w*|recog\w*|recoj\w*|entrega\w*|pick(?:[ -]|\s+)?up|collect\w*)))(?:(?:[ \t]+(?:(?:de|del|of|en|in|para|for|a|al)[ \t]+)?(?:(?:el|la|los|las|the|tu|su)[ \t]+)?\w{{1,20}}\b){{0,3}}?'
    r'[ \t]*(?::|\b(?:es|is|é)\b:?)?)[ \t]*\n?[ \t]*)'
    r'(?i:(?:el|la|los|las|the)[ \t]+(?=[^\s.,;:!?]{3}))?'   # "Código de retiro: el sol", "El Sol"
    r'(?!(?:es|is|para|for|de|del|en|in|a|al|que|y|el|la|tu|your|the|se|te|no)\b)'
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|[^\s.,;:!?«»"“”‘’\']{3,64}(?![^\s.,;:!?«»"“”‘’\'])(?![ \t]*:)'
    + _MORE_WORDS + ')')   # "es luna azul": the words that go with its
# "Código de retiro en tienda, sede Miraflores: girasol" (not across a parenthesis), "Tu código de retiro es el
# siguiente.\ngirasol".
_CODE_LABEL_VALUE = re.compile(
    rf'(?i:\b{_WORD}\b(?![ \t]+(?:de[ \t]+)?(?:seguimiento|rastreo|tracking|env[ií]o|pedido|orden|order|reserva|booking|factura|invoice|cliente|customer|producto|product|postal|zip)\b(?![^\n:.!?]{{0,30}}\b(?:retir\w*|recog\w*|recoj\w*|entrega\w*|pick(?:[ -]|\s+)?up|collect\w*)))(?:(?:[^\n:.!?(;]|\([^()\n]{{0,30}}\)){{0,60}}?:|[^\n:.!?(;]{{0,40}}\([^()\n]{{0,30}}\)[ \t]*\n|[^\n:.!?(;\-–—]{{0,40}}(?:\([^()\n]{{0,30}}\))?[ \t]+[-–—](?=\s)|[^\n(]{{0,40}}\b(?:siguiente|a continuaci[oó]n|below|follows?)\b[ \t]*[.:]?[ \t]*\n)[ \t]*\n?[ \t]*)'
    r'(?i:(?:el|la|los|las|the)[ \t]+(?=[^\s.,;:!?]{3}))?'   # "Código de retiro: el sol", "El Sol"
    r'(?!(?:es|is|para|for|de|del|en|in|a|al|que|y|el|la|tu|your|the|se|te|no)\b)'
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|[^\s.,;:!?«»"“”‘’\']{2,64}(?![^\s.,;:!?«»"“”‘’\'])'
    + _MORE_WORDS + ')')
# In a pickup mail, "la palabra es GIRASOL" / "the word is ...".
_BARE_WORD = re.compile(r'(?i:(?<!admitidos\n)(?<!admitidos:\n)(?<!aceptados\n)(?<!aceptados:\n)(?<!permitidos\n)(?<!permitidos:\n)(?<!formatos disponibles\n)(?<!versiones disponibles\n)(?<!formats disponibles\n)(?<!formatos disponibles:\n)(?<!versiones disponibles:\n)(?<!formats disponibles:\n)(?<!accepted\n)(?<!accepted:\n)(?<!allowed\n)(?<!allowed:\n)(?<!supported\n)(?<!supported:\n)(?<!formato\s)(?<!format\s)(?<!microsoft\s)(?<!archivo\s)(?<!documento\s)(?<!\ben\s)(?<!\bin\s)(?<!\bde\s)\b(?:(?:(?:la|tu|su|the|your)[ \t]+)?(?:(?:secret|safe|magic|security)[ \t]+)?(?:palabra(?:[ \t]+(?!(?:es|is|ser[aá])\b)[^\n:.!?\d()]{1,30})?|word)[ \t]*:(?!//)'
                        r'|(?:la|tu|su|the|your)\s+(?:palabra|word)(?:\s+de\s+[^\W\d_]{3,20}|\s+[^\W\d_]{3,15}(?=\s+(?:es|is|ser[aá]|will\s+be)\b))?\s*\b(?:es|is|ser[aá]|will\s+be)\b[ \t]*:?'
                        r'|\b(?:d[ií](?:le|les|gale|ganle)?|dec[ií](?:le|les)?|diga|dale|d[aá]le|indic[aáe](?:le|les)?|ind[ií]ca(?:le|les)|ind[ií]que(?:le|les)?'
                        r'|mencion[aáe](?:le|les)?|menci[oó]n[ae](?:le|les)|present[aáe](?:le|les)?|pres[eé]nt[ae](?:le|les)'
                        r'|muestr[ae](?:le|les)?|mu[eé]str[ae](?:le|les)|mostr[aá](?:le|les)?|ense[ñn][aáe](?:le|les)?|ens[eé][ñn][ae](?:le|les)'
                        r'|ind[ií]que(?:le|les)|d[ií]gales?'
                        r'|compart[eií](?:le|les)?|comp[aá]rte(?:le|les)|comparta(?:le|les)?|share|tell|say|show|give'
                        r'|decir|diciendo|dici[eé]ndo(?:le|les)|dec[ií]r(?:le|les)|mostrar|mostr[aá]ndo(?:le|les)|mostrar(?:le|les)'
                        r'|mencionar|mencion[aá]ndo(?:le|les)|mencionar(?:le|les)|indicar|indicar(?:le|les)|presentar|presentar(?:le|les)'
                        r'|ense[ñn]ar|ense[ñn]ar(?:le|les)|compartir|compartir(?:le|les)|telling|saying|showing|giving'
                        r'|indicando|mostrando|mencionando|presentando|compartiendo|ense[ñn]ando|dando'
                        r'|indic[aá]ndo(?:le|les)|mencion[aá]ndo(?:le|les)|present[aá]ndo(?:le|les)|compart[ií][eé]ndo(?:le|les)'
                        r'|ense[ñn][aá]ndo(?:le|les)|d[aá]ndo(?:le|les)'
                        r'|con|with|us[aeá]|usando|using|use|utiliz[aeá]|utilizando)\b'
                        r'[^.!?]{0,30}?\b(?:la|the|tu|su|your)\s+(?:(?:siguiente|following|secret|safe|magic|security)\s+)?(?:palabra|word)'
                        r'(?:[ \t]+(?!(?:es|is|ser[aá])\b)[^\n:.!?\d()]{1,30}(?=:(?:\s|$))|[ \t]+(?:de[ \t]+)?[^\W\d_]{3,15}(?=[ \t]*[«"“‘\']))?(?:\s+(?:es|is|ser[aá]|will\s+be)\b)?[ \t]*:?)'
                        r'(?:\s*(?:(?:la|el)\s+siguiente|siguiente|(?:que\s+(?:aparece|ves|est[aá]|figura|va)\s+)?(?:a\s+continuaci[oó]n|(?:aqu[ií]\s+)?abajo|debajo)'
                        r'|(?:the\s+)?following|(?:shown\s+)?below|esta|this)\b[ \t]*[:.]?)?[ \t]*\n?[ \t]*(?:[^\w\s«»"“”‘’\'.,;:]{1,4}[ \t]*\n?[ \t]*)?)' + r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|[^\s.,;:!?«»"“”‘’\']{2,64}(?![^\s.,;:!?«»"“”‘’\'])' + _MORE_WORDS + _NEXT_LINE_WORD + ')')
# Any "palabra … es/será X" or "palabra … «X»" in a pickup mail, whatever sits between ("tu palabra para la
# entrega es girasol", "tu palabra de validación ‘girasol’"): the value after the verb or in the quotes.
_WORD_SAYS = re.compile(r'(?i:(?<!\ben\s)(?<!\bin\s)(?<!\bde\s)\b(?:palabra|word)\b(?:[^\n.!?:]|\.(?=[ \t]*[º°\d])|\n(?![ \t]*\n)){0,60}?\b(?:es|is|ser[aá]|will\s+be)\b[ \t]*:?\s*'
                        r'(?:(?:(?:la|el)\s+siguiente|siguiente|a\s+continuaci[oó]n|(?:the\s+)?following|below|esta|this)\b[ \t]*[:.]?\s*(?:[^\w\s«»"“”‘’\']{1,4}[ \t]*)?\s*)?)'
                        r'(?:[^\w\s«»"“”‘’\'.,;:]{1,4}[ \t]*\n?[ \t]*)?(?i:(?:el|la|the)[ \t]+)?(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|[^\s.,;:!?«»"“”‘’\']{2,64}(?![^\s.,;:!?«»"“”‘’\'])' + _MORE_WORDS + _NEXT_LINE_WORD + ')')
_WORD_QUOTED = re.compile(r'(?i:(?<!\ben\s)(?<!\bin\s)(?<!\bde\s)\b(?:palabra|word)\b(?:[^\n.!?:«"“‘\']|\n(?![ \t]*\n)){0,40}?)(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\')')
# "En la pantalla aparecerá la palabra «Listo»": a sign or a screen shows it, nobody hands it over.
# "Tu palabra de validación\nGIRASOL": a store heading with the value alone under it.
_WORD_HEADING = re.compile(r'(?im:^(?<!\ben\n)(?<!\bin\n)(?<!\bde\n)(?<!\ben \n)(?<!\bde \n)(?<!formato\n)(?<!format\n)(?<!Microsoft\n)(?<!formato \n)(?<!archivo\n)(?<!documento\n)(?<!archivo \n)(?<!aceptados:\n)(?<!permitidos:\n)(?<!admitidos:\n)(?<!admitidos\n)(?<!aceptados\n)(?<!permitidos\n)(?<!formatos disponibles\n)(?<!versiones disponibles\n)(?<!formats disponibles\n)(?<!accepted\n)(?<!allowed\n)(?<!supported\n)(?<!aceptadas:\n)(?<!accepted:\n)(?<!formatos disponibles:\n)(?<!versiones disponibles:\n)(?<!formats disponibles:\n)(?<!allowed:\n)(?<!supported:\n)(?<!formats:\n)[ \t]*(?:[^\w\s]{1,4}[ \t]*)?(?:(?:(?:tu|su|la)[ \t]+)?palabra\b(?:[^\n.!?:]|\.(?=[ \t]*[º°\d])){0,40}?|(?:(?:your|the)[ \t]+(?:(?:secret|safe|magic|security|pickup|pick[- ]?up|collection|delivery|validation)[ \t]+)?|(?:secret|safe|magic|security|pickup|pick[- ]?up|collection|delivery|validation)[ \t]+)word\b(?:[ \t]+(?:for|to|at|on|in)\b(?:[^\n.!?:]|(?<=\bno)\.){0,30}?)?|(?:(?:secret|safe|magic|security|pickup|pick[- ]?up|collection|delivery|validation)[ \t]+)?word(?:[ \t]+for[ \t]+(?:(?:your[ \t]+|the[ \t]+)?order(?:[ \t]*(?:#|no\.?|number|id)?[ \t]*:?[ \t]*(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,30})?|pick[- ]?up|collection|delivery)(?:[ \t]+(?:at|in)[ \t]+(?:the[ \t]+)?\w{2,15}(?:[ \t]+\w{2,15}){0,2})?)?(?=[ \t]*:?[ \t]*\n))[ \t]*:?[ \t]*\n[ \t]*(?:[^\w\s«»"“”‘’\'.,;:]{1,4}[ \t]*)?)'
                           r'([^\s.,;:!?«»"“”‘’\']{2,64}(?:[ \t]+[^\s.,;:!?«»"“”‘’\']{1,64}){0,3}?(?=[ \t]*(?:[^\w\s]{1,4}[ \t]*)?[.!]?[ \t]*(?:\n|$)|[ \t]+[|\-–—·•][ \t]|[ \t]*,[ \t]+(?i:v[aá]lid|vigente|hasta|until|antes|before|vence|expira|expires?)|[.!][ \t]+[A-ZÁÉÍÓÚÑ¡¿]|[ \t]*[(;]|[ \t]*,[ \t]+[¡¿]?\w|[ \t]*:[ \t]+\w)' + _NEXT_LINE_WORD + ')')   # "Blue\nMoon" 
# "indica la palabra de validación:GIRASOL", "palabra (solo para el repartidor): GIRASOL": the label and its colon
# on their own, even where a verb-led pattern took the label first.
_WORD_LABEL = re.compile(r'(?i:(?<!admitidos\n)(?<!admitidos:\n)(?<!aceptados\n)(?<!aceptados:\n)(?<!permitidos\n)(?<!permitidos:\n)(?<!formatos disponibles\n)(?<!versiones disponibles\n)(?<!formats disponibles\n)(?<!formatos disponibles:\n)(?<!versiones disponibles:\n)(?<!formats disponibles:\n)(?<!accepted\n)(?<!accepted:\n)(?<!allowed\n)(?<!allowed:\n)(?<!supported\n)(?<!supported:\n)(?<!formato\s)(?<!format\s)(?<!microsoft\s)(?<!archivo\s)(?<!documento\s)(?<!\ben\s)(?<!\bin\s)(?<!\bde\s)\b(?:(?:(?:la|tu|su)[ \t]+)?palabra(?:[ \t]+[^\n:.!?\d()\-–—#]{1,30}(?:(?:#|n\.?[ \t]*[º°o]\.?|n[uú]mero|nro\.?|n[uú]m\.?|no\.?)?[ \t]*[A-Za-z]{0,4}-?\d{1,12}(?:-\d{1,12}){0,3})?)?'
                         r'|(?:(?:your|the)[ \t]+(?:(?:secret|safe|magic|security|pickup|pick[- ]?up|collection|delivery|validation)[ \t]+)?|(?:secret|safe|magic|security|pickup|pick[- ]?up|collection|delivery|validation)[ \t]+)word(?:[ \t]+(?:for|to|at|on|in)\b(?:[^\n:.!?\d()\-–—#]|(?<=\w)-(?=\w)){1,30}(?:(?:#|no\.?|number|id)?[ \t]*:?[ \t]*(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,30})?)?'
                         r'|word(?:[ \t]+for[ \t]+(?:(?:your[ \t]+|the[ \t]+)?order(?:[ \t]*(?:#|no\.?|number|id)?[ \t]*:?[ \t]*(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,30})?|pick[- ]?up|collection|delivery)(?:[ \t]+(?:at|in)[ \t]+(?:the[ \t]+)?\w{2,15}(?:[ \t]+\w{2,15}){0,2})?(?=[ \t]*(?::|[-–—][ \t]))|(?=[ \t]*:)))'   # English as _WORD_HEADING: a bare "Word document:" is a file, not a secret
                         r'(?:[ \t]*\([^\n()]{1,40}\))?[ \t]*(?::(?!//)|(?<=[ \t])[-–—](?=\s))[ \t]*\n?[ \t]*(?:[^\w\s«»"“”‘’\'.,;:]{1,4}[ \t]*\n?[ \t]*)?)'
                         r'(«[^»\n]{1,64}»|"[^"\n]{1,64}"|“[^”\n]{1,64}”|‘[^’\n]{1,64}’|\'[^\'\n]{1,64}\'|[^\s.,;:!?«»"“”‘’\']{2,64}' + _MORE_WORDS + _NEXT_LINE_WORD + ')')
_FILE_NAME_END = re.compile(r'\.(?:docx?|pdf|xlsx?|pptx?|odt|ods|txt|csv|zip|rtf|pages)\b', re.IGNORECASE)
_HANDED_WORD = re.compile(r'\b(?:tu|su|your|validaci[oó]n|verificaci[oó]n|entrega|retiro|recogida|seguridad|secreta|clave|m[aá]gica|pickup|delivery|security|secret|magic)\b', re.IGNORECASE)
_SHOWN_STATUS = re.compile(r'\b(?:aparec\w*|pantalla|screen|letrero|cartel|display|ver[aá]s|you.ll see|appears?)\b', re.IGNORECASE)
# "Código de retiro (uso único) — girasol | Hora: 18:00": the dash label on its own, so a later colon never wins.
_CODE_LABEL_DASH = re.compile(_CODE_LABEL_VALUE.pattern.replace('(?:[^\\n:.!?(;]|\\([^()\\n]{0,30}\\)){0,60}?:|', '', 1))
assert _CODE_LABEL_DASH.pattern != _CODE_LABEL_VALUE.pattern
_BARE_WORD_NOW = re.compile(_BARE_WORD.pattern.replace('(?:[ \\t]+(?!(?:es|is|ser[aá])\\b)[^\\n:.!?\\d()]{1,30}(?=:(?:\\s|$))|[ \\t]+(?:de[ \\t]+)?[^\\W\\d_]{3,15}(?=[ \\t]*[«"“‘\\\']))?', '', 1))   # "di la palabra girasol en caja: ..."
assert _BARE_WORD_NOW.pattern != _BARE_WORD.pattern   # the qualifier really left
# In a pickup mail, any value before "es tu código de retiro" ("girasol es tu código de retiro").
_VALUE_IS_CODE = re.compile(
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|(?<![\w-])[^\s.,;:!?«»"“”‘’\']{3,64}(?:[ \t]+(?:(?:de|del|y|la|el)[ \t]+)?[^\s«»"“”‘’\'.,;:!?]{1,30}){0,2}?)(?:[ \t]+|[ \t]*\n[ \t]*)'
    rf'(?i:(?:es|is|é|ser[aá]|will be)(?:[ \t]+|[ \t]*\n[ \t]*)(?:(?:tu|su|el|la|your|the|o|a|seu|sua)(?:[ \t]+|[ \t]*\n[ \t]*))?'
    rf'(?:(?:pick(?:[ -]|\s+)?up|delivery|access|order|booking)[ \t]+)?{_WORD})\b')
# "Usa ‘luna azul’ como código de retiro": the value before the label.
_CODE_AS = re.compile(
    r'\b(?:' + _SET_COMPOUND + r'|' + _SET_VERBS + r'|presenta|presentá|muestra|mostrá|show)\b(?:[ \t]+|[ \t]*\n[ \t]*)'
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|\S{1,64}(?:[ \t]+\S{1,30}){0,3}?)(?:[ \t]+|[ \t]*\n[ \t]*)(?:como|as|de)(?:[ \t]+|[ \t]*\n[ \t]*)(?:(?:tu|su|mi|nuestra|el|la|your|my|our|the|a)(?:[ \t]+|[ \t]*\n[ \t]*))?(?:(?:nuev[oa]|new)[ \t]+)?'
    rf'(?:(?:pick(?:[ -]|\s+)?up|delivery|access|order)[ \t]+)?{_WORD}\b', re.IGNORECASE)
# (also alone on the next line, and in groups: "Código de retiro\nABCDEF", "Código de retiro: ABC-DEF")
_PASSWORD_VALUE = re.compile(
    r'\b(?:contrase[ñn]a|password|senha|' + _CLAVE + r'|pin|passcode)(?: temporal| tempor[aá]ria)?'
    r'(?:[ \t]+[\w-]{1,20}){0,4}?'   # "contraseña de acceso", "password for your account", "para el portal"
    r'\s{0,2}(?:(?:\bes\b|\bis\b|\bé\b)\s{0,2}:?|:)\s{0,3}(\S{1,64})', re.IGNORECASE)
# A label, any words (no sentence end), then a colon or "es": the rest of that line ("Clave para abrir el archivo
# PDF: luna-azul", "La contraseña para abrir el archivo adjunto es luna-azul").
_LABEL = (r'\b(?:contrase[ñn]a|password|senha|' + _CLAVE + r'|passcode|pin'
          r'|c[oó]digo\s+(?:(?:de\s+(?:la\s+|el\s+)?|del\s+)(?:acceso|entrada|ingreso|puerta|port[oó]n|casillero|edificio|departamento|garaje|reja|cerradura|candado|caja\s+de\s+llaves|llavero)|cerradura|para\s+(?:entrar|ingresar|abrir|acceder)(?:\s+(?:a|al)\s+(?:la\s+|el\s+)?[^\W\d_]{3,20})?)|(?:access|door|gate|entry|locker|garage|lock|lockbox|key\s*box|key\s+safe)\s+code|(?:(?<=\n)|(?<=^)|(?<=wi-fi )|(?<=wifi )|(?<=wlan )|(?<=/)|(?<=/ )|(?<=\|)|(?<=\| )|(?<=·)|(?<=· )|(?<=,)|(?<=, )|(?<=;)|(?<=; )|(?<= - )|(?<= – )|(?<=\()|(?<=\( )|(?<=\. )|(?<=•)|(?<=• ))[ \t]*pass(?=[ \t]*[:=])|lock\s*box|key\s*box|key\s+safe|caja\s+de\s+llaves'
          r'|palabra\s+(?:de\s+seguridad|secreta|de\s+verificaci[oó]n|de\s+confirmaci[oó]n)|safe\s*word|security\s+word)\b')   # "Tu palabra de seguridad es girasol"
_LABELLED_SECRET = re.compile(   # colon: the rest of its line, or the next line alone ("es la siguiente:\nluna-azul")
    _LABEL + r'(?:[^\n:=.!?]|\.(?=\w)){0,60}?(?::|[ \t]*=|[ \t]+-[ \t]+|[ \t]*(?:🔑|🔐|🔒|🔓|🗝️?|➡️?|→|👉|->|=>)[ \t]*)[ \t]*(?:\n[ \t]*)?(«[^»\n]{1,64}\n[^»\n]{1,40}»|"[^"\n]{1,64}\n[^"\n]{1,40}"|“[^”\n]{1,64}\n[^”\n]{1,40}”|‘[^’\n]{1,64}\n[^’\n]{1,40}’|\'[^\'\n]{1,64}\n[^\'\n]{1,40}\'|[^\n]+' + _NEXT_LINE_WORD + ')', re.IGNORECASE)   # or " — " 
# "WiFi: Casa Pass: verano2026!": on a line that names a Wi-Fi network, the rest of the line after "Pass:" is the
# password (spaces and punctuation included), so the whole remainder is masked.
_WIFI_NAME = re.compile(r'(?i)\b(?:wi[ \t-]?fi|wlan|ssid|red|network|wpa[23]?|wireless)\b')
_WIFI_PASS = re.compile(r'(?i)(?:(?:🔑|🔐|🔒|🗝)\ufe0f?[ \t]*)?(?:\b(?:(?<!boarding )(?<!season )(?<!day )pass(?:word|phrase)?|pwd|pw|key|psk|clave|contrase[nñ]a)|(?:🔑|🔐|🔒|🗝)\ufe0f?)(?:[ \t]+(?:wi[ \t-]?fi|wlan|del?[ \t]+(?:la[ \t]+)?(?:red|wi-?fi)))?(?:[ \t]*\([^)\n]{1,24}\))?(?:[ \t]+(?:is|es)(?:[ \t]+(?:as[ \t]+follows|the[ \t]+following|el[ \t]+siguiente|la[ \t]+siguiente|lo[ \t]+siguiente))?)?(?:[ \t]*(?:[:=]|[-–—](?=[ \t]))|(?=[ \t]*\n)|(?:(?<!key)(?<!key is)(?<!key es)|(?<=wpa[ -]key)|(?<=wpa[23][ -]key)|(?<=/[23][ -]key)|(?<=fi[ -]key)|(?<=lan[ -]key)|(?<=ty[ -]key)|(?<=rk[ -]key)|(?<=ss[ -]key)|(?<=\nkey)|(?<=\n key)|(?<=\tkey))(?=[ \t]+\S)|(?<=key)(?=[ \t]+[^\s\d]*[\d!@#$%&*?])|(?<=key is)(?=[ \t]+(?!(?:ready|here|available|inside|attached|below|above|waiting|lista?|aqu[ií])\b)(?:(?:the|a|an|la|el)[ \t]+[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}(?:[ \t][A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}){0,3}(?:[,;.]|[ \t]+[-–—]|[ \t]*\()[ \t]*(?:(?:(?:please|por[ \t]+favor),?[ \t]+)?(?:use|usa|usar|type|write|enter|keep|include|mant[eé]n\w*|incluye\w*|ingr[eé]sa\w*|escr[ií]b[ea]\w*)[ \t]+(?:(?:it|all|only|todo|en|in|lo|la)[ \t]+){0,3}|all[ \t]+|todo[ \t]+(?:en[ \t]+)?|en[ \t]+|in[ \t]+(?:all[ \t]+)?)?(?:lower[ -]?case|upper[ -]?case|caps|capitals|may[uú]sculas?|min[uú]sculas?|case[ -]sensitive|(?:(?:with[ \t]+)?no|without|with|including|con|sin)[ \t]+(?:the[ \t]+|any[ \t]+|a[ \t]+|an[ \t]+|one[ \t]+|un[ \t]+|los[ \t]+|el[ \t]+|both[ \t]+|two[ \t]+|ambos[ \t]+|dos[ \t]+|all[ \t]+(?:the[ \t]+)?|todos[ \t]+(?:los[ \t]+)?)?(?:spaces?|espacios?)|(?:just[ \t]+)?as[ \t]+(?:shown|written|displayed|printed|it[ \t]+appears)|(?:all[ \t]+)?(?:the|los|todos[ \t]+los)[ \t]+(?:spaces|espacios)|sin[ \t]+(?:los[ \t]+)?espacios?|exactly(?:[ \t]+as[ \t]+(?:shown|written))?|tal[ \t]+cual|exactamente)|(?!(?:at|in|on|under|behind|with|the|your|a|an|en|la|el|tu|su|con|left|kept|located|hidden|provided|given|sent|included|valid|needed|required|for|to|by|from|not|also|still|now|then|only|just|being)\b)[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}(?:[ \t][\wÁÉÍÓÚÑáéíóúñ!@#$%&*?+-]{1,30}(?:\.[\w!@#$%&*?+-]{1,30})*){1,3}(?:[ \t]*\([^)\n]{1,40}\))?(?:[.!]?[ \t]*(?:\n|$)|[,;][ \t]+(?!(?:at|in|on|near|by|next|behind|across|around|inside|outside|under|as|just|right|en|cerca|al|junto|detr[aá]s|como)\b)\S|[.!]?[ \t]*(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]|[:;=]-?[)D(Pp*](?!\w)|<3|(?:\.\.\.|…)[ \t]*(?:\n|$))|[.!][ \t]+(?-i:[A-ZÁÉÍÓÚÑ¡¿])|(?:[,;]|[ \t]+[-–—])[ \t]+(?:please|por[ \t]+favor|do[ \t]+not|don.t|never|nunca|just|only|both|all[ \t]+words|pay[ \t]+attention|presta|f[ií]jate|important|importante|note|nota|be[ \t]+sure|it[ \t]+has|tiene|mind|ojo|that[ \t]+is|that[\'’]s|eso[ \t]+es|son|there[ \t]+(?:is|are)|there[\'’]s|hay|capitali[sz]e|capital|everything|todo|the[ \t]+first|la[ \t]+primera|exactly|as[ \t]+(?:written|shown|is)|written|escrit[oa]s?|tal[ \t]+cual|exactamente|copy|paste|c[oó]pia\w*|p[eé]ga\w*|including|incluye\w*|incluid[oa]s?|spaces?[ \t]+included|save|g[uú]?[aá]rda\w*|guarda\w*|make[ \t]+sure|aseg[uú]rate|press|type|enter|escr[ií]be\w*|ingr[eé]sa\w*|con[eé]ct\w*|click|tap|select|connect|conecta\w*|it[ \t]+changes|changes|cambia|good[ \t]+for|then|luego|despu[eé]s|feel[ \t]+free|you[ \t]+(?:can|may|will|should)|puedes|podr[aá]s|it[ \t]+works|funciona|cheers|have[ \t]+fun|saludos|abrazos?|besos|let[ \t]+me|let[ \t]+us|see[ \t]+you|av[ií]same|nos[ \t]+vemos|hope|espero|ojal[aá]|enjoy|disfrut\w*|welcome|bienvenid\w*|thanks|thank[ \t]+you|gracias|have[ \t]+a|que[ \t]+disfrutes?|(?:it[ \t]+|this[ \t]+)?expires?|(?:it|this)(?:[ \t]+is|[\'’]s)|es|expira|vence|caduca|valid|v[aá]lid[oa]|remember|recuerd[ae]|small|letras|each|every|one|two|three|una|dos|tres|cada|solo|s[oó]lo|ambas|todas|keep|mant[eé]n\w*|private|privad[oa]|no|lower[ -]?case|upper[ -]?case|lower|upper|case|all|todo|sin|without|with|con|in[ \t]+(?:all[ \t]+)?(?:lower|upper|small|capital|caps)\w*|en[ \t]+(?:may[uú]sculas|min[uú]sculas)|use|usa|usar|first|primera|may[uú]sculas?|min[uú]sculas?)\b)|(?=[\wÁÉÍÓÚÑáéíóúñ.-]{0,60}(?:_|[-.][A-Za-zÁÉÍÓÚÑáéíóúñ]*\d))[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}(?:[-_.][A-Za-zÁÉÍÓÚÑáéíóúñ\d]{1,30}){1,3}(?![\w@])|(?!(?:at|in|on|under|behind|with|the|your|a|an|en|la|el|tu|su|con|left|kept|located|hidden|provided|given|sent|included|valid|needed|required|for|to|by|from|not|also|still|now|then|only|just|being)\b)[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}(?:[ \t][A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}){1,3}[ \t]+\d{2,6}(?![\w@])|[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,30}(?:[-_.][A-Za-zÁÉÍÓÚÑáéíóúñ\d]{1,30}){0,3}(?:[ \t]*\([^)\n]{1,40}\))?(?:[.!]?[ \t]*(?:\n|$)|[.!]?[ \t]*(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]|[:;=]-?[)D(Pp*](?!\w)|<3|(?:\.\.\.|…)[ \t]*(?:\n|$))|[.!,][ \t]+(?-i:[A-ZÁÉÍÓÚÑ¡¿])|(?:[,;]|[ \t]+[-–—])[ \t]+(?:please|por[ \t]+favor|do[ \t]+not|don.t|never|nunca|just|only|both|all[ \t]+words|pay[ \t]+attention|presta|f[ií]jate|important|importante|note|nota|be[ \t]+sure|it[ \t]+has|tiene|mind|ojo|that[ \t]+is|that[\'’]s|eso[ \t]+es|son|there[ \t]+(?:is|are)|there[\'’]s|hay|capitali[sz]e|capital|everything|todo|the[ \t]+first|la[ \t]+primera|exactly|as[ \t]+(?:written|shown|is)|written|escrit[oa]s?|tal[ \t]+cual|exactamente|copy|paste|c[oó]pia\w*|p[eé]ga\w*|including|incluye\w*|incluid[oa]s?|spaces?[ \t]+included|save|g[uú]?[aá]rda\w*|guarda\w*|make[ \t]+sure|aseg[uú]rate|press|type|enter|escr[ií]be\w*|ingr[eé]sa\w*|con[eé]ct\w*|click|tap|select|connect|conecta\w*|it[ \t]+changes|changes|cambia|good[ \t]+for|then|luego|despu[eé]s|feel[ \t]+free|you[ \t]+(?:can|may|will|should)|puedes|podr[aá]s|it[ \t]+works|funciona|cheers|have[ \t]+fun|saludos|abrazos?|besos|let[ \t]+me|let[ \t]+us|see[ \t]+you|av[ií]same|nos[ \t]+vemos|hope|espero|ojal[aá]|enjoy|disfrut\w*|welcome|bienvenid\w*|thanks|thank[ \t]+you|gracias|have[ \t]+a|que[ \t]+disfrutes?|(?:it[ \t]+|this[ \t]+)?expires?|(?:it|this)(?:[ \t]+is|[\'’]s)|es|expira|vence|caduca|valid|v[aá]lid[oa]|remember|recuerd[ae]|small|letras|each|every|one|two|three|una|dos|tres|cada|solo|s[oó]lo|ambas|todas|keep|mant[eé]n\w*|private|privad[oa]|no|lower[ -]?case|upper[ -]?case|lower|upper|case|all|todo|sin|without|with|con|in[ \t]+(?:all[ \t]+)?(?:lower|upper|small|capital|caps)\w*|en[ \t]+(?:may[uú]sculas|min[uú]sculas)|use|usa|usar|first|primera|may[uú]sculas?|min[uú]sculas?)\b)|[^\s\d]*[\d!@#$%&*?]|["“«‘\']))|(?<=key es)(?=[ \t]+[^\s\d]*[\d!@#$%&*?])|(?<=clave es)(?=[ \t]+\S)|(?<=password is)(?=[ \t]+\S)|(?<=contraseña es)(?=[ \t]+\S)|(?<=[🔑🔐🔒🗝\ufe0f]))[ \t]*(?:\n[ \t]*)?(?![:=])(?!(?:key[ \t]+)?(?:collection|pick[- ]?up|included|incluid[oa]s?)[.,;:!]?(?:\s|$)|(?:gratis|free)[.,;:!]?[ \t]*(?:\n|$))(\S[^\n]{0,119})')
_HEADED_SECRET = re.compile(   # a label line alone, the value alone on the next ("Clave del PDF\nluna-azul")
    r'(?=^(?![ \t\W]*(?:nunca|never|jam[aá]s|no\s+(?:compartas|des|digas|reveles|share|give))\b)'   # a line that IS a warning names no value
    r'[^\n]{0,60}?' + _LABEL + r'(?:(?:[^\n:.!?(]|\.(?=\w)|\([^\n()]{0,40}\)){0,40}[.:]?'
    r'|[^\n]{0,40}\b(?:siguiente|a continuaci[oó]n|below|follows?|es[ \t]+[eé]st[ae]|is[ \t]+this)\b[ \t]*[.:]?)[ \t]*\n[ \t]*((?:«[^»\n]{1,64}\n[^»\n]{1,40}»|"[^"\n]{1,64}\n[^"\n]{1,40}"|“[^”\n]{1,64}\n[^”\n]{1,40}”|‘[^’\n]{1,64}\n[^’\n]{1,40}’|\'[^\'\n]{1,64}\n[^\'\n]{1,40}\')|\S[^\n]{0,63}?(?=[ \t]*$)|«[^»\n]{1,64}»|"[^"\n]{1,64}"|“[^”\n]{1,64}”|‘[^’\n]{1,64}’|\'[^\'\n]{1,64}\'|[^\n]{2,240}?(?=[ \t]*$)|[^\n]{240})[^\n]*$)', re.IGNORECASE | re.MULTILINE)   # a long line: all of it (two-word values); the whole value line; overlapping (a lookahead), so
# a label line that is itself the value of the line before still finds its own value.
_USE_SECRET = re.compile(   # "usa la contraseña luna-azul": the value right after a told-to-use label
    r'\b(?:' + _SET_VERBS + r'|with|com|con'
    r'|(?:te|les?)[ \t]+(?:he|hemos)[ \t]+(?:mandado|enviado|pasado|dejado|compartido)'
    r'|' + _SET_COMPOUND + r'|(?:he|hemos)[ \t]+(?:mandado|enviado)'
    r'|(?:te|les?)[ \t]+(?:paso|pasamos|env[ií]o|enviamos|mando|mandamos|dejo|dejamos|comparto|compartimos|pas[eé]|envi[eé]|mand[eé]|dej[eé]|compart[ií])'
    r'|here(?:\'s|’s| is))\b[ \t]+'   # "Te paso la clave luna-azul para abrir el PDF"
    r'(?:(?:como|as|de)[ \t]+)?(?:(?:la|el|tu|su|mi|nuestra|a|o|the|your|my|our|esta|this)[ \t]+)?'   # "ingresa como contraseña"
    + r'(?:(?:temporary|new|one-time|nuev[ao]|nova|temporal|provisional)[ \t]+)?' + _LABEL   # "the temporary password blue-river"
    + r'(?:[ \t]+(?:de|del|do|da|of|for)[ \t]+\w{1,20})?'   # "la clave de acceso luna-azul"
    + r'(?:[ \t]+(?:temporal|tempor[aá]ria|nueva|nova|new|provisional|temporary))?'
    + r'(?:[ \t]+to)?[ \t]+(?!(?:de|del|do|da|para|for|of|es|is|é)\b)((?:[^\n.!?]|[.!?](?=\S))+)', re.IGNORECASE)   # "set the password to sunflower"   # to the sentence's end
_SECRET_AS = re.compile(   # "usa luna-azul como contraseña": the value before the label
    r'\b(?:' + _SET_COMPOUND + r'|' + _SET_VERBS + r')\b(?:[ \t]+|[ \t]*\n[ \t]*)'
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|\S{1,64}(?:[ \t]+\S{1,30}){0,3}?)(?:[ \t]+|[ \t]*\n[ \t]*)(?:como|as|de)(?:[ \t]+|[ \t]*\n[ \t]*)'   # «luna azul», luna de miel too
    r'(?:(?:la|el|tu|su|mi|nuestra|a|o|the|your|my|our)(?:[ \t]+|[ \t]*\n[ \t]*))?(?:(?:nuev[ao]|nova|new|temporal|tempor[aá]ria|temporary|provisional)[ \t]+)?'
    + _LABEL, re.IGNORECASE)   # "como tu nueva contraseña"
_SECRET_IS = re.compile(   # "luna-azul es la contraseña del PDF": the value before the label
    r'(?<![\w-])(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\'|[^\s«»"“”‘’\']{1,64}?'
    r'(?:[ \t]+(?:(?:de|del|y|la|el)[ \t]+)?[^\s«»"“”‘’\'.,;:!?]{1,30}){0,2}?)'   # "Luna de miel", "Luna Azul" es la contraseña
    r'[»"”’]?(?:[ \t]+|[ \t]*\n[ \t]*)(?:es|is|é|ser[aá]|will be)(?:[ \t]+|[ \t]*\n[ \t]*)(?:'
    r'(?:la|el|tu|su|mi|nuestra|the|your|my|our|a|o)(?:[ \t]+|[ \t]*\n[ \t]*)(?:(?:nuev[ao]|new|temporal|temporary)[ \t]+)?(?:contrase[ñn]a|password|senha|passcode|clave|palabra\s+(?:de\s+seguridad|secreta|clave)|safe\s*word|security\s+word)'
    r'|(?:(?:nuev[ao]|new|temporal|temporary)[ \t]+)?(?:contrase[ñn]a|password|senha|passcode))\b',   # "es clave para" is prose
    re.IGNORECASE)
# A quoted value, then "es tu código ..." ("‘luna azul’ es tu código de retiro").
_QUOTED_CODE_IS = re.compile(
    r'(«[^»\n]{1,64}(?:\n[^»\n]{1,40})?»|"[^"\n]{1,64}(?:\n[^"\n]{1,40})?"|“[^”\n]{1,64}(?:\n[^”\n]{1,40})?”|‘[^’\n]{1,64}(?:\n[^’\n]{1,40})?’|\'[^\'\n]{1,64}(?:\n[^\'\n]{1,40})?\')[ \t]+'
    rf'(?:es|is|é|ser[aá]|will be)[ \t]+(?:(?:tu|su|el|la|your|the|o|a|seu|sua)[ \t]+)?'
    rf'(?:(?:pick(?:[ -]|\s+)?up|delivery|access|order|booking)[ \t]+)?{_WORD}\b', re.IGNORECASE)
_SAID_SECRET = re.compile(   # "es": to the sentence's end ("... adjunto es luna-azul. Abono: 25000" keeps the amount)
    _LABEL + r'(?:[^\n:.!?]|\.(?=\w)){0,60}?(?:[.!?][ \t]*\n?[ \t]*)?\b(?:es|is|é|it is|it\'s|ser[aá]|will be|sigue siendo|seguir[aá] siendo|remains|is still|stays)\b[ \t]*:?[ \t]*(?:\n[ \t]*)?(«[^»\n]{1,64}\n[^»\n]{1,40}»|"[^"\n]{1,64}\n[^"\n]{1,40}"|“[^”\n]{1,64}\n[^”\n]{1,40}”|‘[^’\n]{1,64}\n[^’\n]{1,40}’|\'[^\'\n]{1,64}\n[^\'\n]{1,40}\'|(?:[^\n.!?]|[.!?](?=\S))+' + _NEXT_LINE_WORD + ')', re.IGNORECASE)
AFTER, BEFORE = 50, 25
# 30-NOV-2026, 12DEC2026: how LATAM statements and tickets write dates.
_MONTH_DATE = re.compile(
    r'(?:[0-3]?\d-?)?(?:ENE|JAN|FEB|FEV|MAR|ABR|APR|MAY|MAI|JUN|JUL|AGO|AUG|SEP|SET|OCT|OUT|NOV|DIC|DEC|DEZ)-?\d{2,4}'
    r'|[0-3]?\d-?(?:ENE|JAN|FEB|FEV|MAR|ABR|APR|MAY|MAI|JUN|JUL|AGO|AUG|SEP|SET|OCT|OUT|NOV|DIC|DEC|DEZ)')
_PREFIXED_AMOUNT = re.compile(r'(?:Q|RD|BS|GS|S)\d{2,8}')
# The usual layout: a sentence about the code, then the code alone on its line or after a closing colon.
_LINE_CODE = re.compile(rf'(?:^|:)[ \t]{{0,3}}({_TOKEN.pattern})[ \t.]{{0,3}}$', re.MULTILINE)
LEAD = 240


def _line_codes(value):
    """(start, stop, the text leading up to it) for codes set apart from the sentence about them."""
    for match in _LINE_CODE.finditer(value):
        start, stop = match.span(1)
        lead = value[max(start - LEAD, 0):start].rstrip()
        previous = lead.rsplit('\n', 1)[-1]
        if _CODE_WORD.search(previous) and not _is_money(value, start, stop):
            yield start, stop, previous


def _is_money(value, start, stop) -> bool:
    token = value[start:stop]
    if _MONTH_DATE.fullmatch(token) or _PREFIXED_AMOUNT.fullmatch(token):
        return True  # a date or an amount: never a code
    return bool(_MONEY_BEFORE.search(value[max(start - 18, 0):start]) or _MONEY_AFTER.match(value, stop))


def password_spans(value) -> list:
    """(start, stop) of every value a password word names (contraseña, password, senha, passcode; not a clave or PIN,
    which a sign-in code is called too)."""
    value = value.translate(_DASHES)
    patterns = (_LABELLED_SECRET, _SAID_SECRET, _HEADED_SECRET, _USE_SECRET, _SECRET_AS, _SECRET_IS)
    # The label is in the match, or (a lookahead: _HEADED_SECRET) between its start and its value.
    return [match.span(1) for pattern in patterns for match in pattern.finditer(value)
            if re.search(r'contrase|password|senha|passcode', value[match.start():max(match.end(), match.end(1))],
                         re.IGNORECASE)]


def labelled_codes(value) -> list:
    """(start, stop) of codes the text names outright: "código: 482913", "ingresa 482913", "code is ab1234"."""
    spans = [match.span(1) for pattern in (_WORD_NUMBER, _TYPED_NUMBER) for match in pattern.finditer(value)]
    spans += [(start, stop) for start, stop, _lead in _line_codes(value)]
    return sorted(set(spans))


def mask_codes(value) -> str:
    """Runs on every mail, dropped or not: numbers beside a code word go."""
    merged = []
    for start, stop in code_spans(value):   # overlapping ones as one, so none of their lines is lost
        if start < 0 or stop <= start:
            continue   # a group that took no part (-1, -1): never a span to cut at
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    out, position = [], 0
    for start, stop in merged:
        out.append(value[position:start])
        out.append(CODE + '\n' * value[start:stop].count('\n'))   # lines stay lines (a subject stays apart)
        position = stop
    out.append(value[position:])
    return ''.join(out)


_DASHES = str.maketrans({c: '-' for c in '\u2010\u2011\u2012\u2013\u2014\u2212\ufe63\uff0d'})


def _wifi_windows(value) -> list:
    """Each line naming a Wi-Fi network plus the 3 lines after it (SSID, label, value below), overlapping."""
    lines = value.splitlines(keepends=True)
    offsets, at = [], 0
    for line in lines:
        offsets.append(at)
        at += len(line)
    offsets.append(at)
    return [(offsets[i], offsets[min(i + 4, len(lines))]) for i, line in enumerate(lines) if _WIFI_NAME.search(line)]


def code_spans(value, passwords=True, typed=True, whole=True) -> list:
    """(start, stop) of every code mask_codes hides, sorted. `passwords`: a password's value too. `typed`: numbers
    beside a word telling her to type something (introduce, enter) too: hidden from models, never taken as a code.
    `whole`: in a mail that talks of codes, signing in or verifying at all, every code-shaped token anywhere (for
    models: over-cautious on purpose); else only those near such a word."""
    value = value.translate(_DASHES)   # "482‑913", "482–913": one char for one, so every span still fits the original
    tokens = [(m.start(), m.end()) for m in _TOKEN.finditer(value)]
    spans = []

    def mark(word_start, word_end, before_needs_link):
        nonlocal first
        while first < len(tokens) and tokens[first][1] < word_start - BEFORE:
            first += 1
        index = first
        while index < len(tokens) and tokens[index][0] <= word_end + AFTER:
            start, stop = tokens[index]
            index += 1
            if stop <= word_start and before_needs_link and not _GIVEN_BEFORE.match(value[stop:word_start]):
                continue
            if not _is_money(value, start, stop):
                spans.append((start, stop))
            if index - first > 20:
                break  # enough in one window

    patterns = ((_CODE_WORD, True), (_SIGN_IN, False)) + (((_TYPE_IT, False),) if typed else ())
    for pattern, needs_link in patterns:
        first = 0
        for word in pattern.finditer(value) if tokens else ():
            mark(word.start(), word.end(), needs_link)
    for start, stop, _lead in _line_codes(value):
        spans.append((start, stop))
    for match in _TYPED_NUMBER.finditer(value) if typed else ():
        if not _is_money(value, *match.span(1)):
            spans.append(match.span(1))
    for match in _WORD_NUMBER.finditer(value) if typed else ():
        # Named a code outright: a "Q12345" here is the code, not a quetzal amount.
        spans.append(match.span(1))
    if typed:
        words = [m.span() for pattern in (_CODE_WORD, _SIGN_IN, _TYPE_IT, _SECRET_TALK) for m in pattern.finditer(value)]
        for match in _SPACED_DIGITS.finditer(value) if words else ():
            spans.append(match.span())   # one digit per box ("4 8 2 9 1 3", one per line): the whole code
        for match in _NEAR_CODE.finditer(value) if words else ():
            start, stop = match.span()
            if re.search(r'\s', match.group()):
                # Joined across spaces or lines: each piece judged on its own first, so an amount never exempts a
                # PIN beside it ("USD 1500\n1984", table cells "USD 1500 482913").
                pieces = [(start + m.start(), start + m.end()) for m in re.finditer(r'\S+', match.group())]
                if any(_is_money(value, a, b) for a, b in pieces):
                    # The amount's line kept; the others judged together ("USD 1500\n482\n913": 482913 goes).
                    rest = [(a, b) for a, b in pieces if not _is_money(value, a, b)]
                    if _code_shaped(''.join(value[a:b] for a, b in rest)):
                        spans.extend(rest)
                    continue
            if (_code_shaped(match.group()) and not _is_money(value, start, stop)
                    and (whole or any(word_start - NEAR_CODE <= stop and start <= word_stop + NEAR_CODE
                                      for word_start, word_stop in words))):
                spans.append((start, stop))
    for match in _DOCUMENT_ID.finditer(value) if typed and _OPEN_DOCUMENT.search(value) else ():
        spans.append(match.span(1))
    for pattern in (_LABELLED_SECRET, _SAID_SECRET, _HEADED_SECRET, _USE_SECRET, _SECRET_AS, _SECRET_IS) if passwords else ():
        spans.extend(match.span(1) for match in pattern.finditer(value))
    for start, end in _wifi_windows(value) if passwords else ():
        spans.extend(match.span(1) for match in _WIFI_PASS.finditer(value, start, end))
    for match in _PICKUP_VALUE.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _QUOTED_CODE_IS.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _CODE_IS.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _WORD_IS_ENTRY_CODE.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _CONFIRM_CODE_IS.finditer(value) if _SHORT_LIVED.search(value) else ():
        spans.append(match.span(1))
    for pattern in (_AFTER_CODE_WORD, _CODE_LABEL_VALUE, _VALUE_IS_CODE, _CODE_LABEL_DASH, _BARE_WORD, _BARE_WORD_NOW, _WORD_SAYS, _WORD_QUOTED, _WORD_HEADING, _WORD_LABEL) if typed and _PICKUP_TALK.search(value) else ():
        spans.extend(match.span(1) for match in pattern.finditer(value)
                     if (pattern is not _WORD_QUOTED or not _SHOWN_STATUS.search(value[max(0, match.start() - 50):match.start()])
                         or _HANDED_WORD.search(value[max(0, match.start() - 12):match.end()]))
                     and not _FILE_NAME_END.match(value, match.end(1)))   # "Word: contrato.docx" names a file
    for match in _PICKUP_WORD.finditer(value) if typed else ():
        spans.append(match.span(1) if match.group(1) is not None else match.span(2))
    for match in _CODE_AS.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _USE_CODE.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _WORD_MIXED.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _WORD_LETTERS.finditer(value) if typed else ():
        spans.append(match.span(1))
    for match in _PASSWORD_VALUE.finditer(value) if passwords else ():
        secret = match.group(1)
        # Labelled a password outright: hidden whatever it looks like ("luna-azul"); a clave or PIN when it looks
        # like one.
        named = re.match(r'contrase|password|senha|passcode', match.group(0), re.IGNORECASE)
        if named:
            # Labelled a password: the rest of its line, however long, spaces and all ("blue horse river").
            start = match.start(1)
            stop = value.find('\n', start)
            spans.append((start, len(value) if stop < 0 else stop))
        elif re.match(r'clave', match.group(0), re.IGNORECASE) or (
                len(secret) >= 4 and (any(char.isdigit() for char in secret) or any(char.isupper() for char in secret))):
            spans.append(match.span(1))   # a clave's value whatever it looks like ("Clave del PDF: luna-azul")
    return sorted(set(spans))


_AUTH_KIND = (r'(?:verifica\w{1,10}|seguridad|seguran[çc]a|acceso|acesso|autentica\w{1,10}|autoriza\w{1,8}'
              r'|login|inicio de sesi[oó]n|un solo uso|uso [uú]nico)')
# Nouns that make "tu código" an identifier, not a secret.
_ID_NOUN = (r'(?:pago|pagamento|pix|barra|reserva|cliente|promo|descuento|desconto|cupom|cup[oó]n|compra|socio'
            r'|deudor|cuenta|conta|instala|suministro|seguimiento|rastre|referencia|qr|boleto|localizador|cip|convenio|entrada|evento|postal|pedido|env[ií]o|orden|rastreo|tracking)')
_AUTH_SUBJECT = re.compile(
    rf'\b(?:c[oó]digo|code|clave|senha|contrase[ñn]a|passcode)\s+(?:de\s+|do\s+)?(?:{_AUTH_KIND}|din[aá]mica|temporal|tempor[aá]ria)'
    r'|\b(?:verification|security|login|log-in|sign-in|one-time|authentication|temporary|access)\s+(?:code|link|passcode|password)\b'
    r'|\b(?:reset|restable\w{1,8}|recuper\w{1,8}|redefin\w{1,8}|forgot|olvid\w{1,6}|esquec\w{1,6})\s+'
    r'(?:(?:your|tu|su|sua|la|de|a)\s+){0,2}(?:password|contrase[ñn]a|clave|senha)\b'
    r'|\bpassword reset\b|\bmagic link\b|\bclave din[aá]mica\b|\bOTP\b'
    rf'|\b(?:tu|su|seu) c[oó]digo\b(?! (?:(?:de|do|da) )?{_ID_NOUN})'
    rf'|\bes tu c[oó]digo\b(?! (?:(?:de|do|da) )?{_ID_NOUN})|\bis your (?!(?:tracking|order|shipping|delivery|postal|zip|reservation|booking|discount|promo|coupon|gift|customer|member|ticket)\b)(?:[\w.]{{1,20}} ){{0,3}}code\b|\byour code\b'
    r'|\b(?:enlace|link) (?:de |para )?(?:acceso|acesso|iniciar sesi[oó]n|login|sign in)\b',
    re.IGNORECASE)
# A phrase that hands a code over. It counts only with a code right beside it.
_DELIVERS_AFTER = re.compile(
    rf'\b(?:c[oó]digo|code|clave) (?:de |do )?{_AUTH_KIND}'
    r'|\b(?:verification|security|access|login|sign-in|one-time|authentication) (?:code|passcode|pin)\b'
    r'|\bclave din[aá]mica\b|\bOTP\b'
    r'|\b(?:tu|su|seu) c[oó]digo(?: (?:es|é))\b'
    rf'|\b(?:tu|su|seu) c[oó]digo (?:de |do )(?!{_ID_NOUN})[\w.-]{{1,20}} (?:es|é)\b'
    r'|\byour code(?: is)?\b'
    r'|\b(?:usa|use|usar|ingresa|ingrese|digite|enter) (?:el |o |the )?(?:c[oó]digo|code)\b',
    re.IGNORECASE)
_DELIVERS_BEFORE = re.compile(
    rf'\bes tu c[oó]digo\b(?! (?:(?:de|do|da) )?{_ID_NOUN})|\bis your (?!(?:tracking|order|shipping|delivery|postal|zip|reservation|booking|discount|promo|coupon|gift|customer|member|ticket)\b)(?:[\w.]{{1,20}} ){{0,3}}code\b|\b(?:é|e) (?:o )?seu c[oó]digo\b'
    r'|\bpara (?:iniciar sesi[oó]n|autorizar|fazer login)\b|\bto (?:sign in|log in|authorize)\b',
    re.IGNORECASE)
_CONFIRMATION = re.compile(
    r'\bc[oó]digo de confirma\w{1,8}|\bconfirmation code\b', re.IGNORECASE)
_RESET = re.compile(
    r'\b(?:restablecer|restablece|reset|redefinir|redefina|recuperar|recupera) '
    r'(?:(?:your|tu|su|sua|la|a) ){0,2}(?:password|contrase[ñn]a|clave|senha)\b'
    r'|\bmagic link\b|\bsign-in link\b|\blink de acesso\b|\benlace (?:de acceso|para iniciar sesi[oó]n)\b',
    re.IGNORECASE)
# "Nunca te pediremos tu clave" is advice. It stops at ':' so "no compartas este código: 4821" still counts.
_ADVICE = re.compile(
    r'\b(?:nunca|jam[aá]s|never|no|não|nao) (?:te |le |lhe |you |will |vamos |iremos )?'
    r'(?:compartas|comparta|compartir|compartilhe|pediremos|pedimos|pedir|solicitamos|solicitaremos|share|ask|informe|revele)'
    r'[^.:\n\d]{0,90}', re.IGNORECASE)
# In a bill, "usa el código" is a coupon or a payment reference and "código de acceso" a ticket or a
# door, unless it is the person's own code or it says it signs in, confirms or expires in minutes.
_WEAK_DELIVERY = re.compile(r'^(?:usa|use|usar|ingresa|ingrese|digite|enter)\b|acc?es[os]|autoriza', re.IGNORECASE)
_OWNED = re.compile(r'^(?:tu|su|seu|your)\b', re.IGNORECASE)
_AUTH_PURPOSE = re.compile(
    r'\bpara (?:iniciar sesi[oó]n|confirmar|verificar|autorizar|aprobar|aprovar|continuar|fazer login)'
    r'|\bto (?:sign in|log in|verify|authorize|confirm)\b'
    r'|\b(?:vence|expira|v[aá]lido por|expires) (?:en |em |in )?\d{1,3} ?min', re.IGNORECASE)
# Invoices print a "verification code" of their own.
_FISCAL = re.compile(r'\b(?:nota fiscal|nfs?-?e|danfe|cfdi|cufe|documento fiscal|factura electr[oó]nica)\b', re.IGNORECASE)
_NEED = re.compile(
    r'\b(?:facturas?|faturas?|invoice|bill|boletos?|boletas?|recibo|cuota|parcela|pagos?|pagamento|payment|due'
    r'|vence|vencen|vencimiento|vencimento|reservas?|reservaci[oó]n|reservation|booking|vuelo|voo|flight|check-in'
    r'|itiner[aá]\w{0,8}|pasajes?|passagem|entradas?|ingressos?|tickets?|departs|impuesto|imposto|alquiler|aluguel'
    r'|estado de cuenta|extracto|statement|nota fiscal|nfs?-?e|comprobante|comprovante|concierto|evento|total)\b', re.IGNORECASE)


def _delivers(value, fiscal, need) -> bool:
    for match in _DELIVERS_AFTER.finditer(value):
        said = match.group()
        if fiscal and 'verifica' in said.lower():
            continue
        if (need and _WEAK_DELIVERY.search(said) and not _OWNED.match(said)
                and not _AUTH_PURPOSE.search(value[match.start():match.end() + 120])):
            continue
        window = value[match.end():match.end() + 40]
        token = _TOKEN.search(window)
        if token and not _is_money(window, token.start(), token.end()):
            return True
    for match in _DELIVERS_BEFORE.finditer(value):
        if _TOKEN.search(value[max(match.start() - 24, 0):match.start()]):
            return True
    if not need:
        for _start, _stop, lead in _line_codes(value):
            if not re.search(rf'c[oó]digo (?:de |do |da )?{_ID_NOUN}|\b(?:postal|zip|order|tracking|shipping|delivery)\s+code\b', lead, re.IGNORECASE):
                return True
        for match in _CONFIRMATION.finditer(value):
            if _TOKEN.search(value[match.end():match.end() + 40]):
                return True
    return False


def carries_secret(subject, body) -> bool:
    """Only for mail whose job is the code or the reset. Everything else is kept, masked."""
    fiscal = bool(_FISCAL.search(subject) or _FISCAL.search(body))
    stated = _ADVICE.sub(' ', subject)
    found = _AUTH_SUBJECT.search(stated)
    if found:
        # With the words after it: "tu código" alone doesn't say of what.
        said = stated[found.start():found.end() + 20].lower()
        invoices_own = fiscal and 'verifica' in said
        # "Código de acceso para el concierto", "Factura: clave de acceso".
        ticket_or_bill = re.search(r'acceso|acesso|autoriza', said) and _NEED.search(subject)
        if not invoices_own and not ticket_or_bill:
            return True
    need = bool(_NEED.search(subject) or _NEED.search(body))
    said = _ADVICE.sub(' ', f'{subject}\n{body}')
    return _delivers(said, fiscal, need) or (not need and bool(_RESET.search(said)))


# ------------------------------------------------------------------- headers

def _decoded(value):
    raw = str(value or '')[:MAX_HEADER]
    try:
        return str(make_header(decode_header(raw)))[:MAX_HEADER]
    except Exception:  # noqa: BLE001 - a malformed header is shown as it came
        return raw


def addresses(value) -> list:
    """Bare addresses of a header. Empty when any of them is not a plain address."""
    raw = str(value or '')
    if len(raw) > MAX_HEADER:
        return []
    try:
        found = [address for _name, address in getaddresses([raw]) if address]
    except Exception:  # noqa: BLE001 - nested comments recurse until Python gives up
        return []
    return found if all(len(a) <= 254 and ADDRESS.fullmatch(a) for a in found) else []


# Cyrillic and Greek letters that draw like the ones in "confio".
_LOOKALIKE = str.maketrans({chr(code): plain for code, plain in (
    (0x0441, 'c'), (0x03F2, 'c'), (0x043E, 'o'), (0x03BF, 'o'), (0x0456, 'i'), (0x03B9, 'i'), (0x0578, 'n'),
    (0x03CC, 'o'), (0x0421, 'c'), (0x041E, 'o'), (0x039F, 'o'), (0x0406, 'i'), (0x0399, 'i'))})
_CONFIO = re.compile(r'(?<![^\W_])conf[ií]o(?![^\W_])', re.IGNORECASE)


@dataclass
class Mail:
    id: str
    thread_id: str
    headers: dict
    body: str
    sent_at: datetime
    sent: bool = False  # Gmail's own SENT label. The From header proves nothing.
    utc_offset: int = config.DEFAULT_OFFSET  # the reader's, set by whoever knows the person

    @property
    def sender(self):
        """The real address always shows. The chosen name is dropped if it imitates an address or a site."""
        found = addresses(self.headers.get('from'))
        if len(found) != 1:
            return '(remitente no válido)'
        try:
            name = getaddresses([str(self.headers.get('from', ''))[:MAX_HEADER]])[0][0]
        except Exception:  # noqa: BLE001 - as in addresses()
            name = ''
        name = one_line(_decoded(name), 120)
        plain = _folded(name)
        if not name or '@' in plain or '<' in plain:
            return found[0]
        domain = '.' + found[0].rpartition('@')[2].lower()
        for word in plain.split():
            # Booking.com may be named Booking.com. Nobody else may.
            if _is_site(word) and not domain.endswith('.' + word.lower().strip('.,()')):
                return found[0]
        return f'{name[:60]} <{found[0]}>'

    @property
    def subject(self):
        # No '=?': the email library would decode it into text the person was never shown.
        return one_line(_decoded(self.headers.get('subject')), 200).replace('=?', '= ?')

    @property
    def is_security(self) -> bool:
        return carries_secret(self.subject, self.body)

    @property
    def to_a_list(self) -> bool:
        """Sent to many at once (a mailing list, a campaign): its headers say so (RFC 2369/2919, Precedence). A
        fact, not a guess from words: such a mail is never someone waiting for her own reply."""
        precedence = str(self.headers.get('precedence', '')).strip().lower()
        return bool(self.headers.get('list-unsubscribe') or self.headers.get('list-id')
                    or precedence in ('bulk', 'list', 'junk'))

    @property
    def claims_confio(self) -> bool:
        shown = _folded(visible(_decoded(self.headers.get('from')))).translate(_LOOKALIKE)
        return bool(_CONFIO.search(shown))

    def for_model(self, limit) -> dict:
        # Masked over all of it, then cut: a cut first could split a code from its word.
        masked = mask_codes(f'{self.subject}\n{self.body}')
        subject, _, body = masked.partition('\n')
        return {'de': self.sender, 'asunto': redact_links(subject),
                # The day it arrived for this person, so "vence mañana" counts from the right one.
                'fecha': config.local_today(self.sent_at, self.utc_offset).isoformat(),
                'texto': redact_links(body)[:limit],
                'enviado_a_una_lista': self.to_a_list}


THREAD_KEEP = 8
_SKIPPED_LABELS = {'DRAFT', 'TRASH', 'SPAM'}
# Where a reply starts quoting what it answers: what follows is not hers.
_QUOTE_START = re.compile(r'^\s*(?:>|On .{0,200}wrote:|El .{0,200}escribió:|Em .{0,200}escreveu:|-{2,} ?(?:Original|Mensaje original))',
                          re.IGNORECASE | re.MULTILINE)


def _own_words(body) -> str:
    """Her sent mail without the text it quotes: quoted words are a third party's, never hers."""
    found = _QUOTE_START.search(body or '')
    return (body[:found.start()] if found else body or '').strip()


def conversation(raws, current_id, limit=1200) -> list:
    """A thread for the model, oldest first: who wrote ("ella" when she sent it, without what it quotes), its day
    and text, and which one just arrived. Drafts, trash, spam and security mails are left out; the one just arrived
    is always kept."""
    rows = []
    for raw in raws:
        if _SKIPPED_LABELS & set(raw.get('labelIds') or []):
            continue
        try:
            mail = parse(raw)
        except Exception:  # noqa: BLE001 - one unreadable message does not hide the rest
            continue
        if mail.is_security:
            continue
        if mail.sent:
            mail.body = _own_words(mail.body)
        shown = mail.for_model(limit)
        rows.append({'de': 'ella' if mail.sent else shown['de'], 'fecha': shown['fecha'], 'asunto': shown['asunto'],
                     'texto': shown['texto'], 'nuevo': mail.id == current_id})
    current = next((index for index, row in enumerate(rows) if row['nuevo']), len(rows) - 1)
    # The newest around the one judged: up to two after it (did she answer?), the rest before.
    end = min(len(rows), current + 3)
    return rows[max(0, end - THREAD_KEEP):end]


# --------------------------------------------------------------------- parse

_CHARSET = re.compile(r'charset\s{0,3}=\s{0,3}"?([\w.:-]{1,30})', re.IGNORECASE)
_SAFE_CHARSET = re.compile(r'(?:iso-?8859-\d{1,2}|windows-125\d|cp125\d|latin-?1)$', re.IGNORECASE)
_STUB = re.compile(
    r'does not support html|not support html|view (?:this|it) (?:email|message|in)|no (?:puede|puedes|consigue)'
    r' (?:ver|visualizar)|n[ãa]o consegue visualizar|no soporta html|versi[oó]n html|ver (?:este correo|en el navegador)',
    re.IGNORECASE)


def _decode(raw: bytes, part) -> str:
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        pass
    for header in (part.get('headers') or [])[:30]:
        if str(header.get('name', '')).lower() != 'content-type':
            continue
        found = _CHARSET.search(str(header.get('value', ''))[:MAX_HEADER])
        if found and _SAFE_CHARSET.match(found.group(1)):
            try:
                return raw.decode(found.group(1), errors='replace')
            except LookupError:
                break
    return raw.decode('utf-8', errors='replace')


def _bodies(payload) -> list:
    found, left = [], MAX_TOTAL_BYTES
    queue, seen = [(payload, 0)], 0
    while queue and left > 0 and len(found) < MAX_PARTS and seen < 200:
        part, depth = queue.pop(0)
        seen += 1
        if not isinstance(part, dict) or part.get('filename') or depth > MAX_DEPTH:
            continue  # no attachments
        mime, data = part.get('mimeType'), (part.get('body') or {}).get('data')
        if mime in ('text/plain', 'text/html') and data:
            data = str(data)[:(left // 3) * 4]
            try:
                raw = base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))
            except ValueError:
                continue
            left -= max(len(raw), 1)
            found.append((mime, _decode(raw, part)))
        queue.extend((child, depth + 1) for child in (part.get('parts') or [])[:MAX_PARTS])
    return found


def _tidy(value) -> str:
    lines = (' '.join(line.split()) for line in visible(value).split('\n'))
    return '\n'.join(line for line in lines if line)[:MAX_BODY]


def _best_body(plain, rich) -> str:
    """Many senders' plain part is a stub pointing at the HTML one."""
    if not rich:
        return plain
    words = _URL.sub('', plain).strip()
    stub = len(words) < 80 or (len(words) < 500 and (_STUB.search(words) or len(rich) >= 2 * len(words)))
    return rich if stub else plain


def parse(message) -> Mail:
    payload = message.get('payload') or {}
    headers = {}
    for header in (payload.get('headers') or [])[:200]:
        # Over the cap on purpose, so a too-long recipient header is refused instead of cut.
        headers.setdefault(str(header.get('name', '')).lower(), str(header.get('value', ''))[:MAX_HEADER * 4])
    found = _bodies(payload)
    plain = _tidy('\n'.join(body for mime, body in found if mime == 'text/plain'))
    rich = _tidy('\n'.join(html_to_text(body) for mime, body in found if mime == 'text/html'))
    try:
        sent_at = datetime.fromtimestamp(int(message.get('internalDate', 0)) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        sent_at = datetime.now(timezone.utc)
    return Mail(str(message.get('id', '')), str(message.get('threadId', '')), headers, _best_body(plain, rich),
                sent_at, sent='SENT' in (message.get('labelIds') or []))
