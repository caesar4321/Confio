"""User-confirmed notebooks. No payment authority, public URLs or model writes."""
import base64
import csv
import io
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.core import signing
from django.db import transaction
from users.funnel import emit_event
from django.utils import timezone
from graphql import GraphQLError

from . import ledger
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
    from .project_reports import Report, document, spreadsheet
    report = Report(book, table, pt)
    if fmt == 'xlsx':
        spreadsheet(out, report)
    elif fmt == 'csv':
        table = [report.header, *report.rows]
        text = io.StringIO()
        if ledger:
            table[0][2:4] = [h+' '+book.currency for h in table[0][2:4]]
        if ledger and report.enriched:
            from .ledger import audit_rows
            table = list(audit_rows(report))
        csv.writer(text, delimiter=';').writerows(table)
        out.write(text.getvalue().encode('utf-8-sig'))
    elif fmt == 'pdf':
        document(out, report)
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
        if item['date'] < '1900-01-01' or ('pending' in data and type(data['pending']) is not bool):
            raise ValueError
        item['amount'] = data['amount']
        item.update(ledger.metadata(data))
    return item


def _progress(user, book, stage):
    if book.kind == 'ledger':
        emit_event('fio_ledger_progress', user=user, source_type='project',
                   properties={'stage': stage, 'book': book.pk})


@transaction.atomic
def apply(user, account, op, data, pt=False):
    from .daily_brief import _local_now
    if not account or account.deleted_at or account.user_id != user.pk or account.account_type != 'personal' or not isinstance(data,dict):
        raise ValueError
    books = FioProject.objects.filter(account=account)
    if op == 'received':
        uid, aid, bid = signing.loads(data['receipt'], salt='fio.xlsx', max_age=900)
        if (uid, aid) != (user.pk, account.pk):
            raise ValueError
        _progress(user, books.get(pk=bid, kind='ledger'), 'received')
        return {}
    if op == 'list':
        return [summary(p) for p in books.order_by('-updated_at')]
    from .service import lock_user
    lock_user(user)
    today = _local_now(user, timezone.now()).date()
    if op == 'xml':
        try:
            if len(data['file']) > 700000:
                raise ValueError
            row = ledger.invoice(base64.b64decode(data['file'],validate=True))
            item = validate_entry('ledger',row)
        except Exception:
            raise GraphQLError('FIO_XML') from None
        draft = dict(item,kind='ledger',title='Caixa' if pt else 'Caja',currency=row['currency'])
        if data.get('id'):
            book = books.get(pk=int(data['id']),kind='ledger')
            if book.updated_at.isoformat()!=data['version']:
                raise GraphQLError('FIO_REFRESH')
            if book.currency != row['currency']:
                raise GraphQLError('FIO_CURRENCY')
            ledger.preference(book,draft)
            draft.update(id=str(book.pk),title=book.title,version=data['version'],
                         alreadySaved=any(e.get('invoice')==row['invoice'] for e in book.entries),
                         duplicate=any(e.get('invoice')==row['invoice'] or
                           (e['date']==row['date'] and abs(Decimal(e['amount']))==abs(Decimal(row['amount'])))
                           for e in book.entries))
        return draft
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
        book = books.create(account=account, title=clean(data['title'],80), kind=kind, currency=currency, nonce=key)
        _progress(user, book, 'created')
        return summary(book)
    p = books.select_for_update().get(pk=int(data['id']))
    if data['version'] != p.updated_at.isoformat():
        raise GraphQLError('FIO_REFRESH')
    if op == 'edit':
        if p.kind != 'ledger' or p.currency != data['currency']:
            raise ValueError
        old = next(e for e in p.entries if e['key']==data['editKey'])
        item = validate_entry('ledger',data)
        if not item.get('pending') and item['date']>str(today):
            raise ValueError
        # An edit cannot replace an imported document or its source amounts.
        if old.get('invoice') != item.get('invoice') or (old.get('invoice') and any(
                old.get(k)!=item.get(k) for k in ('amount','vendor','taxes','subtotal'))):
            raise ValueError
        if old.get('pending') and not item.get('pending'):
            item['issued'] = old.get('issued',old['date'])
        issued = old.get('issued') or item.get('issued') or (old['date'] if old.get('invoice') else None)
        if issued:
            item['issued'] = issued
            if item.get('pending'):
                item['date'] = issued
            elif item['date'] < issued:
                raise ValueError
        if old['amount'] != item['amount'] and (old.get('taxes') or old.get('subtotal')):
            if 'taxes' in item or 'subtotal' in item:
                raise ValueError
            old.pop('taxes',None)
            old.pop('subtotal',None)
        if old.get('due') != item.get('due') or not item.get('pending'):
            old.pop('notified',None)
        for k in ('pending','due'):
            old.pop(k,None)
        ledger.remember(old,{k for k in item if item[k]!=old.get(k)})
        old.update(item)
        p.save()
        return summary(p)
    if op in ('analysis','package','review','feedback','settle','classify'):
        if p.kind != 'ledger':
            raise ValueError
        if op == 'analysis':
            return dict(ledger.analyze(p.entries,today),today=str(today),
                        matches=ledger.matches(p,_local_now(user,timezone.now()).tzinfo))
        if op == 'package':
            return ledger.package(p,pt,today,data['scope'])
        if op in ('feedback','review'):
            if len(data['file']) > 700000:
                raise ValueError
            notes = ledger.comments(base64.b64decode(data['file'],validate=True),p)
            if op=='review':
                return notes
            for row in p.entries:
                if row['key'] in notes:
                    row['comment'] = notes[row['key']]
        else:
            row = next(e for e in p.entries if e['key']==data['key'])
            if op=='settle':
                if not row.get('pending') or date.fromisoformat(row['date'])>today:
                    raise ValueError
                row.update(pending=False,issued=row.get('issued',row['date']),date=str(today))
            else:
                values = ledger.metadata({k:data[k] for k in ('purpose','category') if k in data})
                if not values:
                    raise ValueError
                ledger.remember(row,values)
                row.update(values)
        p.save()
        return summary(p)
    if op == 'delete':
        p.delete()
        return {}
    if op == 'remind':
        p.remind_on = today + timedelta(days=1) if data['enabled'] is True else None
    elif op == 'add':
        if data.get('editKey') or (p.kind=='ledger' and data.get('currency',p.currency)!=p.currency):
            raise ValueError
        if len(p.entries) >= 500:
            raise ValueError
        item = dict(validate_entry(p.kind,data),key=uuid.uuid4().hex)
        if p.kind=='ledger' and not item.get('pending') and item['date']>str(today):
            raise ValueError
        if item.get('invoice') and any(x.get('invoice')==item['invoice'] for x in p.entries):
            raise GraphQLError('FIO_DUPLICATE')
        p.entries.append(item)
    elif op == 'undo' and p.entries:
        p.entries.pop()
    elif op == 'export':
        if not p.entries and (p.kind != 'ledger' or data['format'] != 'xlsx'):
            raise ValueError
        p.today = today
        content = render(p,data['format'],pt)
        work,_ = FioWork.objects.get_or_create(user=user, account=account, kind='document',
            dedupe='doc:'+p.nonce.hex+':'+(p.entries[-1]['key'] if p.entries else 'blank'))
        result = dict(file=content, work=str(work.pk))
        if p.kind == 'ledger' and p.entries and data['format'] == 'xlsx':
            _progress(user, p, 'xlsx')
            result['receipt'] = signing.dumps([user.pk, account.pk, p.pk], salt='fio.xlsx')
        return result
    else:
        raise ValueError
    p.save()
    if op == 'add':
        _progress(user, p, 'entry')
        FioWork.objects.create(user=user,account=account,kind='ledger' if p.kind=='ledger' else 'project',
                               dedupe='entry:'+str(uuid.uuid4()))
    return summary(p)


