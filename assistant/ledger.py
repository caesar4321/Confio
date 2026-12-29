"""Derived cash-basis figures and reviewed entries. No money movement."""
import base64
import csv
import io
import re
import uuid
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from django.core import signing
from graphql import GraphQLError

from .project_reports import normalized, RULES

CATEGORIES = ('transport','food','shopping','lodging','services','health','other')
TAXES = ('IVA','IEPS','ISR','ICMS','ISS','IPI','PIS','COFINS','IGV','ITBIS','IT','IOF')
MONEY = r'[0-9]{1,12}(?:\.[0-9]{1,2})?'


def amount(value):
    if not re.fullmatch(MONEY,str(value)):
        raise ValueError
    return str(value)


def metadata(data):
    from .projects import clean
    row = {}
    for k,choices in [('category',CATEGORIES),('purpose',('business','personal','unknown'))]:
        if data.get(k):
            if data[k] not in choices:
                raise ValueError
            row[k] = data[k]
    if data.get('vendor'):
        row['vendor'] = clean(data['vendor'],100)
    if data.get('subtotal') not in (None,''):
        row['subtotal'] = amount(data['subtotal'])
    if data.get('taxes'):
        row['taxes'] = {k:amount(v) for k,v in data['taxes'].items()}
        if not set(row['taxes']).issubset(TAXES):
            raise ValueError
    if data.get('pending') is True:
        row['pending'] = True
        if data.get('due'):
            row['due'] = date.fromisoformat(data['due']).isoformat()
    if data.get('invoice'):
        row['invoice'] = clean(data['invoice'],50)
        if not re.fullmatch(r'[A-Za-z0-9-]+',row['invoice']):
            raise ValueError
    return row


def category(row,pt):
    key = row.get('category')
    if key == 'other':
        return 'Outros' if pt else 'Otros'
    if key in CATEGORIES[:-1]:
        rule = RULES[CATEGORIES.index(key)]
        return rule[int(pt)]
    return ''


def preference(book, row):
    # Only learn explicit owner corrections for this merchant and this book.
    vendor = normalized(row.get('vendor') or row['note'])
    for field in ('purpose','category'):
        candidates = [e for e in (book.entries if book else [])
                      if e.get('learned', {}).get(field) and
                      normalized(e.get('vendor') or e['note']) == vendor]
        if candidates:
            row[field] = max(candidates, key=lambda e:e['learned'][field])[field]


def remember(row, fields):
    from django.utils import timezone
    for field in ('purpose','category'):
        if field in fields:
            row.setdefault('learned', {})[field] = timezone.now().isoformat()


def revision(row):
    import hashlib, json
    stable = {k:v for k,v in row.items() if k not in ('notified','learned','corrected')}
    return hashlib.sha256(json.dumps(stable,sort_keys=True).encode()).hexdigest()[:24]


def analyze(entries, today):
    periods = defaultdict(lambda: [Decimal(0),Decimal(0)])
    open_items = [Decimal(0),Decimal(0)]
    unknown = 0
    for row in entries:
        n = Decimal(row['amount'])
        if row.get('pending'):
            open_items[int(n<0)] += abs(n)
        elif row.get('purpose') == 'business':
            periods[row['date'][:7]][int(n<0)] += abs(n)
        elif row.get('purpose','unknown') == 'unknown':
            unknown += 1
    current = today.replace(day=1)
    prior = (current-timedelta(days=1)).replace(day=1)
    for day in (current, prior):
        periods[day.isoformat()[:7]]
    series = []
    for m,(inc,out) in sorted(periods.items(),reverse=True):
        prev = (date.fromisoformat(m+'-01')-timedelta(days=1)).isoformat()[:7] if m!='0001-01' else ''
        previous = periods.get(prev,(0,0))[1]
        delta = round((out/previous-1)*100,1) if previous else None
        series.append(dict(month=m,income=str(inc),expense=str(out),net=str(inc-out),
                           change=str(delta) if delta is not None else None,
                           spike=bool(previous and out >= previous*Decimal('1.5'))))
    return dict(months=series,receivable=str(open_items[0]),payable=str(open_items[1]),unknown=unknown)


def matches(book, tz):
    from payment_accounts.models import LedgerEntry
    from payments.models import PaymentTransaction
    from django.db.models import Q
    from datetime import datetime, time
    index = defaultdict(list)
    for row in book.entries:
        if not row.get('pending'):
            index[(row['date'],Decimal(row['amount']))].append(row['key'])
    if not index:
        return {}
    dates = [date.fromisoformat(k[0]) for k in index]
    start = datetime.combine(min(dates),time.min,tzinfo=tz)
    end = datetime.combine(max(dates),time.max,tzinfo=tz)
    counts = Counter()
    def count(stamp,n):
        counts[(stamp.astimezone(tz).date().isoformat(), n)] += 1
    for stamp,n,d in LedgerEntry.objects.filter(
            financial_account__provider_profile__confio_account=book.account,asset=book.currency,
            occurred_at__range=(start,end),operation__status='succeeded',
            operation__operation_type__in=['payout','payin']).exclude(
            financial_account__ownership_structure='platform_liquidity').values_list('occurred_at','amount','direction').iterator():
        count(stamp,abs(n) if d=='credit' else -abs(n))
    if book.currency == 'USD':
        for stamp,n,payer,merchant in PaymentTransaction.objects.filter(
            Q(payer_account=book.account)|Q(merchant_account=book.account),
            status='CONFIRMED',token_type__in=['CUSD','CUSD_PLUS','USDC','USDT'],
            created_at__range=(start,end),deleted_at__isnull=True
        ).values_list('created_at','amount','payer_account_id','merchant_account_id').iterator():
            if payer != merchant:
                count(stamp,-n if payer==book.account_id else n)
    return {key:('possible' if len(keys)==counts[k]==1 else 'ambiguous')
            for k,keys in index.items() if counts[k] for key in keys}


