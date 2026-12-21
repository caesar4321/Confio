// The mailbox's card on «WhatsApp, correo y calendario». Always there in a build that has it (the app release is
// what brings it to people); the address and unread count fill in when the server answers.
import React, { useEffect, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useApolloClient } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { GET_MAILBOX, type Mailbox } from './api';

export default function MailboxRow({ onOpen }: { onOpen: () => void }) {
  const client = useApolloClient();
  const [box, setBox] = useState<Mailbox | null>(null);
  useEffect(() => {
    let current = true;
    // Remounted when the list comes back after its sheet closes: that read is the refresh.
    client.query<any>({ query: GET_MAILBOX, variables: { offset: 0, limit: 1 }, fetchPolicy: 'no-cache', errorPolicy: 'all' })
      .then(({ data }) => { if (current) setBox(data?.agentMailbox ?? null); })
      .catch(() => undefined);
    return () => { current = false; };
  }, [client]);
  if (box?.business) {
    return null;   // her mailbox is in her personal account, never a business one's
  }
  const address = box?.available ? box.address : null;
  const unread = box?.available ? box.unread : 0;
  const pick = !!box?.needsAddress;   // no mailbox yet: she picks her address first
  return (
    <View style={styles.card}>
      <View style={styles.head}>
        <View style={styles.tile}><Icon name="inbox" size={24} color={colors.successText} /></View>
        <View style={styles.flex}>
          <Text style={styles.name}>Correo de Confío IA</Text>
          <Text style={styles.address} numberOfLines={1} ellipsizeMode="middle">
            {address || (pick ? `Elige tu dirección @${box?.domain || 'ia.confio.lat'}` : 'Tu propia dirección de correo')}
          </Text>
        </View>
        {unread ? (
          <View style={styles.badge}>
            <Text style={styles.badgeText} maxFontSizeMultiplier={1.3}>{unread > 99 ? '99+' : unread}</Text>
          </View>
        ) : null}
      </View>
      <Text style={styles.body}>
        Tu dirección para lo que reservo o compro por ti, y para reenviar tu Gmail o iCloud: confirmaciones, recibos y
        códigos llegan aquí y te cuento lo importante.
      </Text>
      <Pressable
        style={({ pressed }) => [styles.button, pressed && styles.pressed]}
        onPress={onOpen}
        accessibilityRole="button"
        accessibilityLabel={pick ? 'Elegir mi dirección de Confío IA'
          : unread ? `Abrir mi correo de Confío IA, ${unread} sin leer` : 'Abrir mi correo de Confío IA'}
      >
        <Text style={styles.buttonText}>{pick ? 'Elegir mi dirección' : 'Abrir mi correo'}</Text>
        <Icon name="arrow-right" size={18} color={colors.white} />
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, minWidth: 0 },
  card: { borderRadius: 20, padding: 16, gap: 12, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.primaryMuted },
  head: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  tile: {
    width: 48, height: 48, borderRadius: 14, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center',
  },
  name: { fontSize: 18, fontWeight: '800', color: colors.textFlat },
  address: { fontSize: 13, fontWeight: '600', color: colors.successText, marginTop: 2 },
  badge: {
    minWidth: 26, minHeight: 26, borderRadius: 13, paddingHorizontal: 7, paddingVertical: 3, backgroundColor: colors.successText,
    alignItems: 'center', justifyContent: 'center',
  },
  badgeText: { fontSize: 12, fontWeight: '800', color: colors.white },
  body: { fontSize: 15, lineHeight: 21, color: colors.textFlat },
  button: {
    flexDirection: 'row', gap: 8, minHeight: 52, borderRadius: 16, backgroundColor: colors.successText,
    alignItems: 'center', justifyContent: 'center', padding: 12,
  },
  buttonText: { color: colors.white, fontSize: 15, fontWeight: '700' },
  pressed: { opacity: 0.85 },
});
