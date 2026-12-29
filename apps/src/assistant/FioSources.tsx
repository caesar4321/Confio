import React, {useState} from 'react';
import {View, Text, Pressable, StyleSheet, TextInput, ActivityIndicator} from 'react-native';
import {gql, useQuery, useMutation} from '@apollo/client';
import {GET_WHATSAPP, PREPARE_WHATSAPP_REPLY, type WhatsAppLink} from './whatsapp/api';
import {GET_MAILBOX, type Mailbox} from './mailbox/api';

const PREVIEW = gql`
  mutation AssistantMailFioPreview($id: ID!, $pt: Boolean!) {
    fioMailReplyPreview(mailId: $id, pt: $pt) {
      sender
      draft
    }
  }
`;
type Source = 'wa' | 'mail' | 'paste';
type Props = {
  br: boolean;
  source: Source;
  change: (s: Source) => void;
  connect?: () => void;
  finish: (draft?: string) => void;
  lock: (v: boolean) => void;
};
export default function FioSources({br, source, change, connect, finish, lock}: Props) {
  const l = (es: string, pt: string) => (br ? pt : es);
  const wa = source === 'wa';
  const notices = useQuery<{whatsAppLink: WhatsAppLink}>(GET_WHATSAPP, {skip: !wa, fetchPolicy: 'no-cache'});
  const mail = useQuery<{agentMailbox: Mailbox}>(GET_MAILBOX, {
    skip: source !== 'mail',
    variables: {limit: 20},
    fetchPolicy: 'no-cache',
  });
  const [prepare] = useMutation(PREPARE_WHATSAPP_REPLY, {fetchPolicy: 'no-cache'});
  const [preview] = useMutation(PREVIEW, {fetchPolicy: 'no-cache'});
  const [id, select] = useState('');
  const [words, setWords] = useState('');
  const [sender, setSender] = useState('');
  const [error, warn] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = React.useRef(false);
  const reset = () => {
    select('');
    setWords('');
    setSender('');
    warn('');
  };
  const renew = wa && notices.data?.whatsAppLink?.consentOutdated;
  const rows = wa
    ? (!renew && notices.data?.whatsAppLink?.state === 'linked' ? notices.data.whatsAppLink.notices : [])?.map(v => ({
        id: v.id,
        name: v.chat,
        body: v.preview || v.summary,
        at: v.createdAt,
      }))
    : mail.data?.agentMailbox?.mails
        ?.filter(v => !v.sent && !v.codeUsed && v.verifiedDomain)
        .map(v => ({id: v.id, name: v.sender, body: v.subject, at: v.receivedAt}));
  const picked = rows?.find(r => r.id === id);
  const current = wa ? notices : mail;
  async function run() {
    if (!picked || guard.current) return;
    guard.current = true;
    setBusy(true);
    let handoff: (() => void) | undefined;
    lock(true);
    warn('');
    try {
      if (wa) {
        const res = await prepare({
          variables: {noticeId: id, instructions: words.trim()},
          refetchQueries: ['GetAssistantThread'],
        });
        if (!res.data?.prepareWhatsAppReply?.success) throw Error();
        handoff = () => finish();
      } else if (!sender) {
        const response = await preview({variables: {id, pt: br}});
        const item = response.data?.fioMailReplyPreview;
        if (!item?.sender || !item.draft) throw Error();
        setSender(item.sender);
        setWords(item.draft);
      } else {
        handoff = () => finish(
          l(
            'Prepara una respuesta al último correo firmado de ',
            'Prepare uma resposta ao último e-mail assinado de ',
          ) +
            sender +
            l(
              '. Muéstrame el destinatario y el borrador antes de enviar. Texto que revisé: ',
              '. Mostre o destinatário e o rascunho antes de enviar. Texto revisado: ',
            ) +
            JSON.stringify(words.trim()),
        );
      }
    } catch {
      warn(
        wa
          ? l('Revisa el chat antes de reintentar.', 'Confira o chat antes de tentar de novo.')
          : l(
              'Elige el último correo firmado de ese remitente, sin códigos ni enlaces de acceso.',
              'Escolha o último e-mail assinado desse remetente, sem códigos ou links de acesso.',
            ),
      );
    } finally {
      guard.current = false;
      lock(false);
      setBusy(false);
    }
    // The parent rejects navigation until its submission lock is released.
    handoff?.();
  }
  return (
    <View style={{gap: 10}}>
      <View style={s.tabs}>
        {(['wa', 'mail', 'paste'] as const).map(key => (
          <Pressable
            key={key}
            accessibilityRole="tab"
            accessibilityState={{selected: source === key}}
            disabled={busy}
            onPress={() => {
              reset();
              change(key);
            }}
            style={[s.tab, source === key && s.white]}
          >
            <Text style={s.label}>
              {key === 'wa' ? 'WhatsApp' : key === 'mail' ? l('Correo', 'E-mail') : l('Pegar', 'Colar')}
            </Text>
          </Pressable>
        ))}
      </View>
      {source !== 'paste' && (
        <>
          <Text style={s.note}>
            {wa
              ? l('Avisos importantes de tu WhatsApp vinculado.', 'Avisos importantes do WhatsApp conectado.')
              : l(
                  'Correos recientes verificados de tu buzón Confío.',
                  'E-mails recentes verificados da sua caixa Confío.',
                )}
          </Text>
          {current.loading ? (
            <ActivityIndicator />
          ) : current.error ? (
            <Pressable onPress={() => void current.refetch().catch(() => {})}>
              <Text style={s.label}>{l('Reintentar', 'Tentar de novo')}</Text>
            </Pressable>
          ) : renew ? (
            <Text style={s.note}>{l('Renueva el permiso de WhatsApp.', 'Renove a permissão do WhatsApp.')}</Text>
          ) : !rows?.length ? (
            <Text style={s.note}>{l('Sin mensajes disponibles.', 'Nenhuma mensagem disponível.')}</Text>
          ) : (
            (picked ? [picked] : rows).map(r => (
              <Pressable
                key={r.id}
                disabled={busy}
                accessibilityRole="button"
                style={[s.row, picked && {borderColor: '#008665'}]}
                onPress={() => {
                  reset();
                  if (!picked) select(r.id);
                }}
              >
                <Text style={s.label} numberOfLines={2}>
                  {r.name}
                </Text>
                <Text style={s.note} numberOfLines={3}>
                  {r.body}
                </Text>
                <Text style={s.date}>
                  {new Date(r.at).toLocaleString(br ? 'pt-BR' : 'es-MX')}{' '}
                  {picked ? l(' · Cambiar', ' · Trocar') : ''}
                </Text>
              </Pressable>
            ))
          )}
          {picked && (
            <>
              {(wa || !!sender) && (
                <TextInput
                  style={s.editor}
                  editable={!busy}
                  maxLength={wa ? 500 : 1500}
                  multiline
                  placeholder={l('¿Qué quieres decirle?', 'O que você quer dizer?')}
                  value={words}
                  onChangeText={setWords}
                />
              )}
              <Text style={s.note}>
                {l(
                  'Fío analizará el mensaje elegido. Revisa el borrador y el destinatario en el chat. No se envía nada automáticamente.',
                  'O Fío vai analisar a mensagem escolhida. Confira o rascunho e o destinatário no chat. Nada será enviado automaticamente.',
                )}
              </Text>
              {!!error && <Text accessibilityRole="alert">{error}</Text>}
              <Pressable
                accessibilityRole="button"
                disabled={busy || ((wa || !!sender) && !words.trim())}
                onPress={run}
                style={[s.cta, (wa || !!sender) && !words.trim() && {opacity: 0.5}]}
              >
                {busy ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <Text style={s.ctaText}>
                    {sender
                      ? l('Revisé el texto · Llevar al chat', 'Revisei o texto · Levar ao chat')
                      : wa
                        ? l('Preparar borrador en el chat', 'Preparar rascunho no chat')
                        : l('Crear borrador con Fío', 'Criar rascunho com o Fío')}
                  </Text>
                )}
              </Pressable>
            </>
          )}
          {!picked && connect && (
            <Pressable accessibilityRole="button" style={s.tab} onPress={connect}>
              <Text style={s.label}>{l('Conexiones y permisos', 'Conexões e permissões')} →</Text>
            </Pressable>
          )}
        </>
      )}
    </View>
  );
}
const s = StyleSheet.create({
  tabs: {flexDirection: 'row', borderRadius: 18, padding: 4, backgroundColor: '#DFEFE9'},
  tab: {flex: 1, alignItems: 'center', justifyContent: 'center', minHeight: 44, borderRadius: 14},
  white: {backgroundColor: 'white'},
  label: {fontSize: 14, color: '#085B4A', fontWeight: '700'},
  row: {
    borderWidth: 1,
    borderColor: '#DAE5E0',
    backgroundColor: 'white',
    borderRadius: 18,
    padding: 15,
    gap: 5,
  },
  note: {fontSize: 15, color: '#354D49', lineHeight: 22},
  date: {fontSize: 12, color: '#576D67'},
  editor: {
    color: '#102E2B',
    minHeight: 92,
    textAlignVertical: 'top',
    padding: 14,
    borderRadius: 16,
    backgroundColor: 'white',
    fontSize: 16,
  },
  cta: {backgroundColor: '#03634F', borderRadius: 18, padding: 16, alignItems: 'center'},
  ctaText: {fontWeight: '700', color: 'white', fontSize: 15},
});

