"""User-confirmed notebooks. No payment authority, public URLs or model writes."""
import base64
import csv
import io
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from graphql import GraphQLError

from .models import FioProject, FioWork


def clean(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError
    return value.strip()


def safe(value):
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value


def rows(book, pt):
    ledger = book.kind == 'ledger'
    headers = ['Data', 'Descrição'] if pt else ['Fecha', 'Concepto']
    if ledger:
        headers += ['Entrada', 'Saída' if pt else 'Salida']
    yield headers
    for x in book.entries:
        row = [x['date'], safe(x['note'])]
        if ledger:
            amount = Decimal(x['amount'])
            row += [max(amount, 0), max(-amount, 0)]
        yield row


def render(book, fmt, pt):
    out = io.BytesIO()
    table = list(rows(book, pt))
    ledger = book.kind == 'ledger'
    title = safe(book.title) + '   ' + book.currency
    totals = [sum(r[i] for r in table[1:]) for i in (2, 3)] if ledger else []
    if fmt == 'xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook()
        sheet = wb.active
        sheet.title = 'Fío'
        sheet.freeze_panes = 'A3'
        sheet.append([title])
        for row in table:
            sheet.append(row)
        for key, width in zip('ABCD', [16, 60, 18, 18]):
            sheet.column_dimensions[key].width = width
        for cell in sheet[2]:
            cell.fill = PatternFill('solid', fgColor='065F50')
            cell.font = Font(color='FFFFFF', bold=True)
        if ledger:
            sheet['F2'], sheet['G2'] = 'Total', book.currency
            for i, (label, formula) in enumerate(zip([*table[0][2:], 'Saldo'], ['=SUM(C3:C10002)', '=SUM(D3:D10002)', '=G3-G4']), 3):
                sheet[f'F{i}'], sheet[f'G{i}'] = label, formula
        wb.save(out)
    elif fmt == 'csv':
        text = io.StringIO()
        if ledger:
            table[0][2:] = [h+' '+book.currency for h in table[0][2:]]
        csv.writer(text, delimiter=';').writerows(table)
        out.write(text.getvalue().encode('utf-8-sig'))
    elif fmt == 'pdf':
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.utils import simpleSplit
        pdf = Canvas(out, pagesize=(595,842))
        def start():
            pdf.setFillColorRGB(.02,.35,.29)
            pdf.setFont('Helvetica-Bold',14)
            pdf.drawString(30,800,'Fío  /  Confío')
            pdf.setFont('Helvetica',11)
            y = 776
            for line in simpleSplit(title,'Helvetica',11,525):
                pdf.drawString(30,y,line)
                y -= 16
            pdf.setFillColorRGB(.1,.16,.2)
            return y-12
        y = start()
        for row in table + ([['','Total',*totals],['','Saldo',totals[0]-totals[1]]] if ledger else []):
            lines = simpleSplit(row[1],'Helvetica',11,260 if ledger else 420)
            if y < 48 + len(lines)*14:
                pdf.showPage()
                y = start()
            pdf.drawString(30,y,row[0])
            for j,v in enumerate(row[2:]):
                pdf.drawRightString(465+95*j,y,str(v))
            for line in lines:
                pdf.drawString(115,y,line)
                y -= 14
            y -= 9
        pdf.save()
    else:
        raise ValueError
    return base64.b64encode(out.getvalue()).decode('ascii')


def summary(p):
    return dict(id=str(p.pk), title=p.title, kind=p.kind, currency=p.currency,
                entries=p.entries, reminder=str(p.remind_on or ''), version=p.updated_at.isoformat())


def validate_entry(kind,data):
    item = dict(date=date.fromisoformat(data['date']).isoformat(), note=clean(data['note'],220))
    if kind == 'ledger':
        if not re.fullmatch(r'-?[0-9]{1,12}(?:[.][0-9]{1,2})?',data['amount']) or not Decimal(data['amount']):
            raise ValueError
        item['amount'] = data['amount']
    return item


@transaction.atomic
def apply(user, account, op, data, pt=False):
    from .daily_brief import _local_now
    if not account or account.deleted_at or account.user_id != user.pk or account.account_type != 'personal' or not isinstance(data,dict):
        raise ValueError
    books = FioProject.objects.filter(account=account)
    if op == 'list':
        return [summary(p) for p in books.order_by('-updated_at')]
    from .service import lock_user
    lock_user(user)
    today = _local_now(user, timezone.now()).date()
    if op == 'start':
        # One transaction for the first line and its parent. Retry never appends again.
        key = uuid.UUID(data['nonce'])
        found = books.filter(nonce=key).first()
        if found:
            if (found.kind != data.get('kind') or found.title != clean(data['title'],80)
                    or found.currency != data.get('currency','')
                    or ('note' in data and (not found.entries or any(
                        found.entries[0].get(k) != v for k,v in validate_entry(found.kind,data).items())))):
                raise GraphQLError('FIO_REFRESH')
            return summary(found)
        new = apply(user,account,'create',data,pt)
        if 'note' not in data:
            return new
        return apply(user,account,'add',dict(data,id=new['id'],version=new['version']),pt)
    if op == 'create':
        key = uuid.UUID(data['nonce'])
        found = books.filter(nonce=key).first()
        if found:
            return summary(found)
        kind = data['kind']
        currency = data.get('currency','') if kind == 'ledger' else ''
        if (kind not in ('ledger','trip','project') or books.count() >= 20 or
                (kind == 'ledger' and not re.fullmatch('[A-Z]{3}',currency))):
            raise ValueError
        return summary(books.create(account=account,title=clean(data['title'],80),kind=kind,currency=currency,nonce=key))
    p = books.select_for_update().get(pk=int(data['id']))
    if data['version'] != p.updated_at.isoformat():
        raise GraphQLError('FIO_REFRESH')
    if op == 'delete':
        p.delete()
        return {}
    if op == 'remind':
        p.remind_on = today + timedelta(days=1) if data['enabled'] is True else None
    elif op == 'add':
        if len(p.entries) >= 500:
            raise ValueError
        item = dict(validate_entry(p.kind,data),key=uuid.uuid4().hex)
        p.entries.append(item)
    elif op == 'undo' and p.entries:
        p.entries.pop()
    elif op == 'export':
        if not p.entries and (p.kind != 'ledger' or data['format'] != 'xlsx'):
            raise ValueError
        content = render(p,data['format'],pt)
        work,_ = FioWork.objects.get_or_create(user=user, account=account, kind='document',
            dedupe='doc:'+p.nonce.hex+':'+(p.entries[-1]['key'] if p.entries else 'blank'))
        return dict(file=content,work=str(work.pk))
    else:
        raise ValueError
    p.save()
    if op == 'add':
        FioWork.objects.create(user=user,account=account,kind='ledger' if p.kind=='ledger' else 'project',
                               dedupe='entry:'+str(uuid.uuid4()))
    return summary(p)


def remind(now):
    from .daily_brief import _local_now, _quiet, _banned, _lang
    from .service import post_system_note, lock_user
    from notifications.models import NotificationType
    from notifications.utils import create_notification, send_push_notification
    due = FioProject.objects.filter(remind_on__lte=now.date()+timedelta(days=1), account__deleted_at=None,
            account__account_index=0,account__account_type="personal", account__user__is_active=True, account__user__deleted_at=None)
    for p in due.select_related('account__user'):
        user = p.account.user
        local = _local_now(user,now)
        if not 9 <= local.hour < 20 or local.date() < p.remind_on or _banned(user) or _quiet(user):
            continue
        with transaction.atomic():
            lock_user(user)
            if not due.filter(pk=p.pk,remind_on=p.remind_on).update(remind_on=None):
                continue
            pt = _lang(user)=='pt'
            text = ('Você pediu um lembrete. Abra Minhas tarefas → Projetos para continuar.' if pt else
                    'Me pediste un recordatorio. Abre Mis tareas → Proyectos para continuar.')
            _, created = post_system_note(user,text,'project-reminder:'+str(p.remind_on),extra={'fio_alert':True})
            if created:
                notice = create_notification(send_push=False,user=user,account=p.account,notification_type=NotificationType.SYSTEM,
                    title='Fío · Confío',message=text,data={'type':'fio_alert','screen':'AssistantThread','fio_event':'task'},
                    action_url='confio://messages/soporte')
                transaction.on_commit(lambda n=notice: send_push_notification(n), robust=True)
