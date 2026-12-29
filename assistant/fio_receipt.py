"""Only numeric facts from the already owner-scoped ramp record."""
import re
from decimal import Decimal, InvalidOperation
from django.core.cache import cache


def conversion(meta, receipt):
    """Read a single settled price, fail soft if unavailable. No new quote or transfer."""
    try:
        from ramps.vexpay_client import VexPayClient
        payment = meta['provider_payload_latest']
        cid = meta['vexpay']['onward']['conversionId']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', cid) or not payment.get('paymentId'):
            return
        key = 'fio:conversion:v1:' + cid
        data = cache.get(key)
        if data is None:
            client = VexPayClient(timeout=2)
            if not client.is_configured:
                return
            raw = client._request('GET', '/v1/conversions/' + cid)
            data = {k: raw[k] for k in ('id', 'paymentId', 'sourceCurrency', 'sourceAmountVes',
                                        'targetAmountUsdt', 'marketRate', 'rate', 'spreadPercent')}
        if (data['id'] != cid or data['paymentId'] != payment['paymentId'] or data['sourceCurrency'] != 'VES'
                or Decimal(str(data['sourceAmountVes'])) != Decimal(receipt['para_cambio_Bs'])
                or Decimal(str(data['targetAmountUsdt'])) != Decimal(receipt['convertido_USDT_antes_del_envío'])):
            return
        rates = {k: str(data[k]) for k in ('marketRate', 'rate', 'spreadPercent')}
        if all(re.fullmatch(r'[0-9]{1,12}(?:[.][0-9]{1,12})?', v) for v in rates.values()):
            receipt.update(tasa_mercado_Bs=rates['marketRate'], tasa_aplicada_Bs=rates['rate'],
                           margen_cambio_porcentaje=rates['spreadPercent'])
            cache.set(key, data, 86400)
    except Exception:
        # The already verified receipt must remain available during a provider outage.
        return


def breakdown(row):
    meta = row.metadata or {}
    try:
        section = meta['vexpay']
        payout = section['onward']
        payment = meta['provider_payload_latest']

        def number(raw):
            n = Decimal(str(raw))
            if not n.is_finite() or not 0 <= n < 10**15 or not -30 <= n.as_tuple().exponent <= 15:
                raise ValueError
            return n

        wallet = number(meta['bsc_arrival_amount'])
        sent = number(payout['amountUsdt'])
        fee = number(payout['feeUsdt'])
        net = number(payment['netVes'])
        credit = number(row.final_amount)
        if not sent or not wallet or not net:
            return {}
        result = {
            'recibido_Bs': number(payment['vesAmount']),
            'costo_ingreso_Bs': number(payment['feeVes']),
            'para_cambio_Bs': net,
            'convertido_USDT_antes_del_envío': sent + fee,
            'costo_envío_USDT': fee,
            'envío_reportado_USDT': sent,
            'recibido_en_red_USDT': wallet,
            'abono_real_cUSD': credit,
        }
        if sent != wallet:
            result['envío_menos_llegada_USDT_causa_sin_confirmar'] = sent - wallet
        if wallet >= credit:
            result['diferencia_al_convertir_a_cUSD'] = wallet - credit
        if section.get('estimated_net') is not None:
            estimate = number(section['estimated_net'])
            result['estimación_inicial_cUSD'] = estimate
            result['abono_menos_estimación_cUSD'] = credit - estimate
        return {k: format(v, 'f') for k, v in result.items()}
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return {}
