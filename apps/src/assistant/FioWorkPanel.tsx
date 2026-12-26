import React, {useEffect, useRef, useState} from 'react';
import {
  ActivityIndicator,
  Image,
  Alert,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import {SafeAreaView} from 'react-native-safe-area-context';
import {gql, useMutation, useQuery} from '@apollo/client';
import QRCode from 'react-native-qrcode-svg';
import ViewShot from 'react-native-view-shot';
import Share from 'react-native-share';
import FioScene, {type Scene} from './FioScene';
import {fioCopy, cents, clock, formatParts, type Work} from './fioTasks';
import {buildInviteLink} from '../utils/inviteLinks';

import {listenImport, unpack, type Incoming} from './fioImport';
const START = gql`
  mutation FioStart {
    fioStart {
      ok
    }
  }
`;
const READ = gql`
  mutation FioReadShared($kind: String!, $value: String!, $pt: Boolean!) {
    fioReadShared(kind: $kind, value: $value, pt: $pt) {
      result
      item {
        id
        kind
        createdAt
      }
    }
  }
`;
const BOARD = gql`
  query FioBoard {
    fioBoard {
      username
      entryPath
      pending
      suggested
      recent {
        id
        kind
        messageId
        createdAt
      }
      week {
        kind
        count
      }
    }
  }
`;
const PREPARE = gql`
  mutation FioPrepare($nonce: String!, $people: Int!, $total: Int!, $excluded: Int!, $trip: Boolean!) {
    fioPrepare(nonce: $nonce, people: $people, total: $total, excluded: $excluded, trip: $trip) {
      item {
        id
        kind
        messageId
        createdAt
      }
      parts
    }
  }
`;
const PREVIEW = gql`
  mutation FioPreview($id: ID!) {
    fioPreview(workId: $id) {
      token
      username
      kind
    }
  }
`;
const TAP = gql`
  mutation FioTap($token: String!) {
    fioTap(token: $token) {
      ok
    }
  }
`;
const poses: Record<string, Scene> = {
  deal: 'deal',
  quote: 'negotiate',
  trip: 'welcome',
  mail: 'brief',
  group: 'search',
  search: 'search',
  week: 'sleep',
};
type Board = {
  entryPath?: string;
  recent: Work[];
  pending: string[];
  suggested?: string;
  username: string;
  week: {kind: string; count: number}[];
};
type Preview = {
  token: string;
  link: string;
  kind: string;
  body: string;
  detail: string;
};
type Choice = {label: string; run: () => void};
type Props = {
  recommendations?: Choice[];
  connect?: () => void;
  example?: 'reply' | 'trip' | 'split';
  dismiss?: () => void;
  onComplete?: () => void;
  embedded?: boolean;
  br: boolean;
  lastId?: string;
  openSeq: number;
  lastBody?: string;
  onDraft: (text: string) => void;
  inline: boolean;
};
const nonce = () =>
  Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), b =>
    b.toString(16).padStart(2, '0'),
  ).join('');

function Button({label, run, light = false}: {label: string; run: () => void; light?: boolean}) {
  return (
    <Pressable
      accessibilityRole="button"
      onPress={run}
      style={({pressed}) => [s.btn, light && s.light, pressed && {opacity: 0.65}]}>
      <Text style={[s.btnText, light && s.ink]}>{label}</Text>
    </Pressable>
  );
}

