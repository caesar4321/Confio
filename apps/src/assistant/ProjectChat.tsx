import LedgerTools, {type Detail, details} from './LedgerTools';
import React, {useRef, useState} from 'react';
import {
  Alert,
  BackHandler,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import {useApolloClient} from '@apollo/client';
import {mime, shareProject, exportError} from './projectExport';
import Icon from 'react-native-vector-icons/Feather';
import {colors as c} from '../config/theme';
import {type Book, PROJECT, nonce} from './FioProjects';

type Proposal = Detail &
  Pick<Book, 'title' | 'kind' | 'currency'> &
  Partial<Pick<Book, 'id' | 'version'>> & {
    date?: string;
    note?: string;
    amount?: string;
    duplicate?: boolean;
    editKey?: string;
    before?: Detail & {note: string; date: string; amount: string};
  };
export type Scope = {
  book: Book;
  screen: string;
  key: string;
  proposal?: Proposal;
  saved?: boolean;
};
export function openProject(book: Book, br: boolean): Scope {
  const key = nonce();
  return {
    book,
    key,
    screen: [
      'project',
      book.kind,
      book.id || '0',
      br ? 'pt' : 'es',
      key.slice(0, 16) + (book.kind === 'ledger' ? ':v2' : ''),
    ].join(':'),
  };
}
export function proposalFor(scope: Scope, raw?: string): Proposal | undefined {
  if (!raw) return;
  try {
    const row = JSON.parse(raw);
    if (
      row.kind === scope.book.kind &&
      (row.id || '') === scope.book.id &&
      row.title &&
      (!row.id || row.version)
    )
      return row;
  } catch {}
}
export function ProjectChat({
  scope,
  br,
  blocked,
  composing,
  backActive = false,
  lock: sharedLock,
  onBusy,
  change,
}: {
  scope: Scope;
  br: boolean;
  blocked: boolean;
  composing: boolean;
  backActive?: boolean;
  lock?: React.MutableRefObject<boolean>;
  onBusy?: (busy: boolean) => void;
  change: (s?: Scope) => void;
}) {
  const l = (es: string, pt: string) => (br ? pt : es);
  const {book, proposal: p} = scope;
  const client = useApolloClient();
  const initialAnalysis = useRef(!!book.openAnalysis);
  const localLock = useRef(false);
  const lock = sharedLock || localLock;
  const active = useRef(true);
  React.useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const [busy, setBusy] = useState(false);
  React.useEffect(
    () => () => {
      if (lock.current && busy) {
        lock.current = false;
        onBusy?.(false);
      }
    },
    [busy, lock, onBusy],
  );
  const run = async (format?: keyof typeof mime) => {
    if (lock.current || blocked || (!format && !p)) return;
    lock.current = true;
    setBusy(true);
    onBusy?.(true);
    try {
      const data = format
        ? {id: book.id, version: book.version, format}
        : {...p, nonce: scope.key};
      const response = await client.mutate({
        mutation: PROJECT,
        variables: {
          op: format
            ? 'export'
            : book.id
              ? p?.editKey
                ? 'edit'
                : 'add'
              : 'start',
          data: JSON.stringify(data),
          pt: br,
        },
        fetchPolicy: 'no-cache',
      });
      if (!active.current) return;
      const result = JSON.parse(response.data.fioProject.result);
      if (format) {
        // File reached the app. The share sheet cannot attest to a save or delivery.
        if (result.receipt && result.file) {
          void client.mutate({
            mutation: PROJECT,
            variables: {op: 'received', data: JSON.stringify({receipt: result.receipt}), pt: br},
            fetchPolicy: 'no-cache',
          }).catch(() => undefined);
        }
        await shareProject(format, result.file, book.kind);
      } else {
        change({...openProject(result, br), saved: true});
      }
    } catch (error) {
      if (!active.current) return;
      if (String(error).includes('FIO_REFRESH')) {
        Alert.alert(
          'Fío',
          l(
            'La caja cambió. Vuelve a abrirla antes de guardar.',
            'O caixa mudou. Abra novamente antes de salvar.',
          ),
        );
        return;
      }
      if (String(error).includes('FIO_DUPLICATE')) {
        Alert.alert(
          'Fío',
          l('Esta factura ya está en la caja.', 'Esta nota já está no caixa.'),
        );
        return;
      }
      if (format) {
        Alert.alert('Fío', exportError(error, br));
        return;
      }
      Alert.alert(
        'Fío',
        l(
          'No pude completar la acción. Vuelve a abrir el proyecto y revisa los registros antes de repetirla.',
          'Não consegui concluir. Reabra o projeto e confira os registros antes de tentar de novo.',
        ),
      );
    } finally {
      if (active.current) {
        lock.current = false;
        setBusy(false);
        onBusy?.(false);
      }
    }
  };
  const close = () =>
    p || composing
      ? Alert.alert(
          l('¿Salir del proyecto?', 'Sair do projeto?'),
          l('El borrador no se guardará.', 'O rascunho não será salvo.'),
          [
            {text: 'Cancelar', style: 'cancel'},
            {text: l('Salir', 'Sair'), onPress: () => change()},
          ],
        )
      : change();
  React.useEffect(() => {
    if (!backActive) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!blocked && !lock.current) close();
      return true;
    });
    return () => sub.remove();
  }, [backActive, blocked, lock, close]);
  const hint =
    book.kind === 'ledger'
      ? l(
          '“Gasté 80 ' +
            (book.currency || 'MXN') +
            ' en un taxi” o envía una factura.',
          '“Gastei 80 ' +
            (book.currency || 'BRL') +
            ' em um táxi” ou envie uma nota.',
        )
      : book.kind === 'trip'
        ? l(
            '“Mañana a las 9, visita al mercado”',
            '“Amanhã às 9, visita ao mercado”',
          )
        : l(
            '“Anota que debo llamar a Ana mañana”',
            '“Anote que devo ligar para Ana amanhã”',
          );
  return (
    <View style={s.box}>
      <View style={s.row}>
        <Icon name="folder" size={17} color={c.primaryDeep} />
        <Text style={s.head} numberOfLines={1}>
          {!p && scope.saved ? l('Guardado · ', 'Salvo · ') : 'Fío · '}
          {p?.title || book.title} {p?.currency || book.currency}
        </Text>
        <Pressable
          disabled={blocked || busy}
          accessibilityRole="button"
          accessibilityLabel={l('Salir del proyecto', 'Sair do projeto')}
          onPress={close}
          style={s.touch}>
          <Icon name="x" size={20} color={c.primaryDeep} />
        </Pressable>
      </View>
      {busy && (
        <Text accessibilityLiveRegion="polite" style={s.hint}>
          {l('Procesando…', 'Processando…')}
        </Text>
      )}
      {!busy &&
        !blocked &&
        !composing &&
        (p ? (
          <>
            {book.kind === 'ledger' && p.amount && (
              <ScrollView style={{maxHeight: 175}} nestedScrollEnabled>
                {p.before && (
                  <Text style={s.hint}>
                    {l('Antes', 'Antes')} · {p.before.date} · {p.before.note} ·{' '}
                    {p.currency} {p.before.amount} · {details(p.before, br)}
                  </Text>
                )}
                {p.editKey && (
                  <Text style={s.link}>
                    {l('Cambio propuesto', 'Alteração proposta')}
                  </Text>
                )}
                <Text style={s.hint}>
                  {p.date} · {p.note} · {p.currency} {p.amount}
                </Text>
                <Text style={s.hint}>{details(p, br)}</Text>
                <View style={s.row}>
                  {(['business', 'personal'] as const).map(x => (
                    <Pressable
                      key={x}
                      style={s.touch}
                      onPress={() =>
                        change({...scope, proposal: {...p, purpose: x}})
                      }>
                      <Text style={s.link}>
                        {p.purpose === x ? '✓ ' : ''}
                        {x === 'business'
                          ? l('Negocio', 'Negócio')
                          : l('Personal', 'Pessoal')}
                      </Text>
                    </Pressable>
                  ))}
                  {!p.editKey && (
                    <Pressable
                      style={s.touch}
                      onPress={() =>
                        change({
                          ...scope,
                          proposal: {...p, pending: !p.pending},
                        })
                      }>
                      <Text style={s.link}>
                        {p.pending
                          ? l('Pendiente → liquidar', 'Pendente → quitar')
                          : l('Liquidado → pendiente', 'Quitado → pendente')}
                      </Text>
                    </Pressable>
                  )}
                </View>
              </ScrollView>
            )}
            <View style={s.row}>
              <Text style={s.hint}>
                {p.duplicate
                  ? l('Posible duplicado. ', 'Possível duplicata. ')
                  : ''}
                {p.invoice
                  ? l('Verifica el estado de pago.', 'Confira o pagamento.')
                  : l('Corrige por voz o texto.', 'Corrija por voz ou texto.')}
              </Text>
              <Pressable
                accessibilityRole="button"
                onPress={() => change({...scope, proposal: undefined})}
                style={s.touch}>
                <Text style={s.link}>{l('Descartar', 'Descartar')}</Text>
              </Pressable>
              <Pressable
                disabled={busy}
                style={s.save}
                accessibilityRole="button"
                onPress={() => void run()}>
                <Text style={s.white}>
                  {p.editKey
                    ? l('Corregir', 'Corrigir')
                    : p.duplicate
                      ? l('Guardar otra vez', 'Salvar de novo')
                      : l('Guardar', 'Salvar')}
                </Text>
              </Pressable>
            </View>
          </>
        ) : (
          <>
            {book.kind === 'ledger' && (
              <LedgerTools
                book={book}
                br={br}
                initialAnalysis={initialAnalysis}
                sharedLock={lock}
                onBusy={onBusy}
                blocked={blocked || busy}
                propose={proposal => change({...scope, proposal})}
                update={b => change({...scope, book: b})}
              />
            )}
            <Text style={s.hint}>
              {hint}{' '}
              {l(
                'Se guarda el registro, no la foto.',
                'Só o registro é salvo, sem a foto.',
              )}
            </Text>
            <View style={s.row}>
              {(Object.keys(mime) as (keyof typeof mime)[]).map(f =>
                book.id &&
                (book.entries.length > 0 ||
                  (book.kind === 'ledger' && f === 'xlsx')) ? (
                  <Pressable
                    accessibilityRole="button"
                    key={f}
                    disabled={busy}
                    onPress={() => void run(f)}
                    style={s.touch}>
                    <Text style={s.link}>
                      {f === 'xlsx' ? 'Excel' : f.toUpperCase()}
                    </Text>
                  </Pressable>
                ) : null,
              )}
            </View>
          </>
        ))}
    </View>
  );
}
const s = StyleSheet.create({
  box: {
    marginHorizontal: 14,
    borderRadius: 18,
    backgroundColor: c.flowIn.chip,
    paddingHorizontal: 14,
    paddingBottom: 6,
  },
  row: {flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8},
  head: {flex: 1, color: c.primaryDeep, fontWeight: '800', fontSize: 16},
  hint: {flexShrink: 1, color: c.primaryDeep, fontSize: 14, lineHeight: 19},
  touch: {
    minHeight: 42,
    minWidth: 42,
    alignItems: 'center',
    justifyContent: 'center',
  },
  save: {
    backgroundColor: c.primaryDeep,
    paddingHorizontal: 16,
    borderRadius: 22,
    minHeight: 44,
    justifyContent: 'center',
  },
  white: {color: 'white', fontWeight: '700'},
  link: {color: c.primaryDeep, fontWeight: '700'},
});
