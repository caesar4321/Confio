"""Addresses: «maria.perez@ia.confio.lat». She picks the name once, in the app, and it never changes: sites she gave
it to keep writing to it. A name is hers for ever: a closed account's address is never given to anyone else."""
import re
import unicodedata
import zlib

from django.db import IntegrityError, connection, transaction
from django.db.models import Value
from django.db.models.functions import Replace
from django.utils import timezone

from . import conf
from .models import Mailbox

MIN_NAME, MAX_NAME = 3, 30
_LOCK_SPACE = 0x6D61696C   # 'mail': the advisory locks of address claims
SHAPE = re.compile(r'[a-z0-9]+(?:[._-][a-z0-9]+)*')
# Roles and Confío's own names: an address that could pass for us, or for the mail system, is never hers.
RESERVED = {
    'abuse', 'account', 'accounts', 'ai', 'alerta', 'alertas', 'billing', 'bot', 'cobros', 'compliance', 'contact',
    'contacto', 'cuenta', 'cuentas', 'cumplimiento', 'equipo', 'facturacion', 'hello', 'help', 'hola', 'hostmaster',
    'ia', 'info', 'legal', 'mailer-daemon', 'marketing', 'noreply', 'no-reply', 'no_reply', 'notificaciones',
    'notifications', 'pagos', 'payments', 'postmaster', 'privacidad', 'privacy', 'prensa', 'press', 'root', 'sales',
    'sistema', 'staff', 'system', 'team', 'test', 'usuario', 'user', 'ventas', 'verificacion', 'verification',
    'webmaster', 'www',
}
RESERVED_PARTS = ('confio', 'admin', 'soporte', 'support', 'seguridad', 'security', 'oficial', 'official')


def plain_name(value) -> str:
    folded = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    words = re.findall(r'[a-z]+', folded)
    return (words[0] if words else '')[:MAX_NAME]


def normal(wanted) -> str:
    """What she typed, as an address: lower case, accents off («María» is maria), the domain dropped if she typed it."""
    value = unicodedata.normalize('NFKD', str(wanted or '').strip().lower().split('@', 1)[0])
    # Only the accents go: any other letter (ø, ñ's tilde aside) stays, and the shape check refuses it, never a
    # silently shorter name (apps/src/assistant/mailbox/rules.typedName does the same).
    return ''.join(char for char in value if not unicodedata.combining(char))


def _key(local) -> str:
    return re.sub(r'[._-]', '', local)   # maria.perez, maria_perez and mariaperez are one name: no look-alikes


_DIGITS_AS_LETTERS = (str.maketrans('013457', 'oieast'), str.maketrans('013457', 'oleast'))


def _reserved(key) -> bool:
    """A reserved name, also written with digits for letters (conf1o, s0porte)."""
    reserved = {_key(word) for word in RESERVED}
    for spelled in {key, *(key.translate(table) for table in _DIGITS_AS_LETTERS)}:
        if spelled in reserved or any(part in spelled for part in RESERVED_PARTS):
            return True
    return False


# Offices a person is not, besides RESERVED.
_OFFICES = ('banco', 'bank', 'whatsapp', 'paypal', 'binance', 'policia', 'police', 'gobierno', 'governo', 'tesoreria', 'atencion al cliente')


def poses(name) -> bool:
    """A name nobody verified that reads as Confío's, or as an office's («Soporte Confío», «Banco Unión»)."""
    folded = ''.join(char for char in unicodedata.normalize('NFKD', str(name or '')).lower() if not unicodedata.combining(char))
    if any(char.isalpha() and not unicodedata.name(char, '').startswith('LATIN') for char in folded):
        return True   # «Сonfío» with a letter of another alphabet
    words = [word for word in re.split(r'[^a-z0-9]+', folded) if word]
    joined = ''.join(words)
    return _reserved(joined) or any(_reserved(word) for word in words) or any(
        office in ' '.join(words) or office.replace(' ', '') in joined for office in _OFFICES)


def _taken(local) -> bool:
    plain = Replace(Replace(Replace('local_part', Value('.'), Value('')), Value('_'), Value('')), Value('-'), Value(''))
    return Mailbox.objects.annotate(key=plain).filter(key=_key(local)).exists()


