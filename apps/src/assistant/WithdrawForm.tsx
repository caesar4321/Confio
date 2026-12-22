// A bank withdrawal made right in the conversation ("Retirar a tu banco",
// where it goes through Koywe).
//
// The person writes how many dollars, picks one of their saved accounts (or
// adds one over the chat), sees the fees and what arrives, and confirms. The
// order and its funding run the withdrawal screen's own code
// (services/placeWithdrawal) after the same checks (screens/SellScreen):
// limits, balance, identity, address and Confío Face. The server enforces
// every one of these again.
//
// One form, one withdrawal: the server says whether this message already has
// one (assistantWithdrawal), read again right before creating (after Confío
// Face), and only one is made at a time in the whole app, so an old message,
// a form drawn twice or another phone never makes a second.
//
// In the floating chat (a modal) Confío Face cannot open: there the form
// hands over to the withdrawal screen with the amount already written.
import React, { useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Modal, Platform, Pressable, StyleSheet, View } from 'react-native';
import { gql, useMutation, useQuery } from '@apollo/client';
import { selectCreateRampOrderMutation } from '../apollo/mutations';
import {
  GET_ME, GET_MY_IDENTITY_STATUS, GET_MY_PERSONAL_KYC_STATUS, GET_MY_RAMP_ADDRESS, GET_RAMP_AVAILABILITY,
  GET_RAMP_TEST_IDENTITY, GET_USER_BANK_ACCOUNTS,
} from '../apollo/queries';
import { AddPayoutMethodModal } from '../components/AddPayoutMethodModal';
import { Text, TextInput } from '../components/common/AppText';
import { isKoyweRoutingEnabledForCountry } from '../config/env';
import { useAccount } from '../contexts/AccountContext';
import { useKoyweReplaced } from '../hooks/useKoyweReplaced';
import { useRampCountry } from '../hooks/useRampCountry';
import { useRampQuoteFlow, validateRampContinue } from '../hooks/useRampQuoteFlow';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { useSavingsResume } from '../hooks/useSavingsResume';
import { navigationRef } from '../navigation/RootNavigation';
import { tryFundKoyweSavingsOffRampInBackground } from '../services/koyweOffRampService';
import { placeWithdrawal, withdrawalMicros } from '../services/placeWithdrawal';
import { resumeSavingsMints } from '../services/savingsLegC';
import { hasKoyweTestIdentity } from '../utils/koyweTestIdentity';
import { formatPercent, getSeparators, normalizeAmountInput, sanitizeAmountInput } from '../utils/numberLocale';
import { getFriendlyRampError } from '../utils/rampErrors';
import { requestRampCriticalAuth } from '../utils/rampFlow';
import { USD_UNIT, formatRampMoney } from '../utils/rampFormat';
import { hasRampIdentity, needsCountryDocument } from '../utils/rampIdentity';
import { formatMicros, microsToNumber, parseUsdMicros } from '../utils/tokenAmount';
import { getBscWithdrawalAvailability } from '../utils/withdrawalRail';
import { AddressForm } from './AddressForm';
import { WithdrawOrderCard, type WithdrawOrder } from './WithdrawOrderCard';

const EMERALD = '#047857';
const INK = '#111827';
const MUTED = '#4B5563';

// Its own operation: a server without it refuses only this one.
export const GET_MESSAGE_WITHDRAWAL = gql`
  query AssistantWithdrawal($messageId: ID!) {
    assistantWithdrawal(messageId: $messageId) { status orderId countryCode fiatCurrency fiatAmount paymentMethodCode paymentMethodDisplay }
  }
`;
const WITHDRAW_PARAMS = gql`
  query AssistantWithdrawParams { cusdPlusConvertParams { vaultAddress cusdAddress } }
`;

// The withdrawal being made now, whichever form started it: a form drawn again keeps waiting for it.
let making = false;
const CREATING_WATCH_MS = 5 * 60 * 1000;
const CHECK_TIMEOUT_MS = 20 * 1000;
class AlreadyMade extends Error {}

type Missing = { text: string; button: string; screen: string } | null;

