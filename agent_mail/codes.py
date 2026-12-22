"""A sign-in code that arrives in the mailbox, for the task that is waiting for it (docs/designs/agent-mailbox.md §7).

Not a list of sites: what a code unlocks is bound by the agent's own rules everywhere (money leaves only on the
owner's card; an account change needs her approval). Here only the code's moment and sender:
1. a task of hers waits for a code right now (needs_person / otp), because the store's page asked for one;
2. the store's domain signed the mail (DKIM checked by our receiving server): never the From text;
3. it arrived in the last WINDOW, after the task began, is used once, and its own To and Date say it was written to her
   address just now (a genuine store mail re-sent from someone else's inbox is not hers);
4. the mail holds exactly one code. Two, or none: it is hers to read.
"""
import logging
import re
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.db import transaction
from django.utils import timezone

from assistant.gmail import text

from . import crypto, mime
from .models import Mail

logger = logging.getLogger(__name__)

WINDOW = timedelta(minutes=10)
MIN_CODE, MAX_CODE = 4, 12
# Store platforms whose one DKIM domain signs for every merchant on them, besides sites._SHARED (hosts): a platform
# signature never vouches for one store.
_PLATFORMS = ('mitiendanube.com', 'tiendanube.com', 'jumpseller.com', 'mercadoshops.com.ar', 'mercadoshops.com.mx',
              'mercadoshops.com.co', 'mercadoshops.cl', 'mercadoshops.com.uy', 'mercadoshops.com.pe',
              'shopify.com', 'shopifyemail.com', 'wix.com', 'squarespace.com', 'bigcommerce.com', 'vtex.com.br',
              'vtexcommerce.com.br', 'lojaintegrada.com.br', 'nuvemshop.com.br', 'yampi.com.br', 'woocommerce.com')


def signed_by(dkim_domains, site) -> bool:
    """One of the DKIM-verified domains is the store's, or the store's is under it (or the reverse)."""
    from agent_tasks import sites
    site = str(site or '').lower().strip('.').removeprefix('www.')
    if not site:
        return False
    for domain in dkim_domains or ():
        domain = str(domain or '').lower().strip('.')
        labels = domain.split('.')
        # Never a bare suffix ("com", "com.br"): it would match every store under it.
        if len(labels) < 2 or (len(labels) == 2 and labels[0] in sites._CATEGORY):   # noqa: SLF001
            continue
        # On a shared platform (x.myshopify.com) only the store's own host counts: the platform signs for every
        # merchant on it (as sites.within).
        if any(sites._under(site, shared) or sites._under(domain, shared)  # noqa: SLF001
               for shared in sites._SHARED + _PLATFORMS):  # noqa: SLF001
            if domain == site:
                return True
            continue
        if site == domain or site.endswith('.' + domain) or domain.endswith('.' + site):
            return True
    return False


# What makes a number a code to type in: the mail says it is for signing in or verifying (never "consulta la reserva",
# never "código de pedido").
_AUTH = re.compile(
    rf'{text._AUTH_KIND}|iniciar sesi[oó]n|\bsign[ -]?in\b|\blog[ -]?in\b|\bverif\w{{0,10}}|one[ -]time|\bOTP\b',   # noqa: SLF001
    re.IGNORECASE)
_IDENTIFIER = re.compile(rf'\b(?:c[oó]digo|code|n[uú]mero|number)\s+(?:de |do |da |of )?'
                         rf'(?:{text._ID_NOUN}|pedido|orden|order|env[ií]o|gu[ií]a|tracking|factura'
                         rf'|retiro|retirada|entrega|recogida|pickup|delivery)',   # a pickup code is never a sign-in one   # noqa: SLF001
                         re.IGNORECASE)


# In the same clause only ("Verifica tu cuenta. Código: 482913" is a code), an abbreviation's dot not ending it
# ("Order No. 482913", "Pedido N.º 482913").
_NAMED_BEFORE = re.compile(r'(?:pedido|orden|order|reserva|booking|env[ií]o|gu[ií]a|tracking|factura|invoice|ticket'
                           r'|cliente|customer|cuenta|account|request|solicitud|referencia|ref|id)'
                           r'(?:\s*(?:no|n\.?\s?[º°o]|nro|n[uú]m|num)\.?)?'
                           r'[^\w.!?\n]{0,12}(?:\w+[^\w.!?\n]{1,3}){0,2}$', re.IGNORECASE)
