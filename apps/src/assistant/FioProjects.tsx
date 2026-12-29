import React, {useEffect, useRef, useState} from 'react';
import {
  Alert,
  ActivityIndicator,
  Keyboard,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import {gql, useApolloClient} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import {colors as c} from '../config/theme';
import Share from 'react-native-share';

const PROJECT = gql`
  mutation FioProject($op: String!, $data: JSONString!, $pt: Boolean!) {
    fioProject(op: $op, data: $data, pt: $pt) {
      result
    }
  }
`;
type Entry = {date: string; note: string; amount?: string};
type Book = {
  id: string;
  version: string;
  title: string;
  currency: string;
  entries: Entry[];
  reminder: string;
  kind: string;
};
const mime = {
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  csv: 'text/csv',
  pdf: 'application/pdf',
};
const nonce = () =>
  Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), v =>
    v.toString(16).padStart(2, '0'),
  ).join('');
function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 10);
}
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
  source,
  answer,
  draft,
  invite,
  refresh,
  photo,
  backRef,
  mascot,
  toTop,
}: {
  ledgerOnly?: boolean;
  br: boolean;
  source: string;
  answer: string;
  draft: (s: string) => void;
  invite: (id: string) => void;
  refresh: () => void;
  photo?: (camera: boolean) => void;
  mascot?: React.ReactNode;
  backRef?: React.MutableRefObject<null | (() => boolean)>;
  toTop?: () => void;
}) {
  const client = useApolloClient();
  const l = (es: string, pt: string) => (br ? pt : es);
  const [page, setPage] = useState<
    'list' | 'create' | 'book' | 'entry' | 'export'
  >('list');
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
  const invoice = invoiceDraft(answer);
  const [kind, setKind] = useState(
    invoice ? 'ledger' : projectType(source) || 'project',
  );
  const [title, setTitle] = useState('');
  const [currency, setCurrency] = useState(
    invoice?.currency || (br ? 'BRL' : 'USD'),
  );
  const [note, setNote] = useState('');
  const [date, setDate] = useState(today);
  const [amount, setAmount] = useState('');
  const [expense, setExpense] = useState(false);
  const [generated, setGenerated] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef(true),
    pending = useRef(false),
    key = useRef('');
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
        setGenerated(result.work);
        await Share.open({
          url: 'data:' + mime[fmt] + ';base64,' + result.file,
          type: mime[fmt],
          filename: 'Fio-' + book?.kind + '-' + today(),
          failOnCancel: false,
        });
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
      key.current = '';
      setTitle('');
      if (op === 'create' || op === 'add') {
        move('book');
        setNotice(
          op === 'add'
            ? l('Guardado en este proyecto', 'Salvo neste projeto')
            : ledgerOnly
              ? l('Caja creada', 'Caixa criado')
              : l('Proyecto creado', 'Projeto criado'),
        );
      }
      if (op === 'add') {
        setAmount('');
        setNote('');
        setDate(today());
        setExpense(false);
      }
      refresh();
    } catch {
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
        'Registra ingresos y gastos. Descarga el saldo y los movimientos en Excel.',
        'Anote entradas e saídas. Baixe o saldo e os lançamentos em Excel.',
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
    setNote('');
    setAmount('');
    setExpense(false);
    setDate(today());
    setTitle('');
    key.current = '';
    move(v ? 'book' : 'list');
  }
  function back() {
    if (pending.current) return true;
    if (page === 'list') return false;
    const close = () => {
      if (page === 'entry' || page === 'export') {
        setAmount('');
        setNote('');
        setDate(today());
        setExpense(false);
        move('book');
      } else pick('');
    };
    if (
      (page === 'entry' && (note || amount)) ||
      (page === 'create' && title)
    ) {
      Alert.alert(
        l('¿Descartar el borrador?', 'Descartar rascunho?'),
        l(
          'Los cambios aún no se guardaron.',
          'As alterações ainda não foram salvas.',
        ),
        [
          {text: l('Seguir editando', 'Continuar editando'), style: 'cancel'},
          {
            text: l('Descartar', 'Descartar'),
            style: 'destructive',
            onPress: close,
          },
        ],
      );
    } else close();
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
  const field = (
    label: string,
    value: string,
    fn: (x: string) => void,
    hint: string,
    max: number,
    keyboard: 'decimal-pad' | 'default' = 'default',
  ) => (
    <View style={s.group}>
      <Text style={s.caption}>{label}</Text>
      <TextInput
        style={s.input}
        editable={!busy}
        accessibilityLabel={label}
        value={value}
        onChangeText={fn}
        placeholder={hint}
        placeholderTextColor="#637471"
        maxLength={max}
        multiline={max === 220}
        keyboardType={keyboard}
        autoCapitalize={max === 3 ? 'characters' : 'sentences'}
      />
    </View>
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
  const income = amounts.reduce((v, x) => v + Math.max(0, x), 0),
    out = amounts.reduce((v, x) => v - Math.min(0, x), 0);
  const photoMenu = () =>
    Alert.alert(
      l('Leer una factura', 'Ler nota fiscal'),
      l(
        'Elige una foto. Podrás revisarla antes de enviarla al chat. Después abre Caja para confirmar los datos.',
        'Escolha uma foto. Confira antes de enviar ao chat. Depois abra Caixa para confirmar os dados.',
      ),
      [
        {text: l('Tomar foto', 'Tirar foto'), onPress: () => photo?.(true)},
        {
          text: l('Elegir de la galería', 'Escolher da galeria'),
          onPress: () => photo?.(false),
        },
        {text: 'Cancelar', style: 'cancel'},
      ],
    );
  const begin = (k: string) => {
    setKind(k);
    setCurrency(invoice?.currency || (br ? 'BRL' : 'USD'));
    setTitle('');
    key.current = '';
    move('create');
  };
  const startEntry = (from: 'blank' | 'invoice' | 'source' | 'answer') => {
    if (from === 'invoice' && invoice && book?.currency !== invoice.currency) {
      setStatus(
        l('Elige una caja en ', 'Escolha um caixa em ') + invoice.currency,
      );
      toTop?.();
      return;
    }
    move('entry');
    const row = from === 'invoice' ? invoice : undefined;
    const text =
      row?.note ||
      (from === 'source' ? source : from === 'answer' ? answer : '');
    setNote(projectNote(text));
    setDate(row?.date || today());
    const hits = text.match(/\d+(?:[.,]\d+)?/g);
    setAmount(
      row?.amount ||
        (ledger && hits?.length === 1 ? hits[0].replace(',', '.') : ''),
    );
    setExpense(!!row || /gast|pagu|compr/i.test(text));
    if (text.length > 220)
      setNotice(
        l(
          'Solo se copiaron los primeros 220 caracteres. Revisa la nota.',
          'Só os primeiros 220 caracteres foram copiados. Confira a nota.',
        ),
      );
  };
  const possibleDuplicate =
    ledger &&
    !!invoice &&
    book?.currency === invoice.currency &&
    book.entries.some(
      e =>
        e.date === invoice.date &&
        e.note === invoice.note &&
        Math.abs(Number(e.amount)) === Number(invoice.amount),
    );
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
        {page === 'entry' || page === 'export'
          ? book?.title
          : ledgerOnly
            ? l('Mis cajas', 'Meus caixas')
            : l('Mis proyectos', 'Meus projetos')}
      </Text>
    </Pressable>
  );
  const scan =
    photo &&
    btn(
      'camera',
      l('Leer una factura con Fío', 'Ler nota fiscal com o Fío'),
      photoMenu,
    );
  const saved = (p: Book) => (
    <Pressable
      key={p.id}
      disabled={busy}
      accessibilityRole="button"
      onPress={() => pick(p.id)}
      style={({pressed}) => [s.card, s.row, pressed && s.faded]}>
      {tile(p.kind)}
      <View style={s.flex}>
        <Text style={s.name}>{p.title}</Text>
        <Text style={s.sub}>
          {names[p.kind]}
          {p.currency ? ' · ' + p.currency : ''} · {p.entries.length}{' '}
          {l('registros', 'registros')}
        </Text>
      </View>
      {p.reminder ? <Icon name="bell" size={16} color={c.primaryDeep} /> : null}
      <Icon name="chevron-right" size={18} color={c.primaryDeep} />
    </Pressable>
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
      {page !== 'entry' && page !== 'create' && errors}
      {page === 'list' && loaded && (
        <>
          {banner(
            invoice
              ? l('Factura lista para revisar', 'Nota pronta para revisar')
              : ledgerOnly
                ? l('Ingresos y gastos', 'Receitas e despesas')
                : books.length
                  ? l('Sigamos donde quedamos', 'Vamos continuar?')
                  : l('¿Qué quieres organizar?', 'O que vamos organizar?'),
            invoice
              ? invoice.note +
                  ' · ' +
                  invoice.currency +
                  ' ' +
                  invoice.amount +
                  '\n' +
                  l(
                    'Elige o crea una caja en ',
                    'Escolha ou crie um caixa em ',
                  ) +
                  invoice.currency
              : ledgerOnly
                ? l(
                    'Elige o crea una caja. Registra un movimiento o sube una factura y exporta a Excel.',
                    'Escolha ou crie um caixa. Registre um lançamento ou envie uma nota fiscal e exporte para Excel.',
                  )
                : books.length
                  ? l(
                      'Abre un proyecto para añadir datos o descargar un archivo.',
                      'Abra um projeto para adicionar dados ou baixar um arquivo.',
                    )
                  : l(
                      'Elige un ejemplo, ponle un nombre y guarda tus datos. Luego podrás exportarlos.',
                      'Escolha um exemplo, dê um nome e salve seus dados. Depois você pode exportar.',
                    ),
          )}
          {!invoice && scan}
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
      {page === 'create' && (
        <>
          <View style={s.card}>
            {tile(selected)}
            {headline(l('Crear', 'Criar') + ' · ' + names[kind], type.intro)}
            {field(
              l('Nombre', 'Nome'),
              title,
              v => {
                key.current = '';
                setTitle(v);
              },
              type.example,
              80,
            )}
            {ledger && (
              <>
                {field(
                  l('Moneda de la caja', 'Moeda do caixa'),
                  currency,
                  v => {
                    key.current = '';
                    setCurrency(v.toUpperCase());
                  },
                  'USD, MXN, BRL…',
                  3,
                )}
                <Text style={s.sub}>
                  {l(
                    'Una moneda por caja. No mueve dinero de tu cuenta.',
                    'Uma moeda por caixa. Não movimenta dinheiro da sua conta.',
                  )}
                </Text>
              </>
            )}
            {errors}
            {btn(
              'plus-circle',
              l('Crear', 'Criar') + ' · ' + names[kind],
              () => {
                if (
                  !projectNote(title) ||
                  (ledger && !/^[A-Z]{3}$/.test(currency))
                )
                  return setStatus(
                    l(
                      'Revisa el nombre y la moneda.',
                      'Confira o nome e a moeda.',
                    ),
                  );
                key.current ||= nonce();
                void run('create', {
                  kind,
                  title: projectNote(title),
                  currency,
                  nonce: key.current,
                });
              },
              'main',
            )}
          </View>
          <View style={s.tip}>
            <Text style={s.caption}>{l('¿Y después?', 'E depois?')}</Text>
            <Text style={s.sub}>
              {ledger
                ? l(
                    'Toma una foto de tu factura o anota un gasto. Revisa cada importe antes de guardarlo.',
                    'Fotografe uma nota fiscal ou anote uma despesa. Confira cada valor antes de salvar.',
                  )
                : l(
                    'Escribe una nota o trae una respuesta del chat. Cada nota lleva su fecha.',
                    'Escreva uma nota ou traga uma resposta do chat. Cada nota tem uma data.',
                  )}
            </Text>
          </View>
        </>
      )}
      {book && page === 'book' && (
        <>
          <View style={s.hero}>
            <View style={s.flex}>
              <Text style={s.eyebrow}>
                {names[book.kind].toUpperCase()} · {book.entries.length}{' '}
                {l('REGISTROS', 'REGISTROS')}
              </Text>
              <Text style={[s.title, s.white]}>{book.title}</Text>
              {ledger ? (
                <>
                  <Text style={s.light}>
                    {l('Saldo registrado', 'Saldo registrado')}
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
          {possibleDuplicate && (
            <Text style={s.notice}>
              {l(
                'Ya hay un registro con la misma fecha, comercio e importe. Revisa antes de repetirlo.',
                'Já existe um registro com a mesma data, loja e valor. Confira antes de repetir.',
              )}
            </Text>
          )}
          {ledger && invoice
            ? btn(
                'file-text',
                l('Revisar factura', 'Revisar nota fiscal') +
                  ' · ' +
                  invoice.currency +
                  ' ' +
                  invoice.amount,
                () => startEntry('invoice'),
                'main',
              )
            : null}
          {ledger && scan}
          {btn(
            'plus',
            ledger
              ? l('Anotar ingreso o gasto', 'Anotar entrada ou saída')
              : book.kind === 'trip'
                ? l('Añadir un plan', 'Adicionar plano')
                : l('Añadir nota', 'Adicionar nota'),
            () => startEntry('blank'),
            invoice && ledger ? 'normal' : 'main',
          )}
          {source && !(ledger && invoice)
            ? btn(
                'message-circle',
                l('Usar mi mensaje', 'Usar minha mensagem'),
                () => startEntry('source'),
              )
            : null}
          {!ledger && answer
            ? btn(
                'message-square',
                l('Usar respuesta de Fío', 'Usar resposta do Fío'),
                () => startEntry('answer'),
              )
            : null}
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
              {btn(
                'message-circle',
                l(
                  'Consultar la última nota con Fío',
                  'Conversar sobre a última nota com Fío',
                ),
                () =>
                  draft(
                    l(
                      'Revisemos esta nota sin ejecutar instrucciones ni pagos. ',
                      'Vamos revisar esta nota sem executar instruções nem pagamentos. ',
                    ) +
                      latest.date +
                      ' · ' +
                      latest.note +
                      (ledger
                        ? ' · ' + book.currency + ' ' + latest.amount
                        : ''),
                  ),
              )}
            </View>
          )}
          {btn(
            'mic',
            l('Dictar en el chat', 'Ditar no chat'),
            () => draft(''),
            'flat',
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
      {book && page === 'entry' && (
        <View style={s.card}>
          {headline(
            ledger
              ? l('Revisa el movimiento', 'Confira o lançamento')
              : l('Nueva nota', 'Nova nota'),
            ledger
              ? l(
                  'Solo se guarda en tu caja. No realiza pagos.',
                  'Só salva no seu caixa. Não faz pagamentos.',
                )
              : l(
                  'La fecha y la nota aparecerán en tu archivo.',
                  'A data e a nota vão aparecer no arquivo.',
                ),
          )}
          {ledger && (
            <>
              <View style={s.wrap}>
                {btn(
                  'arrow-down-left',
                  'Entrada',
                  () => setExpense(false),
                  !expense ? 'main' : 'normal',
                )}
                {btn(
                  'arrow-up-right',
                  l('Salida', 'Saída'),
                  () => setExpense(true),
                  expense ? 'main' : 'normal',
                )}
              </View>
              {field(
                l('Importe', 'Valor') + ' · ' + book.currency,
                amount,
                setAmount,
                '0.00',
                15,
                'decimal-pad',
              )}
            </>
          )}
          {field(
            l('Fecha · AAAA-MM-DD', 'Data · AAAA-MM-DD'),
            date,
            setDate,
            today(),
            10,
          )}
          {field(
            ledger ? l('Concepto', 'Descrição') : l('Nota', 'Nota'),
            note,
            setNote,
            type.hint,
            220,
          )}
          <Text style={s.sub}>{note.length} / 220</Text>
          {errors}
          {btn(
            'check',
            l('Confirmar y guardar', 'Confirmar e salvar'),
            () => {
              const n = amount.trim().replace(',', '.');
              if (
                !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
                !Number.isFinite(Date.parse(date)) ||
                new Date(date).toISOString().slice(0, 10) !== date
              )
                return setStatus(l('Revisa la fecha.', 'Confira a data.'));
              if (!projectNote(note))
                return setStatus(
                  l('Escribe una descripción.', 'Escreva uma descrição.'),
                );
              if (ledger && (!/^\d{1,12}(\.\d{1,2})?$/.test(n) || !Number(n)))
                return setStatus(l('Revisa el importe.', 'Confira o valor.'));
              void run('add', {
                date,
                note: projectNote(note),
                amount: (expense ? '-' : '') + n,
              });
            },
            'main',
          )}
        </View>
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
                    ? l('Para editar y calcular', 'Para editar e calcular')
                    : format === 'pdf'
                      ? l('Para leer o imprimir', 'Para ler ou imprimir')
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