const WA_STATE = gql`
  query FioConnectionWhatsApp {
    whatsAppLink {
      state
      consentOutdated
    }
  }
`;
const MAIL_STATE = gql`
  query AssistantMailFioState {
    agentMailbox(limit: 1) {
      available
      address
    }
  }
`;
// Check only connection state, never fetch private content for a contextual hint.
export function ConnectionHint({request, br, connect, paste}: {
  request: string; br: boolean; connect: () => void; paste: () => void;
}) {
  const wa = /\b(whatsapp|wsp|whats)\b/i.test(request);
  const mail = !wa && /\b(correos?|e-?mails?|buzón|caixa de entrada)\b/i.test(request);
  const intent = /\b(acceder|activar|configurar|vincular|conectar|reenv[ií]o|gmail|icloud|link|connect|read|forward|lee|leer|busca|revisa|resume|responde|responder|env[ií]a|conecta[r]?|vincula[r]?|leia|ler|procure|resuma|envie|mensajes|mensagens|recib[ií]|recebi)\b/i.test(request)
    && !/\b(no|não)\s+(quiero|conect|leas|busques|quero|leia)/i.test(request);
  const {data, loading, error} = useQuery(mail ? MAIL_STATE : WA_STATE, {
    skip: !intent || (!wa && !mail), fetchPolicy: 'no-cache',
  });
  if (!intent || loading || error || (!wa && !mail)) return null;
  if (wa ? !data?.whatsAppLink || (data.whatsAppLink.state === 'linked' && !data.whatsAppLink.consentOutdated)
    : !data?.agentMailbox?.available || data.agentMailbox.address) return null;
  return <View style={s.row}>
    <Text style={s.label}>{mail ? 'Confío Mail' : 'WhatsApp'}</Text>
    <Text style={s.note}>{br ? 'Para essa tarefa, conecte sua conta ou cole só a mensagem.'
      : 'Para esta tarea, conecta tu cuenta o pega solo el mensaje.'}</Text>
    <Pressable accessibilityRole="button" style={s.cta} onPress={connect}>
      <Text style={{color:'#FFF',fontWeight:'700'}}>{mail ? (br?'Configurar e-mail':'Configurar correo') : (br?'Revisar permissões':'Revisar permisos')}</Text>
    </Pressable>
    <Pressable accessibilityRole="button" style={s.tab} onPress={paste}>
      <Text style={s.label}>{br ? 'Colar para responder' : 'Pegar para responder'}</Text>
    </Pressable>
  </View>;
}