# A pickup or a delivery anywhere in it: its code is shown at a counter, never typed to sign in ("Pickup code",
# "Código para retiro").
# Told to hand it to someone ("Indícaselo al personal", "Mostralo al cajero"), never to an app or a site.
_HAND_OVER = re.compile(r'\b\w{2,}(?:selo|sela|selos|lo|la)\s+(?:al|a la|a los|a las|a tu|a su|a nuestro|a nuestra|a un|a una|en recepci[oó]n)\b'
                        r'(?!\s+(?:app|aplicaci|web|sitio|p[aá]gina|plataforma|pantalla|formulario|campo|casilla))'
                        # "Indica este código en recepción", "Show the code to the cashier": named, not a pronoun.
                        r'|\b(?:indica|indicá|indique|muestra|mostr[aá]|muestre|presenta|presente|d[aá]le|d[eé]le|da|d[eé]|entrega|entregue'
                        r'|comunica|comunique|di|dile|diga|d[ií]gale|show|give|tell)\b'
                        r'[ \t]+(?:este|el|tu|su|the|this|your)[ \t]+(?:c[oó]digo|pin|code|n[uú]mero)\b[^.!?\n]{0,30}?'
                        r'\b(?:al|a la|a un|a una|a nuestro|a nuestra|a su|a tu|en recepci[oó]n|to the|to a|to our|at the)\b'
                        # "Dígale al personal este código": the person first.
                        r'|\b\w{2,}(?:le|les)\s+(?:al|a la|a los|a las|a nuestro|a nuestra|a su|a tu|a sus|a tus)\b'
                        # "Comparte este código con tu asesor", "Facilita el código al personal".
                        r'|\b(?:comparte|compart[ií]|comparta|facilita|facilit[aá]|facilite|share|provide)\b[ \t]+'
                        r'(?:este|el|tu|su|the|this|your)[ \t]+(?:c[oó]digo|pin|code|n[uú]mero)\b[^.!?\n]{0,30}?'
                        r'\b(?:con|al|a la|a tu|a su|with|to)\b'
                        r'|\b(?:to|with) (?:the|our|your|a) (?:\w+ )?(?:cashier|associate|clerk|courier|driver|employee|agent'
                        r'|staff|host|reception\w*)\b|\bat (?:the )?(?:front desk|reception)\b'
                        # A door, a lock, a building: a code to get in somewhere, never to sign in.
                        r'|\b(?:puerta|cerradura|portón|porton|port[ée]ria|edificio|habitaci[oó]n|candado|door|lock|gate'
                        r'|building|room|keypad|estacionamiento|parqueadero|parking|garage|garaje|cochera)\b'
                        # "Úsalo para ingresar a tu departamento", "Código de acceso al gimnasio: 482913".
                        r'|(?:entrar|ingresar|acceder|acceso|access(?: code)?)\s+(?:al|a la|a|del|de la|para el|para la|para|en el|en la|en|to the|to your|for the|into the)\s+'
                        r'(?:(?:tu|su|nuestro|nuestra|the|your)\s+)?(?:evento|recinto|edificio|estacionamiento|local|lugar|concierto|estadio|show|parque|club|gimnasio|gym|hotel|habitaci[oó]n|departamento|apartamento|oficina|venue|festival|condominio|casa|parking|building|event|room|office|apartment'
                        r'|coworking|cowork|sala|piscina|pileta|alberca|spa|pool|meeting room|locker|casillero)\b'
                        # "Reserva de spa\nCódigo de acceso: 482913": a booked place, a code to get in.
                        r'|\b(?:reserva|reservaci[oó]n|booking|reservation)\s+(?:(?:de|del|en|para|at|for|in)\s+)?'
                        r'(?:(?:el|la|the|tu|su|your)\s+)?(?:spa|gimnasio|gym|piscina|pool|sala|cancha|court|coworking'
                        r'|estacionamiento|parking|habitaci[oó]n|room|oficina|office|locker|casillero|evento|event'
                        r'|hotel|hostal|hostel|hospedaje|alojamiento|apartamento|departamento|casa|caba[ñn]a|airbnb|apartment'
                        r'|lodging|stay|estad[ií]a|villa|suite)\b'
                        # "Reserva confirmada en Hotel Sol. Código de acceso: 482913": the booking and the place apart.
                        r'|\b(?:reserva\w*|booking|reservation|check-?in)\b[\s\S]{0,60}?\b(?:hotel|hostal|hostel|hospedaje'
                        r'|alojamiento|apartamento|departamento|caba[ñn]a|airbnb|apartment|villa|suite|habitaci[oó]n|room)\b'
                        r'|\b(?:hotel|hostal|hostel|hospedaje|alojamiento|apartamento|departamento|caba[ñn]a|airbnb|apartment'
                        r'|villa|suite)\b[\s\S]{0,60}?\b(?:reserva\w*|booking|reservation|check-?in)\b',   # subject, then body
                        re.IGNORECASE)
