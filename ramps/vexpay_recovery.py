"""Receipt-driven recovery. Chat can only propose. Only the authenticated
owner can authorize a claim, and only VEXPay can establish receipt."""
import re
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import ve_pagomovil as ve, vexpay as vx
from .models import RampTransaction
from .ve_pagomovil import VePagoMovilError as Refused
from .vexpay_client import VexPayError

NOT_FOUND = 'No pude vincular ese comprobante a una recarga cancelada o vencida. No pagues de nuevo.'
DUPLICATE = 'Esta referencia ya está en revisión o fue procesada. No vuelvas a pagar.'
CARACAS = ZoneInfo('America/Caracas')
FIELDS = ('reference', 'date', 'ves', 'bank', 'receiver')
SPEC = {
    'type': 'function', 'name': 'match_pago_movil_receipt', 'strict': True,
    'description': ('Para una recarga de Confío pagada y no acreditada por Pago Móvil venezolano, '
                    'lee el comprobante de pago exitoso adjunto. Solo coteja datos, no mueve dinero. '
                    'reference completa como texto con ceros, date YYYY-MM-DD, ves monto enviado sin '
                    'comisión ni separador de miles, decimal con punto, bank código de banco emisor '
                    'de 4 dígitos, receiver teléfono móvil destino sin espacios con prefijo 0 o 58. '
                    'Usa solo la última foto. Nunca inventes ni completes datos ocultos. '
                    'Si falta un dato pide el comprobante completo, nunca claves. Códigos: '
                    + ', '.join(f'{k} {v}' for k, v in ve.BANKS)),
    'parameters': {'type': 'object', 'properties': {f: {'type': 'string'} for f in FIELDS},
                   'required': list(FIELDS), 'additionalProperties': False},
}


def sources(user, account):
    return RampTransaction.objects.filter(
        actor_user=user, actor_business__isnull=True, country_code='VE', actor_address__iexact=account.bsc_address,
        provider='vexpay', direction='on_ramp', destination='cusd_plus', status='FAILED',
        status_detail__in=('expired_unpaid', 'cancelled_by_user'), metadata__vexpay__method='pago_movil',
        updated_at__gte=timezone.now() - timedelta(days=11))


def offered(belt):
    v = belt.viewer
    return (belt.can_navigate and not belt.waiting_for_team and v.account_type == 'personal'
            and v.request_meta.get('HTTP_X_CONFIO_VE_RECOVERY') == '1'
            and bool(getattr(belt, 'photo_now', False)) and bool(v.account.bsc_address)
            and ve.enabled(ve.TOPUP) and sources(v.user, v.account).exists())


def match(user, account, data, *, lock=False):
    if (account.user_id != user.pk or account.account_type != 'personal' or not account.bsc_address
            or not all(isinstance(data.get(k), str) for k in FIELDS)
            or not re.fullmatch('[0-9]{6,32}', data['reference'])
            or not re.fullmatch('[0-9]{1,10}(?:[.][0-9]{1,2})?', data['ves'])
            or Decimal(data['ves']) <= 0 or not re.fullmatch('[0-9]{4}', data['bank'])
            or not re.fullmatch('[0-9]{11,12}', data['receiver'])
            or not data['date'] or vx.parse_payment_date(data['date']) != data['date']):
        raise Refused(NOT_FOUND)
    rows = sources(user, account).order_by('-pk')
    if lock:
        rows = rows.select_for_update()
    matches = []
    for row in rows:
        s = vx._section(row)
        payer = s.get('payer') or {}
        dest = s.get('receiving_account') or {}
        if (s.get('attempt') or s.get('reference') or row.provider_order_id or s.get('payment_id')
                or s.get('accepted_payment_id') or row.completed_at or row.final_amount is not None
                or s.get('phase') != 'created' or not dest.get('phone') or not dest.get('identification')
                or not payer.get('phone') or not payer.get('cedula')
                or str(payer.get('bank_code')).zfill(4) != data['bank']
                or ve.normalize_phone(dest['phone']) != ve.normalize_phone(data['receiver'])
                or not row.created_at.astimezone(CARACAS).date().isoformat() <= data['date']
                <= row.updated_at.astimezone(CARACAS).date().isoformat()):
            continue
        if matches and any(s[k] != vx._section(matches[0])[k] for k in ('payer', 'receiving_account')):
            raise Refused(NOT_FOUND)
        matches.append(row)
    if not matches:
        raise Refused(NOT_FOUND)
    return matches


def propose(belt, args):
    if (not isinstance(args, dict) or not offered(belt) or belt.result.declined
            or getattr(belt.result, 've_receipt', None)):
        return {'_denied': True, 'error': NOT_FOUND}
    try:
        rows = match(belt.viewer.user, belt.viewer.account, args)
        if vx.active_order(belt.viewer.user):
            return {'error': 'Hay una recarga en curso. Consulta get_topup_status. No pagues otra vez.'}
        check_duplicate(args['reference'], args['date'])
    except Refused as exc:
        return {'error': str(exc)}
    belt.result.ve_receipt = {**{k: args[k] for k in FIELDS}, 'sources': [r.pk for r in rows]}
    return {'ok': True, 'estado': 'Comprobante identificado. Falta autorización. No pagues de nuevo.'}


