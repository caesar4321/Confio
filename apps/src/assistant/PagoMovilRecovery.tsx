import React, { useRef, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, View } from 'react-native';
import { gql, useApolloClient } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import { Text } from '../components/common/AppText';
import { colors } from '../config/theme';
import { FaceCheckError, isFaceStepUpRequired, withFaceStepUp } from '../services/faceStepUp';

const RECOVER = gql`mutation RecoverPagoMovil($messageId: ID!) {
  recoverPagoMovil(messageId: $messageId) { success error nextStep status deliveredUsdt }
}`;

export function PagoMovilRecovery({ messageId }: { messageId: string }) {
  const client = useApolloClient();
  const busy = useRef(false);
  const [loading, setLoading] = useState(false);
  const [note, setNote] = useState('');
  const [done, setDone] = useState(false);
  const authorize = async () => {
    if (busy.current || done) return;
    busy.current = true;
    setLoading(true);
    setNote('');
    try {
      const send = () => client.mutate({
        mutation: RECOVER, variables: { messageId }, fetchPolicy: 'no-cache',
      });
      const response = await withFaceStepUp('on_ramp', send,
        r => isFaceStepUpRequired(r.data?.recoverPagoMovil?.nextStep));
      const result = response.data?.recoverPagoMovil;
      if (!result?.success) {
        setNote(result?.error || 'Revisa el historial. No pagues de nuevo.');
        return;
      }
      setDone(true);
      setNote(result.status === 'FAILED' ? 'No pude validar el comprobante. Revisa los datos. No pagues de nuevo.'
        : result.status === 'COMPLETED' && result.deliveredUsdt ? 'Recarga acreditada.'
          : 'Estoy verificando tu recarga. No pagues de nuevo. Te avisaré aquí.');
    } catch (e) {
      setNote(e instanceof FaceCheckError ? e.message : 'No pude consultar el estado. Revisa tu historial antes de continuar. No pagues de nuevo.');
    } finally {
      busy.current = false;
      setLoading(false);
    }
  };
  return <View style={s.panel}>
    {!done && <Pressable accessibilityRole="button" disabled={loading} onPress={authorize}
      style={({ pressed }) => [s.button, pressed && { opacity: 0.8 }]}>
      {loading ? <ActivityIndicator color="white" /> : <Icon name="shield" size={18} color="white" />}
      <Text style={s.label}>{loading ? 'Verificando…' : 'Confirmar y acreditar mi pago'}</Text>
    </Pressable>}
    {!!note && <Text accessibilityLiveRegion="polite" style={s.note}>{note}</Text>}
  </View>;
}
const s = StyleSheet.create({
  panel: { marginVertical: 8, gap: 8, alignSelf: 'flex-start', maxWidth: '94%' },
  button: { backgroundColor: colors.primaryDark, borderRadius: 20, paddingHorizontal: 18,
    minHeight: 48, paddingVertical: 12, flexDirection: 'row', alignItems: 'center', gap: 8 },
  label: { color: 'white', flexShrink: 1, fontWeight: '700', fontSize: 15 },
  note: { color: colors.primaryDark, fontWeight: '600', paddingHorizontal: 8 },
});
