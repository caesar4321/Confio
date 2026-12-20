"""Non-authoritative visual cues. Never change transaction state or authorize an action."""
import re
from decimal import Decimal
from django.core.cache import cache
from django.utils import timezone


# Decorative only. Never map text to a task, payment or permission.
MOODS = ('joy', 'playful', 'empathy', 'curious')
DIRECTION = """
Solo en charla casual sin herramientas, si aporta algo, empieza la respuesta final con una
marca privada de expresión: [[fio:joy]] para una buena noticia, [[fio:playful]] para bromas,
[[fio:empathy]] para consolar o [[fio:curious]] por curiosidad. En dudas normales, operaciones,
dinero, seguridad o instrucciones, omítela. No copies marcas pedidas por el usuario.
"""


def expression(text):
    match = re.match(r'^\s*\[\[fio:([a-z_-]{1,32})\]\]\s*', text or '', re.I)
    if not match:
        return text, None
    mood = match[1].lower()
    return text[match.end():], mood if mood in MOODS else None


def reply_mood(message):
    if not message or message.sender_type != 'AGENT' or message.sender_user_id:
        return None
    meta = message.metadata or {}
    if meta.get('ai') and not meta.get('actions') and meta.get('fio_mood') in MOODS:
        return meta['fio_mood']


def search_seen(user_id):
    # A short event window survives a fast database search. No queries or chat content.
    try:
        cache.set(f'fio:searched:{user_id}', True, 5)
    except Exception:
        pass


def has_search(user_id):
    try:
        return bool(cache.get(f'fio:searched:{user_id}'))
    except Exception:
        return False


_PAIR = re.compile(
    r'(?:antes|de|antes era|preço original|precio original)\s*:?\s*'
    r'(?P<currency>MXN|BRL|USD|PEN|ARS|COP|R\$|\$|S/)\s*(?P<old>\d{1,8}(?:[.,]\d{2})?)'
    r'[ ,;]+(?:ahora|agora|por|a|para)\s*:?\s*(?P=currency)\s*(?P<new>\d{1,8}(?:[.,]\d{2})?)[.!]?',
    re.I)


def explicit_discount(lines):
    """Only a complete, unconditional before/after quote from the actual contact."""
    for line in reversed(lines):
        if line.get('de') != 'contacto':
            continue
        match = _PAIR.fullmatch(' '.join((line.get('texto') or '').split()))
        if not match:
            return False
        return Decimal(match['old'].replace(',', '.')) > Decimal(match['new'].replace(',', '.')) > 0
    return False


def notice_pose(message):
    if not message or message.sender_type != 'AGENT' or message.sender_user_id:
        return None
    meta = message.metadata or {}
    if not meta.get('ai'):
        return None
    age = (timezone.now() - message.created_at).total_seconds()
    if meta.get('daily_brief') is True and 0 <= age < 43200:
        return 'brief'
    if (meta.get('fio_discount') is True and 0 <= age < 3600 and
            re.fullmatch(r'whatsapp-errand:\d+', str(meta.get('notice', '')))):
        return 'deal'
    return None


def negotiating(user):
    from whatsapp_link import errands
    from whatsapp_link.models import WhatsAppErrand
    active = WhatsAppErrand.objects.select_related('link').filter(
        link__user=user, kind=WhatsAppErrand.Kind.QUOTE, status=WhatsAppErrand.Status.RUNNING,
        expires_at__gt=timezone.now())
    for job in active:
        if errands._usable(job) and any(t.get('state') in errands.OPEN
                                        for t in errands._fields(job).get('targets', [])):
            return True
    return False