def invoice(raw):
    # No external entities, DTDs, compressed input or remote schema resolution.
    text = raw.decode('utf-8-sig').strip()
    if '<!' in text or '\x00' in text:
        raise ValueError
    node = ET.fromstring(text)
    mx = '{http://www.sat.gob.mx/cfd/4}'
    br = '{http://www.portalfiscal.inf.br/nfe}'
    tax = Counter()
    due = None
    if node.tag == mx+'Comprobante' and node.get('Version') == '4.0' and node.get('TipoDeComprobante')=='I':
        vendor = node.find(mx+'Emisor').attrib['Nombre']
        stamp = node.find(mx+'Complemento/{http://www.sat.gob.mx/TimbreFiscalDigital}TimbreFiscalDigital')
        key = str(uuid.UUID(stamp.attrib['UUID']))
        cur, day = node.attrib['Moneda'], node.attrib['Fecha'][:10]
        total, sub = node.attrib['Total'], node.attrib['SubTotal']
        for item in node.findall(mx+'Impuestos/'+mx+'Traslados/'+mx+'Traslado'):
            if item.get('Importe') is not None:
                tax[{'002':'IVA','003':'IEPS'}[item.attrib['Impuesto']]] += Decimal(amount(item.attrib['Importe']))
        if node.find(mx+'Impuestos/'+mx+'Retenciones') is not None:
            raise ValueError
    else:
        if node.tag==br+'nfeProc':
            node = node.find(br+'NFe')
        if node.tag != br+'NFe':
            raise ValueError
        info = node.find(br+'infNFe')
        if info.get('versao') != '4.00' or not re.fullmatch(r'NFe\d{44}',info.attrib['Id']):
            raise ValueError
        key = info.attrib['Id']
        vendor = info.findtext(br+'emit/'+br+'xNome')
        day,cur = info.findtext(br+'ide/'+br+'dhEmi')[:10], 'BRL'
        totals = info.find(br+'total/'+br+'ICMSTot')
        dates = info.findall(br+'cobr/'+br+'dup/'+br+'dVenc')
        if len(dates)==1:
            due = dates[0].text
        total,sub = totals.findtext(br+'vNF'),None
        for k in ('ICMS','IPI','PIS','COFINS'):
            v = totals.findtext(br+'v'+k)
            if v is not None:
                tax[k] = Decimal(amount(v))
    if not re.fullmatch('[A-Z]{3}',cur) or not vendor:
        raise ValueError
    return dict(note=vendor,date=day,currency=cur,amount='-'+amount(total),vendor=vendor,
                invoice=key,pending=True,due=due,subtotal=sub,taxes={k:str(v) for k,v in tax.items()})


def package(book,pt,today,scope):
    from .projects import render, safe
    if scope not in ('business','all'):
        raise ValueError
    rows = [e for e in book.entries if scope=='all' or e.get('purpose')=='business']
    if not rows:
        raise ValueError
    view = SimpleNamespace(entries=rows,title=book.title,currency=book.currency,kind='ledger',today=today)
    buf = io.BytesIO()
    with ZipFile(buf,'w',ZIP_DEFLATED) as z:
        for fmt in ('xlsx','pdf','csv'):
            z.writestr('Confio-Fio.'+fmt,base64.b64decode(render(view,fmt,pt)))
        data = io.StringIO()
        writer = csv.writer(data,delimiter=';')
        writer.writerow(['Ref','Data' if pt else 'Fecha','Descrição' if pt else 'Concepto',book.currency,'Comentario'])
        for row in rows:
            ref = signing.dumps([book.pk,row['key'],revision(row)],salt='fio-review')
            writer.writerow([ref,row['date'],safe(row['note'][:55]),row['amount'],''])
        z.writestr('Revision.csv',data.getvalue().encode('utf-8-sig'))
    return dict(file=base64.b64encode(buf.getvalue()).decode('ascii'))


def comments(raw,book):
    from .projects import clean
    data = csv.reader(io.StringIO(raw.decode('utf-8-sig')),delimiter=';')
    if next(data)[0]!='Ref':
        raise ValueError
    entries = {row['key']:row for row in book.entries}
    notes = {}
    for ref,day,note,n,comment in data:
        if not comment.strip():
            continue
        pk,key,stamp = signing.loads(ref,salt='fio-review',max_age=90*86400)
        if pk!=book.pk or key not in entries or key in notes or stamp != revision(entries[key]):
            raise ValueError
        notes[key] = clean(comment,220)
    if not notes:
        raise ValueError
    return notes


def audit_rows(r):
    from .projects import safe
    t=r.t
    yield [t('Fecha','Data'),t('Concepto','Descrição'),r.currency,t('Uso','Uso'),
           t('Estado','Estado'),t('Vencimiento','Vencimento'),t('Proveedor','Fornecedor'),
           'Subtotal',t('Impuestos','Impostos'),t('Categoría','Categoria'),t('Comentario','Comentário'),'ID',t('Emisión','Emissão')]
    for row in r.records:
        yield [row['date'],safe(row['note']),Decimal(row['amount']),
               {'business':t('Negocio','Negócio'),'personal':t('Personal','Pessoal')}.get(row.get('purpose'),'-'),
               t('Pendiente','Pendente') if row.get('pending') else t('Liquidado','Quitado'),
               row.get('due',''),safe(row.get('vendor','')),Decimal(row['subtotal']) if row.get('subtotal') else '',
               ' / '.join(k+' '+v for k,v in row.get('taxes',{}).items()),category(row,r.pt) or '-',
               safe(row.get('comment','')),safe(row.get('invoice','')),row.get('issued',row['date'])]
