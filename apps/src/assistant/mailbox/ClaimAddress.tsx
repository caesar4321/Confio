// «Elige tu dirección»: before her mailbox exists she picks the name before @ia.confio.lat, once. The server checks
// every name as she types (free, allowed) and again when she takes it; it never changes after, so she confirms.
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { useApolloClient } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';

import { Text, TextInput } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { CHECK_MAILBOX_ADDRESS, CLAIM_MAILBOX, GET_MAILBOX } from './api';
import { CLAIM_MAX, typedName } from './rules';

type Check = { name: string; ok: boolean; address?: string | null; reason?: string | null };

type Props = {
  domain: string;
  suggestions: string[];
  onClaimed: () => void;
};

const WAIT_MS = 350;
const FAILED = 'No pude revisar esa dirección. Revisa tu conexión.';

export default function ClaimAddress({ domain, suggestions, onClaimed }: Props) {
  const client = useApolloClient();
  const open = useRef(true);
  const asked = useRef(0);
  const [name, setName] = useState(suggestions[0] ?? '');
  const [check, setCheck] = useState<Check | null>(null);
  const [checking, setChecking] = useState(false);
  const [taking, setTaking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [tries, setTries] = useState(0);   // a failed check asked again for the same name
  // Hers now: the picker stays busy while her mailbox loads, never offering the name again as free.
  // The address that is hers: the one just taken, or the one another phone took first.
  const [claimed, setClaimed] = useState<string | null>(null);
  const finish = (mine: string) => {
    setClaimed(mine);
    onClaimed();
  };

  useEffect(() => () => { open.current = false; }, []);

  // Each name she types is checked after a pause; only the answer for what is in the field now counts.
  useEffect(() => {
    const wanted = typedName(name);
    const ticket = ++asked.current;
    setProblem(null);
    if (!wanted) {
      setCheck(null);
      setChecking(false);
      return undefined;
    }
    setChecking(true);
    const timer = setTimeout(async () => {
      try {
        const { data } = await client.query<any>({
          query: CHECK_MAILBOX_ADDRESS, variables: { localPart: wanted }, fetchPolicy: 'no-cache',
        });
        const found = data?.agentMailboxAddress;
        if (!open.current || ticket !== asked.current) return;
        // No longer hers to pick (claimed on another phone): her mailbox, if it is there now.
        if (found && !found.ok && !found.address && await opened()) return;
        setCheck(found ? { name: wanted, ok: !!found.ok, address: found.address, reason: found.reason }
          : { name: wanted, ok: false, reason: FAILED });
      } catch {
        if (open.current && ticket === asked.current) setCheck({ name: wanted, ok: false, reason: FAILED });
      } finally {
        if (open.current && ticket === asked.current) setChecking(false);
      }
    }, WAIT_MS);
    return () => clearTimeout(timer);
  }, [client, name, tries]);

  const wanted = typedName(name);
  const current = check && check.name === wanted ? check : null;
  const ready = !!current?.ok && !checking && !taking && claimed === null;
  const address = current?.address || (wanted ? `${wanted}@${domain}` : '');

  // Her mailbox may exist already (claimed on another phone, or this claim's answer was lost): then it opens.
  const opened = async () => {
    try {
      const { data } = await client.query<any>({ query: GET_MAILBOX, variables: { offset: 0, limit: 1 }, fetchPolicy: 'no-cache' });
      if (open.current && data?.agentMailbox?.available) {
        finish(data.agentMailbox.address || '');
        return true;
      }
    } catch {
      // offline: the caller says so
    }
    return false;
  };

  const take = async () => {
    if (!current?.ok) return;
    setTaking(true);
    setProblem(null);
    try {
      const { data } = await client.mutate<any>({ mutation: CLAIM_MAILBOX, variables: { localPart: wanted } });
      const done = data?.claimAgentMailbox;
      if (!open.current) return;
      if (done?.ok) finish(done.address || address);
      else if (await opened()) return;
      // Someone took it meanwhile, or it is no longer allowed: the field says so, and the button turns off.
      else if (done?.reason) setCheck({ name: wanted, ok: false, reason: done.reason });
      else setProblem('No pude guardar tu dirección. Inténtalo de nuevo.');
    } catch {
      // The answer was lost, not necessarily the claim: if her mailbox exists now, it is hers.
      if (await opened()) return;
      if (open.current) setProblem('No pude guardar tu dirección. Revisa tu conexión e inténtalo de nuevo.');
    } finally {
      if (open.current) setTaking(false);   // a claimed name keeps the button busy (busy = taking || claimed)
    }
  };

  const confirm = () => {
    if (!ready) return;
    Alert.alert(
      `¿Usar ${address}?`,
      'No podrás cambiarla después: las reservas y compras que haga Confío IA llegarán siempre aquí.',
      [{ text: 'Cancelar', style: 'cancel' }, { text: 'Usar esta dirección', onPress: () => void take() }],
    );
  };

  return (
    <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={styles.title} accessibilityRole="header">Elige tu dirección</Text>
        <Text style={styles.text}>
          Aquí llegan las reservas, compras y registros que haga Confío IA por ti, y lo que tú reenvíes.
          Elígela con calma: no se puede cambiar después.
        </Text>

        <View style={[styles.field, current && !current.ok && !checking ? styles.fieldBad : null]}>
          <TextInput
            style={styles.input}
            value={name}
            onChangeText={(text) => setName(text.replace(/\s+/g, '').slice(0, 64))}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="off"
            keyboardType="email-address"
            returnKeyType="done"
            onSubmitEditing={confirm}
            placeholder="tu.nombre"
            placeholderTextColor={colors.muted}
            accessibilityLabel={`Nombre de tu dirección, antes de @${domain}`}
            editable={!taking && claimed === null}
          />
          <Text style={styles.domain} numberOfLines={1}>@{domain}</Text>
        </View>

        <View style={styles.status} accessibilityLiveRegion="polite">
          {claimed !== null ? (
            <View style={styles.row}>
              <Icon name="check-circle" size={16} color={colors.successText} />
              <Text style={styles.good} numberOfLines={2}>{claimed ? `${claimed} ya es tuya` : 'Abriendo tu correo…'}</Text>
            </View>
          ) : !wanted ? (
            <Text style={styles.hint}>Letras, números, puntos o guiones. De 3 a {CLAIM_MAX} caracteres.</Text>
          ) : checking || !current ? (
            <View style={styles.row}>
              <ActivityIndicator size="small" color={colors.textSecondary} />
              <Text style={styles.hint}>Revisando…</Text>
            </View>
          ) : current.ok ? (
            <View style={styles.row}>
              <Icon name="check-circle" size={16} color={colors.successText} />
              <Text style={styles.good} numberOfLines={2}>{address} está libre</Text>
            </View>
          ) : (
            <View style={styles.row}>
              <Icon name="alert-circle" size={16} color={colors.error.icon} />
              <Text style={styles.bad}>{current.reason}</Text>
              {current.reason === FAILED ? (
                <Pressable onPress={() => setTries((n) => n + 1)} hitSlop={8} accessibilityRole="button"
                  style={({ pressed }) => pressed && styles.pressed}>
                  <Text style={styles.retry}>Reintentar</Text>
                </Pressable>
              ) : null}
            </View>
          )}
        </View>

        {suggestions.length ? (
          <View style={styles.ideas}>
            <Text style={styles.ideasTitle}>Ideas libres</Text>
            <View style={styles.chips}>
              {suggestions.map((idea) => (
                <Pressable
                  key={idea}
                  onPress={() => (idea === wanted && current?.reason === FAILED ? setTries((n) => n + 1) : setName(idea))}
                  disabled={taking || claimed !== null}
                  style={({ pressed }) => [styles.chip, idea === wanted && styles.chipOn, pressed && styles.pressed]}
                  accessibilityRole="button"
                  accessibilityState={{ selected: idea === wanted }}
                  accessibilityLabel={`Usar ${idea}@${domain}`}
                >
                  <Text style={[styles.chipText, idea === wanted && styles.chipTextOn]}>{idea}</Text>
                </Pressable>
              ))}
            </View>
          </View>
        ) : null}

        <View style={styles.note}>
          <Icon name="info" size={16} color={colors.textSecondary} />
          <Text style={styles.noteText}>
            Tu correo personal sigue siendo el tuyo.
          </Text>
        </View>

        {problem ? <Text style={styles.bad} accessibilityRole="alert">{problem}</Text> : null}

        <Pressable
          onPress={confirm}
          disabled={!ready}
          style={({ pressed }) => [styles.button, !ready && styles.buttonOff, pressed && styles.pressed]}
          accessibilityRole="button"
          accessibilityState={{ disabled: !ready, busy: taking || claimed !== null }}
        >
          {taking || claimed !== null ? <ActivityIndicator color={colors.white} /> : <Text style={styles.buttonText}>Usar esta dirección</Text>}
        </Pressable>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  retry: { fontSize: 14, fontWeight: '700', color: colors.primaryDeep },
  flex: { flex: 1 },
  body: { padding: 20, paddingBottom: 40, gap: 14 },
  title: { fontSize: 22, fontWeight: '800', color: colors.textFlat },
  text: { fontSize: 15, lineHeight: 22, color: colors.gray600 },
  field: {
    flexDirection: 'row', alignItems: 'center', minHeight: 56, paddingHorizontal: 14, borderRadius: 16,
    borderWidth: 1.5, borderColor: colors.border, backgroundColor: colors.background,
  },
  fieldBad: { borderColor: colors.error.border },
  input: { flex: 1, fontSize: 17, fontWeight: '600', color: colors.textFlat, paddingVertical: 12 },
  domain: { flexShrink: 0, maxWidth: '55%', fontSize: 16, color: colors.textSecondary },
  status: { minHeight: 22 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  hint: { fontSize: 13, lineHeight: 18, color: colors.textSecondary },
  good: { flex: 1, fontSize: 14, fontWeight: '600', color: colors.successText },
  bad: { flex: 1, fontSize: 14, lineHeight: 20, color: colors.error.text },
  ideas: { gap: 8 },
  ideasTitle: { fontSize: 13, fontWeight: '700', color: colors.textSecondary },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    minHeight: 40, paddingHorizontal: 14, borderRadius: 20, justifyContent: 'center',
    backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border,
  },
  chipOn: { backgroundColor: colors.mint, borderColor: colors.successText },
  chipText: { fontSize: 14, color: colors.textFlat },
  chipTextOn: { fontWeight: '700', color: colors.successText },
  note: { flexDirection: 'row', gap: 10, padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  noteText: { flex: 1, fontSize: 13, lineHeight: 19, color: colors.textSecondary },
  button: {
    minHeight: 52, borderRadius: 16, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.successText,
  },
  buttonOff: { opacity: 0.45 },
  buttonText: { fontSize: 16, fontWeight: '700', color: colors.white },
  pressed: { opacity: 0.75 },
});
