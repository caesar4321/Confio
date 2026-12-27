"""Local merchant checkout options from actual WhatsApp replies, never model output."""
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import service
from .models import WhatsAppDraft, WhatsAppErrand, WhatsAppInbox

QUESTION = ('¿Aceptan transferencia SPEI? Si es así, ¿me comparten la CLABE? '
            'Si no, ¿tienen enlace de pago o aceptan efectivo al recibir o en el local?')
REQUEST = '¿Podrían compartir la CLABE de 18 dígitos para SPEI en lugar del número de tarjeta?'
LONG = re.compile(r'(?<!\d)\d(?:[ .-]?\d){15,18}(?![ .-]?\d)')
URL = re.compile(r'https?://[^\s<>"]+', re.I)
ROUTES = {
    'Mercado Pago': re.compile(r'https://(?:mpago\.la/[A-Za-z0-9_-]{4,100}|'
                               r'(?:www\.)?mercadopago\.com\.mx/(?:checkout/v1/redirect\?pref_id=[\w-]+|'
                               r'link/[\w-]+)|link\.mercadopago\.com\.mx/[\w-]+)', re.ASCII),
    'Clip': re.compile(r'https://(?:pago\.clip\.mx|pago\.payclip\.com|qr\.payclip\.com)/'
                       r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}'),
}


def country(number):
    from users.country_codes import COUNTRY_CODES
    phone = '+' + (number or '')
    matches = [(len(prefix), iso) for _, prefix, iso in COUNTRY_CODES if phone.startswith(prefix)]
    if not matches:
        return ''
    size = max(matches)[0]
    codes = {iso for n, iso in matches if n == size}
    return next(iter(codes)) if len(codes) == 1 else ''


def supported(number):
    from assistant.pay_rails import RAILS
    iso = country(number)
    return any(r.country == iso and r.way for r in RAILS)


def available(iso, viewer, belt=None):
    from assistant import pay_rails
    return [r.key for r in pay_rails.RAILS if r.country == iso and r.way
            and pay_rails.state(r, viewer, belt) in ('on', 'screen')]


def current(user, target):
    from types import SimpleNamespace
    from users.models import Account
    account = Account.objects.filter(user=user, account_type='personal', account_index=0,
                                     deleted_at__isnull=True).first()
    if not account:
        return []
    viewer = SimpleNamespace(user=user, account=account, account_type='personal',
                             request_meta={'HTTP_X_CONFIO_VERSION': target.get('build', '')})
    live = available(country(target['phone']), viewer)
    return [key for key in target.get('rails', []) if key in live]


def question(keys, brazil=False):
    from assistant.pay_rails import BY_KEY
    if keys == ['spei']:
        return QUESTION
    if brazil:
        labels = {'pix_key': 'chave Pix', 'pix_code': 'QR ou Pix copia e cola'}
        methods = ' ou '.join(labels.get(k, BY_KEY[k].name) for k in keys)
        return f'Aceitam {methods}? Podem enviar os dados para pagamento? Se não, aceitam dinheiro ou link de pagamento?'
    labels = {'ar_cvu': 'CBU o CVU', 'pagomovil': 'Pago Móvil'}
    methods = ' o '.join(labels.get(k, BY_KEY[k].name) for k in keys)
    return f'¿Aceptan {methods}? ¿Me pasan los datos de cobro? Si no, ¿aceptan efectivo o enlace de pago?'


def opener(text, targets, said, limit, belt=None):
    countries = {country(t['phone']) for t in targets}
    if len(countries) != 1 or not belt:
        return text
    iso = countries.pop()
    keys = available(iso, belt.viewer, belt)
    if not keys:
        return text
    # Never silently truncate the approved request or override a preference.
    if re.search(r'\b(?:no pregunt\w*|no pid\w*|sin preguntar|solo (?:precio|efectivo|cotiza\w*)|'
                 r'não pergunte\w*|não peça|só o preço|apenas|no menciones|no hables|no solicites|no quiero que|únicamente|solamente)\b',
                 ' '.join(said), re.I) or re.search(r'\b(?:spei|clabe|pix|cbu|cvu|bre-b|qr|pago móvil)\b', text, re.I):
        return text
    full = text + ' ' + question(keys, iso == 'BR')
    if len(full) > limit:
        return text
    for target in targets:
        target['rails'] = keys
        target['build'] = str((getattr(belt.viewer, 'request_meta', {}) or {}).get('HTTP_X_CONFIO_VERSION', ''))[:30]
    return full


def scrub(text):
    return LONG.sub('[dato bancario]', URL.sub('[enlace]', text or ''))