export default function FioWorkPanel({
  embedded,
  recommendations,
  connect,
  br,
  lastId,
  lastBody,
  openSeq,
  onDraft,
  inline,
  example,
  dismiss,
  onComplete,
}: Props) {
  const l = (es: string, pt: string) => (br ? pt : es);
  const copy = fioCopy(br);
  const [page, setPage] = useState<string>(example || '');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [names, setNames] = useState(
    example === 'trip' ? (br ? 'Mercado\nMuseu\nCafé' : 'Mercado\nMuseo\nCafé') : '',
  );
  const [total, setTotal] = useState(example === 'split' ? '90' : example === 'trip' ? '09:00' : '');
  const [extra, setExtra] = useState(example === 'trip' ? '60' : '');
  const [people, setPeople] = useState(example === 'split' ? '3' : '2');
  const [details, setDetails] = useState('');
  const [reveal, setReveal] = useState(false);
  const [calculation, setCalculation] = useState<{
    item: Work;
    lines: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const shot = useRef<ViewShot>(null);
  const seenSeq = useRef(openSeq);
  const {
    data,
    refetch,
    loading: boardLoading,
  } = useQuery<{fioBoard: Board}>(BOARD, {
    fetchPolicy: 'no-cache',
    pollInterval: page === 'home' ? 30000 : 0,
  });
  const [start] = useMutation(START, {fetchPolicy: 'no-cache'});
  const [read] = useMutation(READ, {fetchPolicy: 'no-cache'});
  const [input, setInput] = useState(
    example === 'reply'
      ? br
        ? 'Você pode cobrir meu turno amanhã?'
        : '¿Puedes cubrir mi turno mañana?'
      : '',
  );
  const [answer, setAnswer] = useState<{result: string; item: Work} | null>(null);
  const [receipt, setReceipt] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [prepare] = useMutation(PREPARE, {fetchPolicy: 'no-cache'});
  const [issue] = useMutation(PREVIEW, {fetchPolicy: 'no-cache'});
  const [tap] = useMutation(TAP, {fetchPolicy: 'no-cache'});
  const board = data?.fioBoard;
  const connectAfterDismiss = useRef(false);
  const menu = (local: Choice[] = []) => {
    if (!recommendations) return null;
    const options = [...local, ...recommendations];
    const unique = options.filter(
      (option, i) =>
        options.findIndex(o => o.label.trim().toLowerCase() === option.label.trim().toLowerCase()) === i,
    );
    return (
      <View style={s.wrap} testID="fio-home-menu">
        {unique.slice(0, 3).map(item => (
          <Pressable key={item.label} accessibilityRole="button" style={s.quick} onPress={item.run}>
            <Text style={s.choice}>{item.label}</Text>
          </Pressable>
        ))}
        <Pressable
          accessibilityRole="button"
          style={[s.quick, s.more]}
          onPress={() => {
            setPage('home');
            if (!board) void refetch?.().catch(() => {});
          }}>
          <Text style={s.kicker}>{l('+ Más tareas', '+ Mais tarefas')}</Text>
        </Pressable>
      </View>
    );
  };
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const timer = setTimeout(() => {
      void refetch?.().catch(() => {});
    }, 400);
    return () => clearTimeout(timer);
  }, [lastId, refetch]);
  useEffect(() => {
    if (openSeq > seenSeq.current) {
      seenSeq.current = openSeq;
      setPage('home');
      void refetch?.().catch(() => {});
    }
  }, [openSeq, refetch]);
  const logged = useRef(false);
  useEffect(() => {
    if (!embedded || !board?.entryPath || !inline || logged.current) return;
    logged.current = true;
    void start().catch(() => {
      logged.current = false;
    });
  }, [embedded, board?.entryPath, inline, start]);
  useEffect(() => {
    if (embedded && board && !page && !busy) return listenImport(importTask);
  }, [embedded, !!board, page, busy]);
  if (!board && embedded)
    return (
      <>
        {menu()}
        {!!page &&
          (boardLoading ? (
            <ActivityIndicator />
          ) : (
            <Button
              light
              label={l('Reintentar', 'Tentar de novo')}
              run={() => void refetch?.().catch(() => {})}
            />
          ))}
      </>
    );
  if (!board)
    return example && dismiss ? (
      <View style={{padding: 12}}>
        {boardLoading ? (
          <ActivityIndicator />
        ) : (
          <Text>{l('Fío no está disponible.', 'Fío indisponível.')}</Text>
        )}
        <Button light label={l('Cerrar', 'Fechar')} run={dismiss} />
      </View>
    ) : null;
  const recent = board.recent;
  const newest = recent.find(x => x.messageId && x.messageId === lastId);
  const suggested =
    board.suggested === 'deal' ? 'quote' : board.suggested === 'week' ? 'split' : board.suggested;
  const tasks = Array.from(
    new Set([
      suggested,
      'split',
      'reply',
      'screen',
      'audio',
      'trip',
      'group',
      'quote',
      'mail',
      'rate',
      'month',
      'brief',
      'search',
    ]),
  ).filter((k): k is string => !!k && !!copy[k]);
  const count = board.week.reduce((n, v) => n + v.count, 0);
  const weekly = board.week.map(v => v.count + ' × ' + copy[v.kind]?.title).join('\n');
  const trip = page === 'trip';
  const go = (next: string) => {
    if (lock.current) return;
    setPage(next);
    setInput('');
    setAnswer(null);
    setReceipt(false);
    setReviewed(false);
    setPreview(null);
    setReveal(false);
    setDetails('');
    setCalculation(null);
    setNames('');
    setTotal(next === 'trip' ? '09:00' : '');
    setExtra(next === 'trip' ? '60' : '');
    setPeople('2');
  };
  function importTask(item: Incoming) {
    go(item.kind === 'receipt' ? 'split' : item.kind);
    setInput(item.value);
  }
  const paste = async () => {
    try {
      const clipboard = require('@react-native-clipboard/clipboard').default;
      const value = unpack(await clipboard.getString(), input);
      if (value) {
        importTask(value);
        return;
      }
    } catch {}
    Alert.alert(l('Vuelve a compartir el archivo.', 'Compartilhe o arquivo novamente.'));
  };
  const pick = async () => {
    const picker = require('react-native-image-picker');
    const options = {
      mediaType: 'photo',
      includeBase64: true,
      quality: 0.75,
      maxWidth: 1440,
      maxHeight: 1440,
      selectionLimit: 1,
    };
    try {
      const result = await picker.launchImageLibrary(options);
      if (result.didCancel) return;
      const value = result.assets?.[0]?.base64;
      if (!value || value.length > 2400000) throw new Error();
      setReceipt(false);
      setInput(value);
    } catch {
      Alert.alert(l('Elige otra imagen.', 'Escolha outra imagem.'));
    }
  };
  const analyze = () =>
    guarded(async () => {
      if (!input.trim()) return;
      try {
        const r = await read({
          variables: {
            kind: page === 'split' ? 'receipt' : page,
            value: input.trim(),
            pt: br,
          },
        });
        const value = r.data.fioReadShared;
        if (page === 'split') {
          setTotal(value.result);
          setReceipt(true);
          setReviewed(false);
        } else {
          setAnswer(value);
          onComplete?.();
          setInput('');
        }
        void refetch?.().catch(() => {});
      } catch (e) {
        const msg = String(e);
        Alert.alert(
          msg.includes('FIO_LIMIT')
            ? l('Límite diario alcanzado. Prueba mañana.', 'Limite diário atingido. Tente amanhã.')
            : msg.includes('FIO_DURATION')
              ? l('El audio debe durar hasta 60 segundos.', 'Use um áudio de até 60 segundos.')
              : l(
                  'No pude leerlo. Revisa el archivo o introduce el total a mano.',
                  'Não consegui ler. Confira o arquivo ou digite o total.',
                ),
        );
      }
    });
  const back = () => {
    if (example && dismiss) {
      if (page === 'preview') setPage(example);
      else dismiss();
      return;
    }
    go(page === 'home' ? '' : 'home');
  };
  const action = (key: string) => {
    const prompt = copy[key]?.prompt;
    if (prompt) {
      go('');
      onDraft(prompt);
    } else go(key);
  };
  async function guarded(fn: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      if (!/cancel|dismiss/i.test(String(e)))
        Alert.alert(l('No salió. Inténtalo de nuevo.', 'Não deu certo. Tente de novo.'));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  const calc = () =>
    guarded(async () => {
      if (receipt && !reviewed) {
        Alert.alert(l('Confirma el total del recibo.', 'Confirme o total da conta.'));
        return;
      }
      const stops = names
        .split('\n')
        .map(x => x.trim())
        .filter(Boolean);
      const n = trip ? stops.length : Number(people);
      const amount = trip ? clock(total) : cents(total);
      const except = trip ? Number(extra) : cents(extra || '0');
      if (
        !Number.isInteger(n) ||
        n < 2 ||
        n > (trip ? 12 : 30) ||
        stops.length > n ||
        amount < 0 ||
        except < 0 ||
        !Number.isInteger(except) ||
        (trip
          ? except < 5 || except > 360 || amount + (n - 1) * except >= 1440
          : amount < n || except > amount || amount > 100000000)
      ) {
        Alert.alert(l('Revisa las cantidades y los horarios.', 'Confira os valores e horários.'));
        return;
      }
      const r = await prepare({
        variables: {
          nonce: nonce(),
          people: n,
          total: amount,
          excluded: except,
          trip,
        },
      });
      const {item, parts} = r.data.fioPrepare;
      setCalculation({item, lines: formatParts(parts, stops, trip, br)});
      onComplete?.();
      void refetch?.().catch(() => {});
    });
  const share = (id: string, lines = '') =>
    guarded(async () => {
      const r = await issue({variables: {id}});
      const {token, username, kind} = r.data.fioPreview;
      if (kind === 'group' && newest?.id === id && lastBody) lines = lastBody.slice(0, 440);
      const link = buildInviteLink({
        username,
        utm: {
          utm_medium: 'fio',
          utm_source: 'system',
          utm_campaign: kind,
          utm_term: token,
        },
      });
      setPreview({token, kind, link, body: copy[kind].lead, detail: lines});
      setDetails('');
      setReveal(false);
      setPage('preview');
    });
  const external = () =>
    guarded(async () => {
      if (!preview || !shot.current?.capture) return;
      const uri = await shot.current.capture();
      const res = await tap({variables: {token: preview.token}});
      if (!res.data.fioTap.ok) throw new Error('expired');
      await Share.open({
        url: uri,
        type: 'image/png',
        filename: 'Fio-Confio',
        failOnCancel: false,
        message: [preview.body, reveal ? preview.detail : '', details.trim(), preview.link]
          .filter(Boolean)
          .join('\n\n'),
      });
    });
  const headline = l('Lo que hizo Fío', 'O que o Fío fez');
  const previewText = l('Vista previa', 'Prévia');
  const empty = l('¿Qué hacemos juntos?', 'O que vamos fazer juntos?');
  const shareLabel = l('Preparar para compartir', 'Preparar para compartilhar');
  const date = (v: Work) => new Date(v.createdAt).toLocaleDateString(br ? 'pt-BR' : 'es-MX');
  return (
    <>
      {inline && (!embedded || recommendations || (newest && copy[newest.kind])) && (
        <View style={s.entry}>
          {menu(
            board.entryPath && !board.week.some(v => v.kind !== 'brief' && v.count > 0)
              ? (board.entryPath === 'new' ? ['reply', 'split'] : ['rate', 'split']).map(k => ({
                  label: copy[k].title,
                  run: () => action(k),
                }))
              : [],
          )}
          {newest && copy[newest.kind] && !recommendations ? (
            <Pressable accessibilityRole="button" onPress={() => go('home')} style={s.hero}>
              <FioScene size={122} scene={poses[newest.kind] || 'brief'} />
              <View style={s.flex}>
                <Text style={s.kicker}>Fío · Confío</Text>
                <Text style={s.title}>{copy[newest.kind].title}</Text>
                <Text style={s.small}>{l('Ver mis resultados', 'Ver meus resultados')} ›</Text>
              </View>
            </Pressable>
          ) : (
            !embedded && (
              <Button
                light
                run={() => go('home')}
                label={
                  (count
                    ? headline + '  ·  ' + count
                    : l('Probar una tarea con Fío', 'Testar uma tarefa com o Fío')) + '  ›'
                }
              />
            )
          )}
          {!embedded && count >= 3 && new Date().getDay() === 0 && !newest && (
            <Button label={copy.week.title + '  ↗'} run={() => share('week', weekly)} />
          )}
          {!embedded && suggested && copy[suggested] && !recent.length && (
            <Button
              label={l('Probar ahora', 'Experimentar agora') + ' · ' + copy[suggested].title}
              run={() => action(suggested)}
            />
          )}
        </View>
      )}
      <Modal
        visible={!!page}
        animationType="slide"
        onRequestClose={back}
        onDismiss={() => {
          if (connectAfterDismiss.current) {
            connectAfterDismiss.current = false;
            connect?.();
          }
        }}>
        <SafeAreaView style={s.screen}>
          <View style={s.nav}>
            <Text style={s.title}>
              {page === 'home'
                ? embedded
                  ? l('Más tareas', 'Mais tarefas')
                  : headline
                : page === 'paste'
                  ? 'Fío'
                  : page === 'preview'
                    ? previewText
                    : copy[page]?.title}
            </Text>
            <Pressable accessibilityRole="button" disabled={busy} onPress={back} hitSlop={12}>
              <Text style={s.kicker}>{page === 'home' ? l('Cerrar', 'Fechar') : l('Volver', 'Voltar')}</Text>
            </Pressable>
          </View>
          <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={s.flex}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.pad}>
              {page === 'paste' && <Button label={l('Pegar y revisar', 'Colar e revisar')} run={paste} />}
              {['reply', 'screen', 'audio', 'split'].includes(page) && !answer && !calculation && (
                <>
                  {page === 'reply' && (
                    <TextInput
                      multiline
                      maxLength={4000}
                      style={s.input}
                      value={input}
                      onChangeText={setInput}
                      placeholder={l('Pega el mensaje aquí', 'Cole a mensagem aqui')}
                    />
                  )}
                  {page === 'audio' && (
                    <Text style={s.text}>
                      {input
                        ? l(
                            'Audio recibido. Un audio de hasta 60 s por día.',
                            'Áudio recebido. Um áudio de até 60 s por dia.',
                          )
                        : l(
                            'En WhatsApp, selecciona el audio y elige Compartir → Confío. Hasta 60 s y 1,5 MB.',
                            'No WhatsApp, selecione o áudio e toque em Compartilhar → Confío. Até 60 s e 1,5 MB.',
                          )}
                    </Text>
                  )}
                  {(page === 'screen' || page === 'split') && (
                    <>
                      <Button
                        light
                        run={pick}
                        label={
                          page === 'split'
                            ? l('Leer foto del recibo', 'Ler foto da conta')
                            : l('Elegir captura', 'Escolher print')
                        }
                      />
                      {!!input && (
                        <Image
                          style={{height: 160}}
                          resizeMode="contain"
                          source={{uri: 'data:image/jpeg;base64,' + input}}
                        />
                      )}
                    </>
                  )}
                  {!!input.trim() && !receipt && (
                    <>
                      <Text style={s.small}>
                        {l(
                          'Se enviará a la IA para analizarlo. Comparte solo lo autorizado, sin claves ni datos sensibles. Nadie recibirá una respuesta automática.',
                          'Será enviado à IA para análise. Compartilhe só o que for autorizado, sem senhas nem dados sensíveis. Nenhuma resposta será enviada automaticamente.',
                        )}
                      </Text>
                      <Button
                        run={analyze}
                        label={l('Enviar a Fío para analizar', 'Enviar ao Fío para analisar')}
                      />
                    </>
                  )}
                  {receipt && (
                    <Button
                      light
                      run={() => setReviewed(true)}
                      label={
                        reviewed
                          ? l('Total confirmado ✓', 'Total confirmado ✓')
                          : l('Revisé el total de abajo · Confirmar', 'Conferi o total abaixo · Confirmar')
                      }
                    />
                  )}
                </>
              )}
              {answer && (
                <>
                  <Text style={s.kicker}>{l('Revisa antes de usar', 'Confira antes de usar')}</Text>
                  <Text style={s.text} selectable>
                    {answer.result}
                  </Text>
                  <Button
                    light
                    label={l('Copiar solo el texto', 'Copiar só o texto')}
                    run={() => require('@react-native-clipboard/clipboard').default.setString(answer.result)}
                  />
                  <Button label={shareLabel} run={() => share(answer.item.id, answer.result)} />
                </>
              )}
              {page === 'home' && (
                <>
                  <View style={s.hero}>
                    <FioScene
                      scene={board.pending.length ? 'negotiate' : count ? 'brief' : 'welcome'}
                      size={132}
                    />
                    <View style={s.flex}>
                      <Text style={s.kicker}>{l('ÚLTIMOS 7 DÍAS', 'ÚLTIMOS 7 DIAS')}</Text>
                      <Text style={s.big}>{count || '🐾'}</Text>
                      <Text style={s.text}>
                        {count ? l('resultados de Fío', 'resultados do Fío') : empty}
                      </Text>
                    </View>
                  </View>
                  {board.pending.map(k => (
                    <Text key={k} style={s.text}>
                      {l('En curso', 'Em andamento')} · {k === 'mail' ? 'Email' : 'WhatsApp'}
                    </Text>
                  ))}
                  {count >= 3 && (
                    <Button label={copy.week.title + '  ↗'} run={() => share('week', weekly)} />
                  )}
                  <Text style={s.title}>{empty}</Text>
                  <View style={s.wrap}>
                    {tasks.map(k => (
                      <Button key={k} light={k !== tasks[0]} label={copy[k].title} run={() => action(k)} />
                    ))}
                  </View>
                  {embedded && (
                    <Button
                      light
                      label={l('Enviar dinero', 'Enviar dinheiro')}
                      run={() => {
                        go('');
                        onDraft(l('Quiero enviar dinero', 'Quero enviar dinheiro'));
                      }}
                    />
                  )}
                  {connect && (
                    <Button
                      light
                      label={l('WhatsApp, correo y calendario', 'WhatsApp, e-mail e calendário')}
                      run={() => {
                        if (busy) return;
                        connectAfterDismiss.current = Platform.OS === 'ios';
                        go('');
                        if (Platform.OS !== 'ios') connect();
                      }}
                    />
                  )}
                  {!!recent.length && (
                    <Text style={s.title}>{l('Resultados recientes', 'Resultados recentes')}</Text>
                  )}
                  {recent.map(
                    v =>
                      copy[v.kind] && (
                        <Pressable
                          key={v.id}
                          accessibilityRole="button"
                          onPress={() => share(v.id)}
                          style={s.row}>
                          <View style={s.flex}>
                            <Text style={s.text}>{copy[v.kind].title}</Text>
                            <Text style={s.small}>{date(v)}</Text>
                          </View>
                          <Text style={s.kicker}>{previewText} ↗</Text>
                        </Pressable>
                      ),
                  )}
                </>
              )}
              {(trip || page === 'split') &&
                (!calculation ? (
                  <>
                    <Text style={s.text}>
                      {trip
                        ? l(
                            'Paradas en orden, una por línea (2–12).',
                            'Paradas em ordem, uma por linha (2–12).',
                          )
                        : l('Total de la cuenta · misma moneda', 'Total da conta · mesma moeda')}
                    </Text>
                    {trip ? (
                      <TextInput
                        multiline
                        style={s.input}
                        value={names}
                        onChangeText={setNames}
                        maxLength={320}
                        placeholder={'Centro\nMuseo\nCafé'}
                      />
                    ) : (
                      <TextInput
                        style={s.input}
                        value={total}
                        onChangeText={v => {
                          setTotal(v);
                          setReviewed(false);
                        }}
                        placeholder="100,00"
                        keyboardType="decimal-pad"
                      />
                    )}
                    <Text style={s.text}>
                      {trip ? l('Salida (HH:MM)', 'Saída (HH:MM)') : l('Personas (2–30)', 'Pessoas (2–30)')}
                    </Text>
                    <TextInput
                      style={s.input}
                      keyboardType={trip ? 'default' : 'number-pad'}
                      value={trip ? total : people}
                      onChangeText={trip ? setTotal : setPeople}
                    />
                    <Text style={s.text}>
                      {trip
                        ? l('Minutos entre paradas', 'Minutos entre paradas')
                        : l(
                            'Del total, ¿cuánto NO comparte la primera persona?',
                            'Do total, quanto a primeira pessoa NÃO divide?',
                          )}
                    </Text>
                    <TextInput
                      style={s.input}
                      keyboardType="decimal-pad"
                      value={extra}
                      onChangeText={setExtra}
                      placeholder="0"
                    />
                    {!trip && (
                      <TextInput
                        style={s.input}
                        value={names}
                        onChangeText={setNames}
                        multiline
                        maxLength={320}
                        placeholder={l('Nombres opcionales, uno por línea', 'Nomes opcionais, um por linha')}
                      />
                    )}
                    <Button
                      run={calc}
                      label={trip ? l('Crear horario', 'Montar horários') : l('Calcular', 'Calcular')}
                    />
                  </>
                ) : (
                  <>
                    <FioScene scene={trip ? 'welcome' : 'brief'} size={142} />
                    <Text style={s.title}>{copy[page].lead}</Text>
                    <Text selectable style={s.text}>
                      {calculation.lines}
                    </Text>
                    <Text style={s.small}>
                      {l(
                        'Estos detalles solo están aquí hasta cerrar.',
                        'Estes detalhes ficam aqui só até fechar.',
                      )}
                    </Text>
                    <Button run={() => share(calculation.item.id, calculation.lines)} label={shareLabel} />
                    <Button light run={() => setCalculation(null)} label={l('Editar', 'Editar')} />
                  </>
                ))}
              {page === 'preview' && preview && (
                <>
                  <ViewShot ref={shot} options={{format: 'png', quality: 1}} style={s.poster}>
                    <Text style={s.kicker}>Fío / Confío</Text>
                    <FioScene
                      size={154}
                      active={false}
                      scene={
                        preview.kind === 'week' && count >= 10
                          ? 'sleep'
                          : preview.kind === 'week'
                            ? 'welcome'
                            : poses[preview.kind] || 'brief'
                      }
                    />
                    <Text style={s.title}>{preview.body}</Text>
                    {reveal && <Text style={s.text}>{preview.detail}</Text>}
                    {!!details.trim() && <Text style={s.text}>{details.trim()}</Text>}
                    <QRCode value={preview.link} size={128} quietZone={9} color="#093C37" />
                    <Text style={s.kicker}>{l('Pruébalo en Confío', 'Experimente no Confío')}</Text>
                    <Text style={s.small}>@{board.username}</Text>
                  </ViewShot>
                  <Text style={s.small}>
                    {l(
                      'El enlace identifica tu usuario. Revisa lo que vas a compartir.',
                      'O link identifica seu usuário. Confira o que vai compartilhar.',
                    )}
                  </Text>
                  {preview.kind === 'group' && !!preview.detail && (
                    <>
                      <Text style={s.small}>
                        {l(
                          'Revisa el resumen privado y elimina nombres o datos sensibles. Solo se comparte si lo incluyes.',
                          'Revise o resumo privado e remova nomes ou dados sensíveis. Só será compartilhado se você incluir.',
                        )}
                      </Text>
                      <TextInput
                        multiline
                        maxLength={440}
                        style={s.input}
                        value={preview.detail}
                        onChangeText={detail => setPreview({...preview, detail})}
                      />
                    </>
                  )}
                  {!!preview.detail && (
                    <Button
                      light
                      run={() => setReveal(!reveal)}
                      label={
                        reveal
                          ? l('Ocultar detalles', 'Ocultar detalhes')
                          : l('Incluir detalles en la tarjeta', 'Incluir detalhes no cartão')
                      }
                    />
                  )}
                  <TextInput
                    style={s.input}
                    multiline
                    maxLength={440}
                    value={details}
                    onChangeText={setDetails}
                    placeholder={l(
                      'Añade solo lo que quieras hacer público',
                      'Adicione só o que quiser tornar público',
                    )}
                  />
                  <Button label={l('Compartir…', 'Compartilhar…')} run={external} />
                </>
              )}
              {busy && <ActivityIndicator color="#086655" />}
            </ScrollView>
          </KeyboardAvoidingView>
        </SafeAreaView>
      </Modal>
    </>
  );
}
const s = StyleSheet.create({
  screen: {flex: 1, backgroundColor: '#FAFCF9'},
  flex: {flex: 1},
  pad: {padding: 20, gap: 15, paddingBottom: 60},
  quick: {
    paddingHorizontal: 14,
    paddingVertical: 10,
    minHeight: 44,
    justifyContent: 'center',
    borderRadius: 22,
    borderWidth: 1,
    borderColor: '#E5E7EB',
    backgroundColor: '#FFFFFF',
  },
  choice: {color: '#123B39', fontSize: 15},
  more: {borderColor: '#D1FAE5', backgroundColor: '#ECFDF5'},
  entry: {marginVertical: 6, gap: 6, alignSelf: 'stretch'},
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderColor: '#DCEAE5',
  },
  nav: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: 20,
  },
  hero: {
    backgroundColor: '#DFF8EE',
    borderRadius: 24,
    padding: 12,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  poster: {
    backgroundColor: '#E3FAF1',
    borderRadius: 25,
    padding: 22,
    alignItems: 'center',
    gap: 14,
  },
  big: {fontSize: 38, fontWeight: '800', color: '#103A36'},
  title: {fontSize: 19, fontWeight: '700', color: '#123B39', flexShrink: 1},
  kicker: {fontSize: 14, fontWeight: '700', color: '#106654'},
  text: {fontSize: 16, lineHeight: 23, color: '#153F3C'},
  small: {fontSize: 13, lineHeight: 19, color: '#45655F'},
  wrap: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
  btn: {
    borderRadius: 18,
    paddingHorizontal: 16,
    paddingVertical: 13,
    alignItems: 'center',
    backgroundColor: '#05614F',
  },
  light: {backgroundColor: '#DEF4EA'},
  ink: {color: '#10534B'},
  btnText: {fontSize: 15, color: '#FFF', fontWeight: '600'},
  input: {
    borderWidth: 1,
    borderColor: '#9EBEB4',
    backgroundColor: '#fff',
    borderRadius: 14,
    padding: 14,
    fontSize: 16,
    color: '#103A36',
  },
});
