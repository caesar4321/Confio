"""Context for the owner's conversation only. No payment or messaging authority."""
import logging
import re
from datetime import date, timedelta

from django.utils import timezone

log = logging.getLogger(__name__)


def credited(row):
    return row.status == 'COMPLETED' and (row.provider != 'vexpay' or
        (row.final_amount is not None and not (row.status_detail or '').startswith('needs_review')))


def deposit_stage(row, item):
    if row.provider != 'vexpay' or row.direction != 'on_ramp' or row.status == 'FAILED':
        return
    detail = row.status_detail or ''
    if detail.startswith('needs_review'):
        stage = 'En revisión. No confirmar abono ni devolución.'
    elif credited(row):
        stage = 'Abono confirmado en tu saldo de Confío.'
        from .fio_receipt import breakdown
        detail_rows = breakdown(row)
        if detail_rows:
            item['desglose'] = detail_rows
            item['que_hacer'] = ('Distingue estimación y abono real. Explica el cambio, envío y abono '
                                 'por separado. Nunca atribuyas diferencias sin identificar a una comisión.')
    elif row.status == 'COMPLETED':
        stage = ('Transferencia recibida en la red. Falta confirmar el abono a tu saldo.'
                 if (row.metadata or {}).get('bsc_arrival_tx_hash') else
                 'VEXPay completó el envío de USDT. Falta confirmar el abono a tu saldo.')
    elif row.status == 'PROCESSING':
        stage = {
            'bank_confirming': 'Esperando confirmación del banco. Aún no consta el pago.',
            'onward_pending': 'Pago recibido. Pendiente de conversión a USDT.',
            'onward_converting': 'Pago recibido. Conversión a USDT en curso.',
            'onward_waiting_release': 'Pago recibido. Esperando liberación del envío de USDT.',
            'onward_sending': 'Pago recibido. Envío de USDT en curso, aún sin abono confirmado.',
        }.get(detail)
    else:
        return
    if stage:
        item['etapa'] = stage
        if not credited(row):
            item['estado'] = 'en revisión' if detail.startswith('needs_review') else 'en proceso'
            item.pop('completada', None)
            item.pop('llego_usd', None)
            item['que_hacer'] = 'Explica la etapa exacta. No repetir el pago. Conserva el comprobante. No prometas plazos.'


DRIVING = re.compile(r'\b(?:conduzco|conduciendo|conducir|conduces|manejando|al volante|android auto|carplay|dirigindo|driving|while i drive)\b', re.I)
NEWS = re.compile(r'qu[eé] hay de nuevo|qu[eé] me perd[ií]|hace (?:mucho|meses).*entr|qu[eé] trae|what did i miss|faz tempo.*entr|actualizaci[oó]n|actualizaciones|novedades.*(?:app|conf[ií]o)|qu[eé] (?:ha )?cambi[oó]|atualizaç|what.s new|app updates?', re.I)


def context(viewer, question):
    note = ''
    if re.search(r'gan(?:ar|o|ó) (?:dinero|plata)|hacer (?:dinero|plata)|ganhar dinheiro|make money|earn money', question, re.I):
        note += ('\nSi busca ingresos sin especificar, pregunta si quiere trabajo, vender algo, '
                 'invertir o saber de invitaciones. No presupongas una ni sugieras trading. '
                 'Si ya lo aclaró, responde solo a ese objetivo. No prometas ganancias ni bonos.')
    if re.search(r'diseñ|design|afiche|flyer|logo\b|exportador|propuesta|estrategia|plan de negocio|programar|crear una web', question, re.I):
        note += ('\nPara trabajo creativo, técnico o de estrategia entrega ahora un primer resultado '
                 'utilizable con supuestos explícitos: texto del anuncio y composición, código de ejemplo '
                 'o propuesta con primer paso verificable. Si faltan datos, usa marcadores y haz una sola '
                 'pregunta al final. No inventes adjuntos, cifras ni acciones externas.')
    if DRIVING.search(question):
        note += ('\nSeguridad vial: primero pide estacionar en un lugar seguro antes de mirar o tocar el teléfono. '
                 'Nunca indiques acciones durante la conducción. No diagnostiques con certeza a distancia.')
    if not NEWS.search(question) or viewer.account_type != 'personal':
        return note
    note += ('\nSi pregunta por novedades de Confío, resume solo cambios conocidos y para qué sirven. '
             'No inventes un historial de versiones. Propón una sola tarea que pueda probar.')
    try:
        from users.activity_tracking import ACTIVITY_DAY_TZ
        from users.models_analytics import UserActivityDay
        today = timezone.localdate(timezone=ACTIVITY_DAY_TZ)
        previous = UserActivityDay.objects.filter(user_id=viewer.user.pk, day__lt=today).order_by(
            '-day').values_list('day', flat=True).first()
        if previous and today - previous >= timedelta(days=30):
            # Activity history is partial. Do not infer absence or claim a precise last visit.
            changes = [(date(2026, 11, 21), 'buscar en la web desde el chat'),
                       (date(2026, 11, 23), 'vincular WhatsApp para recibir avisos'),
                       (date(2026, 11, 25), 'Fío como asistente principal en el inicio')]
            new = [label for launched, label in changes if previous < launched <= today]
            if new:
                note += ' Prioriza estas mejoras posteriores a la actividad registrada: ' + ', '.join(new) + '.'
            if previous < date(2026, 12, 29) <= today and (viewer.request_meta or {}).get('HTTP_X_FIO_PROJECTS') == '1':
                note += ' Destaca también Caja para registrar gastos y generar Excel desde el chat.'
    except Exception:
        log.warning('Fío update history unavailable', exc_info=True)
    return note


def ledger_funnel(people, since, now):
    """Per-person ordered steps. The cohort includes inquiries before tracking shipped."""
    from users.models_analytics import FunnelEvent
    from .models import AssistantTurn
    inquiries = AssistantTurn.objects.filter(
        created_at__range=(since, now), conversation__account__account_type='personal',
        user_message__body__iregex=r'\y(contabilidad|contabilidade|bookkeeping|libro de caja|livro caixa)\y'
    ).order_by('created_at').values_list('user_id', 'created_at')
    asked = {}
    for uid, stamp in inquiries:
        if uid in people:
            asked.setdefault(uid, stamp)
    stages = ('created', 'entry', 'xlsx', 'received')
    reached = {key: set() for key in stages}
    events = FunnelEvent.objects.filter(event_name='fio_ledger_progress', created_at__range=(since, now),
        source_type='project').order_by('created_at', 'pk').values_list('user_id', 'created_at', 'properties')
    progress = {}
    for uid, stamp, props in events:
        if uid not in asked or stamp < asked[uid] or not isinstance(props, dict):
            continue
        key = (uid, str(props.get('book')))
        index = progress.get(key, 0)
        if index < len(stages) and stages[index] == props.get('stage'):
            reached[stages[index]].add(uid)
            progress[key] = index + 1
    return [len(asked)] + [len(reached[s]) for s in stages]


def driving_warning(reply, lang):
    if not reply or re.search(r'estaciona|estacione|park safely|safely parked', reply[:125], re.I):
        return reply
    return {
        'pt': 'Estacione em um lugar seguro antes de mexer no celular.',
        'en': 'Park safely before checking your phone.',
    }.get(lang, 'Estaciona en un lugar seguro antes de mirar o usar el teléfono.') + '\n\n' + reply
