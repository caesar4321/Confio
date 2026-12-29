"""Opt-in personal chat notices. No payment initiation and no amounts on the lock screen."""
import logging
from datetime import timedelta
from zoneinfo import ZoneInfo
from django.db import transaction
from django.utils import timezone
from .models import FioPreferences

log = logging.getLogger(__name__)


def concise(viewer):
    return (getattr(viewer, 'account_type', '') == 'personal' and getattr(getattr(viewer, 'account', None), 'pk', None) and
            FioPreferences.objects.filter(account=viewer.account, terse=True).exists())


@transaction.atomic
def send(pref, tag, text):
    from .service import post_system_note
    from notifications.models import NotificationType
    from notifications.utils import create_notification, send_push_notification
    account = pref.account
    if not FioPreferences.objects.select_for_update().filter(pk=pref.pk, account_id=pref.account_id, pt=pref.pt,
            account__account_type="personal", account__account_index=0, account__deleted_at=None,
            account__user__is_active=True, account__user__deleted_at=None, transfers=pref.transfers, rates=pref.rates,
            pnl=pref.pnl, hour=pref.hour, zone=pref.zone, transfers_since=pref.transfers_since).exists():
        return False
    msg, created = post_system_note(account.user, text, tag, extra={'fio_alert': True})
    if created:
        notice = create_notification(send_push=False, user=account.user, account=account, notification_type=NotificationType.SYSTEM,
            title='Fío · Confío', message='Confira a atualização no chat.' if pref.pt else 'Hay una actualización en el chat.',
            data={'type':'fio_alert', 'screen':'AssistantThread',
                  'fio_event': 'digest' if tag.startswith('fio-digest:') else 'transfer'},
            action_url='confio://messages/soporte')
        transaction.on_commit(lambda: send_push_notification(notice), robust=True)
    return msg is not None


def digest(pref, local):
    from .daily_brief import _stock_lines, _futures_lines
    from .engine import Viewer, exchange_rate_data
    a = pref.account
    def label(es, pt):
        return pt if pref.pt else es
    lines = []
    if pref.rates:
        data = exchange_rate_data(Viewer(a.user, a, 'personal', None, False, local.tzinfo))
        if data.get('disponible'):
            lines.append(label('Cambio de referencia', 'Câmbio de referência') +
                         f" · USD 1 ≈ {data['un_dolar_son']} ({data['actualizado']})")
        else:
            lines.append(label('Cambio local no disponible.', 'Câmbio local indisponível.'))
    if pref.pnl:
        stocks = (_stock_lines(a.bsc_address) or {}) if a.bsc_address else {}
        futures = _futures_lines(a.user, a, local) or {}
        if 'cambio_24h_usd' in stocks:
            lines.append(label('Acciones · cambio 24 h', 'Ações · variação 24 h') + ' · USD ' +
                         str(stocks['cambio_24h_usd']) + (' (parcial)' if stocks.get('cambio_24h_sin_algunas') else ''))
        if 'ganancia_no_realizada_total_usd' in futures:
            lines.append(label('Futuros · sin realizar', 'Futuros · não realizado') + ' · USD ' +
                         str(futures['ganancia_no_realizada_total_usd']))
        if 'cambio_24h_usd' not in stocks and not futures:
            lines.append(label('Sin datos de posiciones disponibles.', 'Sem dados de posições disponíveis.'))
    return '\n'.join(lines)


def updates(pref, now):
    from .fio_retention import transfers, transfer_stage
    since = pref.transfers_since
    for rows, owner, stamp in transfers():
        legacy = stamp == 'completed_at'
        filters = {owner:pref.account.user_id} if legacy else {'confio_account_id':pref.account_id}
        for row in rows.filter(**filters, created_at__gte=since, updated_at__gte=now-timedelta(days=2)):
            state = transfer_stage(row)
            incoming = row.direction in ('to_wallet','on_ramp')
            if state == 'awaiting_credit' and not getattr(row, 'funding_credit_id', None):
                continue
            if state in ('aml_review','review','needs_review','manual_review'):
                state = 'review'
            if state == 'pending' and incoming:
                continue  # no evidence the sender has paid
            if state not in ('completed','failed','refunded','review','refunding'):
                if row.created_at > now-timedelta(minutes=15):
                    continue
                state = 'waiting'
            labels = {'completed':('completada','concluída'), 'failed':('fallida','falhou'),
                      'refunded':('reembolsada','reembolsada'), 'review':('en revisión','em análise'),
                      'refunding':('reembolso en curso','reembolso em andamento'),
                      'waiting':('aún sin confirmación. No repitas la operación','ainda sem confirmação. Não repita a operação')}
            subject = ('Recarga','Recarga') if incoming else ('Transferencia','Transferência')
            text = f"{subject[pref.pt]} · {str(row.internal_id)[:8]} · {labels[state][pref.pt]}."
            send(pref, f'fio-tx:{row._meta.model_name}:{row.pk}:{state}', text)


def sweep():
    from . import conf
    if not conf.get('CONFIO_ASSISTANT_ENABLED'):
        return
    now = timezone.now()
    try:
        from .projects import remind
        remind(now)
    except Exception:
        log.exception('Fío project reminder unavailable')
    for pref in FioPreferences.objects.select_related('account__user').filter(account__deleted_at__isnull=True,
            account__user__is_active=True, account__user__deleted_at__isnull=True,
            account__account_index=0, account__account_type='personal').exclude(rates=False,pnl=False,transfers=False):
        try:
            if pref.transfers and pref.transfers_since:
                updates(pref, now)
        except Exception as exc:
            log.warning('Fio transfer alerts %s skipped (%s)', pref.pk, type(exc).__name__)
        try:
            local = now.astimezone(ZoneInfo(pref.zone))
            if (pref.rates or pref.pnl) and pref.hour == local.hour and pref.last_digest != local.date():
                if send(pref, f'fio-digest:{local.date()}', digest(pref, local)):
                    FioPreferences.objects.filter(pk=pref.pk).update(last_digest=local.date())
        except Exception as exc:
            log.warning('Fio alert %s skipped (%s)', pref.pk, type(exc).__name__)
