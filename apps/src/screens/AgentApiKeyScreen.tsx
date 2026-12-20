/**
 * Perfil → Clave de API (Android only).
 *
 * The member's bot keeps its own key; Confío only registers the bot's public
 * address. The screen shows the member's personal wallet address (what the
 * bot signs its registration for), takes the three values the bot gives back
 * (its address, the signature and signedAt), and registers or replaces the
 * key after a fresh Confío Face check. Revoking only asks to confirm. Nothing
 * here can sign, so there is nothing secret to hide or wipe.
 */
import { dateLocale } from '../i18n/dates';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Platform,
  RefreshControl,
  ScrollView,
  StatusBar,
  StyleSheet,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import Clipboard from '@react-native-clipboard/clipboard';
import Icon from 'react-native-vector-icons/Feather';
import { useApolloClient, useQuery } from '@apollo/client';
import { useFocusEffect, useNavigation } from '@react-navigation/native';
import { Text } from '../components/common/AppText';
import { Button } from '../components/common/Button';
import { Header } from '../navigation/Header';
import { colors } from '../config/theme';
import { useAuthReady } from '../contexts/AuthContext';
import { GET_MY_WALLET_ANCHORS } from '../apollo/queries';
import { ensureFaceCheckSession, isFaceStepUpRequired } from '../services/faceStepUp';
import { openAppStore } from '../services/appUpdate';
import {
  AGENT_API_KEY_STATUS,
  AgentApiKeyResult,
  AgentApiKeyStatus,
  AgentKeyRegistration,
  cleanRegistration,
  REGISTER_AGENT_API_KEY,
  REPLACE_AGENT_API_KEY,
  REVOKE_AGENT_API_KEY,
} from '../services/agentApiKey';
import { FUTUROS_AGENT_SETUP, FuturosAgentSetup } from '../services/futurosAgent';

type Mode = 'register' | 'replace';
type Busy = 'submit' | 'revoke' | null;

const FACE_MUTATIONS = {
  register: { document: REGISTER_AGENT_API_KEY, field: 'registerAgentApiKey' },
  replace: { document: REPLACE_AGENT_API_KEY, field: 'replaceAgentApiKey' },
} as const;

const GENERIC_ERROR = 'No pudimos completar la acción. Intenta de nuevo.';
// security/face_step_up.py NO_REFERENCE_MESSAGE: no reference selfie, fixed by verifying identity again.
const NO_REFERENCE_MESSAGE = 'Necesitamos actualizar tu verificación de identidad antes de continuar.';
// A passed check the server refused before spending (bad signature, address in use…) is tried again within
// this window instead of asking for a new one; the server's own window is 15 minutes.
const FACE_REUSE_MS = 10 * 60_000;
const EMPTY_FORM: AgentKeyRegistration = { address: '', signature: '', signedAt: '' };

/** The server's Spanish message; `error` is a code for the app, never shown. */
export const resultMessage = (payload?: AgentApiKeyResult | null): string =>
  (payload?.message || '').trim() || GENERIC_ERROR;

const formatDate = (iso?: string | null): string | null => {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(dateLocale('es'), { day: 'numeric', month: 'short', year: 'numeric' });
};

