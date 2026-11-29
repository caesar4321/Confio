/**
 * Perfil → Clave de API → Futuros para tu bot (Android only, personal account).
 *
 * The member's bot trades futuros with the member's own money through their Futuros account (ConfioHyperAccount),
 * within two limits the member signs here: the Card rule cap (how much ConfioFuturosSpender may pull per 28 days,
 * signed with Face through the usual Cuenta inteligente sign flow) and the bot key's limits (an EIP-712 Grant signed
 * with the personal wallet key, then a fresh Confío Face check). The member can also take a key's access away and,
 * while a round is live, close it or bring the money home without the bot. Every document is checked against the
 * contract's own types before it is signed (services/futurosAgent.ts).
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Modal,
  Platform,
  RefreshControl,
  ScrollView,
  StatusBar,
  StyleSheet,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import { useApolloClient, useQuery } from '@apollo/client';
import { useFocusEffect, useNavigation, useRoute } from '@react-navigation/native';
import { Text } from '../components/common/AppText';
import { Button } from '../components/common/Button';
import { Header } from '../navigation/Header';
import { colors } from '../config/theme';
import { useAuthReady } from '../contexts/AuthContext';
import { ensureFaceCheckSession } from '../services/faceStepUp';
import { prepareSmartAccountCardRule } from '../services/smartAccount';
import { SignFlowSheet } from '../components/smartAccount/SignFlowSheet';
import { useSignFlow } from '../components/smartAccount/useSignFlow';
import {
  assertClose,
  assertGrant,
  assertRevoke,
  assertSweep,
  checkTyped,
  cleanLeverage,
  cleanUsd,
  FUTUROS_AGENT_SETUP,
  FuturosAgentResult,
  FuturosAgentSetup,
  FuturosMarket,
  FuturosTypedData,
  LEVERAGE_DEFAULT,
  LEVERAGE_MAX,
  LEVERAGE_MIN,
  MAX_MARKETS,
  ownerWallet,
  parseRound,
  parseTypedJson,
  PREPARE_FUTUROS_AGENT_GRANT,
  PREPARE_FUTUROS_AGENT_OWNER_ACTION,
  PREPARE_FUTUROS_AGENT_REVOKE,
  signTyped,
  SUBMIT_FUTUROS_AGENT_GRANT,
  SUBMIT_FUTUROS_AGENT_OWNER_ACTION,
  SUBMIT_FUTUROS_AGENT_REVOKE,
} from '../services/futurosAgent';

const TITLE = 'Futuros para tu bot';
const GENERIC_ERROR = 'No pudimos completar la acción. Intenta de nuevo.';
const MISMATCH_ERROR = 'No pudimos comprobar lo que ibas a firmar, así que no lo firmamos. Intenta de nuevo.';
const ROW_HEIGHT = 52;
// futuros_agent/flow.py SWEEP_ATTENTION_CODES: a round in attention the owner's signed Sweep moves on.
const SWEEP_ATTENTION_CODES = ['sweep_needs_signature', 'sweep_stuck'];

type Busy = 'grant' | 'revoke' | 'close' | 'sweep' | null;

/** The server's Spanish message; `error` is a code for the app, never shown. */
export const resultMessage = (payload?: FuturosAgentResult | null): string =>
  (payload?.message || '').trim() || GENERIC_ERROR;

const shortAddress = (address?: string | null) =>
  address && address.length > 14 ? `${address.slice(0, 8)}…${address.slice(-6)}` : address || '';

