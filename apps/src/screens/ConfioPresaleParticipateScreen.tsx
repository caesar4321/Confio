import { authenticateWithFace } from '../services/faceAuthentication';
import React, { useState } from 'react';
import { View, StyleSheet, ScrollView, TouchableOpacity, Image, Alert, ActivityIndicator, Platform } from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import { Buffer } from 'buffer';
import Icon from 'react-native-vector-icons/Feather';
import { useNavigation } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { MainStackParamList } from '../types/navigation';
import { formatNumber } from '../utils/numberFormatting';
import { usePresaleAccess } from '../hooks/usePresaleAccess';
import CONFIOLogo from '../assets/png/CONFIO.png';
import { useQuery } from '@apollo/client';
import { GET_PRESALE_PARTICIPATE_DATA, GET_BSC_CONFIO_DOLLAR_BALANCE, GET_MY_BALANCES } from '../apollo/queries';
import { TelegramGroupModal } from '../components/TelegramGroupModal';
import { PresaleWsSession } from '../services/presaleWs';
import { LoadingOverlay } from '../components/LoadingOverlay';
import algorandService from '../services/algorandService';
import { colors } from '../config/theme';
import { Header } from '../navigation/Header';
import { BrandFieldBackground } from '../components/common/BrandFieldBackground';
import { useBackupEnforcement } from '../hooks/useBackupEnforcement';
import { presaleEnforcementAction } from '../hooks/enforcementActions';
import { formatAmountString, formatDecimal, formatPercent, getNumberLocaleCountry, normalizeAmountInput, parseAmountInput, sanitizeAmountInput } from '../utils/numberLocale';
import { useNumberLocale } from '../contexts/NumberLocaleProvider';

type ConfioPresaleParticipateScreenNavigationProp = NativeStackNavigationProp<MainStackParamList>;