export const AgentApiKeyScreen = () => {
  const navigation = useNavigation<any>();
  const client = useApolloClient();
  const authReady = useAuthReady();
  const { data, loading, error, refetch } = useQuery(AGENT_API_KEY_STATUS, {
    skip: !authReady,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
    notifyOnNetworkStatusChange: true,
  });
  // The owner the bot signs its registration for: the personal wallet (index 0), as the server checks it.
  const { data: anchors, loading: anchorsLoading, error: anchorsError, refetch: refetchAnchors } = useQuery(GET_MY_WALLET_ANCHORS, {
    skip: !authReady,
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'all',
  });
  const owner: string | null = anchors?.myWalletAnchors?.bscAddress || null;
  // Futuros para tu bot (Android only): its own document, so a server without it fails only the entry.
  const { data: futurosData, refetch: refetchFuturos } = useQuery(FUTUROS_AGENT_SETUP, {
    skip: !authReady || Platform.OS !== 'android',
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  const futuros: FuturosAgentSetup | null | undefined = futurosData?.futurosAgentSetup;
  // Answered, without an address: retrying will not help (the server would refuse the registration too).
  const noOwner = !owner && !anchorsLoading && !anchorsError && anchors !== undefined;
  const status: AgentApiKeyStatus | null | undefined = data?.agentApiKey;
  const [busy, setBusy] = useState<Busy>(null);
  const [formOpen, setFormOpen] = useState(false);
  // Read when an answer arrives: a form closed during the request keeps no check for the next one.
  const formOpenRef = useRef(false);
  formOpenRef.current = formOpen;
  // Register or replace, from the live status: a key revoked or added elsewhere changes it while the form is open.
  const mode: Mode = status?.hasKey ? 'replace' : 'register';
  // A passed Face check not yet spent by the server (its refusal came before Face).
  const unspentFace = useRef<{ id: string; at: number } | null>(null);
  const [form, setForm] = useState<AgentKeyRegistration>(EMPTY_FORM);
  const [pulling, setPulling] = useState(false);
  const [copied, setCopied] = useState<'owner' | 'docs' | null>(null);
  // A ref, not state: two quick taps land before the re-render that disables the buttons.
  const inFlight = useRef(false);
  const visited = useRef(false);
  const focused = useRef(false);

  useFocusEffect(useCallback(() => {
    // Back from the offer or verification: the refusal may be gone. The first
    // focus is the query's own request; never before auth (refetch ignores skip).
    if (visited.current && authReady) {
      refetch().catch(() => undefined);
      refetchAnchors().catch(() => undefined);
      if (Platform.OS === 'android') refetchFuturos().catch(() => undefined);
    }
    // A visit starts once auth is ready: the queries' own first request is that visit's load.
    if (authReady) visited.current = true;
    focused.current = true;
    // A kept Face check never outlives the visit.
    return () => {
      focused.current = false;
      unspentFace.current = null;
    };
  }, [authReady, refetch, refetchAnchors, refetchFuturos]));

  const closeForm = useCallback(() => {
    setFormOpen(false);
    setForm(EMPTY_FORM);
    // "Dirección copiada" says what this form did, not an earlier one.
    setCopied(null);
    // A cancelled form is no retry: the next registration asks for its own check.
    unspentFace.current = null;
  }, []);

  /** The key just revoked or replaced still trades in the Futuros account until its access is taken away there. */
  const afterKeyChange = useCallback((message: string, oldKey?: string | null) => {
    const granted = !!oldKey && (futuros?.grantedKeys || []).some((k) => k.toLowerCase() === oldKey.toLowerCase());
    if (!granted) {
      Alert.alert('Clave de API', message);
      return;
    }
    Alert.alert('Clave de API', `${message} Esa clave todavía puede operar en tu cuenta de Futuros.`, [
      { text: 'Ahora no', style: 'cancel' },
      { text: 'Quitar acceso del bot', onPress: () => navigation.navigate('FuturosAgent', { revokeKey: oldKey }) },
    ]);
  }, [futuros?.grantedKeys, navigation]);

  const submit = useCallback(async () => {
    if (!formOpen || inFlight.current) return;
    const registration = cleanRegistration(form);
    if (!registration) {
      Alert.alert('Clave de API', 'Pega la dirección de tu bot, la firma y signedAt.');
      return;
    }
    inFlight.current = true;
    setBusy('submit');
    try {
      // A check of its own, run right before the mutation; one the server refused before spending is reused.
      const kept = unspentFace.current;
      const faceSessionId = kept && Date.now() - kept.at < FACE_REUSE_MS
        ? kept.id
        : await ensureFaceCheckSession('agent_api_key');
      unspentFace.current = null;
      if (!faceSessionId) return;
      // The form closed or the screen was left during the check: nothing is sent for a form no longer shown.
      if (!formOpenRef.current || !focused.current) return;
      const at = kept && kept.id === faceSessionId ? kept.at : Date.now();
      const { document, field } = FACE_MUTATIONS[mode];
      const oldKey = mode === 'replace' ? status?.address : null;
      const { data: result } = await client.mutate({
        mutation: document,
        variables: { ...registration, faceSessionId },
        fetchPolicy: 'no-cache',
      });
      const payload: AgentApiKeyResult | undefined = result?.[field];
      if (payload?.success) {
        closeForm();
        afterKeyChange(mode === 'replace'
          ? 'Listo: tu bot ya puede usar su nueva clave. La anterior dejó de funcionar y sus órdenes pendientes se cancelaron.'
          : 'Listo: tu bot ya puede usar su clave.', oldKey);
      } else if (isFaceStepUpRequired(payload?.nextStep)) {
        Alert.alert('Confirma que eres tú', resultMessage(payload));
      } else {
        // Refused before Face was spent: the next try reuses this check. The form stays filled: a bad
        // signature is fixed by pasting a new one, not by retyping everything.
        // Only while still on screen: a blur during the request has already dropped what this visit kept.
        if (payload && focused.current && formOpenRef.current) unspentFace.current = { id: faceSessionId, at };
        Alert.alert('Clave de API', resultMessage(payload));
      }
    } catch {
      Alert.alert('Clave de API', GENERIC_ERROR);
    } finally {
      inFlight.current = false;
      setBusy(null);
      refetch().catch(() => undefined);
      if (Platform.OS === 'android') refetchFuturos().catch(() => undefined);
    }
  }, [afterKeyChange, client, closeForm, form, formOpen, mode, refetch, refetchFuturos, status?.address]);

  const revoke = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy('revoke');
    const oldKey = status?.address;
    try {
      const { data: result } = await client.mutate({ mutation: REVOKE_AGENT_API_KEY, fetchPolicy: 'no-cache' });
      const payload: AgentApiKeyResult | undefined = result?.revokeAgentApiKey;
      if (payload?.success) {
        closeForm();
        afterKeyChange('Revocaste la clave: tu bot ya no puede usarla y sus órdenes pendientes se cancelaron.', oldKey);
      } else {
        Alert.alert('Clave de API', resultMessage(payload));
      }
    } catch {
      Alert.alert('Clave de API', GENERIC_ERROR);
    } finally {
      inFlight.current = false;
      setBusy(null);
      refetch().catch(() => undefined);
      if (Platform.OS === 'android') refetchFuturos().catch(() => undefined);
    }
  }, [afterKeyChange, client, closeForm, refetch, refetchFuturos, status?.address]);

  const confirmRevoke = useCallback(() => {
    if (inFlight.current) return;
    Alert.alert(
      'Revocar clave',
      // A new key is promised only when the server would take one.
      !status?.canRegister
        ? 'La clave deja de funcionar ahora y se cancelan las órdenes pendientes de tu bot.'
        : 'La clave deja de funcionar ahora y se cancelan las órdenes pendientes de tu bot. Podrás registrar una nueva cuando quieras.',
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Revocar', style: 'destructive', onPress: () => { void revoke(); } },
      ],
    );
  }, [revoke, status?.canRegister]);

  const copy = useCallback((what: 'owner' | 'docs', value?: string | null) => {
    if (!value) return;
    Clipboard.setString(value);
    setCopied(what);
  }, []);

  // A form the server would no longer take (subscription lapsed, verification needed…) closes: when it can
  // register again the member starts over, never with a stale signature.
  useEffect(() => {
    if (formOpen && status && !status.canRegister) closeForm();
  }, [closeForm, formOpen, status]);

  const pullToRefresh = useCallback(() => {
    if (!authReady) return; // refetch ignores skip: never before auth
    setPulling(true);
    Promise.all([
      refetch().catch(() => undefined),
      refetchAnchors().catch(() => undefined),
      Platform.OS === 'android' ? refetchFuturos().catch(() => undefined) : undefined,
    ]).finally(() => setPulling(false));
  }, [authReady, refetch, refetchAnchors, refetchFuturos]);

  // The entry: set up with a live key, or (key gone) what is still the owner's to do there: a granted key to take
  // away, a live round to close or bring home.
  const showsFuturos = Platform.OS === 'android' && !!futuros && (
    (!!status?.hasKey && futuros.available) || !!futuros.grantedKeys?.length || !!futuros.openRound);
  const createdAt = formatDate(status?.createdAt);
  const lastUsedAt = formatDate(status?.lastUsedAt);
  const setField = (field: keyof AgentKeyRegistration) => (value: string) =>
    setForm((current) => ({ ...current, [field]: value }));

  let body: React.ReactNode;
  if (!status) {
    // Before auth the status query is skipped: still loading, not "not available".
    body = loading || !authReady ? (
      <View style={styles.center}><ActivityIndicator color={colors.primary} /></View>
    ) : (
      <View style={styles.center}>
        <Text style={styles.muted}>
          {error ? 'No pudimos cargar tu clave. Desliza hacia abajo para intentar de nuevo.' : 'La clave de API no está disponible para esta cuenta.'}
        </Text>
      </View>
    );
  } else {
    body = (
      <>
        <Text style={styles.intro}>
          Conecta tu propio bot a Confío. Con su clave puede leer tu cuenta y hacer compras y ventas al contado desde
          tu Cuenta inteligente, dentro de tu límite semanal. Cada orden paga la comisión de 0,9 %.
        </Text>
        <Text style={styles.intro}>
          Tu bot crea y guarda su propia clave: Confío solo registra su dirección pública y nunca ve nada que pueda firmar.
        </Text>

        {status.hasKey && (
          <View style={styles.card}>
            <Text style={styles.label}>Clave de tu bot</Text>
            <View style={styles.row}>
              <Icon name="key" size={18} color={colors.text.secondary} />
              <Text style={styles.mono}>{status.keyHint || status.address || 'Clave activa'}</Text>
            </View>
            {createdAt && <Text style={styles.meta}>Registrada el {createdAt}</Text>}
            <Text style={styles.meta}>{lastUsedAt ? `Último uso: ${lastUsedAt}` : 'Aún sin usar'}</Text>
            <View style={styles.actions}>
              {status.canRegister && !formOpen && (
                <Button title="Cambiar clave" variant="secondary" onPress={() => setFormOpen(true)} disabled={!!busy} />
              )}
              <Button
                title="Revocar"
                variant="ghost"
                onPress={confirmRevoke}
                loading={busy === 'revoke'}
                disabled={!!busy}
                textStyle={styles.revokeText}
              />
            </View>
          </View>
        )}

        {showsFuturos && (
          <TouchableOpacity style={styles.entry} onPress={() => navigation.navigate('FuturosAgent')}
            accessibilityRole="button" testID="agent-key-futuros">
            <Icon name="trending-up" size={20} color={colors.primaryDark} />
            <View style={styles.entryText}>
              <Text style={styles.entryTitle}>Futuros para tu bot</Text>
              <Text style={styles.meta}>Tu bot opera futuros dentro de los límites que firmas.</Text>
            </View>
            <Icon name="chevron-right" size={18} color={colors.text.secondary} />
          </TouchableOpacity>
        )}

        {!status.hasKey && status.canRegister && !formOpen && (
          <Button title="Registrar la clave de mi bot" onPress={() => setFormOpen(true)} disabled={!!busy} />
        )}

        {formOpen && status.canRegister && (
          <View style={styles.card} testID="agent-key-form">
            <Text style={styles.label}>{mode === 'replace' ? 'Nueva clave' : 'Registrar clave'}</Text>
            <Text style={styles.hint}>
              1. Dale a tu bot la dirección de tu billetera de Confío. Con su clave firma el registro
              (EIP-712 RegisterAgentKey) y te devuelve su dirección, la firma y signedAt. La firma vale 10 minutos.
            </Text>
            {owner ? (
              <View style={styles.ownerBox}>
                <Text style={styles.mono} selectable>{owner}</Text>
                <TouchableOpacity style={styles.inlineAction} onPress={() => copy('owner', owner)} accessibilityRole="button"
                  testID="agent-key-copy-owner">
                  <Icon name={copied === 'owner' ? 'check' : 'copy'} size={16} color={colors.primaryDark} />
                  <Text style={styles.inlineActionText}>{copied === 'owner' ? 'Dirección copiada' : 'Copiar mi dirección'}</Text>
                </TouchableOpacity>
              </View>
            ) : anchorsLoading && !anchorsError ? (
              <ActivityIndicator color={colors.primary} />
            ) : noOwner ? (
              <Text style={styles.muted}>Tu cuenta personal todavía no tiene una billetera lista para registrar una clave.</Text>
            ) : (
              <Text style={styles.muted}>No pudimos cargar la dirección de tu billetera. Desliza hacia abajo para intentar de nuevo.</Text>
            )}
            <Text style={styles.hint}>2. Pega aquí lo que te devolvió tu bot.</Text>
            <TextInput
              style={styles.input}
              placeholder="Dirección de tu bot (0x…)"
              placeholderTextColor={colors.text.light}
              value={form.address}
              onChangeText={setField('address')}
              autoCapitalize="none"
              autoCorrect={false}
              testID="agent-key-address"
            />
            <TextInput
              style={[styles.input, styles.inputTall]}
              placeholder="Firma (0x…)"
              placeholderTextColor={colors.text.light}
              value={form.signature}
              onChangeText={setField('signature')}
              autoCapitalize="none"
              autoCorrect={false}
              multiline
              testID="agent-key-signature"
            />
            <TextInput
              style={styles.input}
              placeholder="signedAt"
              placeholderTextColor={colors.text.light}
              value={form.signedAt}
              onChangeText={setField('signedAt')}
              keyboardType="number-pad"
              testID="agent-key-signed-at"
            />
            <View style={styles.actions}>
              <Button
                title={mode === 'replace' ? 'Cambiar clave' : 'Registrar clave'}
                onPress={() => { void submit(); }}
                loading={busy === 'submit'}
                disabled={!!busy || !owner}
              />
              <Button title="Cancelar" variant="ghost" onPress={closeForm} disabled={!!busy} />
            </View>
            {mode === 'replace' && (
              <Text style={styles.hint}>
                La clave actual deja de funcionar en cuanto registres la nueva, y se cancelan las órdenes pendientes de tu bot.
              </Text>
            )}
          </View>
        )}

        {!!status.refusalMessage && (
          <View style={styles.notice}>
            <Text style={styles.noticeText}>{status.refusalMessage}</Text>
            {/* A refusal the person can fix gets the way to fix it. */}
            {status.refusalCode === 'subscription_required' && (
              <Button
                title="Ver Cuenta inteligente"
                onPress={() => navigation.navigate('SmartAccountOffer', { door: 'chip', trigger: 'agent_api_key' })}
              />
            )}
            {(status.refusalCode === 'kyc_required'
              || (status.refusalCode === 'face_unavailable' && status.refusalMessage === NO_REFERENCE_MESSAGE)) && (
              <Button title="Verificar identidad" onPress={() => navigation.navigate('Verification')} />
            )}
            {status.refusalCode === 'update_required' && (
              <Button title="Actualizar Confío" onPress={() => { openAppStore().catch(() => undefined); }} />
            )}
          </View>
        )}

        {!!status.docsUrl && (
          // The docs are JSON for the bot, not a page for a phone browser: copy the address for the bot's settings.
          <View style={styles.docsBox}>
            <Text style={styles.hint}>Tu bot lee la documentación en {status.docsUrl}</Text>
            <TouchableOpacity style={styles.inlineAction} onPress={() => copy('docs', status.docsUrl)} accessibilityRole="button"
              testID="agent-key-copy-docs">
              <Icon name={copied === 'docs' ? 'check' : 'copy'} size={16} color={colors.primaryDark} />
              <Text style={styles.inlineActionText}>{copied === 'docs' ? 'Dirección copiada' : 'Copiar la dirección de la API'}</Text>
            </TouchableOpacity>
          </View>
        )}
      </>
    );
  }

  return (
    <View style={styles.safe}>
      <StatusBar barStyle="light-content" backgroundColor={colors.heroField} />
      <Header
        navigation={navigation}
        title="Clave de API"
        backgroundColor={colors.heroField}
        isLight
        showBackButton
        onBackPress={() => navigation.goBack()}
      />
      <ScrollView
        style={styles.body}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={pullToRefresh} />}
      >
        {body}
      </ScrollView>
    </View>
  );
};

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.neutral },
  body: { flex: 1, backgroundColor: colors.neutral },
  content: { padding: 16, paddingBottom: 40, gap: 16 },
  center: { paddingVertical: 64, alignItems: 'center', paddingHorizontal: 16 },
  muted: { color: colors.text.secondary, textAlign: 'center', fontSize: 14, lineHeight: 21 },
  intro: { color: colors.text.secondary, fontSize: 14, lineHeight: 21 },
  card: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 16,
    gap: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.04,
    shadowRadius: 6,
    elevation: 2,
  },
  label: { fontSize: 11, fontWeight: '700', color: colors.text.light, textTransform: 'uppercase', letterSpacing: 0.6 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  mono: { fontFamily: 'monospace', fontSize: 14, lineHeight: 20, color: colors.text.primary, flexShrink: 1 },
  ownerBox: { backgroundColor: colors.neutral, borderRadius: 10, padding: 12, gap: 6 },
  input: {
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontFamily: 'monospace',
    fontSize: 14,
    color: colors.text.primary,
  },
  inputTall: { minHeight: 72, textAlignVertical: 'top' },
  meta: { fontSize: 13, color: colors.text.secondary },
  actions: { gap: 10, marginTop: 6 },
  revokeText: { color: colors.danger },
  hint: { fontSize: 13, lineHeight: 19, color: colors.text.secondary },
  notice: { backgroundColor: colors.white, borderRadius: 16, padding: 16, gap: 14 },
  noticeText: { fontSize: 14, lineHeight: 21, color: colors.text.primary },
  docsBox: { gap: 4, alignItems: 'center' },
  entry: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: colors.white, borderRadius: 16, padding: 16 },
  entryText: { flex: 1, gap: 2 },
  entryTitle: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  inlineAction: { flexDirection: 'row', alignItems: 'center', gap: 8, alignSelf: 'center', paddingVertical: 8 },
  inlineActionText: { fontSize: 14, fontWeight: '700', color: colors.primaryDark },
});
