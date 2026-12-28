import React from 'react';
import {View, Text, Pressable, StyleSheet, ActivityIndicator} from 'react-native';
import {gql, useQuery, useMutation} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import FioScene from './FioScene';

import type {Work} from './fioTasks';

export type Job = {
  key: string;
  source: string;
  state: 'review' | 'running' | 'stopped';
  updatedAt: string;
  later?: boolean;
  deadline?: string;
  messageId?: string;
  step?: string;
  site?: string;
  sent?: number;
};
const ink = '#103B37',
  jade = '#06634F';
const LATER = gql`
  mutation FioLater($key: String!, $later: Boolean!) {
    fioLater(key: $key, later: $later) {
      ok
    }
  }
`;

export function JobList({
  jobs,
  br,
  open,
  refresh,
  retry,
}: {
  jobs: Job[];
  br: boolean;
  open: (job: Job) => void;
  refresh: () => Promise<unknown>;
  retry: (j: Job) => void;
}) {
  const l = (es: string, pt: string) => (br ? pt : es);
  const [post, {loading} = {}] = useMutation(LATER, {fetchPolicy: 'no-cache'});
  const [failed, setFailed] = React.useState(false);
  const later = async (j: Job) => {
    setFailed(false);
    try {
      await post({variables: {key: j.key, later: !j.later}});
      await refresh();
    } catch {
      setFailed(true);
    }
  };
  const titles: Record<string, string> = {
    mail: l('Correo', 'E-mail'),
    whatsapp: 'WhatsApp',
    reserve: 'Reserva',
    document: l('Documento', 'Documento'),
    buy: 'Compra',
    manage: l('Gestionar pedido', 'Gerenciar pedido'),
    payment: l('Pago', 'Pagamento'),
  };
  const steps: Record<string, string> = {
    quote: l('Cotización', 'Orçamento'),
    case: l('Atención al cliente', 'Atendimento'),
    mail: l('Consulta', 'Consulta'),
    needs_person: l('Abre la sesión para continuar', 'Abra a sessão para continuar'),
    queued: l('En cola', 'Na fila'),
    working: l('Revisando el sitio', 'Consultando o site'),
    awaiting_code: l('Buscando el código de pago', 'Buscando o código de pagamento'),
    captcha: l('Se requiere tu intervención en el sitio.', 'O site exige sua intervenção.'),
    timed_out: l('La sesión venció.', 'A sessão expirou.'),
    not_found: l('No se encontró lo solicitado.', 'O pedido não foi encontrado.'),
    request_unclear: l('Necesito más detalles.', 'Preciso de mais detalhes.'),
    stopped: l(
      'Sesión cerrada. Revisa el último paso antes de reiniciar.',
      'Sessão encerrada. Confira a última etapa antes de reiniciar.',
    ),
    reconnect: l('Conexión perdida', 'Conexão perdida'),
    confirm: l('Revisa la solicitud antes de firmar', 'Revise o pedido antes de assinar'),
  };
  const time = (at: string) =>
    new Date(at).toLocaleString(br ? 'pt-BR' : 'es-MX', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    });
  return (
    <View style={{gap: 12, marginTop: 10}}>
      {failed && (
        <Text accessibilityRole="alert">
          {l('Vuelve a abrir Mis tareas para actualizar.', 'Abra Minhas tarefas para atualizar.')}
        </Text>
      )}
      {jobs.map(j => {
        const review = j.state === 'review',
          stop = j.state === 'stopped',
          reconnect = j.step === 'reconnect';
        const state = j.later
          ? l('Para después', 'Para depois')
          : review
            ? l('Necesito tu respuesta', 'Preciso da sua resposta')
            : stop
              ? l('Interrumpida', 'Interrompida')
              : l('En curso', 'Em andamento');
        const pause = review && ['whatsapp', 'mail'].includes(j.source);
        return (
          <View
            key={j.key}
            style={{
              borderRadius: 24,
              backgroundColor: j.later ? '#F1F4F3' : review ? '#FFF1D7' : stop ? '#FFF0EE' : '#E1F6EF',
              padding: 14,
              gap: 8,
            }}
          >
            <Pressable
              onPress={() => open(j)}
              accessibilityRole="button"
              style={{flexDirection: 'row', alignItems: 'center', gap: 8}}
            >
              <FioScene
                size={66}
                scene={
                  j.later
                    ? 'sleep'
                    : stop
                      ? 'failed'
                      : review
                        ? 'wait'
                        : j.source === 'whatsapp'
                          ? 'negotiate'
                          : 'search'
                }
              />
              <View style={{flex: 1, gap: 4}}>
                <Text style={s.eyebrow}>{state}</Text>
                <Text style={s.title}>
                  {titles[j.source] || 'Fío'} · {j.site || steps[j.step || ''] || time(j.updatedAt)}
                </Text>
                {j.site && <Text style={s.body}>{steps[j.step || '']}</Text>}
                {j.sent != null && (
                  <Text style={s.body}>
                    {l('Mensajes enviados', 'Mensagens enviadas')} · {j.sent}
                  </Text>
                )}
                <Text style={s.eyebrow}>
                  {j.deadline ? l('Hasta ', 'Até ') + time(j.deadline) : time(j.updatedAt)}
                </Text>
                <Text style={s.link}>
                  {reconnect
                    ? l('Reconectar', 'Reconectar')
                    : j.messageId
                      ? l('Ir al mensaje', 'Ver mensagem')
                      : l('Volver al chat', 'Voltar ao chat')}{' '}
                  →
                </Text>
              </View>
            </Pressable>
            {stop && !reconnect && (
              <Pressable accessibilityRole="button" style={s.action} onPress={() => retry(j)}>
                <Icon name="rotate-ccw" size={18} color={jade} />
                <Text style={s.link}>
                  {l('Revisar antes de reintentar', 'Revisar antes de tentar de novo')}
                </Text>
              </Pressable>
            )}
            {pause && (
              <Pressable
                disabled={loading}
                onPress={() => later(j)}
                accessibilityRole="button"
                style={{padding: 12, borderTopWidth: 1, borderTopColor: '#00000012'}}
              >
                <Text style={s.link}>
                  {j.later ? l('Mostrar ahora', 'Mostrar agora') : l('Más tarde · 1 h', 'Mais tarde · 1 h')}
                </Text>
                <Text style={s.eyebrow}>{l('El plazo no cambia.', 'O prazo não muda.')}</Text>
              </Pressable>
            )}
          </View>
        );
      })}
    </View>
  );
}
const RESULT = gql`
  query FioResult($id: ID!) {
    fioResult(workId: $id)
  }
`;
export function ResultDetail({
  item,
  br,
  share,
  repeat,
  jump,
  temporary,
  continueWith,
}: {
  item: Work;
  br: boolean;
  share: (detail?: string) => void;
  repeat?: () => void;
  jump?: () => void;
  temporary?: string;
  continueWith: (text: string) => void;
}) {
  const {data, loading, error, refetch} = useQuery(RESULT, {
    variables: {id: item.id},
    fetchPolicy: 'no-cache',
    skip: !item.messageId,
  });
  return (
    <View style={s.detail}>
      <View style={{flexDirection: 'row', alignItems: 'center', gap: 8}}>
        <FioScene size={68} scene={item.kind === 'deal' ? 'deal' : 'brief'} />
        <Text style={s.eyebrow}>
          {br ? 'Concluída' : 'Completada'} ·{' '}
          {new Date(item.createdAt).toLocaleDateString(br ? 'pt-BR' : 'es-MX')}
        </Text>
      </View>
      {loading ? (
        <ActivityIndicator />
      ) : error ? (
        <Pressable onPress={() => void refetch().catch(() => {})}>
          <Text style={s.link}>{br ? 'Tentar novamente' : 'Reintentar'}</Text>
        </Pressable>
      ) : (
        <Text selectable style={s.body}>
          {temporary ||
            data?.fioResult ||
            (br
              ? 'O conteúdo deste resultado não está armazenado aqui.'
              : 'El contenido de este resultado no está guardado aquí.')}
        </Text>
      )}
      {temporary && (
        <Pressable accessibilityRole="button" style={s.action} onPress={() => continueWith(temporary)}>
          <Icon name="message-circle" size={18} color={jade} />
          <Text style={s.link}>{br ? 'Continuar no chat' : 'Continuar en el chat'}</Text>
        </Pressable>
      )}
      {jump && data?.fioResult && (
        <Pressable accessibilityRole="button" style={s.action} onPress={jump}>
          <Icon name="message-circle" size={18} color={jade} />
          <Text style={s.link}>{br ? 'Ver na conversa' : 'Ver en la conversación'}</Text>
        </Pressable>
      )}
      {repeat ? (
        <Pressable accessibilityRole="button" style={s.action} onPress={repeat}>
          <Icon name="rotate-ccw" size={18} color={jade} />
          <Text style={s.link}>{br ? 'Fazer de novo' : 'Volver a hacer'}</Text>
        </Pressable>
      ) : null}
      <Pressable accessibilityRole="button" style={s.action} onPress={() => share(temporary || data?.fioResult)}>
        <Icon name="share-2" size={18} color={jade} />
        <Text style={s.link}>{br ? 'Preparar para compartilhar' : 'Preparar para compartir'}</Text>
      </Pressable>
    </View>
  );
}
const s = StyleSheet.create({
  tile: {flexDirection: 'row', alignItems: 'center', gap: 14, padding: 16, borderRadius: 22},
  title: {color: ink, fontSize: 16, fontWeight: '700', marginVertical: 5},
  eyebrow: {color: '#70501B', fontSize: 13, fontWeight: '700', letterSpacing: 0.25},
  link: {fontSize: 15, color: jade, fontWeight: '700'},
  detail: {backgroundColor: 'white', padding: 20, borderRadius: 24, gap: 14},
  body: {fontSize: 17, lineHeight: 26, color: ink},
  action: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderTopWidth: 1,
    borderColor: '#D6EBE3',
    minHeight: 50,
  },
});