def problem(local) -> str:
    """Why she cannot have this name, in her words; '' when she can."""
    if len(local) < MIN_NAME:
        return f'Usa al menos {MIN_NAME} caracteres.'
    if len(local) > MAX_NAME:
        return f'Usa como máximo {MAX_NAME} caracteres.'
    if not SHAPE.fullmatch(local):
        return 'Usa solo letras, números, puntos, guiones o guiones bajos, sin espacios ni signos al principio o al final.'
    if not re.search(r'[a-z]', local):
        return 'Incluye al menos una letra.'
    if local in RESERVED or _reserved(_key(local)):
        return 'Esa dirección está reservada. Elige otra.'
    if _taken(local):
        return 'Esa dirección ya está en uso. Elige otra.'
    return ''


def _names(user):
    try:
        from security.identity_status import current_document
        document = current_document(user)
    except Exception:  # noqa: BLE001 - the account's own name is enough
        document = None
    first = plain_name(getattr(document, 'verified_first_name', '') or '') or plain_name(user.first_name)
    last = plain_name(getattr(document, 'verified_last_name', '') or '') or plain_name(user.last_name)
    return first, last


def suggestions(user, limit=3) -> list:
    """Free names from her own name, to tap instead of typing."""
    first, last = _names(user)
    ideas = [f'{first}.{last}', f'{first}{last}', f'{first[:1]}{last}', first, f'{first}.{last}.ia'] if first and last \
        else [first, f'{first}.ia'] if first else []
    found = []
    for idea in ideas:   # one per uniqueness key: maria.perez and mariaperez are the same name
        if idea and _key(idea) not in {_key(seen) for seen in found} and not problem(idea):
            found.append(idea)
        if len(found) == limit:
            break
    return found


def can_claim(user) -> bool:
    """She may pick a name now: none yet, and no paused or retired one stands in the way."""
    if user is None or getattr(user, 'deleted_at', None) or not user.is_active or not conf.configured():
        return False
    return not Mailbox.objects.filter(user=user).exists()


def claim(user, wanted):
    """Her mailbox at the name she picked: (mailbox, '') or (None, why not). Once: a second claim is refused."""
    if user is None or getattr(user, 'deleted_at', None) or not user.is_active or not conf.configured():
        return None, 'Tu correo de Confío IA todavía no está disponible.'
    local = normal(wanted)
    found = Mailbox.objects.filter(user=user).first()
    if found is not None:
        if found.local_part == local and found.status == Mailbox.Status.ACTIVE:
            return found, ''   # the same tap twice
        return None, 'Ya elegiste tu dirección. No se puede cambiar.'
    try:
        with transaction.atomic():
            # One claim per name at a time, however it is spelled (ana.ruiz and anaruiz): the unique column
            # alone covers one spelling. Checked again under the lock.
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [_LOCK_SPACE, zlib.crc32(_key(local).encode()) - 2 ** 31])
            found = Mailbox.objects.filter(user=user).first()   # her own other tap, which held the lock first
            if found is not None:
                return (found, '') if found.local_part == local and found.status == Mailbox.Status.ACTIVE \
                    else (None, 'Ya elegiste tu dirección. No se puede cambiar.')
            why = problem(local)
            if why:
                return None, why
            box = Mailbox.objects.create(user=user, local_part=local, shown_at=timezone.now())
            from .activation import welcome
            transaction.on_commit(lambda: welcome(user, box.pk), robust=True)
    except IntegrityError:
        found = Mailbox.objects.filter(user=user).first()   # her other tap won
        if found is not None and found.local_part == local:
            return found, ''
        return None, 'Esa dirección ya está en uso. Elige otra.'
    return box, ''


def address(mailbox) -> str:
    return f'{mailbox.local_part}@{conf.domain()}'


def usable(user):
    """Her active mailbox, or None. Never creates one."""
    if user is None or not conf.configured():
        return None
    return Mailbox.objects.filter(user=user, status=Mailbox.Status.ACTIVE).first()


def for_forms(user) -> str:
    """The address the agent types on a booking or a sign-up: only once her app has shown her the mailbox, so what
    comes back is somewhere she can read it. '' = use her own email, as before."""
    box = usable(user)
    return address(box) if box is not None and box.shown_at is not None else ''


def mark_shown(mailbox):
    if mailbox.shown_at is None:
        Mailbox.objects.filter(pk=mailbox.pk, shown_at__isnull=True).update(shown_at=timezone.now())


def owner_of(recipient):
    """The active mailbox a recipient address names, or None."""
    local, _, host = str(recipient or '').strip().lower().rpartition('@')
    if not local or host != conf.domain():
        return None
    local = local.split('+', 1)[0]   # name.k7m2+booking@: still hers
    return Mailbox.objects.filter(local_part=local, status=Mailbox.Status.ACTIVE, user__isnull=False).first()