export function ConnectedTask({
  br,
  task,
  stage,
  connect,
}: {
  br: boolean;
  task: string;
  stage: (text: string) => void;
  connect?: () => void;
}) {
  const l = (es: string, pt: string) => (br ? pt : es);
  const [subject, set] = useState('');
  const mail = task === 'mail';
  const {data, error, loading, refetch} = useQuery(mail ? MAIL_STATE : WA_STATE, {fetchPolicy: 'no-cache'});
  const ready = mail
    ? !!(data?.agentMailbox?.available && data.agentMailbox.address)
    : data?.whatsAppLink?.state === 'linked' && !data.whatsAppLink.consentOutdated;
  const topics: Record<string, [string, string, string]> = {
    group: [
      l('¿Cuál es el grupo?', 'Qual é o grupo?'),
      l('Familia, equipo…', 'Família, equipe…'),
      l(
        'Resume los acuerdos y próximos pasos del grupo de WhatsApp llamado ',
        'Resuma os acordos e próximos passos do grupo do WhatsApp chamado ',
      ),
    ],
    search: [
      l('¿Qué buscamos?', 'O que vamos procurar?'),
      l('Un contacto, una fecha o un tema', 'Um contato, data ou assunto'),
      l('Busca en mi WhatsApp mensajes sobre ', 'Procure no meu WhatsApp mensagens sobre '),
    ],
    quote: [
      l('¿Qué quieres comparar?', 'O que quer comparar?'),
      l('Dos presupuestos para una mudanza', 'Dois orçamentos para uma mudança'),
      l(
        'Ayúdame a comparar ofertas por WhatsApp para ',
        'Me ajude a comparar orçamentos pelo WhatsApp para ',
      ),
    ],
    mail: [
      l('¿A quién y sobre qué?', 'Para quem e sobre o quê?'),
      l('Al hotel, si aceptan perros', 'Perguntar ao hotel se aceita cães'),
      l(
        'Prepara un borrador desde mi buzón Confío para ',
        'Prepare um rascunho pela minha caixa Confío para ',
      ),
    ],
  };
  const [question, hint, prefix] = topics[task];
  if (loading) return <ActivityIndicator />;
  if (error)
    return (
      <Pressable style={s.row} onPress={() => void refetch().catch(() => {})}>
        <Text style={s.label}>{l('Reintentar', 'Tentar novamente')}</Text>
      </Pressable>
    );
  return (
    <View style={{gap: 14}}>
      <View style={s.row}>
        <Text style={s.label}>{mail ? data?.agentMailbox?.address || 'Confío Mail' : 'WhatsApp'}</Text>
        <Text style={s.note}>
          {ready
            ? question
            : l(
                'Activa esta conexión para continuar con Fío.',
                'Ative esta conexão para continuar com o Fío.',
              )}
        </Text>
      </View>
      {ready ? (
        <>
          <TextInput
            style={s.editor}
            accessibilityLabel={question}
            placeholder={hint}
            placeholderTextColor="#567069"
            multiline
            value={subject}
            onChangeText={set}
            maxLength={320}
          />
          <Pressable
            accessibilityRole="button"
            disabled={!subject.trim()}
            style={[s.cta, !subject.trim() && {opacity: 0.5}]}
            onPress={() =>
              stage(
                prefix +
                  JSON.stringify(subject.trim()) +
                  l(
                    '. No contactes a nadie sin mi aprobación.',
                    '. Não contate ninguém sem minha aprovação.',
                  ),
              )
            }
          >
            <Text style={s.ctaText}>{l('Revisar en el chat', 'Revisar no chat')}</Text>
          </Pressable>
        </>
      ) : (
        connect && (
          <Pressable style={s.cta} onPress={connect}>
            <Text style={s.ctaText}>{l('Conexiones y permisos', 'Conexões e permissões')}</Text>
          </Pressable>
        )
      )}
    </View>
  );
}
