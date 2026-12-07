// Cuenta inteligente is free with an invitation (spec decisions 43 to 45;
// design review 2026-12-06, D3 to D19).
//
// InviterField: on the offer screen, right under the hero, for someone who
// needs an invitation and has none that works. They type the @usuario of who
// invites them; Confío looks that person up and shows who it is before
// anything is saved ("Te invita …"), so a typo never binds a stranger. The
// server stays authoritative: the choice is checked again when saved.
//
// InviteCard: for someone who may invite (the account's home, Invitar). How
// many invitations are left, who used them, and two ways to invite: WhatsApp
// with the Cuenta inteligente message, or copying their @usuario.
import React, { useRef, useState } from 'react';
import { AccessibilityInfo, StyleSheet, View } from 'react-native';
import Clipboard from '@react-native-clipboard/clipboard';
import { Text } from '../common/AppText';
import { ActionButton, Card, IconDisc, LoadError, Notice, Row, RowsSkeleton, TextField } from './kit';
import { SA } from './tokens';
import {
  chooseSmartAccountInviter, fetchSmartAccountInviterPreview,
  type SmartAccountInvitations, type SmartAccountInvitee,
} from '../../services/smartAccount';

export const INVITER_COPY = {
  title: '¿Quién te invita?',
  lead: 'Escribe el @usuario de alguien que ya tenga su Cuenta inteligente.',
  find: 'Continuar',
  confirm: 'Sí, es esta persona',
  change: 'Cambiar',
} as const;

/** Errors about what was typed (red, under the field). Every other code is a status (a calm notice). */
const INPUT_ERRORS = new Set(['not_found', 'bad_username', 'self']);

const LONGEST_USERNAME = 20;

/** What the field keeps of what was typed or pasted: no spaces, one leading "@", at most 20 characters after it. */
export function cleanUsernameInput(raw: string): string {
  const compact = String(raw || '').replace(/\s+/g, '');
  const at = compact.startsWith('@');
  const name = compact.replace(/^@+/, '').slice(0, LONGEST_USERNAME);
  return at ? `@${name}` : name;
}

/** "Te quedan 7 de 10 invitaciones", or the last one, or none. */
export function invitationsLeftText(left: number, perPerson: number): string {
  if (left <= 0) {
    return `Ya usaste tus ${perPerson} invitaciones.`;
  }
  if (left === 1) {
    return `Te queda 1 de ${perPerson} invitaciones.`;
  }
  return `Te quedan ${left} de ${perPerson} invitaciones.`;
}

/** The one line the offer shows to someone who may invite (D6). */
export function invitationsToGiveText(left: number): string {
  return left === 1 ? 'Tienes 1 invitación para dar.' : `Tienes ${left} invitaciones para dar.`;
}

function announce(message: string) {
  try {
    AccessibilityInfo.announceForAccessibility?.(message);
  } catch {
    // never block on an announcement
  }
}

type Found = { username: string; displayName: string | null };

/**
 * The field's slot on the offer. `loading` / `failed`: the invitations read
 * (D9): a skeleton, or a retry, never an empty space under a blocked button.
 */
export function InviterField({ onChosen, loading, failed, onRetry, inputRef }: {
  onChosen: () => void;
  loading?: boolean;
  failed?: boolean;
  onRetry?: () => void;
  inputRef?: React.Ref<any>;
}) {
  const [username, setUsername] = useState('');
  const [busy, setBusyState] = useState(false);
  // A ref, not the state: a second Return in the same frame sees it at once.
  const inFlight = useRef(false);
  const setBusy = (value: boolean) => { inFlight.current = value; setBusyState(value); };
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [found, setFound] = useState<Found | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const fail = (code: string | null | undefined, message: string | null | undefined, fallback: string) => {
    const text = message || fallback;
    if (code && INPUT_ERRORS.has(code)) {
      setError(text);
      setStatus('');
    } else {
      setStatus(text);
      setError('');
      announce(text);
    }
  };

  const save = async (name: string) => {
    if (inFlight.current) return;  // Return pressed again while a request is out
    setBusy(true);
    let out;
    try {
      out = await chooseSmartAccountInviter(name);
    } finally {
      setBusy(false);
    }
    if (out.success) {
      const message = `Listo. Te invita @${name}.`;
      setFound(null);
      setDone(message);
      announce(message);
      onChosen();
      return;
    }
    setFound(null);
    fail(out.errorCode, out.errorMessage, 'No pudimos guardar tu invitación. Inténtalo de nuevo.');
  };

  const find = async () => {
    if (inFlight.current) return;  // Return pressed again while a request is out
    const name = cleanUsernameInput(username).replace(/^@/, '');
    setError('');
    setStatus('');
    if (!name) {
      setError('Escribe el @usuario de quien te invita.');
      return;
    }
    setBusy(true);
    let preview;
    try {
      preview = await fetchSmartAccountInviterPreview(name);
    } finally {
      setBusy(false);
    }
    if (preview === 'unsupported') {
      // A server without the preview: save directly, as before.
      await save(name);
      return;
    }
    if (preview === 'network') {
      fail('network', null, 'No pudimos buscar ese @usuario. Revisa tu conexión e inténtalo de nuevo.');
      return;
    }
    if (!preview.ok) {
      fail(preview.errorCode, preview.errorMessage, 'No pudimos buscar ese @usuario.');
      return;
    }
    // The name shows only when the two have moved money with each other; otherwise the @usuario alone.
    const who = { username: preview.username || name, displayName: preview.displayName || null };
    setFound(who);
    announce(`Te invita ${who.displayName || `@${who.username}`}. ¿Es esta persona?`);
  };

  let body: React.ReactNode;
  if (loading) {
    body = <RowsSkeleton rows={1} />;
  } else if (failed) {
    body = (
      <LoadError
        onRetry={() => onRetry?.()}
        message="No pudimos revisar tu invitación. Revisa tu conexión e inténtalo de nuevo."
      />
    );
  } else if (done) {
    body = <Notice icon="check" body={done} testID="inviter-done" />;
  } else if (found) {
    body = (
      <View testID="inviter-confirm">
        <Row
          left={<IconDisc icon="user" />}
          title={found.displayName ? `Te invita ${found.displayName}` : `Te invita @${found.username}`}
          subtitle={found.displayName ? `@${found.username}` : undefined}
          testID="inviter-found"
        />
        <ActionButton label={INVITER_COPY.confirm} onPress={() => { void save(found.username); }} busy={busy}
          style={styles.gap} testID="inviter-confirm-yes" />
        <ActionButton label={INVITER_COPY.change} variant="quiet" disabled={busy}
          onPress={() => { setFound(null); }} testID="inviter-change" />
      </View>
    );
  } else {
    body = (
      <>
        <TextField
          ref={inputRef}
          label={INVITER_COPY.title}
          value={username}
          onChange={(t) => { setUsername(cleanUsernameInput(t)); setError(''); }}
          placeholder="@usuario"
          hint={INVITER_COPY.lead}
          error={error}
          maxLength={40}
          onSubmit={() => { void find(); }}
          accessibilityLabel="Usuario de quien te invita"
          testID="inviter-username"
        />
        {status ? <Notice tone="neutral" body={status} style={styles.gap} testID="inviter-status" /> : null}
        <ActionButton label={INVITER_COPY.find} onPress={() => { void find(); }} busy={busy} style={styles.gap}
          testID="inviter-save" />
      </>
    );
  }

  return <View testID="inviter-field">{body}</View>;
}

