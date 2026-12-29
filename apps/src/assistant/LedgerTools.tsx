import React, {useState, useRef, useEffect} from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  NativeModules,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import {SafeAreaProvider, SafeAreaView} from 'react-native-safe-area-context';
import {useApolloClient} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import {withSystemPicker} from '../services/systemPickerGuard';
import {colors as c} from '../config/theme';
import {PROJECT, type Book} from './FioProjects';
import {shareProject} from './projectExport';

export type Detail = {
  key?: string;
  vendor?: string;
  category?: string;
  purpose?: string;
  subtotal?: string;
  taxes?: Record<string, string>;
  pending?: boolean;
  due?: string;
  comment?: string;
  invoice?: string;
};
type Row = Detail & Book['entries'][number];
type Analysis = {
  months: {
    month: string;
    income: string;
    expense: string;
    net: string;
    change: string | null;
    spike: boolean;
  }[];
  receivable: string;
  payable: string;
  unknown: number;
  today: string;
  matches: Record<string, string>;
};
const names: Record<string, string[]> = {
  transport: ['Transporte', 'Transporte'],
  food: ['Comida', 'Alimentação'],
  shopping: ['Compras', 'Compras'],
  lodging: ['Alojamiento', 'Hospedagem'],
  services: ['Servicios', 'Serviços'],
  health: ['Salud', 'Saúde'],
  other: ['Otros', 'Outros'],
};
export function details(row: Detail, br: boolean) {
  return [
    row.vendor,
    row.category && names[row.category]?.[br ? 1 : 0],
    row.purpose === 'business'
      ? br
        ? 'Negócio'
        : 'Negocio'
      : row.purpose === 'personal'
        ? br
          ? 'Pessoal'
          : 'Personal'
        : br
          ? 'Sem uso definido'
          : 'Sin uso definido',
    row.subtotal && 'Subtotal ' + row.subtotal,
    ...Object.entries(row.taxes || {}).map(([k, v]) => k + ' ' + v),
    row.pending && (br ? 'Pendente' : 'Pendiente') + ' ' + (row.due || ''),
  ]
    .filter(Boolean)
    .join(' · ');
}
export default function LedgerTools({
  book,
  br,
  update,
  propose,
  blocked,
}: {
  book: Book;
  br: boolean;
  update: (b: Book) => void;
  propose: (value: any) => void;
  blocked: boolean;
}) {
  const t = (es: string, pt: string) => (br ? pt : es);
  const client = useApolloClient();
  const [info, setInfo] = useState<Analysis>();
  const [busy, setBusy] = useState(false);
  const [limit, setLimit] = useState(20);
  const [pending, setPending] = useState(false);
  const lock = useRef(false);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const api = async (op: string, fields: Record<string, unknown> = {}) => {
    const r = await client.mutate({
      mutation: PROJECT,
      variables: {
        op,
        pt: br,
        data: JSON.stringify({id: book.id, version: book.version, ...fields}),
      },
      fetchPolicy: 'no-cache',
    });
    return JSON.parse(r.data.fioProject.result);
  };
  const run = async (fn: () => Promise<void>) => {
    if (lock.current || blocked || !live.current) return;
    lock.current = true;
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      const msg = String(e);
      if (live.current)
        Alert.alert(
          'Fío',
          msg.includes('FIO_CURRENCY')
            ? t(
                'La moneda no coincide con esta caja.',
                'A moeda não corresponde ao caixa.',
              )
            : msg.includes('FIO_REFRESH')
              ? t(
                  'Vuelve a abrir la caja actualizada.',
                  'Abra o caixa atualizado novamente.',
                )
              : t(
                  'No pude completar la acción. Revisa la caja o el archivo (máx. 512 KB).',
                  'Não consegui concluir. Confira o caixa ou arquivo (máx. 512 KB).',
                ),
        );
    } finally {
      lock.current = false;
      if (live.current) setBusy(false);
    }
  };
  const change = (op: string, fields: Record<string, unknown>) =>
    run(async () => {
      const b = await api(op, fields);
      if (live.current) {
        setInfo(undefined);
        update(b);
      }
    });
  const confirm = (text: string, yes: () => void) =>
    Alert.alert('Fío', text, [
      {text: 'Cancelar', style: 'cancel'},
      {text: t('Continuar', 'Continuar'), onPress: yes},
    ]);
  const pick = (xml: boolean) =>
    confirm(
      xml
        ? t(
            'Elige un CFDI 4.0 o NF-e 4.00 XML para enviarlo a Confío y revisar los datos. No valida el sello fiscal.',
            'Escolha um XML CFDI 4.0 ou NF-e 4.00 para enviar ao Confío e revisar. Não valida a assinatura fiscal.',
          )
        : t(
            'Importa Revision.csv con comentarios. Solo se actualizan las observaciones.',
            'Importe Revision.csv com comentários. Só as observações serão atualizadas.',
          ),
      () =>
        run(async () => {
          const file = await withSystemPicker<string | null>(() =>
            (Platform.OS === 'ios'
              ? NativeModules.FioDocuments
              : NativeModules.MediaPicker
            ).pickLedger(),
          );
          if (file === null || !live.current) return;
          if (!file) throw Error();
          const result = await api(xml ? 'xml' : 'review', {file});
          if (!live.current) return;
          if (xml) {
            const show = (income: boolean) =>
              propose({
                ...result,
                amount: income ? result.amount.slice(1) : result.amount,
              });
            Alert.alert(
              result.vendor,
              result.date +
                ' · ' +
                result.currency +
                ' ' +
                result.amount.slice(1),
              [
                {text: 'Cancelar', style: 'cancel'},
                {
                  text: t('Ingreso', 'Receita'),
                  onPress: () => live.current && show(true),
                },
                {
                  text: t('Gasto', 'Despesa'),
                  onPress: () => live.current && show(false),
                },
              ],
            );
          } else {
            const items = book.entries.filter(
              (e: Row) => e.key && result[e.key],
            );
            const preview = items
              .slice(0, 3)
              .map((e: Row) => e.note + ' — ' + result[e.key!])
              .join('\n');
            confirm(
              t('Reemplazar comentarios en ', 'Substituir comentários em ') +
                items.length +
                ' ' +
                t('registros', 'registros') +
                '?\n' +
                preview,
              () => change('feedback', {file}),
            );
          }
        }),
    );
  const pack = (scope: string) =>
    confirm(
      t(
        'Vas a compartir un ZIP con el nombre de la caja, importes, fechas, conceptos, proveedores, impuestos y comentarios. Revisa el destinatario.',
        'Você vai compartilhar um ZIP com o nome do caixa, valores, datas, descrições, fornecedores, impostos e comentários. Confira o destinatário.',
      ),
      () =>
        run(async () => {
          const r = await api('package', {scope});
          if (live.current) await shareProject('zip', r.file, 'ledger');
        }),
    );
  const btn = (label: string, onPress: () => void, selected = false) => (
    <Pressable
      key={label}
      accessibilityRole="button"
      disabled={busy || blocked}
      onPress={onPress}
      style={[s.btn, selected && s.on]}>
      <Text style={[s.label, selected && s.white]}>{label}</Text>
    </Pressable>
  );
  const rows = (book.entries as Row[])
    .filter(e => !pending || e.pending)
    .reverse();
  return (
    <>
      <View style={s.line}>
        {btn('XML', () => pick(true))}
        {!!book.id &&
          btn(t('Análisis y contador', 'Análise e contador'), () =>
            run(async () => {
              const result = await api('analysis');
              if (live.current) setInfo(result);
            }),
          )}
        {busy && <ActivityIndicator color={c.primaryDeep} />}
      </View>
      {info && (
        <Modal
          visible
          animationType="slide"
          onRequestClose={() => {
            if (!busy) setInfo(undefined);
          }}>
          <SafeAreaProvider>
            <SafeAreaView style={s.area}>
              <View style={s.nav}>
                <Text style={s.title} numberOfLines={1}>
                  {book.title} · {book.currency}
                </Text>
                <Pressable
                  disabled={busy}
                  onPress={() => setInfo(undefined)}
                  accessibilityLabel={t('Volver', 'Voltar')}
                  hitSlop={12}>
                  <Icon name="x" size={25} color={c.primaryDeep} />
                </Pressable>
              </View>
              {busy && <ActivityIndicator color={c.primaryDeep} />}
              <ScrollView contentContainerStyle={s.content}>
                <View style={s.hero}>
                  <Text style={s.white}>Confío / Fío</Text>
                  <Text style={[s.title, s.white]}>
                    {t(
                      'Resultado estimado · Negocio',
                      'Resultado estimado · Negócio',
                    )}
                  </Text>
                  <Text style={s.white}>
                    {t(
                      'Solo cobros y pagos de negocio. Sin clasificar',
                      'Só recebimentos e pagamentos do negócio. Sem classificação',
                    )}{' '}
                    · {info.unknown}
                  </Text>
                  {info.months.slice(0, 6).map(m => (
                    <View key={m.month} style={s.period}>
                      <Text style={s.white}>
                        {m.month} +{m.income} −{m.expense}
                      </Text>
                      <Text style={[s.title, s.white]}>
                        {book.currency} {m.net}
                      </Text>
                      {m.change !== null && (
                        <Text style={{color: m.spike ? '#FFE29D' : '#D7F8E9'}}>
                          {m.spike ? '⚠ ' : ''}
                          {t(
                            'Gasto vs. mes anterior',
                            'Despesa vs. mês anterior',
                          )}{' '}
                          {m.change}%
                        </Text>
                      )}
                    </View>
                  ))}
                </View>
                <Text style={s.title}>
                  {t('Por cobrar', 'A receber')} · {info.receivable}{' '}
                  {t('Por pagar', 'A pagar')} · {info.payable}
                </Text>
                <View style={s.card}>
                  <Text style={s.title}>
                    {t('Para tu contador', 'Para seu contador')}
                  </Text>
                  <Text>
                    {t(
                      'Excel, PDF y CSV. Pide que te devuelvan Revision.csv con notas en Comentario en 90 días.',
                      'Excel, PDF e CSV. Peça Revision.csv de volta com notas em Comentario em até 90 dias.',
                    )}
                  </Text>
                  <View style={s.line}>
                    {book.entries.some((r: Row) => r.purpose === 'business') &&
                      btn(
                        t('ZIP · Solo negocio', 'ZIP · Só negócio'),
                        () => pack('business'),
                        true,
                      )}
                    {!!book.entries.length &&
                      btn(
                        t(
                          'ZIP · Todo, incluso personal',
                          'ZIP · Tudo, inclusive pessoal',
                        ),
                        () => pack('all'),
                      )}
                    {btn(t('Leer revisión', 'Ler revisão'), () => pick(false))}
                  </View>
                </View>
                <View style={s.line}>
                  {btn(t('Todos', 'Todos'), () => setPending(false), !pending)}
                  {btn(
                    t('Pendientes', 'Pendentes'),
                    () => setPending(true),
                    pending,
                  )}
                </View>
                <Text>
                  {t(
                    'Confío compara fecha, moneda e importe. Una coincidencia no confirma el pago.',
                    'O Confío compara data, moeda e valor. Uma coincidência não confirma o pagamento.',
                  )}
                </Text>
                {rows.slice(0, limit).map(e => (
                  <View style={s.card} key={e.key}>
                    <Text style={s.label}>
                      {e.date} · {book.currency} {e.amount}
                    </Text>
                    <Text style={s.title}>{e.note}</Text>
                    <Text>{details(e, br)}</Text>
                    {e.comment && <Text>✎ {e.comment}</Text>}
                    {info.matches[e.key!] && (
                      <Text style={s.label}>
                        {info.matches[e.key!] === 'possible'
                          ? t(
                              'Posible coincidencia en Confío',
                              'Possível correspondência no Confío',
                            )
                          : t(
                              'Coincidencia ambigua',
                              'Correspondência ambígua',
                            )}
                      </Text>
                    )}
                    <View style={s.line}>
                      {btn(
                        t('Negocio', 'Negócio'),
                        () =>
                          change('classify', {key: e.key, purpose: 'business'}),
                        e.purpose === 'business',
                      )}
                      {btn(
                        t('Personal', 'Pessoal'),
                        () =>
                          change('classify', {key: e.key, purpose: 'personal'}),
                        e.purpose === 'personal',
                      )}
                      {e.pending &&
                        btn(
                          t('Marcar como liquidado', 'Marcar como quitado'),
                          () =>
                            confirm(
                              t(
                                '¿Registrar hoy como fecha de pago? No mueve dinero.',
                                'Registrar hoje como data do pagamento? Não movimenta dinheiro.',
                              ),
                              () => change('settle', {key: e.key}),
                            ),
                        )}
                    </View>
                    {Number(e.amount) < 0 && (
                      <View style={s.line}>
                        {Object.keys(names).map(k =>
                          btn(
                            names[k][br ? 1 : 0],
                            () => change('classify', {key: e.key, category: k}),
                            e.category === k,
                          ),
                        )}
                      </View>
                    )}
                  </View>
                ))}
                {rows.length > limit &&
                  btn(t('Ver más', 'Ver mais'), () => setLimit(limit + 20))}
              </ScrollView>
            </SafeAreaView>
          </SafeAreaProvider>
        </Modal>
      )}
    </>
  );
}
const s = StyleSheet.create({
  area: {flex: 1, backgroundColor: '#F1F7F5'},
  content: {padding: 16, gap: 14, paddingBottom: 42},
  nav: {
    padding: 18,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    backgroundColor: 'white',
  },
  line: {flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6},
  hero: {borderRadius: 22, padding: 20, gap: 10, backgroundColor: '#123B38'},
  period: {
    borderTopWidth: 1,
    borderTopColor: '#41645F',
    paddingTop: 10,
    gap: 4,
  },
  title: {fontSize: 18, fontWeight: '800', flexShrink: 1, color: '#123B38'},
  white: {color: 'white'},
  card: {borderRadius: 18, padding: 16, gap: 9, backgroundColor: 'white'},
  btn: {
    borderRadius: 14,
    minHeight: 40,
    paddingHorizontal: 10,
    justifyContent: 'center',
    backgroundColor: '#D7F8E9',
  },
  on: {backgroundColor: '#08765D'},
  label: {color: '#065F46', fontWeight: '700', fontSize: 14},
});