export const ConfioPresaleParticipateScreen = () => {
  const navigation = useNavigation<ConfioPresaleParticipateScreenNavigationProp>();
  const { checkCanBuy, notUsAttestationRequired: bscAttestationRequired } = usePresaleAccess();
  const { checkBackupEnforcement, BackupEnforcementModal } = useBackupEnforcement();

  const [amount, setAmount] = useState('');
  const [hasAcceptedTerms, setHasAcceptedTerms] = useState(false);
  const [hasAttestedNotUs, setHasAttestedNotUs] = useState(false);
  const [showTelegramModal, setShowTelegramModal] = useState(false);

  // One number format app-wide: the user's phone country (utils/numberLocale).
  const countryCode = getNumberLocaleCountry() || 'US';
  useNumberLocale();
  const formatWithLocale = (num: number, options = {}) =>
    formatNumber(num, countryCode, { minimumFractionDigits: 2, maximumFractionDigits: 2, ...options });

  // Phase + curve + chain + telegram in ONE request (was three).
  const { data, loading, error, refetch } = useQuery(GET_PRESALE_PARTICIPATE_DATA, {
    fetchPolicy: 'cache-and-network',
  });
  const curveData = data;
  const telegramData = data;
  // Until the server answers we do NOT know which chain settles a purchase.
  // Acting on the default (Algorand) here would fire the whole opt-in
  // ceremony on a BSC user for nothing, so the init effect waits for this.
  //
  // An ERROR is not an answer. Counting one as "chain known" fell back to
  // Algorand, which ran that ceremony - and its Algorand wallet gate, which
  // a migrated account can never pass - behind the retry screen below. With
  // no active phase there is nothing to prepare either.
  // Purchase-flow chain: 'bsc' = sponsored 7702 buys against the curve
  // vault (no Algorand session/opt-in at all); 'algorand' = legacy WS flow.
  const isBscFlow = data?.presaleChain === 'bsc';
  // The US switch opens only the BSC rail; the legacy rail always asks.
  const notUsAttestationRequired = bscAttestationRequired || !isBscFlow;
  const canPrepare = !!data?.activePresalePhase;
  // Which wallet the backup gate must verify. A BSC purchase settles against
  // the curve vault with the registered EVM wallet; an account migrated to
  // BSC has no Algorand address, and asking for one refused the purchase
  // outright ("Depósito no disponible") for every migrated user.
  const presaleAction = presaleEnforcementAction(isBscFlow);
  // Expensive vault reads — only the BSC rail spends them.
  const {
    data: bscBalanceData,
    loading: bscBalanceLoading,
    error: bscBalanceError,
  } = useQuery(GET_BSC_CONFIO_DOLLAR_BALANCE, {
    fetchPolicy: 'cache-and-network',
    skip: !isBscFlow,
  });
  // Legacy cUSD only funds the Algorand rail; shared app-wide, so this is
  // usually a cache hit rather than a request.
  const {
    data: balancesData,
    loading: legacyBalancesLoading,
    error: legacyBalancesError,
  } = useQuery(GET_MY_BALANCES, {
    fetchPolicy: 'cache-and-network',
    skip: isBscFlow,
  });

  const [busy, setBusy] = useState(false);

  // Get presale data from query
  const presale = data?.activePresalePhase;
  const curve = curveData?.presaleCurveStats;
  // Display price: the moving curve price; the phase price is the fallback
  // for old servers. What the contract charges is the authority — this is
  // never shown as a guaranteed rate.
  const curvePrice = curve ? parseFloat(curve.currentPrice) : NaN;
  const phasePrice = presale ? parseFloat(presale.pricePerToken) : 0.25;
  const presalePrice = Number.isFinite(curvePrice) && curvePrice > 0 ? curvePrice : phasePrice;
  const uiMinPurchase = 10;
  const serverMin = presale ? parseFloat(presale.minPurchase) : uiMinPurchase;
  const minAmount = serverMin || uiMinPurchase;
  const maxAmount = presale ? parseFloat(presale.maxPurchase) : 1000;
  // Spendable balance: universal cUSD on the BSC flow,
  // legacy cUSD (Algorand) otherwise.
  // BSC: cUSD + savings. The buy batch normalizes savings to cUSD, then pays
  // the universal 0.9% conversion fee once before buying.
  const availableCusd = React.useMemo(
    () => isBscFlow
      ? (bscBalanceData?.cusdPlusSummary?.cusdBalanceUsd ?? 0)
        + (bscBalanceData?.cusdPlusSummary?.balanceUsd ?? 0)
      : parseFloat(balancesData?.myBalances?.cusd || '0'),
    [
      isBscFlow,
      bscBalanceData?.cusdPlusSummary?.cusdBalanceUsd,
      bscBalanceData?.cusdPlusSummary?.balanceUsd,
      balancesData?.myBalances?.cusd,
    ]
  );

  // Recaudado-axis progress with absolute milestones (never a % of goal)
  const presaleData = {
    raised: curve ? parseFloat(curve.totalRaisedUsd) : (presale ? parseFloat(presale.totalRaised) : 0),
    nextMilestone: curve ? parseFloat(curve.nextMilestoneUsd) : 0,
    participants: curve?.participants || presale?.totalParticipants || 0,
  };
  const milestoneProgress = presaleData.nextMilestone > 0
    ? Math.min((presaleData.raised / presaleData.nextMilestone) * 100, 100)
    : 0;
  const formatMilestone = (value: number) => {
    if (value >= 1000000) {
      const millions = value / 1000000;
      return `$${formatWithLocale(millions, { minimumFractionDigits: 0, maximumFractionDigits: 1 })} ${millions === 1 ? 'millón' : 'millones'}`;
    }
    return `$${formatWithLocale(value / 1000, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} mil`;
  };
  // Early on the curve moves in the 4th decimal — users must SEE it move.
  const formatPrice = (value: number) =>
    formatWithLocale(value, value < 1
      ? { minimumFractionDigits: 4, maximumFractionDigits: 4 }
      : { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  const calculateTokens = (cUsdAmount: number) => {
    return cUsdAmount / presalePrice;
  };

  const parsedAmount = (() => { const v = parseAmountInput(amount); return Number.isFinite(v) ? v : 0; })();
  // What leaves the screen: canonical "12.5", never the typed "12,5".
  const amountCanonical = normalizeAmountInput(amount) ?? '';
  const conversionFeeBps = isBscFlow
    ? Number(bscBalanceData?.cusdPlusSummary?.conversionFeeBps ?? 90)
    : 0;
  const confioFee = parsedAmount * conversionFeeBps / 10_000;
  const tokensReceived = calculateTokens(Math.max(0, parsedAmount - confioFee));
  const isValidAmount = parsedAmount >= minAmount && parsedAmount <= maxAmount;
  const activeBalancesLoading = isBscFlow ? bscBalanceLoading : legacyBalancesLoading;
  const activeBalanceError = isBscFlow ? bscBalanceError : legacyBalancesError;
  const exceedsBalance = !activeBalancesLoading && !activeBalanceError && parsedAmount > availableCusd;
  const canSubmit = isValidAmount
    && parsedAmount > 0
    && !activeBalancesLoading
    && !activeBalanceError
    && !exceedsBalance
    && hasAcceptedTerms
    && (hasAttestedNotUs || !notUsAttestationRequired)
    && !busy;

  // Ensure user is opted into the presale app (explicit opt-in on enter and before swap)
  // Throws an error if the server returns an error message (e.g., backup check failure)
  const ensureOptedIn = async (session?: any): Promise<boolean> => {
    const s = session || new PresaleWsSession();
    if (!session) await s.open();
    const pack = await s.optinPrepare();

    // Check for server-side error in response
    if (pack && !pack.transactions && pack.error) {
      throw new Error(pack.error);
    }

    const txns = Array.isArray(pack?.transactions) ? pack.transactions : [];
    if (txns.length === 0) return true; // already opted in
    const user = txns.find((t: any) => t?.index === 1 && !t?.signed);
    if (!user) return true; // nothing to sign
    const userTxnBytes = Buffer.from(user.transaction, 'base64');
    const signed = await algorandService.signTransactionBytes(userTxnBytes);
    const userSignedB64 = Buffer.from(signed).toString('base64');
    await s.optinSubmit(userSignedB64, pack.sponsor_transactions || []);
    return true;
  };

  const [initializing, setInitializing] = React.useState(true);
  const [loadingMessage, setLoadingMessage] = React.useState('');
  React.useEffect(() => {
    (async () => {
      // Outside the try on purpose: the `finally` must NOT clear the spinner
      // while the chain is still unknown, or we'd flash the form and then
      // start an opt-in behind it. The effect re-runs when the answer lands.
      if (!canPrepare) return;
      try {
        const allowed = await checkBackupEnforcement(presaleAction);
        if (!allowed) {
          navigation.goBack();
          return;
        }
        // BSC: nothing to opt into (no app opt-in, no ASA, no MBR) — the
        // Algorand pre-flight below is pure latency for these users.
        if (isBscFlow) return;

        setLoadingMessage('Preparando preventa...');
        const s = new PresaleWsSession();
        await s.open();
        await ensureOptedIn(s);
      } catch (e: any) {
        // Show the error message from server (e.g., backup check failure)
        const errorMessage = e?.message || 'Error al preparar la preventa';
        Alert.alert(
          'No disponible',
          errorMessage,
          [{ text: 'Entendido', onPress: () => navigation.goBack() }]
        );
        return; // Don't complete initialization
      } finally {
        setInitializing(false);
        setLoadingMessage('');
      }
    })();
  }, [checkBackupEnforcement, navigation, isBscFlow, canPrepare, presaleAction]);

  const executeSwap = async () => {
    try {
      const walletSafe = await checkBackupEnforcement(presaleAction);
      if (!walletSafe) {
        return;
      }

      const bioOk = await authenticateWithFace();
      if (!bioOk) {
        Alert.alert('Autenticación requerida', 'Confirma con Confío Face para continuar.', [{ text: 'Entendido' }]);
        return;
      }

      setBusy(true);

      // ── BSC flow: sponsored 7702 batch against the curve vault ──
      if (isBscFlow) {
        const { buyPresaleBsc } = await import('../services/presaleBsc');
        await buyPresaleBsc(amountCanonical, { notUsAttestation: hasAttestedNotUs });
        setBusy(false);
        setAmount('');
        refetch();
        const tgEnabledB = telegramData?.presaleTelegramGroup?.enabled;
        const tgUrlB = telegramData?.presaleTelegramGroup?.url;
        if (tgEnabledB && tgUrlB) {
          setShowTelegramModal(true);
        } else {
          Alert.alert(
            'Compra exitosa',
            'Tu compra fue exitosa.',
            [{ text: 'Ok', onPress: () => navigation.navigate('BottomTabs', { screen: 'Home' }) }]
          );
        }
        return;
      }

      // ── Legacy Algorand flow ──
      const session = new PresaleWsSession();
      await session.open();

      // 0) Ensure presale app opt-in explicitly before preparing
      await ensureOptedIn(session);

      // 1) Prepare purchase
      let pack: any;
      try {
        pack = await session.preparePurchase(amountCanonical, undefined, hasAttestedNotUs);
      } catch (e: any) {
        // If the server requires opt-in, perform it silently, then retry
        if (String(e?.message || '').includes('requires_presale_app_optin')) {
          await ensureOptedIn(session);
          // Retry purchase prepare after opt-in
          pack = await session.preparePurchase(amountCanonical, undefined, hasAttestedNotUs);
        } else {
          throw e;
        }
      }

      // 2) Sign user purchase txn (index 1)
      const txns = Array.isArray(pack?.transactions) ? pack.transactions : [];
      const sponsorTxns = (pack?.sponsor_transactions || []).slice();
      const userToSign = txns.find((t: any) => t?.index === 1 && (t?.needs_signature || !t?.signed));
      if (!userToSign) throw new Error('purchase_missing_user_txn');
      const userBytes = Buffer.from(userToSign.transaction, 'base64');
      const signedUser = await algorandService.signTransactionBytes(userBytes);
      const signedUserB64 = Buffer.from(signedUser).toString('base64');

      // 3) Submit group
      // 3) Submit group
      const internalId = pack?.internal_id || pack?.purchase_id || pack?.purchaseId; // Fallback for backward compatibility
      if (!internalId) throw new Error('purchase_id_missing');
      try {
        await session.submitPurchase(internalId, signedUserB64, sponsorTxns);
      } catch (e: any) {
        // If server requires opt-in at submit, auto opt-in and retry silently
        if (String(e?.message || '').includes('requires_presale_app_optin')) {
          // Ensure opt-in
          await ensureOptedIn(session);
          // Rebuild group and resubmit
          const retryPack = await session.preparePurchase(amountCanonical, undefined, hasAttestedNotUs);
          const retryTxns = Array.isArray(retryPack?.transactions) ? retryPack.transactions : [];
          const retrySponsorTxns = (retryPack?.sponsor_transactions || []).slice();
          const retryUserToSign = retryTxns.find((t: any) => t?.index === 1 && (t?.needs_signature || !t?.signed));
          if (!retryUserToSign) throw new Error('purchase_missing_user_txn');
          const retryUserBytes = Buffer.from(retryUserToSign.transaction, 'base64');
          const retrySignedUser = await algorandService.signTransactionBytes(retryUserBytes);
          const retrySignedUserB64 = Buffer.from(retrySignedUser).toString('base64');
          const retryInternalId = retryPack?.internal_id || retryPack?.purchase_id || retryPack?.purchaseId || '';
          await session.submitPurchase(retryInternalId, retrySignedUserB64, retrySponsorTxns);
        } else {
          throw e;
        }
      }

      setBusy(false);
      setAmount('');
      refetch();

      // Show Telegram group modal if enabled, otherwise plain success alert
      const tgEnabled = telegramData?.presaleTelegramGroup?.enabled;
      const tgUrl = telegramData?.presaleTelegramGroup?.url;
      if (tgEnabled && tgUrl) {
        setShowTelegramModal(true);
      } else {
        Alert.alert(
          'Compra exitosa',
          'Tu compra fue exitosa.',
          [{ text: 'Ok', onPress: () => navigation.navigate('BottomTabs', { screen: 'Home' }) }]
        );
      }
    } catch (e: any) {
      setBusy(false);
      // For opt-in race, we handled silently above. Only show other errors.
      if (!String(e?.message || '').includes('requires_presale_app_optin')) {
        const { presaleErrorMessage } = await import('../services/presaleBsc');
        Alert.alert('No se pudo comprar', presaleErrorMessage(e?.message, { min: minAmount, max: maxAmount }));
      }
    }
  };

  const handleSwap = async () => {
    const allowed = await checkBackupEnforcement(presaleAction);
    if (!allowed) {
      return;
    }

    if (!checkCanBuy()) return;

    if (!isValidAmount) {
      Alert.alert('Error', `Monto debe estar entre $${minAmount} y $${formatWithLocale(maxAmount)}`);
      return;
    }
    if (exceedsBalance) {
      Alert.alert('Saldo insuficiente', 'No tienes saldo suficiente para esta compra.');
      return;
    }
    if (!hasAcceptedTerms) {
      Alert.alert('Confirmación requerida', 'Debes aceptar los Términos de la preventa antes de continuar.');
      return;
    }
    if (notUsAttestationRequired && !hasAttestedNotUs) {
      Alert.alert('Confirmación requerida', 'Debes confirmar que no vives en Estados Unidos antes de continuar.');
      return;
    }

    Alert.alert(
      'Confirmar compra',
      `¿Comprar ${formatWithLocale(tokensReceived, { minimumFractionDigits: 2 })} $CONFIO por $${formatAmountString(amountCanonical)}?${isBscFlow ? `\nComisión de Confío: $${formatWithLocale(confioFee, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : ''}`,
      [
        {
          text: 'Cancelar',
          style: 'cancel',
        },
        {
          text: 'Confirmar',
          onPress: () => executeSwap(),
        },
      ]
    );
  };

  if (loading) {
    return (
      <View style={styles.container}>
        <BackupEnforcementModal />
        <Header
          navigation={navigation as any}
          title="Convertir a $CONFIO"
          backgroundColor={colors.secondary}
          isLight
          showBackButton
        />
        <View style={styles.loadingContainer}>
          <ActivityIndicator size="large" color={colors.secondary} />
          <Text style={styles.loadingText}>Cargando datos de preventa...</Text>
        </View>
      </View>
    );
  }

  if (error || !presale) {
    return (
      <View style={styles.container}>
        <BackupEnforcementModal />
        <Header
          navigation={navigation as any}
          title="Convertir a $CONFIO"
          backgroundColor={colors.secondary}
          isLight
          showBackButton
        />
        <View style={styles.errorContainer}>
          <Icon name="alert-circle" size={48} color={colors.secondary} />
          <Text style={styles.errorText}>No hay preventa activa en este momento</Text>
          <TouchableOpacity style={styles.retryButton} onPress={() => refetch()}>
            <Text style={styles.retryButtonText}>Reintentar</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <BackupEnforcementModal />
      <LoadingOverlay visible={initializing || busy} message={loadingMessage || (busy ? 'Procesando intercambio...' : 'Preparando preventa...')} />
      {busy && (
        <View style={styles.overlay}>
          <ActivityIndicator size="large" color={colors.white} />
        </View>
      )}
      <Header
        navigation={navigation as any}
        title="Convertir a $CONFIO"
        backgroundColor={colors.secondary}
        isLight
        showBackButton
      />

      <ScrollView style={styles.scrollView} showsVerticalScrollIndicator={false}>
        {/* Hero Section */}
        <View style={styles.heroSection}>
          <BrandFieldBackground id="presaleParticipateField" fromColor={colors.secondary} toColor={colors.secondaryDark} ringCy="22%" ringR={80} ringWidth={20} />
          <View style={styles.heroInner}>
          <View style={styles.tokenIcon}>
            <Image
              source={CONFIOLogo}
              style={styles.tokenImage}
              resizeMode="contain"
            />
          </View>
          <Text style={styles.heroTitle}>Preventa $CONFIO</Text>
          <Text style={styles.heroSubtitle}>
            El precio sube automáticamente con cada compra 🌱
          </Text>

          <View style={styles.priceBadge}>
            <Text style={styles.priceText}>Precio actual: ${formatPrice(presalePrice)} por $CONFIO</Text>
          </View>
          </View>
        </View>

        {/* Current Status */}
        <View style={styles.statusSection}>
          <View style={styles.statusCard}>
            <Text style={styles.statusTitle}>¡Preventa Activa!</Text>
            <Text style={styles.statusDescription}>
              Una sola preventa continua: cada compra sube el precio para el siguiente.
              Cuanto antes participes, mejor precio obtienes.
            </Text>
            <View style={styles.progressContainer}>
              <Text style={styles.progressLabel}>Recaudado</Text>
              <Text style={styles.progressAmount}>
                ${formatWithLocale(presaleData.raised, { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
              </Text>

              {presaleData.nextMilestone > 0 && (
                <Text style={styles.progressGoal}>
                  Próximo hito: {formatMilestone(presaleData.nextMilestone)}
                </Text>
              )}

              <View style={styles.progressBarContainer}>
                <View style={styles.progressBar}>
                  <View style={[
                    styles.progressFill,
                    { width: `${milestoneProgress}%` },
                  ]} />
                </View>
                <Text style={styles.progressPercentage}>
                  El siguiente comprador pagará más
                </Text>
              </View>

              <View style={styles.participantStats}>
                <Icon name="users" size={14} color={colors.primary} />
                <Text style={styles.participantText}>
                  <Text style={styles.participantCount}>
                    {formatWithLocale(presaleData.participants, { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
                  </Text> personas ya participaron
                </Text>
              </View>
            </View>
          </View>
        </View>

        {/* Swap Interface */}
        <View style={styles.swapSection}>
          <Text style={styles.sectionTitle}>Comprar $CONFIO</Text>

          <View style={styles.swapCard}>
            <View style={styles.inputContainer}>
              <Text style={styles.inputLabel}>Cantidad en dólares</Text>
              <View style={styles.inputWrapper}>
                <TextInput
                  style={styles.textInput}
                  value={amount}
                  onChangeText={(text) => setAmount((prev) => sanitizeAmountInput(text, 2, undefined, prev))}
                  placeholder="Ej: 100"
                  keyboardType="numeric"
                  placeholderTextColor={colors.text.light}
                />
                <Text style={styles.inputSuffix}>USD</Text>
              </View>
              <Text style={styles.inputHelper}>
                {activeBalancesLoading
                  ? 'Cargando saldo…'
                  : activeBalanceError
                    ? 'No pudimos cargar tu saldo.'
                    : `Saldo: $${formatWithLocale(availableCusd)} • Mínimo: $${minAmount} • Máximo: $${formatWithLocale(maxAmount)}`}
              </Text>
              <Text style={styles.inputHelper}>
                {isBscFlow
                  ? 'Pagas con tu Confío Dollar; si no alcanza, usamos tu ahorro'
                  : 'Pagas con tu saldo de cUSD'}
              </Text>
            </View>

            {parsedAmount > 0 && (
              <View style={styles.resultContainer}>
                <View style={styles.resultRow}>
                  <Text style={styles.resultLabel}>Recibirás aprox.:</Text>
                  <Text style={styles.resultValue}>
                    {formatWithLocale(tokensReceived, { minimumFractionDigits: 2 })} $CONFIO
                  </Text>
                </View>
                <View style={styles.resultRow}>
                  <Text style={styles.resultLabel}>Precio actual:</Text>
                  <Text style={styles.resultValue}>${formatPrice(presalePrice)}</Text>
                </View>
                {isBscFlow && (
                  <View style={styles.resultRow}>
                    <Text style={styles.resultLabel}>Comisión de Confío ({formatPercent(conversionFeeBps / 100)}%):</Text>
                    <Text style={styles.resultValue}>${formatWithLocale(confioFee, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</Text>
                  </View>
                )}
                {!isValidAmount && (
                  <Text style={styles.errorText}>
                    Monto debe estar entre ${minAmount} y ${formatWithLocale(maxAmount)}
                  </Text>
                )}
                {exceedsBalance && (
                  <Text style={styles.errorText}>
                    Saldo insuficiente: tienes ${formatWithLocale(availableCusd)}.
                  </Text>
                )}
              </View>
            )}

            <View style={styles.disclosureCard}>
              <Text style={styles.disclosureTitle}>Resumen importante</Text>
              <Text style={styles.disclosureText}>
                $CONFIO es un token de acceso al ecosistema. No representa participación en la empresa, dividendos ni derechos sobre ingresos o activos de Confío.
              </Text>
              <Text style={styles.disclosureText}>
                Su valor y utilidad futura no están garantizados, y la compra puede implicar pérdida total.
              </Text>
            </View>

            <TouchableOpacity
              style={styles.checkboxRow}
              activeOpacity={0.85}
              onPress={() => setHasAcceptedTerms(current => !current)}
            >
              <Icon
                name={hasAcceptedTerms ? 'check-square' : 'square'}
                size={20}
                color={hasAcceptedTerms ? colors.primary : colors.text.light}
              />
              <Text style={styles.checkboxText}>
                He leído y acepto los{' '}
                <Text
                  style={styles.checkboxLink}
                  onPress={() => navigation.navigate('LegalDocument', { docType: 'terms' })}
                >
                  Términos de Servicio
                </Text>
                {' '}y entiendo que no hay garantía de valor ni de liquidez.
              </Text>
            </TouchableOpacity>

            {notUsAttestationRequired && (
              <TouchableOpacity
                style={styles.checkboxRow}
                activeOpacity={0.85}
                onPress={() => setHasAttestedNotUs(current => !current)}
              >
                <Icon
                  name={hasAttestedNotUs ? 'check-square' : 'square'}
                  size={20}
                  color={hasAttestedNotUs ? colors.primary : colors.text.light}
                />
                <Text style={styles.checkboxText}>
                  Confirmo que no vivo en Estados Unidos.
                </Text>
              </TouchableOpacity>
            )}
          </View>
        </View>

        {/* Swap Execution */}
        <View style={styles.swapSection}>
          <TouchableOpacity
            style={[
              styles.swapButton,
              !canSubmit && styles.swapButtonDisabled
            ]}
            onPress={handleSwap}
            disabled={!canSubmit}
          >
            {busy ? null : (
              <>
                <Icon name="refresh-cw" size={20} color={colors.white} />
                <Text style={styles.swapButtonText}>Comprar Ahora</Text>
              </>
            )}
          </TouchableOpacity>

          <View style={styles.lockingNotice}>
            <Icon name="lock" size={16} color={colors.offRampIcon} />
            <Text style={styles.lockingText}>
              <Text style={styles.lockingBold}>Importante:</Text> Las monedas $CONFIO pueden permanecer bloqueadas hasta la habilitación del reclamo o de funciones futuras definidas por Confío.
              La disponibilidad depende del despliegue técnico y operativo del ecosistema.
            </Text>
          </View>

          <View style={styles.riskDisclosure}>
            <Icon name="alert-triangle" size={14} color={colors.danger} />
            <Text style={styles.riskText}>
              <Text style={styles.riskBold}>Riesgo:</Text> El valor, utilidad y liquidez de $CONFIO no están garantizados.
              Participa solo si entiendes estos riesgos.
            </Text>
          </View>
        </View>

        {/* Benefits */}
        <View style={styles.benefitsSection}>
          <Text style={styles.sectionTitle}>Beneficios de Participar</Text>

          <View style={styles.benefitsList}>
            <View style={styles.benefitItem}>
              <Icon name="star" size={20} color={colors.secondary} />
              <Text style={styles.benefitText}>
                <Text style={styles.benefitBold}>Acceso temprano:</Text> Participas antes que el resto de la comunidad en esta fase
              </Text>
            </View>

            <View style={styles.benefitItem}>
              <Icon name="users" size={20} color={colors.secondary} />
              <Text style={styles.benefitText}>
                <Text style={styles.benefitBold}>Comunidad fundadora:</Text> Serás parte de la base que construye el futuro
              </Text>
            </View>

            <View style={styles.benefitItem}>
              <Icon name="shield" size={20} color={colors.secondary} />
              <Text style={styles.benefitText}>
                <Text style={styles.benefitBold}>Transparencia total:</Text> Fundador comprometido, sin estafas ni sorpresas
              </Text>
            </View>

            <View style={styles.benefitItem}>
              <Icon name="zap" size={20} color={colors.secondary} />
              <Text style={styles.benefitText}>
                <Text style={styles.benefitBold}>Acceso prioritario:</Text> Serás de los primeros cuando lancemos nuevas funciones
              </Text>
            </View>
          </View>
        </View>

        <View style={styles.bottomPadding} />
      </ScrollView>

      <TelegramGroupModal
        visible={showTelegramModal}
        telegramUrl={telegramData?.presaleTelegramGroup?.url || ''}
        onClose={() => {
          setShowTelegramModal(false);
          navigation.navigate('BottomTabs', { screen: 'Home' });
        }}
      />
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.white,
  },
  overlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(0,0,0,0.35)',
    justifyContent: 'center',
    alignItems: 'center',
    zIndex: 20,
  },
  scrollView: {
    flex: 1,
  },
  heroSection: {
    backgroundColor: colors.secondary,
    overflow: 'hidden',
  },
  heroInner: {
    alignItems: 'center',
    paddingVertical: 32,
    paddingHorizontal: 20,
  },
  tokenIcon: {
    width: 80,
    height: 80,
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 16,
  },
  tokenImage: {
    width: 80,
    height: 80,
  },
  heroTitle: {
    fontSize: 24,
    fontWeight: 'bold',
    color: colors.white,
    marginBottom: 8,
    textAlign: 'center',
  },
  heroSubtitle: {
    fontSize: 16,
    color: 'rgba(255,255,255,0.85)',
    textAlign: 'center',
    marginBottom: 16,
    lineHeight: 24,
  },
  priceBadge: {
    backgroundColor: 'rgba(255,255,255,0.18)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.3)',
    paddingHorizontal: 20,
    paddingVertical: 10,
    borderRadius: 25,
  },
  priceText: {
    color: colors.white,
    fontSize: 16,
    fontWeight: 'bold',
  },
  statusSection: {
    paddingHorizontal: 20,
    paddingVertical: 24,
  },
  statusCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 20,
    borderWidth: 1,
    borderColor: colors.border,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.05,
    shadowRadius: 8,
    elevation: 2,
  },
  statusTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: colors.dark,
    marginBottom: 12,
  },
  statusDescription: {
    fontSize: 14,
    color: colors.text.secondary,
    lineHeight: 22,
    marginBottom: 20,
  },
  progressContainer: {
    alignItems: 'center',
  },
  progressLabel: {
    fontSize: 14,
    color: colors.text.secondary,
    marginBottom: 4,
  },
  progressAmount: {
    fontSize: 24,
    fontWeight: 'bold',
    color: colors.primary,
    marginBottom: 2,
  },
  progressGoal: {
    fontSize: 14,
    color: colors.text.secondary,
    marginBottom: 16,
  },
  progressBarContainer: {
    width: '100%',
    alignItems: 'center',
  },
  progressBar: {
    width: '100%',
    height: 12,
    backgroundColor: colors.border,
    borderRadius: 6,
    marginBottom: 8,
    overflow: 'hidden',
  },
  progressFill: {
    height: 12,
    backgroundColor: colors.primary,
    borderRadius: 6,
  },
  progressPercentage: {
    fontSize: 12,
    color: colors.primary,
    fontWeight: '600',
  },
  participantStats: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
  },
  participantText: {
    fontSize: 13,
    color: colors.text.secondary,
  },
  participantCount: {
    fontWeight: 'bold',
    color: colors.primary,
  },
  progressAmountExceeded: {
    color: colors.secondary,
  },
  exceededContainer: {
    alignItems: 'center',
    gap: 8,
    marginBottom: 16,
  },
  exceededBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.secondary,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 16,
    gap: 6,
  },
  exceededText: {
    color: colors.white,
    fontSize: 12,
    fontWeight: 'bold',
  },
  progressFillExceeded: {
    backgroundColor: colors.secondary,
  },
  progressPercentageExceeded: {
    color: colors.secondary,
  },
  participantCountExceeded: {
    color: colors.secondary,
  },
  swapSection: {
    paddingHorizontal: 20,
    paddingBottom: 24,
  },
  sectionTitle: {
    fontSize: 20,
    fontWeight: 'bold',
    color: colors.dark,
    marginBottom: 20,
    textAlign: 'center',
  },
  swapCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 20,
    borderWidth: 1,
    borderColor: colors.border,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.05,
    shadowRadius: 8,
    elevation: 2,
  },
  inputContainer: {
    marginBottom: 20,
  },
  inputLabel: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.dark,
    marginBottom: 8,
  },
  inputWrapper: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderColor: colors.borderMedium,
    borderRadius: 12,
    paddingHorizontal: 16,
    backgroundColor: colors.white,
  },
  textInput: {
    flex: 1,
    paddingVertical: 16,
    fontSize: 16,
    color: colors.dark,
  },
  inputSuffix: {
    fontSize: 16,
    color: colors.text.secondary,
    fontWeight: '600',
    marginLeft: 8,
  },
  inputHelper: {
    fontSize: 12,
    color: colors.text.secondary,
    marginTop: 4,
  },
  resultContainer: {
    backgroundColor: colors.violetLight,
    borderRadius: 12,
    padding: 16,
    marginBottom: 16,
  },
  resultRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 8,
  },
  resultLabel: {
    fontSize: 14,
    color: colors.text.secondary,
  },
  resultValue: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.secondary,
  },
  errorText: {
    fontSize: 12,
    color: colors.danger,
    marginTop: 8,
    textAlign: 'center',
  },
  swapButton: {
    flexDirection: 'row',
    backgroundColor: colors.primary,
    paddingHorizontal: 32,
    paddingVertical: 18,
    borderRadius: 24,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    marginBottom: 16,
    shadowColor: colors.primary,
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.3,
    shadowRadius: 8,
    elevation: 5,
  },
  swapButtonDisabled: {
    backgroundColor: colors.borderMedium,
    shadowOpacity: 0,
    elevation: 0,
  },
  swapButtonText: {
    fontSize: 18,
    fontWeight: 'bold',
    color: colors.white,
  },
  disclosureCard: {
    backgroundColor: colors.neutral,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: 12,
    padding: 14,
    marginBottom: 16,
  },
  disclosureTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.dark,
    marginBottom: 8,
  },
  disclosureText: {
    fontSize: 13,
    lineHeight: 19,
    color: colors.text.secondary,
    marginBottom: 6,
  },
  checkboxRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 12,
  },
  checkboxText: {
    flex: 1,
    fontSize: 13,
    lineHeight: 19,
    color: colors.text.secondary,
  },
  checkboxLink: {
    color: colors.secondary,
    fontWeight: '700',
    textDecorationLine: 'underline',
  },
  lockingNotice: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    backgroundColor: colors.warningLight,
    borderColor: colors.offRampIcon,
    borderWidth: 1,
    borderRadius: 12,
    padding: 16,
    marginHorizontal: 20,
    gap: 12,
  },
  lockingText: {
    flex: 1,
    fontSize: 13,
    color: colors.warning.text,
    lineHeight: 18,
  },
  lockingBold: {
    fontWeight: 'bold',
    color: '#78350f',
  },
  riskDisclosure: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    backgroundColor: colors.error.background,
    borderColor: colors.danger,
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
    marginHorizontal: 20,
    marginTop: 12,
    gap: 8,
  },
  riskText: {
    flex: 1,
    fontSize: 12,
    color: '#7f1d1d',
    lineHeight: 16,
  },
  riskBold: {
    fontWeight: 'bold',
    color: '#991b1b',
  },
  benefitsSection: {
    paddingHorizontal: 20,
    paddingBottom: 24,
  },
  benefitsList: {
    gap: 16,
  },
  benefitItem: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 12,
  },
  benefitText: {
    flex: 1,
    fontSize: 14,
    color: colors.text.secondary,
    lineHeight: 20,
  },
  benefitBold: {
    fontWeight: 'bold',
    color: colors.dark,
  },
  bottomPadding: {
    height: 40,
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  loadingText: {
    marginTop: 16,
    fontSize: 16,
    color: colors.text.secondary,
  },
  errorContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  retryButton: {
    backgroundColor: colors.secondary,
    paddingHorizontal: 24,
    paddingVertical: 12,
    borderRadius: 20,
  },
  retryButtonText: {
    color: colors.white,
    fontSize: 14,
    fontWeight: '600',
  },
});
