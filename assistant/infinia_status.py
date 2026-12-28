"""Read-only local payment history for Fío. Never advance a journey here."""
import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from payment_accounts.activation import visible_accounts
from payment_accounts.activity import display_stage, progress_message
from payment_accounts.models import FinancialAccount, InfiniaJourney, LedgerEntry
from payment_accounts.payin_hold import RETURN_AFTER, returns_at
from security.face_step_up import step_up_enabled

LIMIT = 20
UNAVAILABLE = {'disponible': False, 'motivo': 'No se pudo verificar el historial de ingresos locales.'}
STATES = {
    'pending': 'Ingreso registrado, pendiente de procesamiento.',
    'started': 'Procesamiento iniciado.',
    'review': 'Ingreso en revisión.',
    'returning': 'Devolución al remitente en curso, sin confirmación final.',
    'returned': 'Devolución al remitente completada.',
    'return_failed': 'Falló la devolución. No está confirmada.',
}


def recent(viewer, since):
    owner = getattr(viewer, 'account', None)
    if (not getattr(owner, 'pk', None) or viewer.is_employee or owner.deleted_at
            or owner.account_type != viewer.account_type):
        return UNAVAILABLE.copy()
    if viewer.account_type == 'personal':
        if owner.user_id != viewer.user.pk:
            return UNAVAILABLE.copy()
    elif not (viewer.account_type == 'business' and viewer.is_business_owner
              and viewer.business_id and viewer.business_id == owner.business_id):
        return UNAVAILABLE.copy()
    try:
        return _history(owner, since, viewer.tz)
    except Exception:
        # Keep the independent Koywe lookup usable, without reporting a false zero.
        logging.getLogger(__name__).exception('Infinia history unavailable')
        return UNAVAILABLE.copy()


def _history(owner, since, tz):
    def stamp(dt):
        return timezone.localtime(dt, tz).isoformat(timespec='minutes')

    face = owner.account_type == 'personal' and step_up_enabled()
    accounts = visible_accounts(FinancialAccount.objects.filter(
        provider_profile__confio_account=owner, provider_profile__provider='infinia',
    ).exclude(ownership_structure='platform_liquidity').exclude(country='XXX'))
    # Start from the original credit, including holds before a journey exists.
    credits = LedgerEntry.objects.filter(
        Q(funded_journey__isnull=False) | Q(provider_data__operation__type__isnull=True)
        | Q(provider_data__operation__type__in=['PAYIN', 'CREDIT']),
        provider='infinia', direction='credit', amount__gt=0, occurred_at__gte=since,
        financial_account__in=accounts,
    ).select_related('financial_account', 'automatic_payin', 'funded_journey__money_flow',
                     'funded_journey__local_account', 'funded_journey__wallet_conversion')
    items = []
    for entry in credits.order_by('-occurred_at', '-pk')[:LIMIT + 1]:
        item = dict(tipo='recarga', fecha=stamp(entry.occurred_at),
                    monto=f'{entry.amount.normalize():f} {entry.asset}', via=entry.financial_account.payin_rail)
        j = getattr(entry, 'funded_journey', None)
        row = getattr(entry, 'automatic_payin', None)
        if j:
            if (j.confio_account_id != owner.pk or j.direction != 'to_wallet'
                    or j.local_account_id != entry.financial_account_id):
                continue
            item['estado'] = progress_message(j, display_stage(j))
        elif (face and row and row.status == 'awaiting_face' and row.awaiting_since
              and not row.released_at):
            item['estado'] = 'Pendiente de Confío Face. Verifica en la app si sigue disponible.'
            item['limite_confirmacion'] = stamp(returns_at(row))
        else:
            item['estado'] = STATES.get(getattr(row, 'status', None),
                                        'Ingreso local registrado, acreditación en billetera sin confirmar.')
        items.append((entry.occurred_at, item))

    withdrawals = InfiniaJourney.objects.filter(
        confio_account=owner, direction='to_bank', created_at__gte=since,
        bridge__source_tx_hash__isnull=False,
    ).exclude(bridge__source_tx_hash='').select_related('bridge', 'money_flow', 'local_account')
    for j in withdrawals.order_by('-created_at', '-pk')[:LIMIT + 1]:
        flow = j.money_flow
        items.append((j.created_at, dict(tipo='retiro', fecha=stamp(j.created_at),
            monto_origen=f'{flow.source_amount.normalize():f} {flow.source_asset}',
            estado=progress_message(j, display_stage(j)))))
    items.sort(key=lambda pair: pair[0], reverse=True)
    result = dict(disponible=True, desde=stamp(since), parcial=len(items) > LIMIT,
                  movimientos=[item for _, item in items[:LIMIT]])
    if face:
        hours = RETURN_AFTER // timedelta(hours=1)
        result['regla'] = (
            f'Solo si el ingreso se registra y queda esperando Confío Face sin confirmación durante {hours} h '
            'desde el inicio de esa espera, se inicia la devolución automática al remitente. '
            'No se cuenta desde el envío. El plazo no confirma que se haya devuelto.'
        )
    return result
