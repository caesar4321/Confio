"""Private project reports. Derived labels never change the source ledger."""
import io
from zipfile import ZipFile, ZIP_DEFLATED
from xml.etree import ElementTree as ET
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import unicodedata

FACE = Path(__file__).resolve().parents[1] / 'web/src/images/fio-social.png'
INK, TEAL, MINT, GRAY, PAPER = '123B38', '08765D', 'D7F8E9', '466663', 'F1F7F5'
RULES = [
    ('Transporte', 'Transporte', r'taxi|uber|cabify|didi|bus|autobus|onibus|metro|gasolina|peaje|pedagio'),
    ('Comida', 'Alimentação', r'comida|restaurante|cafe|desayuno|almuerzo|almoco|cena|jantar|taqueria|tacos|padaria'),
    ('Compras', 'Compras', r'oxxo|supermercado|walmart|mercado|tienda|loja|carrefour'),
    ('Alojamiento', 'Hospedagem', r'hotel|hostal|airbnb|hospedagem|hospedaje'),
    ('Servicios', 'Serviços', r'internet|electricidad|energia|luz|telefono|telefone|telcel'),
    ('Salud', 'Saúde', r'farmacia|medico|hospital|consulta medica'),
]


def normalized(text):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', text.casefold())
                            if not unicodedata.combining(c)).split())


class Report:
    def __init__(self, book, table, pt):
        self.pt = pt
        self.ledger = book.kind == 'ledger'
        self.currency = book.currency
        self.title = book.title
        self.header = table[0]
        self.rows = sorted((list(row) for row in table[1:]), key=lambda r: r[0])
        self.records = sorted(getattr(book,'entries',[]), key=lambda e:e['date']) if self.ledger else []
        self.cash = [e for e in self.records if not e.get('pending')]
        if self.records:
            self.rows = [row for row,e in zip(self.rows,self.records) if not e.get('pending')]
        self.period = ''
        if self.rows:
            days = [date.fromisoformat(r[0]).strftime('%d/%m/%Y') for r in self.rows]
            self.period = days[0] if days[0] == days[-1] else days[0] + ' - ' + days[-1]
        if self.records:
            pending = len(self.records) - len(self.cash)
            self.period += ('   /   ' if self.period else '') + str(len(self.cash)) + self.t(' liquidados',' quitados') + ' · ' + str(pending) + self.t(' pendientes',' pendentes')
        self.months = defaultdict(lambda: [Decimal(0), Decimal(0)])
        self.categories = Counter()
        self.income = self.expense = Decimal(0)
        self.repeats = 0
        if not self.ledger:
            return
        t = self.t
        self.labels = [t('Ingresos', 'Receitas'), t('Gastos', 'Despesas'), 'Saldo']
        self.other = t('Sin clasificar', 'Sem categoria')
        self.header = self.header + [t('Categoría sugerida', 'Categoria sugerida'), t('Revisión', 'Revisão')]
        seen = set()
        from .ledger import analyze,category as suggested
        self.analytics = analyze(self.records,getattr(book,'today',date.today()))
        self.enriched = any(any(k in e for k in ('pending','purpose','category','taxes','vendor','subtotal','comment','invoice')) for e in self.records)
        for i,row in enumerate(self.rows):
            day, note, inc, out = row
            text = normalized(note)
            key = (day, text, inc, out)
            repeated = key in seen
            self.repeats += int(repeated)
            seen.add(key)
            category = next((t(es, br) for es, br, pattern in RULES
                             if re.search(r'\b(?:' + pattern + r')\b', text)), self.other) if out else t('Ingreso','Receita')
            if out and self.cash:
                e = self.cash[i]
                category = suggested(e,pt) or category
            row.extend([category, t('Posible duplicado', 'Possível duplicata') if repeated else ''])
            if out:
                self.categories[category] += out
            self.months[day[:7]][0] += inc
            self.months[day[:7]][1] += out
            self.income += inc
            self.expense += out
        self.totals = [self.income, self.expense, self.income - self.expense]

    def t(self, es, br):
        return br if self.pt else es

    def insight(self):
        t = self.t
        if self.repeats:
            return t(f'Posibles duplicados incluidos en el saldo: {self.repeats}. Revisa las filas marcadas.',
                     f'Possíveis duplicatas incluídas no saldo: {self.repeats}. Confira as linhas marcadas.')
        if not self.expense:
            return t('No hay gastos registrados.', 'Não há despesas registradas.')
        name, amount = self.categories.most_common(1)[0]
        pct = f'{amount / self.expense:.0%}'
        if name == self.other:
            return t(f'El {pct} de los gastos quedó sin clasificar. Revisa los conceptos.',
                     f'{pct} das despesas ficaram sem categoria. Confira as descrições.')
        return t(f'{name} representa el {pct} de tus gastos.', f'{name} representa {pct} das suas despesas.')