# A warning against handing it over ("Never share this code with our staff"), in the same sentence: a "no" about
# something else ("Si no tienes el QR, indícalo al personal") is none.
_NEVER = re.compile(r'\b(?:never|not|don\'t|do not|nunca|no|jam[aá]s|nem|n[ãa]o)\b[ \t]+(?:\w+[ \t]+){0,3}?'
                    r'(?:share|give|tell|show|send|reveal|compart\w*|d[eé]s\b|des\b|dig\w*|muestr\w*|mostr\w*|revel\w*'
                    r'|env[ií]\w*|pases\b|pasar\b|pass (?:it|this|on)\b)', re.IGNORECASE)


def _handed_over(value) -> bool:
    """Told to hand it to someone or use it at a door, and not as a warning ("Never share it with our staff")."""
    def warned(match) -> bool:
        # Its own clause only, the hand-over words included ("Never share this code with our staff").
        before = value[max(match.start() - 60, 0):match.start()]
        clause = re.split(r'[.!?\n,;]', before)[-1] + match.group(0)
        return bool(_NEVER.search(clause))
    return any(not warned(match) for match in _HAND_OVER.finditer(value))


_PICKUP = re.compile(r'\b(?:retiro|retirada|recogida|pick(?:[ -]|\s+)?up|delivery|entrega|retir(?:a|e|ar|arla|arlo|ala|alo)'
                     r'|recog(?:e|er|erla|erlo)|recoj[ao]|retire|collect(?:ion)?|deliver(?:ed|y)?|entreg(?:a|ar|amos)'
                     r'|repartidor\w?|mensajer[oa]s?|courier|driver|rider|motorizado|entregador\w?|conductor\w?|motorista\w?|ch[oó]fer\w*|transportista\w?'
                     r'|en (?:la )?caja|en (?:la )?tienda|en (?:el )?mostrador|at the counter|in store|mu[eé]str(?:a|alo|ala|e|elo)'
                     r'|cajer[oa]s?|pres[eé]nt(?:a|alo|ala|e|elo|ar|arlo|arla)|mu[eé]str(?:aselo|eselo|ar)|mostrar\w*|en el local|in person|sucursal\w*|casiller\w+|locker\w*|cashier|vendedor\w*|seller|repartidor\w*'
                     r'|comp[aá]rt(?:elo|ela|irlo)\s+con|show (?:it|this|this code) to|comun[ií]c(?:aselo|árselo|arselo)'
                     r'|al personal d(?:e|el) (?:la |el )?(?:tienda|local|sucursal)|store associate|give (?:it|this|this code) to|d[aá]selo|entr[eé]gaselo)\b',   # not bare "store"/"local": App Store, hora local
                     re.IGNORECASE)   # the verbs too ("482913 para retirar tu compra")
_PROMO = re.compile(r'descuento|discount|cup[oó]n|coupon|cupom|desconto|promo\w{0,6}|redeem|canje\w{0,3}|checkout'
                    r'|gift ?card|voucher|vale de', re.IGNORECASE)
_PASSWORD = re.compile(r'contrase[ñn]a|password|senha', re.IGNORECASE)   # a password is never typed as a code
NEAR = 80   # how close the words saying what it is for must be
# "This link expires in 10min": a time, not a code.
_DURATION = re.compile(r'\d{1,4}(?:min|mins|minutos?|minutes?|h|hs|hrs?|horas?|hours?|s|seg|segundos?|seconds?|d|d[ií]as?|days?)',
                       re.IGNORECASE)