const usd = (value?: string | null) => {
  const n = Number(value);
  return Number.isFinite(n) ? `US$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '';
};

const ROUND_STATE: Record<string, string> = {
  pulling: 'Enviando el dinero a tu cuenta de Futuros',
  bridging: 'Enviando el dinero a tu cuenta de Futuros',
  funded: 'Abriendo la operación',
  opening: 'Abriendo la operación',
  open: 'Operación abierta',
  unfilled: 'La orden no se llenó',
  closing: 'Cerrando la operación',
  flat: 'Cerrada: el dinero va a volver',
  sweeping: 'El dinero está volviendo',
  returning: 'El dinero está volviendo',
  attention: 'Estamos revisando esta operación',
};

export const FuturosAgentScreen = () => {
  const navigation = useNavigation<any>();
  const route = useRoute<any>();
  const client = useApolloClient();
  const authReady = useAuthReady();
  const android = Platform.OS === 'android';
  const { data, loading, error, refetch } = useQuery(FUTUROS_AGENT_SETUP, {
    skip: !authReady || !android,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
    notifyOnNetworkStatusChange: true,
  });
  const setup: FuturosAgentSetup | null | undefined = data?.futurosAgentSetup;
  const markets: FuturosMarket[] = useMemo(() => setup?.markets || [], [setup?.markets]);
  const round = parseRound(setup?.openRound);
  const roundCoin = round?.asset !== undefined ? markets.find((m) => m.asset === round.asset)?.coin : undefined;
  const grantedKeys = setup?.grantedKeys || [];
  // Only where the server takes them (flow.py _close, _sweep_signed): nothing is signed just to be refused.
  // ('funded' before its Open is relayed is sweepable too, but the app cannot tell it from one already relayed.)
  const canClose = !!round && ['open', 'closing'].includes(round.state || '');
  const canSweep = !!round && (round.state === 'unfilled'
    || (round.state === 'attention' && SWEEP_ATTENTION_CODES.includes(round.error_code || '')));

  const [busy, setBusy] = useState<Busy>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [pulling, setPulling] = useState(false);
  const [cap, setCap] = useState('');
  const [leverage, setLeverage] = useState(String(LEVERAGE_DEFAULT));
  const [margin, setMargin] = useState('');
  const [assets, setAssets] = useState<number[]>([]);
  const [picking, setPicking] = useState(false);
  const [search, setSearch] = useState('');
  // A ref, not state: two quick taps land before the re-render that disables the buttons.
  const inFlight = useRef(false);
  const focused = useRef(false);
  const visited = useRef(false);
  const prefilled = useRef(false);
  const revokeOffered = useRef(false);
  const flow = useSignFlow();

  useFocusEffect(useCallback(() => {
    // Back from verification or the offer: the refusal may be gone. Never before auth (refetch ignores skip).
    if (visited.current && authReady && android) refetch().catch(() => undefined);
    if (authReady) visited.current = true;
    focused.current = true;
    return () => { focused.current = false; };
  }, [android, authReady, refetch]));

  // The form starts from what is signed now: the live cap and the bot's live limits.
  useEffect(() => {
    if (!setup || prefilled.current) return;
    prefilled.current = true;
    if (setup.cardRule?.capUsd) setCap(String(Number(setup.cardRule.capUsd)));
    if (setup.grant?.maxLeverage) setLeverage(String(setup.grant.maxLeverage));
    if (setup.grant?.maxMarginUsd) setMargin(String(Number(setup.grant.maxMarginUsd)));
    // Only markets the picker shows: a delisted one would be signed again without the member seeing it.
    const listed = new Set((setup.markets || []).map((m) => m.asset));
    if (setup.grant?.assets?.length) setAssets(setup.grant.assets.filter((a) => listed.has(a)));
  }, [setup]);

  const reload = useCallback(() => { if (authReady && android) refetch().catch(() => undefined); }, [android, authReady, refetch]);

  const pullToRefresh = useCallback(() => {
    if (!authReady || !android) return;
    setPulling(true);
    refetch().catch(() => undefined).finally(() => setPulling(false));
  }, [android, authReady, refetch]);

  /** One signing action at a time: prepare → check → sign → (Face) → submit; the server's message on refusal. */
  const run = useCallback(async (kind: Exclude<Busy, null>, action: () => Promise<string | null>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    try {
      const done = await action();
      if (done) Alert.alert(TITLE, done);
    } catch (e) {
      Alert.alert(TITLE, (e as Error)?.name === 'TypedDataMismatch' ? MISMATCH_ERROR : GENERIC_ERROR);
    } finally {
      inFlight.current = false;
      setBusy(null);
      reload();
    }
  }, [reload]);

  const mutate = useCallback(async (mutation: any, field: string, variables: Record<string, unknown>) => {
    const { data: result } = await client.mutate({ mutation, variables, fetchPolicy: 'no-cache' });
    return result?.[field] as FuturosAgentResult | undefined;
  }, [client]);

  /** The personal wallet's key, only when it is the account's owner the server named. */
  const signer = useCallback(async () => {
    const wallet = await ownerWallet();
    if (!setup?.ownerAddress || wallet.address.toLowerCase() !== setup.ownerAddress.toLowerCase()) {
      const err = new Error('owner mismatch');
      err.name = 'TypedDataMismatch';
      throw err;
    }
    return wallet;
  }, [setup?.ownerAddress]);

  /** The account a prepared document is for: the server's, and the one this screen shows when it shows one. */
  const accountOf = useCallback((payload: FuturosAgentResult): string => {
    const account = payload.hyperAccount || '';
    if (!account || (setup?.hyperAccount && setup.hyperAccount.toLowerCase() !== account.toLowerCase())) {
      const err = new Error('account mismatch');
      err.name = 'TypedDataMismatch';
      throw err;
    }
    return account;
  }, [setup?.hyperAccount]);

  // ── Límite (Card rule) ──
  const signCap = useCallback(() => {
    const amountUsd = cleanUsd(cap);
    if (!amountUsd || !setup?.spenderAddress) {
      Alert.alert(TITLE, 'Escribe un monto.');
      return;
    }
    void flow.start({
      faceStepUp: true,
      prepare: () => prepareSmartAccountCardRule({
        ruleId: setup.cardRule?.ruleId ?? null, spender: setup.spenderAddress!, amountUsd, frequency: 'monthly',
      }),
    });
  }, [cap, flow, setup]);

  // ── Límites del bot (Grant) ──
  const signGrant = useCallback(() => {
    const maxLeverage = cleanLeverage(leverage);
    const maxMarginUsd = cleanUsd(margin);
    const key = setup?.apiKeyAddress;
    if (!maxLeverage) { Alert.alert(TITLE, `El apalancamiento va de ${LEVERAGE_MIN} a ${LEVERAGE_MAX}.`); return; }
    if (!maxMarginUsd) { Alert.alert(TITLE, 'Escribe el máximo por operación.'); return; }
    if (!assets.length) { Alert.alert(TITLE, 'Elige al menos un mercado.'); return; }
    if (!key) return;
    const terms = { key, maxLeverage, maxMarginUsd, assets };
    void run('grant', async () => {
      const prepared = await mutate(PREPARE_FUTUROS_AGENT_GRANT, 'prepareFuturosAgentGrant',
        { maxLeverage, maxMarginUsd, assets: terms.assets });
      if (!prepared?.success || !prepared.grantId || !prepared.typedData) return resultMessage(prepared);
      const typed = checkTyped(parseTypedJson(prepared.typedData), 'Grant', accountOf(prepared));
      assertGrant(typed, terms);
      const signature = signTyped(typed, (await signer()).privKeyHex);
      // A check of its own, right before the mutation that spends it: these limits decide what the bot may trade.
      const faceSessionId = await ensureFaceCheckSession('agent_api_key');
      if (!faceSessionId) return null;
      // Left the screen during the check: nothing is sent for limits no longer shown.
      if (!focused.current) return 'No se envió porque saliste de la pantalla. Vuelve a firmar tus límites.';
      const result = await mutate(SUBMIT_FUTUROS_AGENT_GRANT, 'submitFuturosAgentGrant',
        { grantId: prepared.grantId, signature, faceSessionId });
      // A refusal (Face included: its message says what to do) is the server's own words.
      return result?.success
        ? 'Listo: tu bot ya puede operar dentro de estos límites. Se activan en unos minutos.'
        : resultMessage(result);
    });
  }, [accountOf, assets, leverage, margin, mutate, run, setup?.apiKeyAddress, signer]);

  // ── Quitar acceso del bot (Revoke) ──
  const revoke = useCallback((key: string) => {
    if (inFlight.current) return;
    setRevoking(key);
    void run('revoke', async () => {
      const prepared = await mutate(PREPARE_FUTUROS_AGENT_REVOKE, 'prepareFuturosAgentRevoke', { key });
      if (!prepared?.success || !prepared.revokeId || !prepared.typedData) return resultMessage(prepared);
      const typed = checkTyped(parseTypedJson(prepared.typedData), 'Revoke', accountOf(prepared));
      assertRevoke(typed, key);
      const signature = signTyped(typed, (await signer()).privKeyHex);
      const result = await mutate(SUBMIT_FUTUROS_AGENT_REVOKE, 'submitFuturosAgentRevoke',
        { revokeId: prepared.revokeId, signature });
      return result?.success ? 'Listo: esa clave ya no puede operar en tu cuenta de Futuros.' : resultMessage(result);
    });
  }, [accountOf, mutate, run, signer]);

  const confirmRevoke = useCallback((key: string) => {
    if (inFlight.current) return;
    Alert.alert('Quitar acceso del bot', `La clave ${shortAddress(key)} deja de poder operar en tu cuenta de Futuros.`, [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Quitar acceso', style: 'destructive', onPress: () => revoke(key) },
    ]);
  }, [revoke]);

  // From the key screen, after the member revoked or replaced the key: offer it once, for a key still granted.
  const revokeKey: string | undefined = route.params?.revokeKey;
  useEffect(() => {
    if (!revokeKey || revokeOffered.current || !setup) return;
    revokeOffered.current = true;
    const match = grantedKeys.find((k) => k.toLowerCase() === revokeKey.toLowerCase());
    if (match) confirmRevoke(match);
  }, [confirmRevoke, grantedKeys, revokeKey, setup]);

  // ── the owner's way out (Close / Sweep) ──
  const ownerAction = useCallback((action: 'close' | 'sweep') => {
    const asset = round?.asset;
    void run(action, async () => {
      const prepared = await mutate(PREPARE_FUTUROS_AGENT_OWNER_ACTION, 'prepareFuturosAgentOwnerAction', { action });
      if (!prepared?.success || !prepared.typedData) return resultMessage(prepared);
      const account = accountOf(prepared);
      const raw = parseTypedJson(prepared.typedData);
      let documents: FuturosTypedData[];
      if (action === 'close') {
        if (Array.isArray(raw)) throw Object.assign(new Error('shape'), { name: 'TypedDataMismatch' });
        const typed = checkTyped(raw, 'Close', account);
        assertClose(typed, asset);
        documents = [typed];
      } else {
        if (!Array.isArray(raw) || raw.length < 1 || raw.length > 3) {
          throw Object.assign(new Error('shape'), { name: 'TypedDataMismatch' });
        }
        documents = raw.map((item) => {
          const typed = checkTyped(item, 'Sweep', account);
          assertSweep(typed);
          return typed;
        });
      }
      const { privKeyHex } = await signer();
      const signatures = documents.map((typed) => signTyped(typed, privKeyHex));
      const messages = action === 'close' ? documents[0].message : documents.map((typed) => typed.message);
      const result = await mutate(SUBMIT_FUTUROS_AGENT_OWNER_ACTION, 'submitFuturosAgentOwnerAction',
        { action, messages: JSON.stringify(messages), signatures });
      if (!result?.success) return resultMessage(result);
      return action === 'close'
        ? 'Listo: tu posición se está cerrando. Después el dinero vuelve a tu Cuenta inteligente.'
        : 'Listo: el dinero está volviendo a tu Cuenta inteligente.';
    });
  }, [accountOf, mutate, round?.asset, run, signer]);

  const confirmClose = useCallback(() => {
    if (inFlight.current) return;
    Alert.alert('Cerrar ahora', 'Tu posición se cierra al precio de mercado y el dinero vuelve a tu Cuenta inteligente.', [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Cerrar ahora', onPress: () => ownerAction('close') },
    ]);
  }, [ownerAction]);

  const toggleAsset = useCallback((asset: number) => {
    if (!assets.includes(asset) && assets.length >= MAX_MARKETS) {
      Alert.alert(TITLE, `Puedes elegir hasta ${MAX_MARKETS} mercados.`);
      return;
    }
    setAssets((current) => (current.includes(asset) ? current.filter((a) => a !== asset) : [...current, asset]));
  }, [assets]);

  const filteredMarkets = useMemo(() => {
    const q = search.trim().toUpperCase();
    return q ? markets.filter((m) => m.coin.toUpperCase().includes(q)) : markets;
  }, [markets, search]);

  const chosenCoins = assets
    .map((a) => markets.find((m) => m.asset === a)?.coin)
    .filter(Boolean) as string[];
  const anyBusy = !!busy || flow.state.phase === 'preparing' || flow.state.phase === 'signing';

  let body: React.ReactNode;
  if (!android) {
    body = <View style={styles.center}><Text style={styles.muted}>Futuros para tu bot está disponible en Android.</Text></View>;
  } else if (!setup) {
    body = loading || !authReady ? (
      <View style={styles.center}><ActivityIndicator color={colors.primary} /></View>
    ) : (
      <View style={styles.center}>
        <Text style={styles.muted}>
          {error ? 'No pudimos cargar Futuros para tu bot. Desliza hacia abajo para intentar de nuevo.' : 'Futuros para tu bot no está disponible para esta cuenta.'}
        </Text>
      </View>
    );
  } else {
    body = (
      <>
        <Text style={styles.intro}>
          Tu bot opera futuros con tu dinero, dentro de los límites que firmas aquí. Cada operación paga la comisión
          de 0,9 % al salir y al volver.
        </Text>

        {!!setup.refusalMessage && (
          <View style={styles.notice}><Text style={styles.noticeText}>{setup.refusalMessage}</Text></View>
        )}

        <View style={styles.card}>
          {!!setup.apiKeyAddress && (
            <View style={styles.field}>
              <Text style={styles.label}>Clave de tu bot</Text>
              <Text style={styles.mono} selectable>{setup.apiKeyAddress}</Text>
            </View>
          )}
          {!!setup.ownerAddress && (
            <View style={styles.field}>
              <Text style={styles.label}>Tu billetera</Text>
              <Text style={styles.mono} selectable>{setup.ownerAddress}</Text>
            </View>
          )}
          <View style={styles.field}>
            <Text style={styles.label}>Tu cuenta de Futuros</Text>
            {setup.hyperAccount
              ? <Text style={styles.mono} selectable>{setup.hyperAccount}</Text>
              : <Text style={styles.hint}>Se crea cuando firmes los límites de tu bot.</Text>}
          </View>
        </View>

        {!!round && (
          <View style={styles.card} testID="futuros-round">
            <Text style={styles.label}>Operación en curso</Text>
            <Text style={styles.roundTitle}>
              {roundCoin || (round.asset !== undefined ? `Mercado ${round.asset}` : 'Futuros')}
              {round.margin_usd ? ` · ${usd(round.margin_usd)}` : ''}
            </Text>
            <Text style={styles.meta}>{ROUND_STATE[round.state || ''] || 'En curso'}</Text>
            {(canClose || canSweep) && (
              <View style={styles.actions}>
                {canClose && (
                  <Button title="Cerrar ahora" variant="secondary" onPress={confirmClose}
                    loading={busy === 'close'} disabled={anyBusy} />
                )}
                {canSweep && (
                  <Button title="Traer el dinero" variant="ghost" onPress={() => ownerAction('sweep')}
                    loading={busy === 'sweep'} disabled={anyBusy} />
                )}
              </View>
            )}
          </View>
        )}

        {setup.available && !!setup.spenderAddress && (
          <View style={styles.card} testID="futuros-cap">
            <Text style={styles.label}>Límite</Text>
            <Text style={styles.hint}>
              {setup.cardRule?.capUsd
                ? `Hoy: hasta ${usd(setup.cardRule.capUsd)} cada 28 días, comisión incluida.`
                : 'Lo máximo que tu bot puede usar de tu Cuenta inteligente cada 28 días, comisión incluida.'}
            </Text>
            <TextInput style={styles.input} value={cap} onChangeText={setCap} keyboardType="decimal-pad"
              placeholder="US$ cada 28 días" placeholderTextColor={colors.text.light} testID="futuros-cap-input" />
            <Button title="Firmar con Confío Face" onPress={signCap} disabled={anyBusy}
              loading={flow.state.phase === 'preparing'} />
          </View>
        )}

        {setup.available && !!setup.apiKeyAddress && (
          <View style={styles.card} testID="futuros-grant">
            <Text style={styles.label}>Límites del bot</Text>
            <Text style={styles.fieldLabel}>Apalancamiento máximo ({LEVERAGE_MIN}–{LEVERAGE_MAX})</Text>
            <TextInput style={styles.input} value={leverage} onChangeText={setLeverage} keyboardType="number-pad"
              placeholder={String(LEVERAGE_DEFAULT)} placeholderTextColor={colors.text.light} testID="futuros-leverage" />
            <Text style={styles.fieldLabel}>Máximo por operación</Text>
            <TextInput style={styles.input} value={margin} onChangeText={setMargin} keyboardType="decimal-pad"
              placeholder="US$" placeholderTextColor={colors.text.light} testID="futuros-margin" />
            <Text style={styles.fieldLabel}>Mercados</Text>
            <TouchableOpacity style={styles.picker} onPress={() => setPicking(true)} accessibilityRole="button"
              testID="futuros-markets-open">
              <Text style={chosenCoins.length ? styles.pickerText : styles.pickerPlaceholder} numberOfLines={2}>
                {chosenCoins.length ? chosenCoins.join(', ') : 'Elegir mercados'}
              </Text>
              <Icon name="chevron-right" size={18} color={colors.text.secondary} />
            </TouchableOpacity>
            <Button title="Firmar límites del bot" onPress={signGrant} loading={busy === 'grant'} disabled={anyBusy} />
          </View>
        )}

        {grantedKeys.length > 0 && (
          <View style={styles.card} testID="futuros-granted">
            <Text style={styles.label}>Quitar acceso del bot</Text>
            {grantedKeys.map((key) => (
              <View key={key} style={styles.keyRow}>
                <Text style={styles.mono}>{shortAddress(key)}</Text>
                <Button title="Quitar acceso" variant="ghost" onPress={() => confirmRevoke(key)}
                  loading={busy === 'revoke' && revoking === key} disabled={anyBusy} textStyle={styles.revokeText} />
              </View>
            ))}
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
        title={TITLE}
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

      <Modal visible={picking} animationType="slide" transparent onRequestClose={() => setPicking(false)}>
        <View style={styles.modalBackdrop}>
          <View style={styles.modal}>
            <View style={styles.modalHeader}>
              <Text style={styles.modalTitle}>Mercados</Text>
              <TouchableOpacity onPress={() => setPicking(false)} accessibilityRole="button" testID="futuros-markets-done">
                <Text style={styles.inlineActionText}>Listo</Text>
              </TouchableOpacity>
            </View>
            <TextInput style={styles.input} value={search} onChangeText={setSearch} placeholder="Buscar"
              placeholderTextColor={colors.text.light} autoCapitalize="characters" autoCorrect={false}
              testID="futuros-markets-search" />
            <FlatList
              data={filteredMarkets}
              keyExtractor={(m) => String(m.asset)}
              extraData={assets}
              keyboardShouldPersistTaps="handled"
              initialNumToRender={20}
              maxToRenderPerBatch={10}
              windowSize={21}
              getItemLayout={(_, index) => ({ length: ROW_HEIGHT, offset: ROW_HEIGHT * index, index })}
              renderItem={({ item }) => {
                const on = assets.includes(item.asset);
                return (
                  <TouchableOpacity style={styles.marketRow} onPress={() => toggleAsset(item.asset)}
                    accessibilityRole="checkbox" accessibilityState={{ checked: on }} testID={`futuros-market-${item.asset}`}>
                    <Text style={styles.marketCoin}>{item.coin}</Text>
                    <Text style={styles.meta}>hasta {item.maxLeverage}x</Text>
                    <Icon name={on ? 'check-square' : 'square'} size={20} color={on ? colors.primaryDark : colors.text.light} />
                  </TouchableOpacity>
                );
              }}
              ListEmptyComponent={<Text style={styles.muted}>No hay mercados con ese nombre.</Text>}
            />
          </View>
        </View>
      </Modal>

      <SignFlowSheet flow={flow} copy={{
        confirmLabel: 'Firmar con Confío Face',
        successBody: 'Listo: tu límite de Futuros quedó firmado.',
      }} onDone={reload} onUnknownDone={reload} />
    </View>
  );
};

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.neutral },
  body: { flex: 1, backgroundColor: colors.neutral },
  content: { padding: 16, paddingBottom: 40, gap: 16 },
  center: { paddingVertical: 64, alignItems: 'center', paddingHorizontal: 16 },
  muted: { color: colors.text.secondary, textAlign: 'center', fontSize: 14, lineHeight: 21, paddingVertical: 16 },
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
  field: { gap: 4 },
  label: { fontSize: 11, fontWeight: '700', color: colors.text.light, textTransform: 'uppercase', letterSpacing: 0.6 },
  fieldLabel: { fontSize: 13, fontWeight: '600', color: colors.text.primary },
  mono: { fontFamily: 'monospace', fontSize: 13, lineHeight: 19, color: colors.text.primary, flexShrink: 1 },
  roundTitle: { fontSize: 17, fontWeight: '700', color: colors.text.primary },
  meta: { fontSize: 13, color: colors.text.secondary },
  hint: { fontSize: 13, lineHeight: 19, color: colors.text.secondary },
  input: {
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
    color: colors.text.primary,
  },
  picker: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 12,
  },
  pickerText: { fontSize: 15, color: colors.text.primary, flexShrink: 1 },
  pickerPlaceholder: { fontSize: 15, color: colors.text.light },
  actions: { gap: 10, marginTop: 6 },
  keyRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  revokeText: { color: colors.danger },
  notice: { backgroundColor: colors.white, borderRadius: 16, padding: 16 },
  noticeText: { fontSize: 14, lineHeight: 21, color: colors.text.primary },
  inlineActionText: { fontSize: 15, fontWeight: '700', color: colors.primaryDark },
  modalBackdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', justifyContent: 'flex-end' },
  modal: {
    backgroundColor: colors.white,
    borderTopLeftRadius: 20,
    borderTopRightRadius: 20,
    padding: 16,
    gap: 12,
    maxHeight: '80%',
    minHeight: '50%',
  },
  modalHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  modalTitle: { fontSize: 17, fontWeight: '700', color: colors.text.primary },
  marketRow: {
    height: ROW_HEIGHT,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  marketCoin: { flex: 1, fontSize: 15, fontWeight: '600', color: colors.text.primary },
});
