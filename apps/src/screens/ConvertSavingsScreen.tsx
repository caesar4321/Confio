// Ahorrar en Confío Dollar+ — convert flow from the user's cUSD balance.
//
// Flow: amount → live quote preview (pass-through cost, never hidden) →
// confirm → processing → success. Three guard states are designed in, not
// bolted on:
// - insufficient balance / below minimum
// - market-conditions pause (bridge quote above the remote-config threshold;
//   partial-fill handled upstream — see the fill-guard spec)
// - quote refresh while typing
//
// Wiring points (all stubbed until the BSC backend lands):
// - getQuote(): becomes the Django quote endpoint (Allbridge leg + IM mint),
//   remote-config threshold, partial-fill max.
// - onConfirm(): becomes biometric sign + atomic tx submit + state machine
//   (IDLE → QUOTED → SUBMITTED → BRIDGING → DONE, resumable on failure).

import { dateLocale } from '../i18n/dates';
import React, { useMemo, useState } from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  StatusBar,
  Image,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
} from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import { SafeAreaView } from 'react-native-safe-area-context';
import Icon from 'react-native-vector-icons/Feather';
import { useNavigation } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@apollo/client';
import { MainStackParamList } from '../types/navigation';
import { colors } from '../config/theme';
import { useNumberFormat } from '../utils/numberFormatting';
import { GET_MY_BALANCES } from '../apollo/queries';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { useConvertQuote } from '../hooks/useConvertQuote';
import { formatUsdDeltaAbs } from '../utils/savingsFormat';
import { SuccessHero } from '../components/common/SuccessHero';
import { ReceiptCard } from '../components/common/ReceiptCard';
import cUSDPlusLogo from '../assets/png/cUSDPlus.png';
import { formatDecimal, formatPercent, parseAmountInput, sanitizeAmountInput, toAmountInput } from '../utils/numberLocale';

type NavProp = NativeStackNavigationProp<MainStackParamList>;

const MIN_AMOUNT_USD = 1;


type Phase = 'input' | 'processing' | 'success';

