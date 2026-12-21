// «Ver correo» under a mail the assistant told from her Confío IA mailbox (agent_mail/react.py): opens that mail.
import React from 'react';
import { Pressable, StyleSheet } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { openConnections, type Where } from '../connections/store';
import { useViewer } from '../connections/useConnections';
import { mailboxSession } from './session';

type Action = { type: string; target?: string | number | null; label?: string | null };

export function MailboxOpenChip({ actions, where }: { actions: Action[]; where: Where }) {
  const userId = useViewer();
  const action = actions.find((a) => a.type === 'agent_mail_open' && a.target);
  if (!userId || !action) {
    return null;
  }
  return (
    <Pressable
      style={({ pressed }) => [styles.chip, pressed && styles.pressed]}
      onPress={() => {
        const session = mailboxSession(userId);
        session.open = true;
        // 'inbox': her list (asked for in the chat); otherwise the mail the chat told her about.
        session.mailId = action.target === 'inbox' ? null : String(action.target);
        session.fromChat = true;
        // Over the place it was tapped from: Inicio's screen cannot open above the floating box.
        openConnections(userId, where);
      }}
      accessibilityRole="button"
    >
      <Icon name="mail" size={16} color={colors.successText} />
      <Text style={styles.text}>{action.label || 'Ver correo'}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  chip: {
    flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', minHeight: 44, paddingHorizontal: 14,
    borderRadius: 20, borderWidth: 1, borderColor: colors.primaryMuted, backgroundColor: colors.white, marginTop: 6,
  },
  pressed: { opacity: 0.8 },
  text: { fontSize: 14, fontWeight: '600', color: colors.successText },
});