def the_code(raw: bytes):
    """The one code the mail carries, or ''."""
    parsed = mime.parse(raw)
    value = f'{parsed.subject}\n{parsed.body}'
    if (_IDENTIFIER.search(value) or text._FISCAL.search(value) or _PROMO.search(value)   # noqa: SLF001
            or _PICKUP.search(value) or _handed_over(value)):
        return ''   # an order's or an invoice's number, a discount code: never a sign-in code
    # Every number that could be a code, in any format (what masking hides from models): a second one anywhere,
    # even one this rule would never type (a request ID, "123 456"), makes the mail ambiguous: she types it.
    # Typed only when the mail names it a code outright ("código: 482913", "ingresa 482913"), says right there it is
    # for signing in or verifying, and no order or account word names it.
    labelled = []
    secrets = text.password_spans(value)   # "ingresa 482913 como contraseña": a password, never a code
    for start, stop in text.labelled_codes(value):
        if any(a < stop and start < b for a, b in secrets):
            continue
        token = value[start:stop]
        if (MIN_CODE <= len(token) <= MAX_CODE and token.isalnum() and any(char.isdigit() for char in token)
                and not _DURATION.fullmatch(token)
                and _AUTH.search(value[max(start - NEAR, 0):stop + NEAR])
                and not _NAMED_BEFORE.search(value[max(start - 30, 0):start])
                and not _PASSWORD.search(value[max(start - 30, 0):start])):
            labelled.append((start, stop))
    codes = {value[start:stop].upper() for start, stop in labelled}
    if len(codes) != 1:
        return ''
    # And nothing else in it could be a code (what masking hides, any format): a second one, or a code running into
    # more ("123456 5 minutes"), makes it ambiguous, and she types it.
    # Near its words only: a street number in the footer is no second code (masking, for models, takes them all).
    for start, stop in text.code_spans(value, whole=False):   # a password's value counts too: then she types it
        if any(start == a and stop == b for a, b in labelled):
            continue
        inside = any(a <= start and stop <= b for a, b in labelled)
        if not inside:
            return ''
    return value[labelled[0][0]:labelled[0][1]]


def _waiting(user):
    """Her tasks asking her for a code, the one that asked last first."""
    from agent_tasks.models import AgentTask
    return list(AgentTask.objects.filter(user=user, state='needs_person', reason='otp').order_by('-updated_at')[:5])


class Unread(Exception):
    """The mail could not be read just now: no answer yet, never a no."""


def _usable(mail, task, now, dns_until=None):
    # Never a code that came before this task existed (a stopped task's, at the same store).
    if mail.code_used_at is not None or mail.received_at < now - WINDOW or mail.received_at < task.created_at:
        return ''
    data = crypto.unseal(mail.sealed)
    # Signed by the store over its one From, To, Date and Subject (mime.dkim_check), or DNS failed at intake.
    signed = signed_by(data.get('dkim_codes'), task.site)
    # A second look only when this store's own signer went unanswered: never a stranger's slow DNS again.
    if not signed and not signed_by(data.get('dkim_retry'), task.site):
        return ''
    from . import addresses, mime, store
    try:
        raw = store.read(mail.key, 2 * 1024 * 1024)
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning('Agent mail code not read: %s', type(exc).__name__)
        raise Unread() from exc
    if not signed:
        checked = mime.dkim_check(raw, dns_until)
        if not signed_by(checked['dkim_codes'], task.site):
            if signed_by(checked['dkim_retry'], task.site):
                raise Unread()   # its DNS still did not answer: no answer yet, asked again next poll
            return ''
        _keep_checked(mail, checked)
    # Written to her, and lately: never a genuine store mail re-sent here from someone else's login.
    sent = mime.sent_at(raw)
    # Written to her alone: never one of several (a name the sender let a stranger choose could hold an address).
    if mime.recipient_count(raw) != 1 or not mime.written_to(raw, addresses.address(mail.mailbox)) \
            or sent is None or abs(now - sent) > WINDOW:
        return ''
    return the_code(raw)


def _keep_checked(mail, checked):
    """Verified now, its DNS had failed at intake: her mailbox and her mail tareas know this sender signs."""
    from . import crypto, errands, mime
    try:
        data = crypto.unseal(mail.sealed) or {}
        for name in ('dkim', 'dkim_codes', 'dkim_thread'):
            data[name] = list(dict.fromkeys([*(data.get(name) or []), *checked[name]]))
        data['dkim_retry'] = checked['dkim_retry']
        sealed = crypto.seal(data)
        if Mail.objects.filter(pk=mail.pk, sealed=mail.sealed).update(sealed=sealed):
            mail.sealed = sealed
            errands.now_signed(mail, mime.shown_address(data.get('from')))
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - the code is good all the same
        logger.warning('Agent mail signature not kept: %s', type(exc).__name__)