export const ConvertSavingsScreen = () => {
  const navigation = useNavigation<NavProp>();
  const { formatNumber } = useNumberFormat();
  const { savings } = useSavingsPortfolio();

  const { data: balancesData } = useQuery(GET_MY_BALANCES, {
    fetchPolicy: 'cache-and-network',
  });
  const available = parseFloat(balancesData?.myBalances?.cusd || '0') || 0;

  const [raw, setRaw] = useState('');
  const [phase, setPhase] = useState<Phase>('input');

  const amount = useMemo(() => {
    const v = parseAmountInput(raw);
    return Number.isFinite(v) ? v : 0;
  }, [raw]);

  // Live quote: client-side Allbridge pool math + server guard params.
  const quote = useConvertQuote(amount);

  const fmtUsd = (v: number, digits = 2) =>
    `$${formatNumber(v, { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;

  const overBalance = amount > available;
  const belowMin = amount > 0 && amount < MIN_AMOUNT_USD;
  // Issuer geo-gate (deposit-only screen): the server rejects ineligible
  // to_savings conversions regardless; this keeps the UI honest.
  const geoBlocked = !savings.enabled;
  const canConfirm =
    !geoBlocked && amount >= MIN_AMOUNT_USD && !overBalance && quote.status === 'ready';

  // First-year feel: what does this amount earn per day at the current rate?
  const dailyEstimate = (quote.receiveUsd * savings.netApyPct) / 100 / 365;

  const onConfirm = () => {
    // Conversion (cUSD→cUSD+) needs the Allbridge burn+bridge group, whose
    // server-side resource population is the last open piece
    // (prepare_leg_ab.py §6 TODO). Until it lands this screen stays behind
    // the server kill switch (quote.paused), so onConfirm is never reachable
    // in production; the direct USDT rail (ReceiveSavings → leg C via
    // savingsLegC) is the live mint path. Stub simulates the happy path for
    // review builds only.
    setPhase('processing');
    setTimeout(() => setPhase('success'), 1600);
  };

  if (phase === 'success') {
    return (
      <View style={styles.container}>
        <StatusBar barStyle="light-content" backgroundColor={colors.heroField} />
        <SafeAreaView edges={['top']} style={{ backgroundColor: colors.heroField }} />
        <View style={styles.successWrap}>
          <SuccessHero
            title="Tu ahorro empezó a crecer"
            amount={fmtUsd(quote.receiveUsd)}
            hint={formatUsdDeltaAbs(dailyEstimate)
              ? `Mañana tu ahorro habrá acumulado ≈ ${formatUsdDeltaAbs(dailyEstimate)}, según la tasa anual actual.`
              : 'Tu ahorro acumula rendimiento cada día según una tasa anual variable.'}
          />
          <ReceiptCard
            style={{ marginTop: 4 }}
            items={[
              { label: 'Convertiste', value: `${fmtUsd(amount)} cUSD` },
              { label: 'Costo de conversión', value: `${fmtUsd(quote.costUsd)} (${formatDecimal(quote.costPct)}%)` },
              { label: 'Recibido en tu ahorro', value: fmtUsd(quote.receiveUsd), color: colors.primaryDark },
              { label: 'Fecha', value: `${new Date().toLocaleDateString(dateLocale('es-ES'))} · ${new Date().toLocaleTimeString(dateLocale('es-ES'), { hour: '2-digit', minute: '2-digit' })}` },
              { label: 'Estado', value: 'Completado', color: colors.success, icon: 'check-circle' },
            ]}
          />
          <TouchableOpacity
            style={styles.successCta}
            onPress={() => navigation.goBack()}
            activeOpacity={0.85}
          >
            <Text style={styles.successCtaText}>Ver mi ahorro</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <StatusBar barStyle="light-content" backgroundColor={colors.heroField} />
      <SafeAreaView edges={['top']} style={{ backgroundColor: colors.heroField }}>
        <View style={styles.header}>
          <TouchableOpacity
            onPress={() => navigation.goBack()}
            style={styles.headerIconBtn}
            disabled={phase === 'processing'}
          >
            <Icon name="arrow-left" size={24} color="#fff" />
          </TouchableOpacity>
          <Text style={styles.headerTitle}>Ahorrar en Confío Dollar+</Text>
          <View style={styles.headerIconBtn} />
        </View>
      </SafeAreaView>

      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          keyboardShouldPersistTaps="handled"
        >
          {/* Amount */}
          <View style={styles.amountCard}>
            <Text style={styles.amountLabel}>¿Cuánto quieres ahorrar?</Text>
            <View style={styles.amountRow}>
              <Text style={styles.amountCurrency}>$</Text>
              <TextInput
                style={styles.amountInput}
                value={raw}
                onChangeText={(text) => setRaw((prev) => sanitizeAmountInput(text, 2, undefined, prev))}
                keyboardType="decimal-pad"
                placeholder="0.00"
                placeholderTextColor={colors.text.light}
                editable={phase === 'input'}
                autoFocus
              />
            </View>
            <View style={styles.balanceRow}>
              <Text style={[styles.balanceText, overBalance && styles.balanceTextError]}>
                Disponible: {fmtUsd(available)} cUSD
              </Text>
              <TouchableOpacity
                onPress={() => setRaw(available > 0 ? toAmountInput(available) : '')}
                disabled={phase !== 'input' || available <= 0}
              >
                <Text style={styles.maxBtn}>MAX</Text>
              </TouchableOpacity>
            </View>
          </View>

          {/* Quote preview — the honest receipt, live while typing.
              Every branch is a designed state: loading (real math takes a
              beat), partial (pool fits only $X under the guard — first-class,
              never an error), paused (guard tripped even for the minimum),
              error (no network — never show a fabricated price). */}
          {amount > 0 && !belowMin && !overBalance && (
            quote.status === 'loading' ? (
              <View style={styles.quoteCard}>
                <View style={styles.quoteLoadingRow}>
                  <ActivityIndicator size="small" color={colors.primaryDark} />
                  <Text style={styles.quoteLoadingText}>Calculando el costo real…</Text>
                </View>
              </View>
            ) : quote.status === 'error' ? (
              <View style={styles.pausedCard}>
                <Icon name="wifi-off" size={18} color="#B45309" />
                <View style={{ flex: 1 }}>
                  <Text style={styles.pausedTitle}>No pudimos calcular el costo</Text>
                  <Text style={styles.pausedBody}>
                    Revisa tu conexión — reintentamos automáticamente. Nunca te
                    mostraremos un precio inventado.
                  </Text>
                </View>
              </View>
            ) : quote.status === 'partial' && quote.partialMaxUsd != null ? (
              <View style={styles.pausedCard}>
                <Icon name="scissors" size={18} color="#B45309" />
                <View style={{ flex: 1 }}>
                  <Text style={styles.pausedTitle}>
                    Ahora mismo conviene convertir hasta {fmtUsd(quote.partialMaxUsd)}
                  </Text>
                  <Text style={styles.pausedBody}>
                    Para montos mayores el costo sube por condiciones del mercado.
                    Puedes convertir esta parte ahora y el resto más tarde.
                  </Text>
                  <TouchableOpacity
                    style={styles.partialCta}
                    onPress={() => setRaw(toAmountInput(quote.partialMaxUsd ?? 0))}
                    activeOpacity={0.85}
                  >
                    <Text style={styles.partialCtaText}>
                      Usar {fmtUsd(quote.partialMaxUsd)}
                    </Text>
                  </TouchableOpacity>
                </View>
              </View>
            ) : quote.status === 'paused' ? (
              // Not an error: a designed state. The guard skipped this window;
              // it retries automatically (foreground checks).
              <View style={styles.pausedCard}>
                <Icon name="pause-circle" size={18} color="#B45309" />
                <View style={{ flex: 1 }}>
                  <Text style={styles.pausedTitle}>Pausado por condiciones de mercado</Text>
                  <Text style={styles.pausedBody}>
                    El costo de conversión está alto en este momento. Lo reintentaremos
                    automáticamente — no tienes que hacer nada.
                  </Text>
                </View>
              </View>
            ) : (
              <View style={styles.quoteCard}>
                <View style={styles.quoteRow}>
                  <Text style={styles.quoteLabel}>Costo de conversión</Text>
                  <Text style={styles.quoteValue}>
                    ~{formatNumber(quote.costPct, { maximumFractionDigits: 2 })}% ·{' '}
                    {fmtUsd(quote.costUsd)}
                  </Text>
                </View>
                <View style={styles.quoteDivider} />
                <View style={styles.quoteRow}>
                  <Text style={styles.quoteLabelStrong}>Recibirás en tu ahorro</Text>
                  <Text style={styles.quoteValueStrong}>≈ {fmtUsd(quote.receiveUsd)}</Text>
                </View>
                {formatUsdDeltaAbs(dailyEstimate) != null && (
                  <View style={styles.quoteEstimateRow}>
                    <Icon name="trending-up" size={13} color={colors.primaryDark} />
                    <Text style={styles.quoteEstimateText}>
                      Ganarás ≈ {formatUsdDeltaAbs(dailyEstimate)} al día a la tasa actual (~
                      {formatNumber(savings.netApyPct, { maximumFractionDigits: 1 })}% anual)
                    </Text>
                  </View>
                )}
              </View>
            )
          )}

          {geoBlocked && (
            <Text style={styles.hintError}>
              El ahorro con rendimiento no está disponible en tu país por
              requisitos del emisor (Ondo Finance).
            </Text>
          )}
          {belowMin && (
            <Text style={styles.hintError}>El monto mínimo es {fmtUsd(MIN_AMOUNT_USD)}.</Text>
          )}
          {overBalance && (
            <Text style={styles.hintError}>
              No tienes suficiente cUSD — tu disponible es {fmtUsd(available)}.
            </Text>
          )}

          <View style={{ flex: 1 }} />

          {/* Confirm */}
          <TouchableOpacity
            style={[styles.confirmBtn, (!canConfirm || phase === 'processing') && styles.confirmBtnDisabled]}
            onPress={onConfirm}
            disabled={!canConfirm || phase === 'processing'}
            activeOpacity={0.85}
          >
            {phase === 'processing' ? (
              <>
                <ActivityIndicator color="#fff" size="small" />
                <Text style={styles.confirmBtnText}>Convirtiendo…</Text>
              </>
            ) : (
              <>
                <Image source={cUSDPlusLogo} style={styles.confirmLogo} />
                <Text style={styles.confirmBtnText}>
                  {amount > 0 && canConfirm ? `Ahorrar ${fmtUsd(amount)}` : 'Ahorrar'}
                </Text>
              </>
            )}
          </TouchableOpacity>
          <Text style={styles.confirmFootnote}>
            Verás el resultado al instante. Tu cUSD+ está respaldado por bonos del Tesoro de
            EE.UU. y puedes retirarlo cuando quieras.
          </Text>
        </ScrollView>
      </KeyboardAvoidingView>
    </View>
  );
};

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.neutral },

  header: {
    backgroundColor: colors.heroField,
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 16,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  headerIconBtn: { padding: 6, width: 40, alignItems: 'center' },
  headerTitle: { fontSize: 18, fontWeight: 'bold', color: '#fff' },

  scrollContent: { padding: 16, paddingBottom: 32, flexGrow: 1 },

  amountCard: {
    backgroundColor: '#fff',
    borderRadius: 16,
    padding: 20,
    marginBottom: 14,
  },
  amountLabel: { fontSize: 14, color: colors.text.secondary },
  amountRow: { flexDirection: 'row', alignItems: 'center', marginTop: 10 },
  amountCurrency: { fontSize: 34, fontWeight: '700', color: colors.text.primary, marginRight: 4 },
  amountInput: {
    flex: 1,
    fontSize: 40,
    fontWeight: 'bold',
    color: colors.text.primary,
    padding: 0,
  },
  balanceRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: 10,
  },
  balanceText: { fontSize: 13, color: colors.text.secondary },
  balanceTextError: { color: '#DC2626' },
  maxBtn: { fontSize: 13, fontWeight: '800', color: colors.primaryDark },

  quoteCard: {
    backgroundColor: '#fff',
    borderRadius: 16,
    padding: 16,
    marginBottom: 14,
  },
  quoteRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  quoteLabel: { fontSize: 13, color: colors.text.secondary },
  quoteValue: { fontSize: 13, fontWeight: '600', color: colors.text.primary },
  quoteDivider: { height: 1, backgroundColor: colors.surfaceMuted, marginVertical: 12 },
  quoteLabelStrong: { fontSize: 14, fontWeight: '700', color: colors.text.primary },
  quoteValueStrong: { fontSize: 16, fontWeight: '800', color: colors.primaryDark },
  quoteEstimateRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
    backgroundColor: colors.primaryLight,
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 8,
  },
  quoteEstimateText: { flex: 1, fontSize: 12, color: colors.primaryDark, fontWeight: '600' },

  quoteLoadingRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  quoteLoadingText: { fontSize: 13, color: colors.text.secondary },
  partialCta: {
    alignSelf: 'flex-start',
    backgroundColor: '#B45309',
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 8,
    marginTop: 10,
  },
  partialCtaText: { color: '#fff', fontSize: 13, fontWeight: '700' },
  pausedCard: {
    flexDirection: 'row',
    gap: 10,
    backgroundColor: '#FEF3C7',
    borderRadius: 14,
    padding: 14,
    marginBottom: 14,
  },
  pausedTitle: { fontSize: 14, fontWeight: '700', color: '#92400E' },
  pausedBody: { fontSize: 12, color: '#92400E', marginTop: 3, lineHeight: 17 },

  hintError: { fontSize: 13, color: '#DC2626', marginBottom: 14, marginLeft: 4 },

  confirmBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
    backgroundColor: colors.primary,
    borderRadius: 14,
    paddingVertical: 16,
  },
  confirmBtnDisabled: { opacity: 0.5 },
  confirmBtnText: { color: '#fff', fontSize: 16, fontWeight: '700' },
  confirmLogo: { width: 22, height: 22, borderRadius: 11 },
  confirmFootnote: {
    fontSize: 11,
    color: colors.text.light,
    textAlign: 'center',
    marginTop: 10,
    lineHeight: 15,
  },

  successWrap: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 32 },
  successCta: {
    backgroundColor: colors.primary,
    borderRadius: 14,
    paddingVertical: 15,
    paddingHorizontal: 40,
    marginTop: 32,
  },
  successCtaText: { color: '#fff', fontSize: 16, fontWeight: '700' },
});
