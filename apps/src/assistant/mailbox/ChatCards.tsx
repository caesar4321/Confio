// A mail that came to her Confío IA mailbox, told in the conversation (agent_mail/react.py): the card it is drawn as,
// and «Ver correo» under it, which opens that mail.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { openConnections, type Where } from '../connections/store';
import { useViewer } from '../connections/useConnections';
import { MailKindChip } from '../mail/ChatCards';
import { mailboxSession } from './session';

type Action = { type: string; target?: string | number | null; label?: string | null };

export type MailboxNotice = {
  type: 'mail' | 'access' | 'impostor';
  sender: string;
  subject: string | null;
  summary: string | null;
  kind: string | null;
  /** From the site of a store she used, proved by its signature (the server says so); any other name is the sender's own. */
  store: boolean;
  helped: boolean;
};

const SUMMARY = 'Según el correo: ';
// The server's fixed sentences (KIND_WORDS in assistant/gmail/chat.py).
export const KIND_SENTENCES: Record<string, string> = {
  'Parece un pago pendiente.': 'payment',
  'Parece un pasaje o una entrada.': 'ticket',
  'Parece sobre un viaje.': 'trip',
  'Parece un vencimiento.': 'deadline',
  'Parece que espera tu respuesta.': 'reply',
  'Parece una cita o una reunión.': 'appointment',
  'Parece sobre una entrega.': 'delivery',
  'Parece dinero que recibes o te deben.': 'money',
};

/** The parts of a notice the server wrote (agent_mail/react.py words), or null: any other body stays plain text.
 * Read from the text, so the mails told before this build are drawn too. */
export function parseMailboxNotice(body: string): MailboxNotice | null {
  const [first = '', ...rest] = String(body || '').split('\n').map((line) => line.trim());
  const base = { subject: null, summary: null, kind: null, store: false, helped: false };
  const impostor = /^Llegó a tu correo de Confío IA un correo que dice ser de Confío \(«([^«»]+)»\)\. /.exec(first);
  if (impostor) {
    return { ...base, type: 'impostor', sender: impostor[1] };
  }
  const access = /^«([^«»]+)» envió un código o un enlace de acceso a tu correo de Confío IA\.$/.exec(first);
  if (access) {
    return { ...base, type: 'access', sender: access[1] };
  }
  // A sender's name comes between «»; a store she used, by its site's name alone.
  const mail = /^(?:«([^«»]+)»|([^\s«»]+)) escribió a tu correo de Confío IA( sobre lo que te ayudé a hacer)?: «([^«»]*)»$/
    .exec(first);
  if (!mail) {
    return null;
  }
  const summary = rest.find((line) => line.startsWith(SUMMARY));
  const kind = rest.find((line) => KIND_SENTENCES[line]);
  return {
    type: 'mail',
    sender: mail[1] || mail[2],
    subject: mail[4] === 'sin asunto' ? null : mail[4],
    summary: summary ? summary.slice(SUMMARY.length) : null,
    kind: kind ? KIND_SENTENCES[kind] : null,
    store: !!mail[2],
    helped: !!mail[3],
  };
}

/** The notice under a mail told from her mailbox, or null (her whole list, 'inbox', is an answer of the assistant's). */
export function mailboxNotice(actions: Action[], body: string): MailboxNotice | null {
  return actions.some((a) => a.type === 'agent_mail_open' && a.target && a.target !== 'inbox')
    ? parseMailboxNotice(body) : null;
}

const ICONS = { mail: 'inbox', access: 'key', impostor: 'alert-triangle' };

/** Who wrote, the subject, what it says and what it seems to be, as Gmail's card (../mail/ChatCards.tsx). One that
 * says it is from Confío never has its sender as the title: the title is the warning. */
export function MailboxNoticeCard({ notice }: { notice: MailboxNotice }) {
  const impostor = notice.type === 'impostor';
  return (
    <View style={styles.card} accessible>
      <View style={styles.head}>
        <View style={[styles.tile, impostor && styles.tileWarn]}>
          <Icon name={ICONS[notice.type]} size={16} color={impostor ? colors.warning.icon : colors.successText} />
        </View>
        <View style={styles.flex}>
          {impostor ? <Text style={styles.from}>Dice ser de Confío</Text>
            : <Text noTranslate style={styles.from}>{notice.sender}</Text>}
          <Text style={styles.via}>A tu correo de Confío IA</Text>
        </View>
      </View>
      {notice.type === 'mail' ? (
        <>
          {notice.subject ? <Text noTranslate style={styles.subject}>{notice.subject}</Text>
            : <Text style={styles.subject}>Sin asunto</Text>}
          {notice.summary ? <Text style={styles.summary}>Según el correo: {notice.summary}</Text> : null}
          {notice.helped ? <Text style={styles.summary}>Es sobre algo que te ayudé a hacer.</Text>
            : notice.store ? <Text style={styles.summary}>Es de una tienda donde te ayudé.</Text> : null}
          <MailKindChip kind={notice.kind} />
        </>
      ) : notice.type === 'access' ? <Text style={styles.subject}>Te envió un código o un enlace de acceso</Text> : (
        <>
          <Text style={styles.summary}>Confío no te escribe a esa dirección.</Text>
          <Text style={styles.summary}>Remitente: {notice.sender}</Text>
        </>
      )}
    </View>
  );
}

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
  card: {
    borderRadius: 18, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.background, padding: 12, gap: 8,
    shadowColor: '#111827', shadowOpacity: 0.05, shadowRadius: 8, shadowOffset: { width: 0, height: 2 }, elevation: 1,
  },
  head: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  flex: { flex: 1 },
  tile: {
    width: 32, height: 32, borderRadius: 10, backgroundColor: colors.surface, alignItems: 'center', justifyContent: 'center',
  },
  tileWarn: { backgroundColor: colors.warning.background },
  from: { fontSize: 15, fontWeight: '700', color: colors.textFlat },
  via: { fontSize: 12, color: colors.textSecondary },
  subject: { fontSize: 15, fontWeight: '600', color: colors.textFlat, lineHeight: 20 },
  summary: { fontSize: 13, color: colors.textSecondary, lineHeight: 18 },
  chip: {
    flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', minHeight: 44, paddingHorizontal: 14,
    borderRadius: 20, borderWidth: 1, borderColor: colors.primaryMuted, backgroundColor: colors.white, marginTop: 6,
  },
  pressed: { opacity: 0.8 },
  text: { fontSize: 14, fontWeight: '600', color: colors.successText },
});