export function WithdrawForm({ messageId, label, onLeaveBox }: {
  /** The assistant's message this form hangs from: its withdrawal is found by it. */
  messageId: string;
  label: string;
  /** In the floating chat: closes it before a screen opens (and Face cannot run there). */
  onLeaveBox?: () => void;
}) {
  const { activeAccount } = useAccount() as any;
  const personal = activeAccount?.type === 'personal';
  const { countryCode, loading: countryLoading } = useRampCountry();
  const koywe = isKoyweRoutingEnabledForCountry(countryCode);
  const replaced = useKoyweReplaced().withdraw;
  const [creating, setCreating] = useState(false);
  const { data: keptData, error: keptError, refetch: refetchKept } = useQuery(GET_MESSAGE_WITHDRAWAL, {
    variables: { messageId }, fetchPolicy: 'network-only', pollInterval: creating ? 5000 : 0,
  });
  const kept = keptData?.assistantWithdrawal;
  const live = kept?.status === 'none' && personal;
  React.useEffect(() => {
    setCreating(kept?.status === 'creating');
    // One nobody ever confirmed stays that way: not asked for ever.
    const timer = kept?.status === 'creating' ? setTimeout(() => setCreating(false), CREATING_WATCH_MS) : undefined;
    return () => clearTimeout(timer);
  }, [kept?.status]);
  const { data: meData } = useQuery(GET_ME);
  const { data: identityData, refetch: refetchIdentity } = useQuery(GET_MY_IDENTITY_STATUS, { fetchPolicy: 'cache-and-network' });
  const { data: personalKycData } = useQuery(GET_MY_PERSONAL_KYC_STATUS);
  const { data: addressData, loading: addressLoading } = useQuery(GET_MY_RAMP_ADDRESS, {
    fetchPolicy: 'cache-and-network', skip: !koywe,
  });
  const { data: availabilityData, loading: availabilityLoading } = useQuery(GET_RAMP_AVAILABILITY, {
    variables: { countryCode }, fetchPolicy: 'cache-and-network', skip: !koywe,
  });
  const { data: testIdentityData } = useQuery(GET_RAMP_TEST_IDENTITY, {
    variables: { countryCode }, skip: !koywe, fetchPolicy: 'network-only', errorPolicy: 'ignore',
  });
  const { data: accountsData, loading: accountsLoading, refetch: refetchAccounts } = useQuery(GET_USER_BANK_ACCOUNTS, {
    fetchPolicy: 'cache-and-network',
  });
  const { data: paramsData } = useQuery(WITHDRAW_PARAMS);
  const vaultAddress: string = paramsData?.cusdPlusConvertParams?.vaultAddress || '';
  const cusdAddress: string = paramsData?.cusdPlusConvertParams?.cusdAddress || '';
  const [createRampOrder] = useMutation(selectCreateRampOrderMutation(true));

  // What can be withdrawn: the person's dollars, never USDT still being converted (SellScreen).
  const { savings, cusdBalanceUsd, usdtBalanceUsd, loading: balanceLoading, refetch: refetchBalance } = useSavingsPortfolio();
  const { mintingSavings } = useSavingsResume(live, usdtBalanceUsd);
  const { spendableUsd, normalizationPending, normalizationRetryable } = getBscWithdrawalAvailability({
    enabled: true, cusdPlusUsd: savings?.balanceUsd ?? 0, cusdUsd: cusdBalanceUsd ?? 0, rawUsdtUsd: usdtBalanceUsd ?? 0,
    normalizationRunning: mintingSavings,
  });
  const wasMinting = useRef(false);
  React.useEffect(() => {
    if (wasMinting.current && !mintingSavings) void refetchBalance();
    wasMinting.current = mintingSavings;
  }, [mintingSavings, refetchBalance]);

  const availability = availabilityData?.rampAvailability;
  const methods: any[] = availability?.offRampMethods || [];
  const fiatCurrency: string = availability?.fiatCurrency || '';
  const mapped = koywe && !replaced && !!availability?.offRampEnabled && methods.length > 0;

  const [amount, setAmount] = useState('');
  const [accountId, setAccountId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [missing, setMissing] = useState<Missing>(null);
  const [needsAddress, setNeedsAddress] = useState(false);
  const [order, setOrder] = useState<WithdrawOrder | null>(null);
  const submitting = useRef(false);

  // The saved accounts this country's withdrawal can pay, each with its method.
  const accounts = useMemo(() => ((accountsData?.userBankAccounts || []) as any[]).flatMap((saved) => {
    const id = saved.rampPaymentMethod?.id || saved.paymentMethod?.id;
    const method = methods.find((m) => m.paymentMethodId && m.paymentMethodId === id);
    return method ? [{ ...saved, method }] : [];
  }), [accountsData?.userBankAccounts, methods]);
  const account = accounts.find((a) => a.id === accountId) || accounts.find((a) => a.isDefault) || accounts[0] || null;
  const method = account?.method || methods[0] || null;

  const minimum = Number(method?.offRampMinAmount || 0);
  const maximum = Number(method?.offRampMaxAmount || 0);
  const { parsedAmount, amountReady, quote, quoteLoading, quoteError } = useRampQuoteFlow({
    direction: 'OFF_RAMP', amount, countryCode: availability?.countryCode, fiatCurrency, paymentMethodCode: method?.code,
    enabled: mapped && live && !order, destination: 'cusd_plus',
  });
  const amountError = !amountReady || balanceLoading ? null
    : parsedAmount > spendableUsd ? `Tu saldo disponible es ${formatRampMoney(String(spendableUsd), USD_UNIT)}.`
      : minimum > 0 && parsedAmount < minimum ? `El mínimo por operación es ${formatRampMoney(String(minimum), USD_UNIT)}.`
        : maximum > 0 && parsedAmount > maximum ? `El máximo permitido es ${formatRampMoney(String(maximum), USD_UNIT)}.` : null;
  const verified = (mapped && hasKoyweTestIdentity(meData?.me?.username, countryCode, testIdentityData?.rampAvailability))
    || hasRampIdentity(identityData?.myIdentityStatus, personalKycData?.myPersonalKycStatus?.status, countryCode);

  const go = (screen: string, params?: Record<string, unknown>) => {
    onLeaveBox?.();
    setTimeout(() => {
      if (navigationRef.isReady()) {
        (navigationRef as any).navigate(screen, params);
      }
    }, onLeaveBox ? 250 : 0);
  };
  const openScreen = () => go('Sell', { destination: 'cusd_plus', ...(amount ? { amount } : {}) });
  // An order the server recovered without its method: its instructions would be guessed, the history is not.
  const details = (o: WithdrawOrder) => (!o.paymentMethodCode ? go('RampHistory', { initialFilter: 'off_ramp' }) : go('RampInstructions', {
    direction: 'OFF_RAMP', orderId: o.orderId, countryCode: o.countryCode, paymentMethodCode: o.paymentMethodCode,
    paymentMethodDisplay: o.paymentMethodDisplay, amountOut: o.amountOut, fiatCurrency: o.fiatCurrency,
    destinationSummary: o.destination, paymentDetails: o.paymentDetails,
  }));

  const submit = async () => {
    if (submitting.current) return;
    setError('');
    setMissing(null);
    if (onLeaveBox) {
      openScreen();
      return;
    }
    if (normalizationPending) {
      // It stopped halfway: started again here, as the withdrawal screen does.
      if (normalizationRetryable) void resumeSavingsMints(vaultAddress, cusdAddress);
      setError('Estoy terminando de preparar tus dólares. Inténtalo de nuevo en un momento.');
      return;
    }
    if (balanceLoading) {
      setError('Estoy cargando tu saldo. Inténtalo de nuevo en un momento.');
      return;
    }
    const problem = validateRampContinue({
      hasSelectedMethod: !!method, amountReady, quoteLoading, quoteError, quote, amountError,
    });
    if (problem) {
      setError(problem);
      return;
    }
    if (!account) {
      setError('Agrega la cuenta o billetera donde vas a recibir el dinero.');
      return;
    }
    // What is approved, ordered and sent is this one number.
    const requested = parseUsdMicros(normalizeAmountInput(amount));
    if (!requested) {
      setError('Revisa el monto que quieres retirar.');
      return;
    }
    if (!vaultAddress && !cusdAddress) {
      setError('Estoy preparando tu retiro. Inténtalo de nuevo en un momento.');
      return;
    }
    if (making) {
      setError('Ya hay un retiro creándose. Espera a que termine.');
      return;
    }
    const exactMicros = withdrawalMicros(requested, spendableUsd);
    making = true;
    submitting.current = true;
    setBusy(true);
    let asked = false;
    try {
      let isVerified = verified;
      if (!isVerified) {
        // Just back from verifying: read it again before saying it is missing.
        const fresh = await refetchIdentity().catch(() => null);
        isVerified = hasRampIdentity(fresh?.data?.myIdentityStatus, personalKycData?.myPersonalKycStatus?.status, countryCode);
      }
      if (!isVerified) {
        setMissing(needsCountryDocument(identityData?.myIdentityStatus, countryCode)
          ? { text: 'Para retirar en este país hace falta un documento de aquí.', button: 'Abrir Retirar', screen: 'Sell' }
          : { text: 'Antes de retirar necesitamos validar tu identidad.', button: 'Verificar mi identidad', screen: 'Verification' });
        return;
      }
      if (addressLoading && !addressData) {
        setError('Estoy revisando tu dirección. Inténtalo de nuevo en un momento.');
        return;
      }
      if (!addressData?.myRampAddress?.isComplete) {
        setNeedsAddress(true);
        return;
      }
      // This message may already have its withdrawal (made in another screen or phone).
      const stillFree = async () => {
        // A question with no answer must not hold the lock; only creating and sending may wait as long as they need.
        let timer: ReturnType<typeof setTimeout> | undefined;
        const late = new Promise<never>((_resolve, reject) => {
          timer = setTimeout(() => reject(new Error('Network request failed')), CHECK_TIMEOUT_MS);
        });
        const now = await Promise.race([refetchKept(), late]).finally(() => clearTimeout(timer));
        if (now?.data?.assistantWithdrawal?.status !== 'none') throw new AlreadyMade();
      };
      await stillFree();
      if (!(await requestRampCriticalAuth({
        amount: microsToNumber(exactMicros), assetUnit: USD_UNIT, assetNote: 'ahorro', actionLabel: 'retiro',
      }))) return;
      asked = true;
      const placed = await placeWithdrawal({
        createOrder: async () => {
          // Again: the fingerprint and Confío Face take as long as the person does.
          await stillFree();
          return createRampOrder({
            variables: {
              direction: 'OFF_RAMP', amount: formatMicros(exactMicros), countryCode: availability?.countryCode, fiatCurrency,
              paymentMethodCode: method.code, bankInfoId: account.id, destination: 'cusd_plus',
            },
          });
        },
        // The personal dollars approved here, even if the person changes account meanwhile.
        fund: (created) => tryFundKoyweSavingsOffRampInBackground({
          amountMicros: exactMicros, paymentDetails: created.paymentDetails, vaultAddress, cusdAddress,
          walletContext: { type: 'personal', index: 0 },
        }),
      });
      if (placed.kind === 'cancelled') return;
      if (placed.kind === 'refused') {
        setError(getFriendlyRampError(placed.error));
        // Refused, yet an order may have been left behind: then its card says so.
        void refetchKept().catch(() => undefined);
        return;
      }
      setOrder({
        orderId: placed.order.orderId, countryCode: availability?.countryCode, paymentMethodCode: method.code,
        paymentMethodDisplay: placed.order.paymentMethodDisplay || method.displayName, amountIn: formatMicros(exactMicros),
        amountOut: placed.order.amountOut || undefined, fiatCurrency, destination: account.summaryText || undefined,
        paymentDetails: placed.order.paymentDetails, warning: placed.warning, sent: placed.funding?.status === 'submitted',
      });
      void refetchBalance();
    } catch (e: any) {
      if (e instanceof AlreadyMade) return;
      setError(getFriendlyRampError(e?.message));
      // A lost answer may hide an order the server did create: then its card takes the form's place.
      if (asked) void refetchKept().catch(() => undefined);
    } finally {
      making = false;
      submitting.current = false;
      setBusy(false);
    }
  };

  if (order) {
    return <WithdrawOrderCard order={order} onOpen={() => details(order)} />;
  }
  // While this form is creating it, the order it finds on the server is its own.
  if (kept?.status === 'order' && kept.orderId && !busy) {
    const again: WithdrawOrder = {
      orderId: kept.orderId, countryCode: kept.countryCode || undefined, fiatCurrency: kept.fiatCurrency || undefined,
      amountOut: kept.fiatAmount || undefined, paymentMethodCode: kept.paymentMethodCode || undefined,
      paymentMethodDisplay: kept.paymentMethodDisplay || undefined,
    };
    return <WithdrawOrderCard order={again} onOpen={() => details(again)} />;
  }
  const line = (text: string, spinner = false) => (
    <View style={[styles.card, styles.line]}>
      {spinner ? <ActivityIndicator size="small" color={EMERALD} /> : null}
      <Text style={styles.lineText}>{text}</Text>
    </View>
  );
  if (kept?.status === 'creating' && !busy) {
    return line('Tu retiro se está creando. Si sigue así en unos minutos, escríbeme antes de crear otro.', true);
  }
  if (kept?.status === 'expired') return line('Este formulario venció. Pídeme el retiro de nuevo.');
  if (kept?.status === 'gone') return line('Este formulario ya no está disponible.');
  if (!kept && keptError) return line('No pude comprobar este retiro. Revisa tu conexión y vuelve a abrir el chat.');
  if (activeAccount && !personal) return line('Para retirar a tu banco, cambia a tu cuenta personal.');
  if (!kept || !activeAccount || countryLoading || (koywe && availabilityLoading && !availability)) return line('Preparando…', true);
  if (!mapped || !method) {
    return (
      <View style={styles.card}>
        <Text style={styles.title}>{label}</Text>
        <Text style={styles.body}>Desde aquí no puedo crear este retiro. Ábrelo en su pantalla.</Text>
        <Pressable onPress={() => go('Sell', { destination: 'cusd_plus' })} style={styles.submit} accessibilityRole="button" accessibilityLabel="Abrir Retirar">
          <Text style={styles.submitText}>Abrir Retirar</Text>
        </Pressable>
      </View>
    );
  }
  const most = maximum > 0 ? Math.min(maximum, spendableUsd) : spendableUsd;
  const fillAll = () => {
    if (busy || balanceLoading || most <= 0) return;
    setError('');
    // Floored to the micro: never a hair above the balance.
    setAmount(formatMicros(BigInt(Math.floor(most * 1e6))).replace('.', getSeparators().decimal));
  };
  const shown = amountError || (quoteError && amountReady ? getFriendlyRampError(quoteError.message) : '');
  const row = (text: string, value: string) => (
    <View style={styles.row} accessible>
      <Text style={styles.rowLabel}>{text}</Text>
      <Text style={styles.rowValue}>{value}</Text>
    </View>
  );
  const action = onLeaveBox ? 'Continuar en Retirar' : 'Retirar';
  return (
    <View style={styles.card}>
      <Text style={styles.title}>{label}</Text>
      <Text style={styles.fieldLabel}>Cuánto retiras (US$)</Text>
      <TextInput
        style={styles.input}
        value={amount}
        onChangeText={(value: string) => {
          setError('');
          setMissing(null);
          setAmount((prev) => sanitizeAmountInput(value, 6, undefined, prev));
        }}
        placeholder="0"
        placeholderTextColor="#6B7280"
        keyboardType="decimal-pad"
        editable={!busy}
        accessibilityLabel="Cuánto retiras, en dólares"
      />
      <Pressable onPress={fillAll} style={styles.available} accessibilityRole="button" accessibilityLabel="Retirar todo lo disponible">
        <Text style={styles.availableText}>
          {balanceLoading ? 'Cargando tu saldo…' : `Disponible: ${formatRampMoney(String(spendableUsd), USD_UNIT)}`}
        </Text>
        <Text style={styles.secondText}>Todo</Text>
      </Pressable>
      {onLeaveBox ? null : (
        <>
          <Text style={styles.fieldLabel}>A qué cuenta</Text>
          {accountsLoading && !accountsData ? <ActivityIndicator size="small" color={EMERALD} /> : null}
          {accounts.map((a) => {
            const selected = a.id === account?.id;
            return (
              <Pressable key={a.id} disabled={busy} onPress={() => { setAccountId(a.id); setError(''); }}
                style={[styles.account, selected && styles.accountSelected]} accessibilityRole="radio"
                accessibilityState={{ selected }} accessibilityLabel={`${a.method.displayName}, ${a.summaryText || ''}`}>
                <Text style={[styles.accountName, selected && styles.accountNameSelected]}>{a.accountHolderName}</Text>
                <Text style={styles.accountText}>{a.summaryText || a.method.displayName}</Text>
              </Pressable>
            );
          })}
          <Pressable onPress={() => setAdding(true)} disabled={busy} style={styles.second} accessibilityRole="button"
            accessibilityLabel="Agregar cuenta">
            <Text style={styles.secondText}>Agregar cuenta</Text>
          </Pressable>
        </>
      )}
      {quote ? (
        <>
          {row('Comisión del procesador de pagos',
            formatRampMoney(String(Number(quote.feeAmount || 0) + Number(quote.networkFeeAmount || 0)), quote.feeCurrency))}
          {row('Comisión de Confío',
            `${formatRampMoney(quote.confioFeeAmount || 0, USD_UNIT)} (${formatPercent(Number(quote.confioFeeBps ?? 0) / 100)}%)`)}
        </>
      ) : null}
      <View style={styles.quote} accessible>
        <Text style={styles.quoteLabel}>Recibes aprox.</Text>
        <Text style={styles.quoteValue}>
          {quote ? formatRampMoney(quote.amountOut, fiatCurrency) : quoteLoading && amountReady ? '…' : '—'}
        </Text>
      </View>
      {shown ? <Text style={styles.error}>{shown}</Text> : null}
      {error && error !== shown ? <Text style={styles.error}>{error}</Text> : null}
      {missing ? (
        <>
          <Text style={styles.body}>{missing.text}</Text>
          <Pressable onPress={() => go(missing.screen)} style={styles.second} accessibilityRole="button" accessibilityLabel={missing.button}>
            <Text style={styles.secondText}>{missing.button}</Text>
          </Pressable>
        </>
      ) : null}
      {needsAddress && !addressData?.myRampAddress?.isComplete ? (
        <AddressForm bare label="Falta tu dirección: el banco la pide para recargas y retiros."
          onSaved={() => setNeedsAddress(false)} onOpenScreen={() => go('RampAddress')} />
      ) : null}
      <Pressable onPress={() => void submit()} disabled={busy}
        style={({ pressed }) => [styles.submit, pressed && styles.submitPressed]}
        accessibilityRole="button" accessibilityState={{ busy }} accessibilityLabel={action}>
        {busy ? <ActivityIndicator size="small" color="#FFFFFF" /> : <Text style={styles.submitText}>{action}</Text>}
      </Pressable>
      <Modal visible={adding} animationType="slide" presentationStyle={Platform.OS === 'ios' ? 'pageSheet' : 'fullScreen'}
        onRequestClose={() => setAdding(false)}>
        {adding ? (
          <AddPayoutMethodModal
            isVisible
            onClose={() => setAdding(false)}
            onSuccess={() => {
              setAdding(false);
              const before = new Set(accounts.map((a) => a.id));
              refetchAccounts().then((fresh: any) => {
                // The one just added is the one they want.
                const added = (fresh?.data?.userBankAccounts || []).find((a: any) => !before.has(a.id)
                  && methods.some((m) => m.paymentMethodId === (a.rampPaymentMethod?.id || a.paymentMethod?.id)));
                if (added) setAccountId(added.id);
              }).catch(() => undefined);
            }}
            accountId={activeAccount?.id || null}
            editingPayoutMethod={null}
            initialCountryCode={countryCode}
            allowedCountryCodes={countryCode ? [countryCode] : undefined}
            allowedPaymentMethodIds={methods.map((m) => m.paymentMethodId).filter(Boolean) as string[]}
            initialPaymentMethodId={method.paymentMethodId || null}
            lockCountry
          />
        ) : null}
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    marginTop: 4, marginBottom: 4, maxWidth: 340, padding: 14, borderRadius: 16,
    borderWidth: 1, borderColor: '#A7F3D0', backgroundColor: '#FFFFFF',
  },
  line: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  lineText: { flexShrink: 1, fontSize: 15, color: INK },
  title: { fontSize: 15, fontWeight: '700', color: INK },
  body: { fontSize: 14, lineHeight: 20, color: INK, marginTop: 10 },
  fieldLabel: { fontSize: 13, color: MUTED, marginTop: 12, marginBottom: 4 },
  input: {
    minHeight: 46, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16, color: INK,
    backgroundColor: '#F3F4F6',
  },
  available: { minHeight: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  availableText: { fontSize: 13, color: MUTED },
  account: {
    minHeight: 52, justifyContent: 'center', paddingHorizontal: 12, paddingVertical: 8, marginTop: 6, borderRadius: 12,
    borderWidth: 1, borderColor: '#D1D5DB',
  },
  accountSelected: { borderColor: EMERALD, backgroundColor: '#ECFDF5' },
  accountName: { fontSize: 15, color: INK },
  accountNameSelected: { fontWeight: '700' },
  accountText: { fontSize: 13, color: MUTED, marginTop: 2 },
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, marginTop: 8 },
  rowLabel: { flexShrink: 1, fontSize: 13, color: MUTED },
  rowValue: { fontSize: 13, color: INK },
  quote: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline', marginTop: 12 },
  quoteLabel: { fontSize: 14, color: MUTED },
  quoteValue: { fontSize: 16, fontWeight: '700', color: INK },
  error: { fontSize: 13, lineHeight: 18, color: '#B91C1C', marginTop: 10 },
  submit: { marginTop: 14, height: 48, borderRadius: 14, alignItems: 'center', justifyContent: 'center', backgroundColor: EMERALD },
  submitPressed: { backgroundColor: '#065F46' },
  submitText: { fontSize: 16, fontWeight: '700', color: '#FFFFFF' },
  second: { marginTop: 6, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  secondText: { fontSize: 15, fontWeight: '700', color: EMERALD },
});
