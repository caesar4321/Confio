import React, {useEffect, useRef, useState} from 'react';
import {
  Alert,
  ActivityIndicator,
  Keyboard,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import {gql, useApolloClient} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import {colors as c} from '../config/theme';
import {mime, shareProject, exportError} from './projectExport';
export const PROJECT = gql`
  mutation FioProject($op: String!, $data: JSONString!, $pt: Boolean!) {
    fioProject(op: $op, data: $data, pt: $pt) {
      result
    }
  }
`;
type Entry = {pending?: boolean; date: string; note: string; amount?: string};
export type Book = {
  openAnalysis?: boolean;
  id: string;
  version: string;
  title: string;
  currency: string;
  entries: Entry[];
  reminder: string;
  kind: string;
};
export const nonce = () =>
  Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), v =>
    v.toString(16).padStart(2, '0'),
  ).join('');
export function projectNote(text: string) {
  // A project entry is one line. Never split a Unicode character at the length limit.
  const line = text
    .replace(
      /[\s\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f]+/g,
      ' ',
    )
    .trim();
  return line.slice(0, 220).replace(/[\ud800-\udbff]$/, '');
}
export function invoiceDraft(text: string) {
  const lines = text
    .split('\n')
    .filter(line => /^(Caja|Caixa) *\|/i.test(line.trim()));
  if (lines.length !== 1) return;
  const fields = lines[0].split('|').map(t => t.trim());
  if (fields.length !== 5) return;
  const [, date, note, currency, amount] = fields;
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
    !Number.isFinite(Date.parse(date)) ||
    new Date(date).toISOString().slice(0, 10) !== date ||
    !note ||
    note.length > 120 ||
    !/^[A-Z]{3}$/.test(currency) ||
    !/^\d{1,12}([.,]\d{1,2})?$/.test(amount) ||
    Number(amount.replace(',', '.')) <= 0
  )
    return;
  return {date, note, currency, amount: amount.replace(',', '.')};
}
export function projectType(text: string) {
  if (
    /facturas?|nota fiscal|notas fiscais|contabil|contas do meu|libro de caja|cobr[eé] |gast[eé] |recebi |gastei |registrar (un )?(ingreso|gasto)/i.test(
      text,
    )
  )
    return 'ledger';
  if (/itinerario|roteiro|viaj|viaje|viagem|aeropuerto|aeroporto/i.test(text))
    return 'trip';
  if (/excel|planilha|proyecto|projeto|guardar (esta|este)|pdf|csv/i.test(text))
    return 'project';
  return '';
}
export function FioProjects({
  ledgerOnly = false,
  br,
  chat,
  invite,
  refresh,
  backRef,
  mascot,
  toTop,
}: {
  ledgerOnly?: boolean;
  br: boolean;
  chat: (book: Book) => void;
  invite: (id: string) => void;
  refresh: () => void;
  mascot?: React.ReactNode;
  backRef?: React.MutableRefObject<null | (() => boolean)>;
  toTop?: () => void;
}) {
  const client = useApolloClient();
  const l = (es: string, pt: string) => (br ? pt : es);
  const [page, setPage] = useState<'list' | 'book' | 'export'>('list');
  const [limit, setLimit] = useState(5);
  const [loaded, setLoaded] = useState(false);
  const [retryable, setRetryable] = useState(false);
  const [notice, setNotice] = useState('');
  const [options, setOptions] = useState(false);
  const [allBooks, setBooks] = useState<Book[]>([]);
  const books = ledgerOnly
    ? allBooks.filter(b => b.kind === 'ledger')
    : allBooks;
  const [id, select] = useState('');
  const kind = 'project';
  const [generated, setGenerated] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef(true),
    pending = useRef(false);
  const book = books.find(b => b.id === id);
  const ledger = (book?.kind || kind) === 'ledger';
  const names: Record<string, string> = {
    ledger: l('Caja', 'Caixa'),
    trip: l('Viaje', 'Viagem'),
    project: l('Cuaderno', 'Caderno'),
  };
  async function run(op: string, fields: Record<string, unknown> = {}) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setRetryable(false);
    setStatus('');
    try {
      const data = {id, version: book?.version, ...fields};
      const r = await client.mutate({
        mutation: PROJECT,
        variables: {op, data: JSON.stringify(data), pt: br},
        fetchPolicy: 'no-cache',
      });
      if (!active.current) return;
      const result = JSON.parse(r.data.fioProject.result);
      if (op === 'list') {
        setLoaded(true);
        setBooks(result);
        if (id && !result.some((p: Book) => p.id === id)) pick('');
        return;
      }
      if (op === 'export') {
        const fmt = fields.format as keyof typeof mime;
        // File reached the app. The share sheet cannot attest to a save or delivery.
        if (result.receipt && result.file) {
          void client.mutate({
            mutation: PROJECT,
            variables: {op: 'received', data: JSON.stringify({receipt: result.receipt}), pt: br},
            fetchPolicy: 'no-cache',
          }).catch(() => undefined);
        }
        await shareProject(fmt, result.file, book?.kind);
        if (!active.current) return;
        setGenerated(result.work);
        refresh();
        return;
      }
      setGenerated('');
      if (op === 'delete') {
        setBooks(prev => prev.filter(b => b.id !== id));
        pick('');
        refresh();
        return;
      }
      setBooks(prev => [result, ...prev.filter(b => b.id !== result.id)]);
      select(result.id);
      refresh();
    } catch (error) {
      if (op === 'export' && active.current) {
        setStatus(exportError(error, br));
        setRetryable(true);
        return;
      }
      if (active.current) setRetryable(true);
      if (active.current)
        setStatus(
          l(
            'No se pudo completar. Actualiza antes de reintentar.',
            'Não foi possível concluir. Atualize antes de tentar novamente.',
          ),
        );
    } finally {
      pending.current = false;
      if (active.current) setBusy(false);
    }
  }
  useEffect(() => {
    active.current = true;
    void run('list');
    return () => {
      active.current = false;
    };
  }, []);
  const types: Record<
    string,
    {
      icon: string;
      bg: string;
      ink: string;
      example: string;
      intro: string;
      hint: string;
    }
  > = {
    ledger: {
      icon: 'bar-chart-2',
      bg: c.flowIn.chip,
      ink: c.primaryDeep,
      example: l('Caja de mi taller', 'Caixa da oficina'),
      intro: l(
        'Registra ingresos y gastos. Fío organiza tus gastos por categoría y por mes.',
        'Anote entradas e saídas. O Fío organiza suas despesas por categoria e por mês.',
      ),
      hint: l('Compra de materiales', 'Compra de materiais'),
    },
    trip: {
      icon: 'map',
      bg: c.flowOut.chip,
      ink: c.flowOut.textSmall,
      example: l('Fin de semana en Cusco', 'Fim de semana em Cusco'),
      intro: l(
        'Guarda un plan por día y comparte el itinerario en PDF.',
        'Salve um plano por dia e compartilhe o roteiro em PDF.',
      ),
      hint: l('Visita al mercado a las 9', 'Visita ao mercado às 9'),
    },
    project: {
      icon: 'edit-3',
      bg: c.warning.background,
      ink: c.warning.text,
      example: l('Ideas para mi negocio', 'Ideias para meu negócio'),
      intro: l(
        'Reúne notas y respuestas de Fío en un documento.',
        'Reúna anotações e respostas do Fío em um documento.',
      ),
      hint: l('Pedir dos presupuestos', 'Pedir dois orçamentos'),
    },
  };
  const selected = book?.kind || kind;
  const type = types[selected];
  const latest = book?.entries[book.entries.length - 1];
  function move(next: typeof page) {
    Keyboard.dismiss();
    setPage(next);
    setRetryable(false);
    setOptions(false);
    setStatus('');
    setNotice('');
    setLimit(5);
    toTop?.();
  }
  function pick(v: string) {
    select(v);
    setGenerated('');
    move(v ? 'book' : 'list');
  }
  function back() {
    if (pending.current) return true;
    if (page === 'list') return false;
    if (page === 'export') move('book');
    else pick('');
    return true;
  }
  useEffect(() => {
    if (backRef) backRef.current = back;
    return () => {
      if (backRef) backRef.current = null;
    };
  });
  const btn = (
    icon: string,
    label: string,
    fn: () => void,
    mode: 'main' | 'flat' | 'danger' | 'normal' = 'normal',
  ) => (
    <Pressable
      accessibilityRole="button"
      key={label}
      onPress={fn}
      disabled={busy}
      style={({pressed}) => [
        s.btn,
        mode === 'main' && s.primary,
        mode === 'flat' && s.flat,
        (busy || pressed) && s.faded,
      ]}>
      <Icon
        name={icon}
        size={18}
        color={
          mode === 'main'
            ? c.white
            : mode === 'danger'
              ? c.error.text
              : c.primaryDeep
        }
      />
      <Text
        style={[
          s.buttonText,
          mode === 'main' && s.white,
          mode === 'danger' && s.danger,
        ]}>
        {label}
      </Text>
    </Pressable>
  );
  const tile = (k: string) => (
    <View style={[s.icon, {backgroundColor: types[k].bg}]}>
      <Icon name={types[k].icon} size={23} color={types[k].ink} />
    </View>
  );
  const headline = (titleText: string, desc: string) => (
    <View style={s.group}>
      <Text style={s.title}>{titleText}</Text>
      <Text style={s.sub}>{desc}</Text>
    </View>
  );
  const banner = (titleText: string, desc: string) => (
    <View style={s.hero}>
      <View style={s.circle} />
      <View style={s.flex}>
        <Text style={s.eyebrow}>FÍO / CONFÍO</Text>
        <Text style={[s.title, s.white]}>{titleText}</Text>
        <Text style={s.light}>{desc}</Text>
      </View>
      {mascot}
    </View>
  );
  const money = (n: number) =>
    (n / 100).toLocaleString(br ? 'pt-BR' : 'es-MX', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  const amounts =
    book?.entries.map(e => Math.round(Number(e.amount || 0) * 100)) || [];
  const settled = amounts.filter((_, i) => !book?.entries[i].pending);
  const income = settled.reduce((v, x) => v + Math.max(0, x), 0),
    out = settled.reduce((v, x) => v - Math.min(0, x), 0);
  const begin = (k: string) =>
    chat({
      kind: k,
      title: names[k],
      id: '',
      entries: [],
      currency: '',
      version: '',
      reminder: '',
    });
  const errors = !!status && (
    <View accessibilityLiveRegion="polite" style={s.error}>
      <Text style={s.danger}>{status}</Text>
      {retryable &&
        btn(
          'refresh-cw',
          l('Actualizar', 'Atualizar'),
          () => run('list'),
          'flat',
        )}
    </View>
  );
  const prev = page !== 'list' && (
    <Pressable accessibilityRole="button" style={s.back} onPress={back}>
      <Icon name="arrow-left" size={16} color={c.primaryDeep} />
      <Text style={s.buttonText}>
        {page === 'export'
          ? book?.title
          : ledgerOnly
            ? l('Mis cajas', 'Meus caixas')
            : l('Mis proyectos', 'Meus projetos')}
      </Text>
    </Pressable>
  );
  const saved = (p: Book) => (
    <View key={p.id} style={[s.card, s.row]}>
      <Pressable
        disabled={busy}
        accessibilityRole="button"
        onPress={() => chat(p)}
        style={[s.row, s.flex]}>
        {tile(p.kind)}
        <View style={s.flex}>
          <Text style={s.name}>{p.title}</Text>
          <Text style={s.sub}>
            {names[p.kind]} {p.currency} · {p.entries.length} ·{' '}
            {l('Abrir chat', 'Abrir chat')}
          </Text>
        </View>
      </Pressable>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={
          l('Archivos y ajustes', 'Arquivos e ajustes') + ' ' + p.title
        }
        disabled={busy}
        style={{padding: 12}}
        onPress={() => pick(p.id)}>
        <Icon
          name={p.reminder ? 'bell' : 'folder'}
          size={22}
          color={c.primaryDeep}
        />
        <Text style={s.caption}>{l('Ver', 'Ver')}</Text>
      </Pressable>
    </View>
  );
  const [expanded, setExpanded] = useState(false);
  return (
    <View style={s.stack}>
      {prev}
      {busy && <ActivityIndicator color={c.primaryDeep} />}
      {!!notice && (
        <Text accessibilityLiveRegion="polite" style={s.notice}>
          {notice}
        </Text>
      )}
      {errors}
      {page === 'list' && loaded && (
        <>
          {banner(
            ledgerOnly
              ? l('Ingresos y gastos', 'Receitas e despesas')
              : l('Proyectos con Fío', 'Projetos com Fío'),
            l(
              'Elige un proyecto o crea uno en el chat. Habla, escribe o adjunta una foto. Fío prepara el registro y tú decides si se guarda.',
              'Escolha um projeto ou crie um no chat. Fale, escreva ou envie uma foto. Fío prepara o registro e você decide se quer salvar.',
            ),
          )}
          {!!books.length && (
            <>
              <Text style={s.heading}>
                {ledgerOnly
                  ? l('Mis cajas', 'Meus caixas')
                  : l('Mis proyectos', 'Meus projetos')}
              </Text>
              {(expanded ? books : books.slice(0, 3)).map(saved)}
              {books.length > 3 &&
                btn(
                  expanded ? 'chevron-up' : 'chevron-down',
                  expanded
                    ? l('Ver menos', 'Ver menos')
                    : l('Ver todos', 'Ver todos') + ' (' + books.length + ')',
                  () => setExpanded(!expanded),
                  'flat',
                )}
            </>
          )}
          {ledgerOnly ? (
            btn(
              'plus-circle',
              l('Crear caja', 'Criar caixa'),
              () => begin('ledger'),
              'main',
            )
          ) : (
            <>
              <Text style={s.heading}>
                {l('Nuevo proyecto', 'Novo projeto')}
              </Text>
              {Object.keys(types).map(k => (
                <Pressable
                  key={k}
                  accessibilityRole="button"
                  disabled={busy}
                  onPress={() => begin(k)}
                  style={({pressed}) => [s.card, pressed && s.faded]}>
                  <View style={s.row}>
                    {tile(k)}
                    <View style={s.flex}>
                      <Text style={s.name}>{names[k]}</Text>
                      <Text style={s.sub}>{types[k].intro}</Text>
                    </View>
                    <Icon name="plus" size={21} color={c.primaryDeep} />
                  </View>
                  <View style={[s.sample, {backgroundColor: types[k].bg}]}>
                    <Text style={[s.caption, {color: types[k].ink}]}>
                      {l('Ej. ', 'Ex. ')}
                      {types[k].example}
                    </Text>
                  </View>
                </Pressable>
              ))}
            </>
          )}
          {btn(
            'refresh-cw',
            l('Actualizar lista', 'Atualizar lista'),
            () => run('list'),
            'flat',
          )}
        </>
      )}
      {book && page === 'book' && (
        <>
          <View style={s.hero}>
            <View style={s.flex}>
              <Text style={s.eyebrow}>
                {names[book.kind].toUpperCase()} · {book.entries.length}{' '}
                {book.entries.length === 1 ? 'REGISTRO' : 'REGISTROS'}
              </Text>
              <Text style={[s.title, s.white]}>{book.title}</Text>
              {ledger ? (
                <>
                  <Text style={s.light}>
                    {l('Saldo sin pendientes', 'Saldo sem pendências')}
                  </Text>
                  <Text style={[s.title, s.white]}>
                    {book.currency} {money(income - out)}
                  </Text>
                  <View style={s.wrap}>
                    <Text style={s.light}>
                      +{money(income)} {l('entradas', 'entradas')}
                    </Text>
                    <Text style={s.light}>
                      −{money(out)} {l('salidas', 'saídas')}
                    </Text>
                  </View>
                </>
              ) : (
                <Text style={s.light}>{type.intro}</Text>
              )}
            </View>
          </View>
          {btn(
            'message-circle',
            l('Continuar con Fío', 'Continuar com Fío'),
            () => chat(book),
            'main',
          )}
          {ledger &&
            !!latest &&
            btn(
              'bar-chart-2',
              l('Análisis y contador', 'Análise e contador'),
              () => chat({...book, openAnalysis: true}),
            )}
          {!latest && (
            <View style={s.tip}>
              <Text style={s.caption}>
                {l('Ejemplo de registro', 'Exemplo de registro')}
              </Text>
              <Text style={s.name}>
                {type.hint}
                {ledger ? '  ·  −' + book.currency + ' 45.00' : ''}
              </Text>
              <Text style={s.sub}>
                {l(
                  'Aún no hay registros. El ejemplo no se guarda.',
                  'Ainda não há registros. O exemplo não é salvo.',
                )}
              </Text>
            </View>
          )}
          {latest
            ? btn(
                'download',
                l(
                  'Exportar a Excel, PDF o CSV',
                  'Exportar para Excel, PDF ou CSV',
                ),
                () => move('export'),
              )
            : ledger
              ? btn('download', l('Plantilla Excel', 'Modelo Excel'), () =>
                  run('export', {format: 'xlsx'}),
                )
              : null}
          {latest && (
            <View style={s.card}>
              <Text style={s.heading}>
                {l('Últimos registros', 'Últimos registros')}
              </Text>
              {book.entries
                .slice(-limit)
                .reverse()
                .map((e, i) => (
                  <View key={book.entries.length - i} style={s.line}>
                    <Text style={s.sub}>{e.date}</Text>
                    <Text style={s.name}>{e.note}</Text>
                    {ledger && (
                      <Text
                        style={[
                          s.caption,
                          {
                            color:
                              Number(e.amount) < 0
                                ? c.flowOut.textSmall
                                : c.flowIn.textSmall,
                          },
                        ]}>
                        {e.pending ? l('Pendiente · ', 'Pendente · ') : ''}
                        {Number(e.amount) < 0 ? '−' : '+'}
                        {book.currency}{' '}
                        {money(Math.abs(amounts[amounts.length - 1 - i]))}
                      </Text>
                    )}
                  </View>
                ))}
              {limit < book.entries.length &&
                btn(
                  'chevron-down',
                  l('Ver más', 'Ver mais'),
                  () => setLimit(limit + 10),
                  'flat',
                )}
            </View>
          )}
          {btn(
            book.reminder ? 'bell-off' : 'bell',
            book.reminder
              ? l('Cancelar aviso', 'Cancelar aviso') + ' · ' + book.reminder
              : l('Recordarme mañana', 'Lembrar amanhã'),
            () => run('remind', {enabled: !book.reminder}),
          )}
          {btn(
            'settings',
            ledgerOnly
              ? l('Administrar caja', 'Gerenciar caixa')
              : l('Administrar proyecto', 'Gerenciar projeto'),
            () => setOptions(!options),
            'flat',
          )}
          {options && (
            <View style={s.card}>
              {latest &&
                btn('rotate-ccw', l('Deshacer último', 'Desfazer último'), () =>
                  Alert.alert(
                    l(
                      '¿Borrar el último registro?',
                      'Excluir o último registro?',
                    ),
                    latest.note,
                    [
                      {text: 'Cancelar'},
                      {
                        text: l('Eliminar', 'Excluir'),
                        style: 'destructive',
                        onPress: () => run('undo'),
                      },
                    ],
                  ),
                )}
              {btn(
                'trash-2',
                ledgerOnly
                  ? l('Eliminar caja', 'Excluir caixa')
                  : l('Eliminar proyecto', 'Excluir projeto'),
                () =>
                  Alert.alert(
                    ledgerOnly
                      ? l(
                          '¿Eliminar la caja y todos sus registros?',
                          'Excluir o caixa e todos os registros?',
                        )
                      : l(
                          '¿Eliminar el proyecto y todos sus registros?',
                          'Excluir o projeto e todos os registros?',
                        ),
                    book.title,
                    [
                      {text: 'Cancelar'},
                      {
                        text: l('Eliminar', 'Excluir'),
                        style: 'destructive',
                        onPress: () => run('delete'),
                      },
                    ],
                  ),
                'danger',
              )}
            </View>
          )}
        </>
      )}
      {book && page === 'export' && (
        <>
          {headline(
            l('Elige un archivo', 'Escolha um arquivo'),
            book.title +
              ' · ' +
              book.entries.length +
              ' ' +
              l('registros', 'registros'),
          )}
          <View style={s.tip}>
            <Icon name="lock" color={c.primaryDeep} size={18} />
            <Text style={s.sub}>
              {l(
                'Incluye todos tus registros. Elige dónde guardarlo o con quién compartirlo en la siguiente pantalla.',
                'Inclui todos os registros. Escolha onde salvar ou com quem compartilhar na próxima tela.',
              )}
            </Text>
          </View>
          {Object.keys(mime).map(format => (
            <Pressable
              key={format}
              disabled={busy}
              accessibilityRole="button"
              onPress={() => run('export', {format})}
              style={({pressed}) => [s.row, s.card, pressed && s.faded]}>
              {tile(
                format === 'xlsx'
                  ? 'ledger'
                  : format === 'csv'
                    ? 'trip'
                    : 'project',
              )}
              <View style={s.flex}>
                <Text style={s.name}>
                  {format === 'xlsx' ? 'Excel · XLSX' : format.toUpperCase()}
                </Text>
                <Text style={s.sub}>
                  {format === 'xlsx'
                    ? ledger
                      ? l(
                          'Resumen y movimientos editables',
                          'Resumo e lançamentos editáveis',
                        )
                      : l('Para editar y ordenar', 'Para editar e ordenar')
                    : format === 'pdf'
                      ? ledger
                        ? l(
                            'Informe de gastos y saldo',
                            'Relatório de despesas e saldo',
                          )
                        : l('Para leer o imprimir', 'Para ler ou imprimir')
                      : l(
                          'Para importar en otra app',
                          'Para importar em outro app',
                        )}
                </Text>
              </View>
              <Icon name="download" color={c.primaryDeep} size={19} />
            </Pressable>
          ))}
          {generated
            ? btn(
                'user-plus',
                l(
                  'Invitar sin adjuntar mi archivo',
                  'Convidar sem anexar meu arquivo',
                ),
                () => invite(generated),
                'flat',
              )
            : null}
        </>
      )}
    </View>
  );
}
const s = StyleSheet.create({
  stack: {gap: 12},
  group: {gap: 6},
  flex: {flex: 1, gap: 5, minWidth: 0},
  row: {flexDirection: 'row', alignItems: 'center', gap: 12},
  wrap: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
  back: {flexDirection: 'row', gap: 6, alignItems: 'center', minHeight: 44},
  hero: {
    overflow: 'hidden',
    borderRadius: 24,
    padding: 18,
    backgroundColor: '#073F3B',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  circle: {
    position: 'absolute',
    width: 205,
    height: 205,
    borderRadius: 103,
    right: -92,
    top: -28,
    backgroundColor: '#10564B',
  },
  eyebrow: {
    fontWeight: '800',
    letterSpacing: 1.5,
    fontSize: 11,
    color: c.primary,
  },
  title: {
    fontSize: 23,
    letterSpacing: -0.55,
    fontWeight: '800',
    color: c.textFlat,
  },
  white: {color: c.white},
  light: {fontSize: 14, lineHeight: 20, color: '#D3F6EB'},
  heading: {fontSize: 18, fontWeight: '800', color: c.textFlat, marginTop: 4},
  card: {
    borderWidth: 1,
    borderColor: c.border,
    borderRadius: 20,
    padding: 15,
    backgroundColor: c.white,
    gap: 12,
  },
  name: {fontWeight: '700', fontSize: 17, color: c.text.primary},
  sub: {fontSize: 14, lineHeight: 20, color: '#475B58'},
  icon: {
    width: 46,
    height: 46,
    borderRadius: 15,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sample: {borderRadius: 10, paddingVertical: 7, paddingHorizontal: 12},
  caption: {fontSize: 14, fontWeight: '700', color: c.primaryDeep},
  tip: {backgroundColor: c.primaryLight, borderRadius: 17, padding: 15, gap: 6},
  btn: {
    flexGrow: 1,
    minHeight: 48,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 14,
    paddingVertical: 12,
    gap: 9,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: c.border,
    backgroundColor: c.white,
  },
  buttonText: {
    fontSize: 15,
    fontWeight: '700',
    color: c.primaryDeep,
    flexShrink: 1,
  },
  primary: {backgroundColor: c.primaryDeep, borderColor: c.primaryDeep},
  flat: {backgroundColor: 'transparent', borderColor: 'transparent'},
  faded: {opacity: 0.6},
  danger: {color: c.error.text},
  error: {
    padding: 12,
    gap: 6,
    borderRadius: 14,
    backgroundColor: c.error.background,
  },
  notice: {
    borderRadius: 14,
    padding: 12,
    fontWeight: '600',
    backgroundColor: c.primaryLight,
    color: c.primaryDeep,
  },
  input: {
    fontSize: 16,
    color: c.textFlat,
    borderRadius: 14,
    borderColor: '#BDCCC8',
    borderWidth: 1,
    padding: 13,
    minHeight: 48,
  },
  line: {gap: 4, paddingVertical: 10, borderTopWidth: 1, borderColor: c.border},
});