def check_duplicate(reference, day, exclude=None):
    # Bank notifications may use another prefix for the same movement.
    # Serialize with all Pago Móvil submissions, not just chat recoveries.
    prior = RampTransaction.objects.filter(
        provider='vexpay', direction='on_ramp', metadata__vexpay__date_movement=day,
        metadata__vexpay__reference__endswith=reference[-6:]).exclude(pk=exclude)
    for r in prior:
        s = vx._section(r)
        if (r.status != 'FAILED' and not vx.can_confirm(r)) or s.get('accepted_payment_id') or r.provider_order_id:
            raise Refused(DUPLICATE)


def recover(user, account, message_id):
    from inbox.models import SupportMessage
    from security.face_step_up import (missing_face_step_up, claim_on_ramp_check,
                                       FACE_STEP_UP_MESSAGE, FACE_STEP_UP_NEXT_STEP)
    from . import vexpay_topup as topup
    if (not re.fullmatch('[0-9]{1,18}', message_id) or not ve.enabled(ve.TOPUP)
            or ve.topup_adapter() is not topup):
        raise Refused(NOT_FOUND)
    msg = SupportMessage.objects.filter(
        pk=int(message_id), conversation__user=user, conversation__account=account,
        conversation__business__isnull=True, sender_type='AGENT', metadata__ai=True,
        created_at__gte=timezone.now()-timedelta(hours=24)).first()
    data = (msg.metadata or {}).get('ve_receipt') if msg else None
    if (not data or not any(a.get('type') == 've_recovery' for a in msg.metadata.get('actions', []))):
        raise Refused(NOT_FOUND)

    def existing():
        return RampTransaction.objects.filter(actor_user=user, provider='vexpay', direction='on_ramp',
            metadata__vexpay__recovery_message=msg.pk).first()
    previous = existing()
    if previous:
        return previous
    match(user, account, data)
    step = missing_face_step_up(user, 'on_ramp')
    if step:
        raise Refused(step, FACE_STEP_UP_NEXT_STEP)
    if not cache.add(f've-recover:{user.pk}', 1, 10):
        raise Refused('Espera unos segundos mientras reviso tu pago.')
    client = topup._client()
    try:
        terms = vx.fee_terms(client)
        if not terms.get('payout_available') or not any(
                m.get('method') == 'pago_movil' and m.get('available')
                for m in client.payment_methods().get('methods', [])):
            raise Refused(topup.UNAVAILABLE)
        dest = client.receiving_account()
        amount = vx.verify_usd_amount({'expected_ves': data['ves']}, client)
        if not amount.is_finite() or amount <= 0:
            raise Refused(NOT_FOUND)
        vx.check_provider_minimums(amount, terms)
    except VexPayError as exc:
        raise Refused(topup.GENERIC_ERROR) from exc
    with transaction.atomic():
        vx._lock_reservations()
        previous = existing()
        if previous:
            return previous
        rows = match(user, account, data, lock=True)
        s = vx._section(rows[0])
        original = s['receiving_account']
        if ([r.pk for r in rows] != data['sources'] or not dest.get('configured')
                or not dest.get('bankCode') or str(dest['bankCode']) != str(original['bank_code'])
                or dest.get('identification') != original['identification']
                or ve.normalize_phone(dest['phone']) != ve.normalize_phone(original['phone'])):
            raise Refused(NOT_FOUND)
        if vx.active_order(user):
            raise Refused('Ya hay una recarga en curso. Revisa su estado y no pagues de nuevo.')
        check_duplicate(data['reference'], data['date'])
        ramp = vx.reserve_on_ramp(user=user, account=account, usd_amount=amount, method='pago_movil',
                                  payer=s['payer'], terms=terms)
        if not claim_on_ramp_check(user, consumed_by=f'ramp:on_ramp:{ramp.internal_id}')[0]:
            raise Refused(FACE_STEP_UP_MESSAGE, FACE_STEP_UP_NEXT_STEP)
        vx._update(ramp.pk, phase='created', expected_ves=data['ves'], receiving_account=original,
                   recovery_sources=data['sources'], recovery_message=msg.pk)
        ramp = vx._claim(ramp, 'pago_movil', reference=data['reference'], date_movement=data['date'])
    # Never put a provider write inside the transaction that records its key.
    try:
        return vx.submit_verification(ramp, client, amount)
    except Refused as exc:
        ramp.refresh_from_db()
        if ramp.status == 'FAILED':
            raise Refused('El banco no confirmó los datos. Conserva tu comprobante y no pagues de nuevo.') from exc
        return ramp


def notify_credit(pk):
    from assistant.service import post_system_note
    row = RampTransaction.objects.select_related('actor_user').filter(
        pk=pk, status='COMPLETED', final_amount__gt=0, conversion_id__isnull=False).first()
    if row and vx._section(row).get('recovery_message'):
        post_system_note(row.actor_user, 'Ya se acreditó tu recarga por Pago Móvil. '
                         'Puedes ver el monto en tu historial.', f've-recovery-credit:{pk}')