def inspect(messages):
    from payment_accounts.local_money import clabe_valid
    links, keys = {}, set()
    card = cash = False
    for text in messages:
        for match in URL.finditer(text):
            url = match.group().rstrip('.,!;)')
            for provider, pattern in ROUTES.items():
                if pattern.fullmatch(url):
                    links[url] = provider
        plain = URL.sub('', text)
        for match in LONG.finditer(plain):
            digits = re.sub(r'\D', '', match.group())
            if len(digits) == 16:
                card = True
            elif clabe_valid(digits) and re.search(r'\bclabe\b', plain, re.I):
                keys.add(digits)
        if re.search(r'\b(?:efectivo|contra ?entrega|cash|dinheiro|na entrega)\b', plain, re.I):
            cash = not re.search(r'\b(?:no|sin|excepto|nunca|não|sem)\b.{0,36}\b(?:efectivo|contra ?entrega|cash|dinheiro|na entrega)\b', plain, re.I)
    # Never choose between conflicting destinations or open a merchant link automatically.
    url = next(iter(links)) if len(links) == 1 else ''
    return dict(url=url, provider=links.get(url, ''), cash=cash, card=card,
                clabe=next(iter(keys)) if len(keys) == 1 else '')


def actions(errand, targets):
    if errand.kind != 'quote':
        return []
    return [dict(type='whatsapp_checkout', target=f"{errand.pk}:{t['seen']}", label=t.get('name') or '+' + t['phone'])
            for t in targets if supported(t.get('phone')) and t.get('jid') and t.get('seen')
            and t.get('state') in ('offer', 'owner', 'stuck')]


def review(user, token, *, lock=False):
    from . import errands
    if not re.fullmatch(r'[1-9]\d{0,17}:[1-9]\d{0,17}', token or ''):
        raise service.LinkRefused('not_found')
    pk, seen = map(int, token.split(':'))
    link = service._linked_of(user)
    rows = WhatsAppErrand.objects.filter(pk=pk, link=link, grant=link.grant, kind='quote',
                                         created_at__gte=timezone.now()-timedelta(hours=24))
    job = (rows.select_for_update() if lock else rows).first()
    if not job or job.reason in ('gone', 'replaced'):
        raise service.LinkRefused('not_found')
    fields = errands._fields(job)
    target = next((t for t in fields.get('targets', []) if t.get('seen') == seen and actions(job, [t])), None)
    if not target or errands._newest_from_them(job, target['jid']) != seen:
        raise service.LinkRefused('not_found')
    messages = WhatsAppInbox.objects.filter(link=link, from_me=False, created_at__gte=job.created_at,
        chat_key=service._chat_key(link, target['jid'])).order_by('-created_at', '-pk')[:20]
    data = inspect(reversed([(service._unseal(row.sealed, {}) or {}).get('text') or '' for row in messages]))
    live = current(user, target)
    if 'spei' not in live:
        data.update(card=False, clabe='')
    data['request'] = question(live, country(target['phone']) == 'BR') if live else ''
    return job, fields, target, dict(data, merchant=errands._who(target), summary=scrub(target.get('summary')))


@transaction.atomic
def draft(user, token, mode, body):
    from . import chat, errands
    job, fields, target, data = review(user, token, lock=True)
    if target.get('mx_draft'):
        raise service.LinkRefused('not_found')
    if mode == 'details' and data['request'] and not data['clabe']:
        text = REQUEST if data['card'] else data['request']
    elif mode in ('order', 'reserve') and data['cash']:
        detail = ' '.join((body or '').split())
        if not detail or len(detail) > 360 or URL.search(detail) or LONG.search(detail) or errands._secret(detail):
            raise service.LinkRefused('body')
        intent = 'hacer este pedido' if mode == 'order' else 'hacer esta reserva'
        text = f'Hola, quisiera {intent}: {detail}. Pagaría en efectivo. ¿Me confirman el total y la disponibilidad?'
        if country(target['phone']) == 'BR':
            intent = 'um pedido' if mode == 'order' else 'uma reserva'
            text = f'Olá, gostaria de fazer {intent}: {detail}. Pagaria em dinheiro. Podem confirmar o total e a disponibilidade?'
    else:
        raise service.LinkRefused('body')
    # A normal composer replaces existing drafts. Never do that from an offer.
    if WhatsAppDraft.objects.select_for_update().filter(link=job.link, errand__isnull=True,
            status=WhatsAppDraft.Status.DRAFT, expires_at__gt=timezone.now()).exists():
        raise service.LinkRefused('draft_pending', 'Ya tienes un borrador en WhatsApp. Revísalo primero.')
    result = chat.prepare(user, text, phone='+' + target['phone'])
    target['mx_draft'] = True
    job.sealed = service._seal(fields)
    job.save(update_fields=['sealed'])
    return result