def _claim(mail, task, now) -> bool:
    return bool(Mail.objects.filter(pk=mail.pk, code_used_at__isnull=True).update(code_used_at=now, task=task))


def offer(mail, only=None, dns_until=None) -> bool:
    """A new mail: the code for her waiting task, typed by the agent. True when used. With only: that task alone."""
    from . import conf
    if not conf.configured():
        return False   # the kill switch stops codes too, not only intake
    now = timezone.now()
    task, code = None, ''
    for waiting in ([only] if only is not None else _waiting(mail.mailbox.user)):
        try:
            code = _usable(mail, waiting, now, dns_until)
        except Unread:
            if only is not None:
                raise   # recheck: looked at again next poll
            code = ''
        if code:
            task = waiting
            break
    if task is None:
        return False
    from agent_tasks import conf as agent_conf, runner, vault
    from agent_tasks.models import AgentTask
    with transaction.atomic():
        if not _claim(mail, task, now):
            return False
        vault.put_code(task, code)
        # As the person's own answer (service.give_code), from the same wait only.
        # The same checks as her own answer (agent_tasks.service._answered): on, and still within its wait.
        if not agent_conf.get('AGENT_TASKS_ENABLED') or not AgentTask.objects.filter(
                pk=task.pk, state='needs_person', reason='otp', steps=task.steps, wait_until__gt=now).update(
                state='working', reason='', wait_until=None, updated_at=now):
            transaction.set_rollback(True)
            return False
        transaction.on_commit(lambda: runner.kick(task.pk))
    return True


RECHECK_SECONDS = 15   # then the poll gets on with the new mail


def recheck() -> int:
    """A code that came while its task was still working, before it asked: offer() then found nothing waiting.
    Each poll looks once more at recent mails for every task now waiting on a code (also one whose read failed when
    it came): once each per wait, after a definite answer."""
    from django.core.cache import cache
    from agent_tasks.models import AgentTask
    from .models import Mailbox
    import time
    now = timezone.now()
    until = time.monotonic() + RECHECK_SECONDS
    used = 0
    for task in AgentTask.objects.filter(state='needs_person', reason='otp', wait_until__gt=now,
                                         updated_at__gte=now - WINDOW).order_by('-updated_at')[:50]:
        for mail in Mail.objects.filter(
                mailbox__user_id=task.user_id, mailbox__status=Mailbox.Status.ACTIVE, code_used_at__isnull=True,
                sent=False,   # Confío IA's own sent copies never hold a store's code: they must not crowd it out
                received_at__gte=max(task.created_at, now - WINDOW),
        ).select_related('mailbox__user').order_by('-received_at')[:3]:
            if time.monotonic() > until:
                return used
            seen = f'agent-mail:recheck:{task.pk}:{task.steps}:{mail.pk}'
            if cache.get(seen):
                continue   # looked at once for this wait already
            try:
                # This task alone: never the code another task (same store, also waiting) asked for.
                taken = offer(mail, only=task, dns_until=until)
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - not answered: looked at again next poll
                logger.warning('Agent mail code recheck failed: %s', type(exc).__name__)
                continue
            cache.set(seen, 1, int(WINDOW.total_seconds()))
            if taken:
                used += 1
                break
    return used


def take(task) -> str:
    """Before asking her (operate: the store asks for a code): one that already arrived for this task, or ''."""
    try:
        from . import conf
        from .models import Mailbox
        if not conf.configured():
            return ''
        box = Mailbox.objects.filter(user_id=task.user_id, status=Mailbox.Status.ACTIVE).first()
        if box is None:
            return ''
        now = timezone.now()
        for mail in Mail.objects.filter(mailbox=box, code_used_at__isnull=True, sent=False,
                                        received_at__gte=now - WINDOW).order_by('-received_at')[:5]:
            try:
                code = _usable(mail, task, now)
            except Unread:
                continue
            if code and _claim(mail, task, now):
                return code
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - she is asked, as before
        logger.warning('Agent mail code lookup failed: %s', type(exc).__name__)
    return ''