/** Loaded on tap: the share path pulls in analytics, which the account screens never need otherwise. */
async function share(username: string, surface: string): Promise<void> {
  const { shareSmartAccountInviteOnWhatsApp } = await import('../../services/referralShare');
  await shareSmartAccountInviteOnWhatsApp(username, surface);
}

const INVITEE_STATE: Record<string, string> = {
  opening: 'Abriendo su cuenta',
  open: 'Cuenta abierta',
};

export function InviteCard({ invitations, invitees, surface = 'smart_account_invite' }: {
  invitations: SmartAccountInvitations;
  /** Who used an invitation (D10); null/undefined on a server without the list. */
  invitees?: SmartAccountInvitee[] | null;
  surface?: string;
}) {
  const [copied, setCopied] = useState(false);
  if (!invitations.canInvite) {
    return null;
  }
  const left = invitations.left;
  const username = invitations.username;
  const list = (invitees ?? []).filter((i) => i.username);
  return (
    <View testID="invite-card">
      <Card style={styles.card}>
        <View style={styles.row}>
          <IconDisc icon="user-plus" size={40} />
          <View style={styles.text}>
            <Text style={styles.title} accessibilityRole="header">Invita a quien confías</Text>
            <Text style={styles.lead} testID="invite-left">
              {left > 0
                ? `${invitationsLeftText(left, invitations.perPerson)} Es gratis para quien invitas. Una invitación cuenta cuando esa persona abre su cuenta.`
                : `Ya usaste tus ${invitations.perPerson} invitaciones. Gracias por traer a tu gente.`}
            </Text>
          </View>
        </View>
        {list.length > 0 ? (
          <View style={styles.list} testID="invitee-list">
            {list.map((i, n) => (
              <Row
                key={`${i.username}-${n}`}
                divider
                left={<IconDisc icon={i.state === 'open' ? 'check' : 'clock'} tone={i.state === 'open' ? 'mint' : 'neutral'} size={36} />}
                title={`@${i.username}`}
                subtitle={INVITEE_STATE[i.state] || ''}
                testID="invitee-row"
              />
            ))}
          </View>
        ) : null}
        {left > 0 && username ? (
          <>
            <ActionButton label="Invitar por WhatsApp" icon="send"
              onPress={() => { void share(username, surface); }} style={styles.gap}
              testID="invite-share" />
            <ActionButton label={copied ? 'Copiado' : 'Copiar mi @usuario'} variant="secondary" icon="copy"
              accessibilityLabel={copied ? `Copiado: @${username}` : `Copiar mi usuario, @${username}`}
              onPress={() => { Clipboard.setString(`@${username}`); setCopied(true); announce('Copiado'); }}
              style={styles.gapSmall} testID="invite-copy" />
          </>
        ) : null}
      </Card>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { padding: 18 },
  row: { flexDirection: 'row', alignItems: 'flex-start' },
  text: { flex: 1, marginLeft: 14 },
  title: { fontSize: 16, lineHeight: 22, fontWeight: '700', color: SA.text },
  lead: { fontSize: 14, lineHeight: 20, color: SA.muted, marginTop: 4 },
  list: { marginTop: 8 },
  gap: { marginTop: 14 },
  gapSmall: { marginTop: 10 },
});
