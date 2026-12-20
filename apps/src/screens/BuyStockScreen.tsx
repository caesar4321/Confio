// Comprar acción — buy flow funded from cUSD+ (sweep model).
//
// Same grammar as ConvertSavingsScreen: amount → live quote preview →
// confirm → processing → success. The quote line shows token quantity
// (fractional shares) and the pass-through operation cost.
//
// Preview uses Ondo's non-binding soft quote; confirmation requests a fresh
// binding attestation and settles it through the sponsored stock router.
//
// Empty-funds cross-sell: if cUSD+ can't cover the amount, the error links
// straight into the savings funding flow — investing money always passes
// through the sweep account, never around it.

import { dateLocale } from '../i18n/dates';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  StatusBar,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  Image,
} from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Header } from '../navigation/Header';
import Icon from 'react-native-vector-icons/Feather';
import { useNavigation, useRoute, RouteProp } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { MainStackParamList } from '../types/navigation';
import { colors } from '../config/theme';
import { SuccessHero } from '../components/common/SuccessHero';
import { ReceiptCard } from '../components/common/ReceiptCard';
import { StockTradeSuccessContent } from '../components/common/StockTradeSuccessContent';
import { requestActivityShare } from '../services/communityShare';
import { StockTradeLoadingOverlay } from '../components/common/StockTradeLoadingOverlay';
import { useNumberFormat } from '../utils/numberFormatting';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { useAccount } from '../contexts/AccountContext';
import { openTuMesNow } from '../hooks/useStockMonthNow';
import { useStockFeePolicy } from '../hooks/useStockFeePolicy';
import { feePercent } from '../services/stockFeeMath';
import { CUSD_CONVERSION_UI_ENABLED, STOCKS_TRADING_UI_ENABLED } from '../config/features';
import { useGmMarket, useGmComplexProducts } from '../hooks/useGmMarket';
import { StockRiskSheet } from '../components/StockRiskSheet';
import { TickerLogo } from '../components/TickerLogo';
import cUSDPlusLogo from '../assets/png/cUSDPlus.png';
import {
  buyStockWithSavings, friendlyTradeError, getSoftStockQuote, isComplexProductAckRequired,
} from '../services/ondoStocks';
import { createSponsoredRequestId } from '../services/sponsored7702';
import { isOutcomeUnknown } from '../services/evmWallet';
import { formatDecimal, formatPercent, parseAmountInput, sanitizeAmountInput } from '../utils/numberLocale';
import { reportGuideTap, useGuideAnchor } from '../assistant/guidePointer';

type NavProp = NativeStackNavigationProp<MainStackParamList>;
type BuyRoute = RouteProp<MainStackParamList, 'BuyStock'>;

const MIN_AMOUNT_USD = 1.01; // stays above Ondo's ~$0.98 deposit minimum after the 0.9% fee

type Phase = 'input' | 'processing' | 'success';

