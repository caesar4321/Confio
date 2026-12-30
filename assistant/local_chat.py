"""Parse one complete typed instruction. No model fields, guesses or history."""
import re

from payment_accounts import chat_recipient, intent_rails, local_money, payment_intents
from payment_accounts.services import PaymentAccountError
from . import confirm

_VERB = r'(?:(?:quiero|quero|please) +)?(?:env[ií]a(?:le|r)?|envie|manda(?:le|r)?|mándale|mande|paga(?:r)?|pague|transfiere|transferir|transfira|send|pay)'
_NUMBER = r'[0-9]{1,9}(?:[.,][0-9]{1,2})?'
_TO = r'(?:(?:a|al|por|para|pra|via|to|pela) +)?(?:(?:la|esta|a|essa|the) +)?'
_METHOD = {'mx_clabe': r'(?:spei +(?:a +(?:la +)?)?)?clabe', 'br_pix': r'(?:(?:chave|clave) +)?pix'}
_UNITS = {'mx_clabe': r'mxn|pesos?(?: +mexicanos?)?', 'br_pix': r'brl|reais|real|r\$'}
_EXAMPLE = {'mx_clabe': 'Envía 500 MXN a la CLABE …', 'br_pix': 'Envie R$ 50,25 para a chave Pix …'}


def parse(text, rail):
    unit = '(?:' + _UNITS[rail] + ')'
    money = rf'(?:{unit} *(?P<first>{_NUMBER})|(?P<last>{_NUMBER}) +{unit})'
    dest = _METHOD[rail] + r'(?:: *| +)(?P<key>[^ \n]+)'
    for pattern in (money + ' +' + _TO + dest, _TO + dest + r' +(?:por +)?' + money):
        match = re.fullmatch(_VERB + ' +' + pattern, text, re.I)
        if not match:
            continue
        key = match['key']
        if rail == 'br_pix' and '@' not in key:
            key = key.lower()
        if not chat_recipient.valid_key(rail, key):
            return None
        amount = (match['first'] or match['last']).replace(',', '.')
        try:
            exact = intent_rails.exact_local({'amount_local': amount}, local_money.METHODS[rail])
        except PaymentAccountError:
            return None
        return {'method_id': rail, 'amount_local': exact, 'value': key}


def reply(viewer, text, *, recent_photo=False):
    from .engine import Toolbelt, TurnResult
    if payment_intents.find_pix_codes(text):
        return None
    if not re.match(_VERB + r'\b', text, re.I):
        return None
    rail = 'mx_clabe' if re.search(r'\bclabe\b', text, re.I) else 'br_pix'
    if not re.search(r'\b(?:clabe|pix)\b', text, re.I) or not chat_recipient.enabled(rail):
        return None
    if re.search(r'\b(?:qr|copia|código)\b|(?:^| )000201', text, re.I) and not re.search(r'\bclabe\b', text, re.I):
        return None
    lang = confirm.language([text])
    if re.match(r'(?:envie|mande|transfira|quero)\b', text, re.I):
        lang = 'pt'
    result = TurnResult(reply='')
    belt = Toolbelt(viewer, result, analyses_left=0, can_navigate=True)
    if not belt.payments_ready() or not local_money.fixed_qr_build_supported(viewer.request_meta):
        return None
    request = parse(text, rail)
    if not request:
        if recent_photo:
            return None
        result.reply = {'es': 'Revisa el destino y escribe un solo monto con moneda. Ejemplo',
                        'pt': 'Confira o destino e escreva um valor com a moeda. Exemplo',
                        'en': 'Check the recipient and enter one amount with currency. Example'}[lang] + ' · ' + _EXAMPLE[rail]
        return result
    label = 'CLABE' if rail == 'mx_clabe' else 'Pix'
    key = request['value']
    amount = request['amount_local']
    if '@' in key:
        name, domain = key.split('@')
        hint = name[:1] + '···@' + domain
    else:
        hint = key[:3] + '···' + key[-4:]
    line = f"{chat_recipient.CURRENCIES[rail]} {amount} → {label} {hint}"
    question = {'es': 'Titular sin verificar. Compara el destino y el monto con los datos de quien recibe. ¿Preparo el resumen? No se enviará dinero.',
                'pt': 'Titular não verificado. Confira o destino e o valor com quem vai receber. Posso preparar o resumo? Nenhum dinheiro será enviado.',
                'en': 'Owner unverified. Check the key and amount with the recipient. Prepare a summary? No money will be sent.'}[lang]
    confirm.ask(result, 'payment', line + '\n' + question, {'local_key': True, 'request': request,
                                                            'source': 'owner_words'}, lang)
    result.reply = result.pending_action['question']
    return result