def remind(now):
    from .daily_brief import _local_now, _quiet, _banned, _lang
    from .service import post_system_note, lock_user
    from notifications.models import NotificationType
    from notifications.utils import create_notification, send_push_notification
    from django.db.models import Q
    due = FioProject.objects.filter(Q(remind_on__lte=now.date()+timedelta(days=1)) |
            Q(kind='ledger',entries__contains=[{'pending':True}]), account__deleted_at=None,
            account__account_index=0,account__account_type="personal", account__user__is_active=True, account__user__deleted_at=None)
    for p in due.select_related('account__user'):
        user = p.account.user
        local = _local_now(user,now)
        if not 9 <= local.hour < 20 or _banned(user) or _quiet(user):
            continue
        with transaction.atomic():
            lock_user(user)
            current = due.select_for_update().filter(pk=p.pk).first()
            if not current:
                continue
            outstanding = [e for e in current.entries if e.get('pending') and e.get('due')
                           and e['due']<=str(local.date()) and not e.get('notified')]
            regular = current.remind_on and current.remind_on<=local.date()
            if not regular and not outstanding:
                continue
            pt = _lang(user)=='pt'
            text = ('Você pediu um lembrete. Abra Minhas tarefas → Projetos para continuar.' if pt else
                    'Me pediste un recordatorio. Abre Mis tareas → Proyectos para continuar.')
            if outstanding:
                text = ('Há vencimentos em aberto. Confira seu livro-caixa no Fío.' if pt else
                        'Tienes vencimientos pendientes. Revisa tu libro de caja con Fío.')
                for e in outstanding:
                    e['notified'] = True
            if regular:
                current.remind_on = None
            current.save(update_fields=['entries','remind_on'])
            tag = 'project-reminder:'+str(local.date())+(':due' if outstanding else '')
            _, created = post_system_note(user,text,tag,extra={'fio_alert':True})
            if created:
                notice = create_notification(send_push=False,user=user,account=p.account,notification_type=NotificationType.SYSTEM,
                    title='Fío · Confío',message=text,data={'type':'fio_alert','screen':'AssistantThread','fio_event':'task'},
                    action_url='confio://messages/soporte')
                transaction.on_commit(lambda n=notice: send_push_notification(n), robust=True)