export const BuyStockScreen = () => {
  const confirmAnchor = useGuideAnchor('asset_confirm');
  const navigation = useNavigation<NavProp>();
  // Tu mes is owners only (employees never see the month).
  const canOpenMonth = !useAccount().activeAccount?.isEmployee;
  const route = useRoute<BuyRoute>();
  const { formatNumber } = useNumberFormat();
  const { savings, stocks, refetch } = useSavingsPortfolio();
  const { byTicker, tradabilityFor } = useGmMarket(stocks.enabled);

  const stock = byTicker(route.params.ticker);
  // Leveraged/inverse funds: confirmed once before the first purchase.
  const complex = useGmComplexProducts(stocks.enabled);
  const isComplex = complex.factorFor(route.params.ticker) !== undefined;
  const [riskSheet, setRiskSheet] = useState(false);
  // Set the moment the person confirms, before the query refetch lands, so
  // the purchase that follows doesn't ask again.
  const riskAcknowledged = useRef(false);
  const available = savings.balanceUsd;

  const [raw, setRaw] = useState('');
  const [phase, setPhase] = useState<Phase>('input');
  const [softTokens, setSoftTokens] = useState(0);
  const [softTokenWei, setSoftTokenWei] = useState(0n);
  const [quoteLoading, setQuoteLoading] = useState(false);
  const [tradeError, setTradeError] = useState<string | null>(null);
  const [settledTokens, setSettledTokens] = useState(0);
  const confirmInFlight = useRef(false);
  const requestIdRef = useRef<string | null>(null);
  // The latest onConfirm, for continuing a purchase after the risk sheet
  // (declared with the other hooks, above the early return).
  const onConfirmRef = useRef<() => Promise<void>>(async () => undefined);
  // Each risk-sheet opening is a flow; dismissing it, changing the amount or
  // leaving the screen starts a new one, so a confirmation that lands late
  // (or its delayed continuation) can never buy anything the person didn't
  // just ask for.
  const riskFlow = useRef(0);
  const riskTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    riskFlow.current += 1;
    if (riskTimer.current) clearTimeout(riskTimer.current);
  }, []);
  const openRiskSheet = (delayMs = 0) => {
    riskFlow.current += 1;
    const flow = riskFlow.current;
    if (riskTimer.current) clearTimeout(riskTimer.current);
    if (delayMs <= 0) {
      setRiskSheet(true);
      return;
    }
    riskTimer.current = setTimeout(() => {
      if (flow === riskFlow.current) setRiskSheet(true);
    }, delayMs);
  };

  const changeAmount = (value: string) => {
    requestIdRef.current = null;
    riskFlow.current += 1;
    setRaw((prev) => sanitizeAmountInput(value, 2, undefined, prev));
  };

  const amount = useMemo(() => {
    const v = parseAmountInput(raw);
    return Number.isFinite(v) ? v : 0;
  }, [raw]);

  const feePolicy = useStockFeePolicy();
  const quote = useMemo(() => {
    const costPct = feePolicy ? feePercent(feePolicy) : 0;
    return {
      costPct,
      costUsd: amount * (costPct / 100),
      tokensOut: softTokens,
      paused: quoteLoading || softTokens <= 0 || !feePolicy,
    };
  }, [amount, feePolicy, quoteLoading, softTokens]);

  useEffect(() => {
    let cancelled = false;
    setTradeError(null);
    setSoftTokens(0);
    setSoftTokenWei(0n);
    setQuoteLoading(false);
    if (!stock || !feePolicy || !stocks.buyEnabled || amount < MIN_AMOUNT_USD || amount > available) return;
    setQuoteLoading(true);
    const timer = setTimeout(() => {
      getSoftStockQuote(stock.symbol, 'buy', amount)
        .then((q) => {
          if (!cancelled) {
            const tokenWei = BigInt(q.tokenAmount);
            setSoftTokenWei(tokenWei);
            setSoftTokens(Number(tokenWei) / 1e18);
          }
        })
        .catch((e) => {
          if (!cancelled) setTradeError(e instanceof Error ? e.message : 'No pudimos cotizar la compra.');
        })
        .finally(() => { if (!cancelled) setQuoteLoading(false); });
    }, 350);
    return () => { cancelled = true; clearTimeout(timer); };
    // feePolicy: a fee change (e.g. after FEE_CHANGED at cutover) changes the
    // notional, so the token quote and its slippage floor must be redone.
  }, [amount, available, feePolicy, stock, stocks.buyEnabled]);

  const fmtUsd = (v: number, digits = 2) =>
    `$${formatNumber(v, { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;

  // Deep-link defense: the server gate is authoritative even though the
  // binary contains the execution client.
  if (!STOCKS_TRADING_UI_ENABLED || !stocks.enabled || !stocks.buyEnabled || !stock) {
    return (
      <View style={[styles.container, { justifyContent: 'center', alignItems: 'center' }]}>
        <Text style={{ color: colors.text.secondary, textAlign: 'center', paddingHorizontal: 32 }}>
          {stock ? 'Muy pronto podrás comprar acciones desde tu ahorro.' : 'Acción no encontrada'}
        </Text>
        <TouchableOpacity onPress={() => navigation.goBack()} style={{ marginTop: 16 }}>
          <Text style={{ color: colors.primaryDark, fontWeight: '600' }}>Volver</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const tradability = tradabilityFor(stock);
  const overBalance = amount > available;
  const belowMin = amount > 0 && amount < MIN_AMOUNT_USD;
  const canConfirm =
    amount >= MIN_AMOUNT_USD && !overBalance && !quote.paused && tradability !== 'closed';

  const onConfirm = async () => {
    // React state updates on the next render; the ref closes the same-frame
    // double-tap window before either network request can start.
    if (!canConfirm || confirmInFlight.current) return;
    if (isComplex && !complex.acknowledged && !riskAcknowledged.current) {
      openRiskSheet();
      return;
    }
    confirmInFlight.current = true;
    setTradeError(null);
    setPhase('processing');
    try {
      const requestId = requestIdRef.current || createSponsoredRequestId();
      requestIdRef.current = requestId;
      const result = await buyStockWithSavings({
        symbol: stock.symbol,
        grossAmountUsd: amount,
        minTokenAmountWei: (softTokenWei * 99n) / 100n,
        expectedFeeBps: feePolicy?.feeBps,
        requestId,
      });
      setSettledTokens(Number(result.tokenAmountWei) / 1e18);
      setPhase('success');
      // The global share sheet opens right away (the server previews a trade still settling).
      requestActivityShare({ group: 'stock', reference: result.txHash });
      // Chain execution is the settlement boundary. A stale portfolio query
      // must never turn a completed trade back into a retryable input form.
      void refetch().catch(() => undefined);
    } catch (e) {
      if (!isOutcomeUnknown(e)) requestIdRef.current = null;
      if (isComplexProductAckRequired(e)) {
        // The server knows this fund needs the confirmation even when the
        // list hadn't loaded here. Nothing was quoted or charged.
        riskAcknowledged.current = false;
        setPhase('input');
        void complex.refetch().catch(() => undefined);
        // iOS shows one modal at a time: let the loading overlay finish
        // closing before the sheet slides in.
        openRiskSheet(400);
        return;
      }
      setTradeError(friendlyTradeError(e, 'buy'));
      setPhase('input');
    } finally {
      confirmInFlight.current = false;
    }
  };

  onConfirmRef.current = onConfirm;

  if (phase === 'success') {
    return (
      <View style={styles.container}>
        <StatusBar barStyle="light-content" backgroundColor={colors.heroField} />
        <SafeAreaView edges={['top']} style={{ backgroundColor: colors.heroField }} />
        <StockTradeSuccessContent>
          <SuccessHero
            title={`Ya tienes ${stock.ticker}`}
            amount={`≈ ${formatNumber(settledTokens, { maximumFractionDigits: 4 })} ${stock.ticker}`}
            hint="Los dividendos se reinvierten automáticamente en el valor de tu posición. Puedes vender cuando quieras."
            icon={<TickerLogo ticker={stock.ticker} color={stock.color} logoUrl={stock.logoUrl} size={72} />}
          />
          <ReceiptCard
            style={{ marginTop: 4 }}
            items={[
              { label: 'Invertiste desde tu ahorro', value: fmtUsd(amount) },
              { label: 'Comisión de Confío', value: `${fmtUsd(quote.costUsd)} (${formatDecimal(quote.costPct)}%)` },
              { label: 'Recibiste', value: `≈ ${formatNumber(settledTokens, { maximumFractionDigits: 4 })} ${stock.ticker}`, color: colors.primaryDark },
              { label: 'Fecha', value: `${new Date().toLocaleDateString(dateLocale('es-ES'))} · ${new Date().toLocaleTimeString(dateLocale('es-ES'), { hour: '2-digit', minute: '2-digit' })}` },
              { label: 'Estado', value: 'Completado', color: colors.success, icon: 'check-circle' },
            ]}
          />
          <TouchableOpacity
            style={styles.successCta}
            onPress={() => navigation.goBack()}
            activeOpacity={0.85}
          >
            <Text style={styles.successCtaText}>Ver mi posición</Text>
          </TouchableOpacity>
          {canOpenMonth && (
          <TouchableOpacity
            style={styles.successMonthLink}
            onPress={() => { void openTuMesNow(navigation); }}
            accessibilityRole="button"
            testID="stock-success-month-link"
          >
            <Text style={styles.successMonthLinkText}>Ver cómo va en Tu mes</Text>
          </TouchableOpacity>
          )}
        </StockTradeSuccessContent>
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <StatusBar barStyle="light-content" backgroundColor={colors.heroField} />
      <Header
        navigation={navigation as any}
        title={`Comprar ${stock.ticker}`}
        titleAccessory={<TickerLogo ticker={stock.ticker} color={stock.color} logoUrl={stock.logoUrl} size={26} />}
        backgroundColor={colors.heroField}
        isLight
        showBackButton
        onBackPress={() => { if (phase !== 'processing') navigation.goBack(); }}
      />

      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          keyboardShouldPersistTaps="handled"
        >
          <View style={styles.amountCard}>
            <Text style={styles.amountLabel}>¿Cuánto quieres invertir?</Text>
            <View style={styles.amountRow}>
              <Text style={styles.amountCurrency}>$</Text>
              <TextInput
                style={styles.amountInput}
                value={raw}
                onChangeText={changeAmount}
                keyboardType="decimal-pad"
                placeholder="0.00"
                placeholderTextColor={colors.text.light}
                editable={phase === 'input'}
                autoFocus
              />
            </View>
            <View style={styles.balanceRow}>
              <Text style={[styles.balanceText, overBalance && styles.balanceTextError]}>
                Disponible en tu ahorro: {fmtUsd(available)}
              </Text>
              <TouchableOpacity
                onPress={() => changeAmount(available > 0 ? String(available) : '')}
                disabled={phase !== 'input' || available <= 0}
              >
                <Text style={styles.maxBtn}>MAX</Text>
              </TouchableOpacity>
            </View>
          </View>

          {/* Funding instrument, payment-method style: the sweep model must
              be visible at a glance — you pay with your savings (cUSD+).
              Amounts stay in $ (decision A: never show share counts). */}
          <View style={styles.fundingSource}>
            <Image source={cUSDPlusLogo} style={styles.fundingLogo} />
            <View style={{ flex: 1 }}>
              <Text style={styles.fundingTitle}>Pagas con tu ahorro</Text>
              <Text style={styles.fundingSub}>
                Confío Dollar+ · {fmtUsd(available)} disponibles
              </Text>
            </View>
            <Icon name="check-circle" size={16} color={colors.primaryDark} />
          </View>

          {tradability === 'reduced' && (
            <View style={styles.sessionHint}>
              <Icon name="moon" size={14} color="#92400E" />
              <Text style={styles.sessionHintText}>
                Sesión extendida: el costo de operación puede ser un poco mayor.
              </Text>
            </View>
          )}

          {amount > 0 && !belowMin && !overBalance && (
            <View style={styles.quoteCard}>
              <View style={styles.quoteRow}>
                <Text style={styles.quoteLabel}>Precio actual</Text>
                <Text style={styles.quoteValue}>{fmtUsd(stock.priceUsd)}</Text>
              </View>
              <View style={styles.quoteRow}>
                <Text style={styles.quoteLabel}>Comisión de Confío</Text>
                <Text style={styles.quoteValue}>
                  ~{formatNumber(quote.costPct, { maximumFractionDigits: 2 })}% ·{' '}
                  {fmtUsd(quote.costUsd)}
                </Text>
              </View>
              <View style={styles.quoteDivider} />
              <View style={styles.quoteRow}>
                <Text style={styles.quoteLabelStrong}>Recibirás</Text>
                <Text style={styles.quoteValueStrong}>
                  ≈ {formatNumber(quote.tokensOut, { maximumFractionDigits: 4 })} {stock.ticker}
                </Text>
              </View>
            </View>
          )}

          {belowMin && (
            <Text style={styles.hintError}>El monto mínimo es {fmtUsd(MIN_AMOUNT_USD)}.</Text>
          )}
          {overBalance && (
            <View style={styles.fundRow}>
              <Text style={styles.hintError}>
                Tu ahorro disponible es {fmtUsd(available)}.
              </Text>
              <TouchableOpacity
                onPress={() => {
                  // Conversion UI hidden: route to the savings ACCOUNT
                  // (bank/USDT funding) instead of the cUSD→cUSD+ flow.
                  if (CUSD_CONVERSION_UI_ENABLED) {
                    (navigation as any).navigate('ConvertSavings');
                    return;
                  }
                  (navigation as any).navigate('AccountDetail', {
                    accountType: 'cusd_plus',
                    accountName: 'Confío Dollar+',
                    accountSymbol: '$cUSD+',
                    accountBalance: '0.00',
                  });
                }}
              >
                <Text style={styles.fundLink}>Ahorrar primero →</Text>
              </TouchableOpacity>
            </View>
          )}
          {tradeError && <Text style={styles.hintError}>{tradeError}</Text>}

          <View style={{ flex: 1 }} />

          <TouchableOpacity
            ref={confirmAnchor}
            style={[styles.confirmBtn, (!canConfirm || phase === 'processing') && styles.confirmBtnDisabled]}
            onPress={() => {
              reportGuideTap('asset_confirm');
              onConfirm();
            }}
            disabled={!canConfirm || phase === 'processing'}
            activeOpacity={0.85}
          >
            {phase === 'processing' ? (
              <>
                <ActivityIndicator color="#fff" size="small" />
                <Text style={styles.confirmBtnText}>Comprando…</Text>
              </>
            ) : (
              <Text style={styles.confirmBtnText}>
                {amount > 0 && canConfirm ? `Comprar ${fmtUsd(amount)}` : 'Comprar'}
              </Text>
            )}
          </TouchableOpacity>
          <Text style={styles.confirmFootnote}>
            Se actualizará la cotización al confirmar; si cambia más de 1%, no se ejecutará.
          </Text>
        </ScrollView>
      </KeyboardAvoidingView>
      <StockRiskSheet
        visible={riskSheet}
        title={complex.title}
        points={complex.points}
        version={complex.version}
        onRefresh={complex.refetch}
        onClose={() => {
          riskFlow.current += 1;
          setRiskSheet(false);
        }}
        beginAccept={() => riskFlow.current}
        onAccepted={(flow) => {
          // Saved on the server either way: the person did confirm.
          riskAcknowledged.current = true;
          void complex.refetch().catch(() => undefined);
          // The flow of the sheet the person actually tapped. Dismissing,
          // editing or reopening since then started a new one: no purchase.
          if (flow === undefined || flow !== riskFlow.current) return;
          setRiskSheet(false);
          // Continue the purchase the person started, once the sheet is gone
          // (the loading overlay is another modal).
          if (riskTimer.current) clearTimeout(riskTimer.current);
          riskTimer.current = setTimeout(() => {
            if (flow === riskFlow.current) void onConfirmRef.current();
          }, 400);
        }}
      />
      <StockTradeLoadingOverlay
        visible={phase === 'processing'}
        side="buy"
        ticker={stock.ticker}
      />
    </View>
  );
};

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.neutral },


  scrollContent: { padding: 16, paddingBottom: 32, flexGrow: 1 },

  fundingSource: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 12,
    marginBottom: 12,
  },
  fundingLogo: { width: 30, height: 30, borderRadius: 15 },
  fundingTitle: { fontSize: 13, fontWeight: '700', color: colors.text.primary },
  fundingSub: { fontSize: 12, color: colors.text.secondary, marginTop: 1 },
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

  sessionHint: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: '#FEF3C7',
    borderRadius: 12,
    padding: 12,
    marginBottom: 14,
  },
  sessionHintText: { flex: 1, fontSize: 12, color: '#92400E', lineHeight: 17 },

  quoteCard: {
    backgroundColor: '#fff',
    borderRadius: 16,
    padding: 16,
    marginBottom: 14,
  },
  quoteRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 8,
  },
  quoteLabel: { fontSize: 13, color: colors.text.secondary },
  quoteValue: { fontSize: 13, fontWeight: '600', color: colors.text.primary },
  quoteDivider: { height: 1, backgroundColor: colors.surfaceMuted, marginVertical: 8 },
  quoteLabelStrong: { fontSize: 14, fontWeight: '700', color: colors.text.primary },
  quoteValueStrong: { fontSize: 16, fontWeight: '800', color: colors.primaryDark },

  hintError: { fontSize: 13, color: '#DC2626', marginBottom: 14, marginLeft: 4 },
  fundRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  fundLink: { fontSize: 13, fontWeight: '800', color: colors.primaryDark, marginBottom: 14 },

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
  confirmFootnote: {
    fontSize: 11,
    color: colors.text.light,
    textAlign: 'center',
    marginTop: 10,
    lineHeight: 15,
  },

  successTitle: { fontSize: 20, fontWeight: '700', color: colors.text.primary, marginTop: 20 },
  successAmount: { fontSize: 34, fontWeight: 'bold', color: colors.primaryDark, marginTop: 10 },
  successHint: {
    fontSize: 14,
    color: colors.text.secondary,
    textAlign: 'center',
    marginTop: 14,
    lineHeight: 20,
  },
  successCta: {
    backgroundColor: colors.primary,
    borderRadius: 14,
    paddingVertical: 15,
    paddingHorizontal: 40,
    marginTop: 32,
  },
  successMonthLink: { marginTop: 8, minHeight: 44, justifyContent: 'center', paddingHorizontal: 16 },
  successMonthLinkText: { color: colors.primaryDark, fontSize: 15, fontWeight: '600' },
  successCtaText: { color: '#fff', fontSize: 16, fontWeight: '700' },
});
