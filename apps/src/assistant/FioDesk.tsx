import React from 'react';
import {View, Text, Pressable, StyleSheet, ActivityIndicator} from 'react-native';
import {gql, useQuery} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import FioFace from './FioFace';
import type {Work} from './fioTasks';

export type Job = {source: string; state: 'review' | 'running' | 'stopped'; updatedAt: string};
const ink = '#103B37',
  jade = '#06634F';
export function JobList({jobs, br, back}: {jobs: Job[]; br: boolean; back: () => void}) {
  const sources: Record<string, string> = {
    mail: br ? 'E-mail' : 'Correo',
    whatsapp: 'WhatsApp',
    reserve: br ? 'Reserva' : 'Reserva',
    document: br ? 'Documento' : 'Documento',
    buy: br ? 'Compra' : 'Compra',
  };
  if (!jobs.length) return null;
  return (
    <View style={{gap: 10, marginTop: 12}}>
      {jobs.map((job, i) => {
        const review = job.state === 'review',
          stopped = job.state === 'stopped';
        const state = review
          ? br
            ? 'Preciso de você'
            : 'Necesito tu ayuda'
          : stopped
            ? br
              ? 'Interrompida'
              : 'Se detuvo'
            : br
              ? 'Em andamento'
              : 'En curso';
        return (
          <Pressable
            key={i}
            accessibilityRole="button"
            onPress={back}
            style={({pressed}) => [
              s.tile,
              {
                backgroundColor: review ? '#FFF0D9' : stopped ? '#F5F1EF' : '#E6F8F1',
                opacity: pressed ? 0.75 : 1,
              },
            ]}
          >
            <FioFace size={42} mood={review ? 'review' : stopped ? 'concerned' : 'working'} />
            <View style={{flex: 1}}>
              <Text style={s.eyebrow}>{state}</Text>
              <Text style={s.title}>
                {sources[job.source] || 'Fío'} ·{' '}
                {new Date(job.updatedAt).toLocaleString(br ? 'pt-BR' : 'es-MX', {
                  day: 'numeric',
                  month: 'short',
                  hour: '2-digit',
                  minute: '2-digit',
                })}
              </Text>
              <Text style={s.link}>{br ? 'Voltar à conversa' : 'Volver al chat'} →</Text>
            </View>
          </Pressable>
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
}: {
  item: Work;
  br: boolean;
  share: () => void;
  repeat?: () => void;
}) {
  const {data, loading, error, refetch} = useQuery(RESULT, {
    variables: {id: item.id},
    fetchPolicy: 'no-cache',
    skip: !item.messageId,
  });
  return (
    <View style={s.detail}>
      <View style={{flexDirection: 'row', alignItems: 'center', gap: 8}}>
        <FioFace size={42} mood="happy" />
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
          {data?.fioResult ||
            (br
              ? 'O conteúdo deste resultado não está armazenado aqui.'
              : 'El contenido de este resultado no está guardado aquí.')}
        </Text>
      )}
      {repeat ? (
        <Pressable accessibilityRole="button" style={s.action} onPress={repeat}>
          <Icon name="rotate-ccw" size={18} color={jade} />
          <Text style={s.link}>{br ? 'Fazer de novo' : 'Volver a hacer'}</Text>
        </Pressable>
      ) : null}
      <Pressable accessibilityRole="button" style={s.action} onPress={share}>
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
