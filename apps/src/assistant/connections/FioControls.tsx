import React, {useState} from 'react';
import {View, Text, Pressable, ActivityIndicator} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import {gql, useQuery} from '@apollo/client';
import MemoryEntry from '../memory/MemoryEntry';

const EVENTS = gql`
  query FioRecentEvents {
    fioEvents {
      kind
      at
    }
  }
`;
function Events({br}: {br: boolean}) {
  const {data, error, loading, refetch} = useQuery(EVENTS, {
    fetchPolicy: 'no-cache',
    context: {queryDeduplication: false},
  });
  const labels: Record<string, string> = br
    ? {
        submitted: 'Pagamento enviado para processamento',
        whatsapp: 'Mensagem enviada pelo WhatsApp',
        whatsapp_auto: 'WhatsApp · envio delegado',
        mail: 'E-mail enviado',
        approved_wa: 'Tarefa autorizada no WhatsApp',
        approved_mail: 'Tarefa autorizada por e-mail',
        work: 'Tarefa concluída',
      }
    : {
        submitted: 'Pago enviado a procesar',
        whatsapp: 'Mensaje enviado por WhatsApp',
        whatsapp_auto: 'WhatsApp · envío delegado',
        mail: 'Correo enviado',
        approved_wa: 'Tarea autorizada en WhatsApp',
        approved_mail: 'Tarea autorizada por correo',
        work: 'Tarea terminada',
      };
  if (loading) return <ActivityIndicator />;
  if (error)
    return (
      <Pressable style={{padding: 14}} onPress={() => void refetch().catch(() => {})}>
        <Text>{br ? 'Tentar novamente' : 'Reintentar'}</Text>
      </Pressable>
    );
  if (!data?.fioEvents?.length) return <Text>{br ? 'Sem atividade recente' : 'Sin actividad reciente'}</Text>;
  return (
    <View>
      {data.fioEvents.map((event: {kind: string; at: string}, i: number) => (
        <View key={i} style={{paddingVertical: 11, borderBottomWidth: 1, borderBottomColor: '#D4E8E3'}}>
          <Text style={{fontSize: 15, color: '#123E36', fontWeight: '600'}}>{labels[event.kind]}</Text>
          <Text style={{fontSize: 13, color: '#42615A', marginTop: 3}}>
            {new Date(event.at).toLocaleString(br ? 'pt-BR' : 'es-MX')}
          </Text>
        </View>
      ))}
    </View>
  );
}
export default function FioControls({br}: {br: boolean}) {
  const [expanded, set] = useState(false);
  return (
    <View style={{padding: 18, borderRadius: 22, backgroundColor: '#EAF6F0', marginBottom: 12}}>
      <View style={{flexDirection: 'row', alignItems: 'center', gap: 10}}>
        <Icon name="shield" color="#075444" size={21} />
        <Text style={{fontSize: 17, fontWeight: '700', color: '#073F3B'}}>
          {br ? 'Limites e autorizações' : 'Límites y autorizaciones'}
        </Text>
      </View>
      <Text style={{fontSize: 15, color: '#18483D', lineHeight: 22, marginVertical: 10}}>
        {br
          ? 'Uma tarefa autorizada pode enviar várias mensagens dentro do combinado. Para pagar pelo chat, confira o destinatário e o valor antes de assinar. Revise as regras automáticas na Conta inteligente.'
          : 'Una tarea autorizada puede enviar varios mensajes dentro de lo acordado. Para pagar desde el chat, revisa el destinatario y el importe antes de firmar. Consulta tus reglas automáticas en Cuenta inteligente.'}
      </Text>
      <Pressable
        accessibilityRole="button"
        accessibilityState={{expanded}}
        style={{minHeight: 48, flexDirection: 'row', alignItems: 'center', gap: 10}}
        onPress={() => set(x => !x)}
      >
        <Icon name="clock" color="#075444" size={18} />
        <Text style={{flex: 1, fontWeight: '700', fontSize: 15, color: '#075444'}}>
          {br ? 'Atividade recente do Fío' : 'Actividad reciente de Fío'}
        </Text>
        <Icon name={expanded ? 'chevron-up' : 'chevron-down'} color="#075444" size={18} />
      </Pressable>
      {expanded && <Events br={br} />}
      <MemoryEntry />
    </View>
  );
}