def spreadsheet(out, r):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.formatting.rule import DataBarRule
    from openpyxl.utils import get_column_letter as col
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    wb.properties.creator = 'Fío · Confío'
    t = r.t
    money = '#,##0.00;[Red](#,##0.00);0.00'
    summary = wb.active
    detail = wb.create_sheet('Movimientos' if not r.pt else 'Movimentos') if r.ledger else summary
    summary.title = t('Resumen','Resumo') if r.ledger else 'Agenda'
    for ws in wb:
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.tabColor = TEAL
        ws.oddFooter.left.text = 'Confío  /  Fío'
        ws.oddFooter.right.text = '&P / &N'

    def cell(ws, y, x, value, bg='FFFFFF', color=INK, bold=False, size=11, fmt=None, span=1):
        if span > 1:
            ws.merge_cells(start_row=y, start_column=x, end_row=y, end_column=x+span-1)
        c = ws.cell(y,x,value)
        c.font = Font(name='Calibri',size=size,bold=bold,color=color)
        c.fill = PatternFill('solid',fgColor=bg)
        c.alignment = Alignment(vertical='center', wrap_text=True, indent=1,
                                horizontal='right' if fmt else 'left')
        if fmt:
            c.number_format = fmt
        return c

    def banner(ws, widths):
        for x, w in enumerate(widths,1):
            ws.column_dimensions[col(x)].width = w
        ws.row_dimensions[1].height = 48
        cell(ws,1,1,'',INK)
        if FACE.exists():
            face = Image(str(FACE))
            face.width = face.height = 60
            ws.add_image(face,'A1')
        cell(ws,1,2,'Confío    /    Fío      ·      '+r.title+'   '+r.currency,INK,'FFFFFF',True,15,span=len(widths)-1)

    def heading(ws, y, labels):
        ws.row_dimensions[y].height = 28
        for x, label in enumerate(labels,1):
            cell(ws,y,x,label,TEAL,'FFFFFF',True,10)

    banner(detail,[17,46,24,24,25,24] if r.ledger else [18,95])
    heading(detail,2,r.header)
    detail.freeze_panes = 'B3'
    detail.print_title_rows = '1:2'
    for y,row in enumerate(r.rows,3):
        detail.row_dimensions[y].height = max(30, 18*(1+len(row[1])//(32 if r.ledger else 70)))
        for x,v in enumerate(row,1):
            c = cell(detail,y,x,v, 'FFF2DB' if r.ledger and row[-1] else PAPER if y%2 else 'FFFFFF',
                     TEAL if x==3 else INK,fmt=money if x in (3,4) else None)
            if x == 1:
                c.value = date.fromisoformat(v)
                c.number_format = 'dd/mm/yyyy'
    detail.auto_filter.ref = f'A2:{col(len(r.header))}{max(3,len(r.rows)+2)}'
    if r.ledger:
        cache = dict(zip(['A5','B5','C5','D5'], [*r.totals,len(r.rows)]))
        counts = Counter(row[4] for row in r.rows if row[3])
        names = [t(es,br) for es,br,_ in RULES]+[r.other,t('Otros','Outros')]
        dv = DataValidation(type='list',formula1='"'+','.join(names+[t('Ingreso','Receita')])+'"',allow_blank=True)
        detail.add_data_validation(dv)
        dv.add('E3:E10002')
        banner(summary,[25,26,26,26])
        s = summary
        cell(s,2,1,(r.period or t('Plantilla','Modelo'))+'    /    '+t('Importes en ','Valores em ')+r.currency,MINT,TEAL,True,span=4)
        s.row_dimensions[2].height = 28
        heading(s,4,r.labels+[t('Registros','Registros')])
        s.row_dimensions[5].height = 40
        ref = detail.title+'!'
        for x,f in enumerate([f'=SUM({ref}C3:C10002)',f'=SUM({ref}D3:D10002)','=A5-B5',f'=COUNTA({ref}A3:A10002)'],1):
            cell(s,5,x,f,MINT if x==3 else PAPER,INK,True,13,money if x<4 else '0')
        cell(s,7,1,t('Edita los conceptos y categorías en Movimientos. Los totales se recalculan.',
                     'Edite as descrições e categorias em Movimentos. Os totais são recalculados.'),PAPER,TEAL,span=4)
        s.row_dimensions[7].height=26
        heading(s,9,[t('Categoría','Categoria'),r.labels[1],t('Porcentaje','Percentual'),t('Operaciones','Operações')])
        for y,name in enumerate(names,10):
            amount = r.categories[name]
            cache.update({f'B{y}':amount, f'C{y}':amount/r.expense if r.expense else 0, f'D{y}':counts[name]})
            bg = PAPER if y%2==0 else 'FFFFFF'
            s.row_dimensions[y].height=23
            cell(s,y,1,name,bg)
            cell(s,y,2,f'=SUMIF({ref}E3:E10002,A{y},{ref}D3:D10002)',bg,fmt=money)
            cell(s,y,3,f'=IFERROR(B{y}/B5,0)',bg,fmt='0.0%')
            cell(s,y,4,f'=COUNTIFS({ref}E3:E10002,A{y},{ref}D3:D10002,">0")',bg,fmt='0')
        s.conditional_formatting.add('C10:C17',DataBarRule(start_type='num',start_value=0,end_type='num',end_value=1,color='63D8AE'))
        cell(s,18,1,t('Al exportar','Na exportação')+'   /   '+r.insight(), 'FFF2DB' if r.repeats else MINT,INK,True,span=4)
        s.row_dimensions[18].height=35
        if r.months:
            heading(s,20,[t('Mes','Mês')]+r.labels)
            for y,m in enumerate(r.months,21):
                inc, exp = r.months[m]
                cache.update({f'B{y}':inc, f'C{y}':exp, f'D{y}':inc-exp})
                s.row_dimensions[y].height=24
                cell(s,y,1,date.fromisoformat(m+'-01'),PAPER,fmt='mmm yyyy')
                for x,letter in [(2,'C'),(3,'D')]:
                    cell(s,y,x,f'=SUMIFS({ref}{letter}3:{letter}10002,{ref}A3:A10002,">="&A{y},{ref}A3:A10002,"<"&DATE(YEAR(A{y}),MONTH(A{y})+1,1))',PAPER,fmt=money)
                cell(s,y,4,f'=B{y}-C{y}',MINT,fmt=money)
        s.freeze_panes='A6'
        if r.enriched:
            from .ledger import audit_rows
            sheets = [(t('Negocio','Negócio'),business_rows(r),[22,23,23,24,22,20]),
                      (t('Registro','Registro'),list(audit_rows(r)),[17,36,21,20,20,18,32,19,40,25,40,32,18])]
            for title,table,widths in sheets:
                extra = wb.create_sheet(title)
                extra.sheet_view.showGridLines = False
                extra.freeze_panes='B3'
                extra.sheet_properties.tabColor=TEAL
                banner(extra,widths)
                extra['B1'].value += t(' · Foto al exportar',' · Retrato na exportação')
                heading(extra,2,table[0])
                for y,values in enumerate(table[1:],3):
                    extra.row_dimensions[y].height = 112 if title=='Registro' else 26
                    for x,v in enumerate(values,1):
                        cell(extra,y,x,v,PAPER if y%2 else 'FFFFFF',fmt=money if isinstance(v,Decimal) else None)
                extra.auto_filter.ref = f'A2:{col(len(widths))}{len(table)+1}'
        save_cached(wb, out, cache)
    else:
        wb.save(out)


def save_cached(wb, out, values):
    # openpyxl writes formulas without preview values. Fill only the numeric
    # results in our generated first sheet. Excel recalculates on open/edit.
    buf = io.BytesIO()
    wb.save(buf)
    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with ZipFile(buf) as src, ZipFile(out, 'w', ZIP_DEFLATED) as dst:
        for path in src.namelist():
            data = src.read(path)
            if path == 'xl/worksheets/sheet1.xml':
                root = ET.fromstring(data)
                for c in root.iter(ns+'c'):
                    if c.find(ns+'f') is not None:
                        v = c.find(ns+'v')
                        if v is None:
                            v = ET.SubElement(c,ns+'v')
                        v.text = str(values[c.attrib['r']])
                data = ET.tostring(root,encoding='utf-8')
            dst.writestr(path,data)


def business_rows(r):
    t = r.t
    result = [[t('Mes','Mês'), *r.labels, t('Gasto vs. mes','Gasto vs. mês'), t('Alerta','Alerta')]]
    for m in r.analytics['months']:
        result.append([m['month'],Decimal(m['income']),Decimal(m['expense']),Decimal(m['net']),
                       m['change']+'%' if m['change'] is not None else '-',
                       t('Alza >= 50%', 'Alta >= 50%') if m['spike'] else ''])
    return result


def document(out,r):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.colors import HexColor
    from reportlab.lib.utils import simpleSplit
    c = Canvas(out, pagesize=(595,842))
    t = r.t
    c.setTitle('Confío  /  '+r.title)
    c.setAuthor('Fío · Confío')

    def box(x,y,w,h,color,radius=0):
        c.setFillColor(HexColor('#'+color))
        c.roundRect(x,y,w,h,radius,stroke=0,fill=1)

    def text(x,y,value,size=10,color=INK,bold=False,right=False,width=520):
        font = 'Helvetica-Bold' if bold else 'Helvetica'
        c.setFillColor(HexColor('#'+color))
        value = str(value)
        size = min(size,size*width/max(1,c.stringWidth(value,font,size)))
        c.setFont(font,size)
        (c.drawRightString if right else c.drawString)(x,y,value)

    def wrap(value,width):
        lines = []
        for line in simpleSplit(value,'Helvetica',10,width):
            while c.stringWidth(line,'Helvetica',10)>width:
                n = 1
                while c.stringWidth(line[:n+1],'Helvetica',10)<=width:
                    n += 1
                lines.append(line[:n])
                line = line[n:]
            lines.append(line)
        return lines

    def money(n):
        v = f'{n:,.2f}'
        return v.translate(str.maketrans('.,',',.')) if r.pt else v

    def page():
        box(0,750,595,92,INK)
        if FACE.exists():
            c.drawImage(str(FACE),493,760,70,70,mask='auto')
        text(32,813,'Confío    /    Fío',14,MINT,True)
        text(32,781,r.title,23,'FFFFFF',True,width=444)
        text(32,729,(r.period if r.records else r.period+'     /     '+str(len(r.rows))+' '+t('registros','registros')),10,GRAY,width=460)
        text(563,729,r.currency,11,TEAL,True,True)
        box(32,40,531,1,MINT)
        text(32,23,t('Preparado por Fío','Preparado pelo Fío')+'   ·   confio.lat',9,GRAY)
        text(563,23,str(c.getPageNumber()),9,TEAL,True,True)
        return 707

    def header(y,label):
        box(32,y-8,531,24,TEAL,5)
        text(41,y,label,10,'FFFFFF',True)
        if r.ledger:
            for x,v in zip([337,443,555],r.labels):
                text(x,y,v,9,'FFFFFF',True,True)
        return y-24

    y = page()
    if r.ledger:
        for i,(label,n) in enumerate(zip(r.labels,r.totals)):
            x = 32+180*i
            box(x,y-59,171,62,MINT if i==2 else PAPER,9)
            text(x+11,y-16,label,10,TEAL,True)
            text(x+11,y-44,money(n),17,INK,True,width=149)
        y -= 87
        text(33,y,t('Gastos por categoría','Despesas por categoria'),14,INK,True)
        text(563,y,t('Clasificación sugerida','Classificação sugerida'),9,GRAY,False,True)
        y -= 22
        for name,amount in r.categories.most_common():
            share = float(amount/r.expense)
            text(33,y,name,10)
            box(147,y,213,6,PAPER,3)
            box(147,y,max(2,213*share),6,TEAL,1)
            text(410,y,f'{share:.0%}',10,GRAY,False,True)
            text(560,y,money(amount),10,INK,True,True)
            y -= 19
        box(32,y-16,531,30,'FFF2DB' if r.repeats else MINT,6)
        text(43,y-5,r.insight(),10,INK,True,width=510)
        y -= 49
        y = header(y,t('Mes','Mês'))
        for month,(inc,exp) in r.months.items():
            if y<70:
                c.showPage()
                y = header(page(),t('Mes','Mês'))
            text(41,y,month)
            for x,v in zip([337,443,555],[inc,exp,inc-exp]):
                text(x,y,money(v),10,INK,False,True,99)
            y -= 19
        y -= 16
    label = t('Fecha     /     Concepto','Data     /     Descrição')
    if y<112:
        c.showPage()
        y = page()
    y = header(y,label)
    balance = Decimal(0)
    for i,row in enumerate(r.rows):
        lines = wrap(row[1],150 if r.ledger else 430)
        h = 14*len(lines)+(22 if r.ledger else 10)
        if y-h<39:
            c.showPage()
            y = header(page(),label)
        if i%2==0 or (r.ledger and row[-1]):
            box(32,y-h+13,531,h,'FFF2DB' if r.ledger and row[-1] else PAPER)
        text(41,y,date.fromisoformat(row[0]).strftime('%d/%m/%Y'),9,GRAY)
        for j,line in enumerate(lines):
            text(108,y-j*14,line)
        if r.ledger:
            inc,exp,cat,flag = row[2:]
            balance += inc-exp
            text(108,y-len(lines)*14,cat+('  /  '+flag if flag else ''),8,TEAL,True,width=149)
            for x,v,w in zip([337,443,555],[inc,exp,balance],[76,99,106]):
                text(x,y,money(v) if v or x==555 else '-',10,TEAL if x==337 else INK,x==555,True,w)
        y -= h
    if r.ledger and r.enriched:
        c.showPage()
        y = page()
        text(33,y,t('Negocio · Resultado estimado de caja','Negócio · Resultado estimado de caixa'),15,INK,True)
        y -= 21
        text(33,y,t('Solo cobros y pagos clasificados como negocio. No es una declaración fiscal.',
                    'Só recebimentos e pagamentos do negócio. Não é uma declaração fiscal.'),10,GRAY)
        y -= 32
        y = header(y,t('Mes  /  variación de gastos','Mês  /  variação de despesas'))
        for m,inc,exp,net,pct,flag in business_rows(r)[1:]:
            if y < 66:
                c.showPage()
                y = header(page(),t('Mes','Mês'))
            text(41,y,m+'     '+pct+'    '+flag,10,TEAL,True)
            for x,v in zip([337,443,555],[inc,exp,net]):
                text(x,y,money(v),10,INK,False,True,99)
            y-=19
        if y<135:
            c.showPage()
            y=page()
        y-=18
        text(33,y,t('Pendientes · Todos los usos','Pendentes · Todos os usos'),13,INK,True)
        y-=22
        text(33,y,t('Por cobrar','A receber')+'   '+money(Decimal(r.analytics['receivable']))+
             '      /      '+t('Por pagar','A pagar')+'   '+money(Decimal(r.analytics['payable'])),11,TEAL,True)
        y-=24
        for e in r.records:
            if not e.get('pending'):
                continue
            lines = wrap(e['note'],310)
            if y<65+14*len(lines):
                c.showPage()
                y=page()
                text(33,y,t('Pendientes · Vencimiento','Pendentes · Vencimento'),12,TEAL,True)
                y-=22
            text(33,y,e.get('due','-'),9,GRAY)
            for j,line in enumerate(lines):
                text(108,y-14*j,line,10,width=315)
            text(560,y,money(Decimal(e['amount'])),10,INK,True,True,125)
            y-=14*len(lines)+6
        taxes=Counter()
        for e in r.cash:
            for name,value in e.get('taxes',{}).items():
                taxes[(name,Decimal(e['amount'])<0)] += Decimal(value)
        if taxes:
            if y<117:
                c.showPage()
                y=page()
            y-=18
            text(33,y,t('Impuestos registrados · Todos los usos','Impostos registrados · Todos os usos'),13,INK,True)
            y-=22
            for (name,expense),value in sorted(taxes.items()):
                if y<65:
                    c.showPage()
                    y=page()
                text(33,y,name+'  /  '+r.labels[int(expense)],10,GRAY)
                text(560,y,money(value),10,INK,True,True)
                y-=18
    c.save()
