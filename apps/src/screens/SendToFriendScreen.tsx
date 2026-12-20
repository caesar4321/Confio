import FioScene from '../assistant/FioScene';
import React, { useState, useEffect } from 'react';
import { View, TouchableOpacity, StyleSheet, Platform, ScrollView, Image, Modal, ActivityIndicator, Alert } from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import { useNavigation, useRoute } from '@react-navigation/native';
import Icon from 'react-native-vector-icons/Feather';
import Svg, { Defs, Stop, LinearGradient as SvgLinearGradient, Rect, Circle } from 'react-native-svg';
import { InlineBanner } from '../components/common/InlineBanner';
import { GET_ACCOUNT_BALANCE } from '../apollo/queries';
import { apolloClient } from '../apollo/client';
import { SafeAreaView } from 'react-native-safe-area-context';
import cUSDLogo from '../assets/png/cUSD.png';
import CONFIOLogo from '../assets/png/CONFIO.png';
import cUSDPlusLogo from '../assets/png/cUSDPlus.png';
import { useNumberFormat } from '../utils/numberFormatting';
import { useAuth } from '../contexts/AuthContext';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { getSupportCopy } from '../utils/supportMessaging';
import { colors } from '../config/theme';
import { IdentityStatusLine } from '../components/IdentityStatusLine';
import { Button } from '../components/common/Button';
import { inviteSendService } from '../services/inviteSendService';
import { LINK_MAX_USD, LINK_SEND_ERRORS, ResolvedRecipient, forgetRecipient, resolveRecipientForPhone, saveRecipient } from '../services/linkSend';
import {
  formatRecipientPhoneForDisplay,
  isVerifiedInternationalRecipientPhone,
  recipientConfirmationService,
  recipientNeedsConfirmation,
} from '../services/recipientConfirmationService';
import { formatDecimal, normalizeAmountInput, parseAmountInput, sanitizeAmountInput, toAmountInput } from '../utils/numberLocale';
import { userCountryIso } from '../utils/userCountry';

type TokenType = 'cusd' | 'confio' | 'cusd_plus';

const tokenConfig = {
  cusd: {
    name: 'cUSD',
    fullName: 'Confío Dollar',
    logo: cUSDLogo,
    color: colors.primary,
    colorDark: colors.primaryDark,
    chipBg: colors.primarySoft,
    chipText: colors.primaryDark,
    minSend: 1,
    fee: 0,  // Sponsored transactions
    description: 'Envía cUSD a cualquier dirección Algorand',
    quickAmounts: ['10.00', '50.00', '100.00'],
  },
  confio: {
    name: 'CONFIO',
    fullName: 'Confío',
    logo: CONFIOLogo,
    color: colors.secondary,
    colorDark: colors.secondaryDark,
    chipBg: colors.violetLight,
    chipText: colors.secondaryDark,
    minSend: 1,
    fee: 0,  // Sponsored transactions
    description: 'Envía CONFIO por BNB Smart Chain',
    quickAmounts: ['10.00', '50.00', '100.00'],
  },
  // The BSC dollar (Phase 2): displayed as cUSD+; the server decides what
  // actually moves (cUSD+ shares, atomic redeem, or raw USDT).
  cusd_plus: {
    name: 'cUSD+',
    fullName: 'Confío Dollar+',
    logo: cUSDPlusLogo,
    color: colors.primary,
    colorDark: colors.primaryDark,
    chipBg: colors.primarySoft,
    chipText: colors.primaryDark,
    minSend: 1,
    fee: 0,  // Sponsored transactions
    description: 'Envía dólares por BNB Smart Chain',
    quickAmounts: ['10.00', '50.00', '100.00'],
  },
};

type Friend = {
  name: string;
  avatar: string;
  isOnConfio: boolean;
  phone: string;
  normalizedPhones?: string[];
  algorandAddress?: string;
  userId?: string;
  id?: string; // Some screens pass 'id' instead of 'userId'
  contactRecordId?: string;
  confioUsername?: string;
  confioFirstName?: string;
  confioLastName?: string;
  confioMatchedPhone?: string;
  confioMatchWasInferred?: boolean;
  phoneWasInferred?: boolean;
};

export const SendToFriendScreen = () => {
  const navigation = useNavigation();
  const route = useRoute();
  // Safe area handled with SafeAreaView
  const { formatNumber } = useNumberFormat();
  const { userProfile } = useAuth();
  const supportCopy = getSupportCopy(userCountryIso(userProfile));

  const routeFriend: Friend = (route.params as any)?.friend || { name: 'Friend', avatar: 'F', isOnConfio: true, phone: '' };
  const routePhone = routeFriend.confioMatchedPhone
    || routeFriend.normalizedPhones?.find(p => p.startsWith('+'))
    || (routeFriend.phone?.startsWith('+') ? routeFriend.phone : '');

  // A contact is not "on Confío" by itself: this sender reaches an account
  // through a number only once they paid it by link and confirmed it (SAVED)
  // or while it is a phone-verified account from before phone-less signup
  // (LEGACY). Asked live, one number at a time; the address book never
  // leaves the phone (send/link_invite.py).
  // Any recipient picked by number is resolved, whatever an old cached match
  // says; only an account picked by @usuario (no phone) skips it.
  const needsResolution = Boolean(routePhone);
  const [resolution, setResolution] = useState<ResolvedRecipient | null>(null);
  const [resolutionError, setResolutionError] = useState(false);
  const [resolveAttempt, setResolveAttempt] = useState(0);
  useEffect(() => {
    if (!needsResolution) return;
    let alive = true;
    setResolutionError(false);
    resolveRecipientForPhone(routePhone)
      .then((r) => { if (alive) setResolution(r); })
      .catch(() => { if (alive) setResolutionError(true); });
    return () => { alive = false; };
  }, [needsResolution, routePhone, resolveAttempt]);
  const resolving = needsResolution && !resolution && !resolutionError;

  const friend: Friend = React.useMemo(() => {
    const user = resolution?.user;
    // CLAIMED is not an answer yet: until the sender confirms who opened
    // their link, money to this number still goes by link.
    if (!needsResolution) return routeFriend;
    if (!user || resolution?.kind === 'NONE' || resolution?.kind === 'CLAIMED') {
      // No account for this sender behind the number: never a stale user id.
      return { ...routeFriend, isOnConfio: false, userId: undefined, id: undefined,
        confioUsername: undefined, confioFirstName: undefined, confioLastName: undefined };
    }
    const [first, ...rest] = (user.displayName || '').split(' ');
    return {
      ...routeFriend,
      isOnConfio: true,
      userId: user.userId,
      confioUsername: user.username,
      confioFirstName: first || undefined,
      confioLastName: rest.join(' ') || undefined,
      confioMatchedPhone: routePhone,
    };
  }, [needsResolution, resolution, routeFriend, routePhone]);
  const receivesByQrOnly = Boolean(resolution?.user?.receivesByQrOnly);
  const recipientSource = needsResolution ? resolution?.kind : undefined;

  // The server identifies a recipient by the FULL number, so always hand it
  // the international form when we have one. A bare local number resolves to
  // nobody — deliberately, since it names no country.
  const friendInternationalPhone = friend.confioMatchedPhone
    || friend.normalizedPhones?.find(p => p.startsWith('+'))
    || (friend.phone?.startsWith('+') ? friend.phone : '')
    || friend.phone
    || '';
  const confioProfileName = [friend.confioFirstName, friend.confioLastName]
    .map(value => value?.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .join(' ');
  const confioUsername = friend.confioUsername?.replace(/\s+/g, '').trim();
  const confioIdentity = confioProfileName || (confioUsername ? `@${confioUsername}` : '');

  const confirmInferredRecipient = async (): Promise<boolean> => {
    const needsConfirmation = recipientNeedsConfirmation(
      friend.isOnConfio,
      friend.confioMatchWasInferred,
      friend.phoneWasInferred,
    );
    if (!needsConfirmation) return true;
    const senderId = userProfile?.id || '';
    const matchedPhone = friend.confioMatchedPhone || friendInternationalPhone;
    const recipientId = friend.isOnConfio
      ? friend.userId || friend.id || ''
      : matchedPhone ? `invite:${matchedPhone}` : '';
    if (!senderId || !recipientId || !matchedPhone || (friend.isOnConfio && !confioIdentity)) {
      Alert.alert(
        'No pudimos verificar el destinatario',
        'Faltan datos de la cuenta Confío vinculada a este contacto. Actualiza tus contactos e inténtalo de nuevo.',
      );
      return false;
    }

    if (await recipientConfirmationService.isConfirmed(
      senderId, friend.contactRecordId || friend.name, recipientId, matchedPhone,
    )) return true;

    return await new Promise<boolean>((resolve) => {
      const usernameLine = confioUsername && confioProfileName ? `\nUsuario: @${confioUsername}` : '';
      const identityCopy = friend.isOnConfio
        ? `\n\nCuenta encontrada: ${confioIdentity}${usernameLine}`
        : '\n\nEsta persona todavía no tiene una cuenta Confío. El dinero quedará vinculado a este número hasta que acepte la invitación.';
      Alert.alert(
        'Confirma el destinatario',
        `${friend.name} está guardado sin código de país. Confío interpretó el número como ${formatRecipientPhoneForDisplay(matchedPhone)}.${identityCopy}\n\nConfirma que el país y el número son correctos antes de enviar dinero.`,
        [
          { text: 'Cancelar', style: 'cancel', onPress: () => resolve(false) },
          {
            text: 'Sí, es la persona correcta',
            onPress: async () => {
              await recipientConfirmationService.confirm(
                senderId, friend.contactRecordId || friend.name, recipientId, matchedPhone,
              );
              resolve(true);
            },
          },
        ],
        { cancelable: false },
      );
    });
  };

  // Debug log to check friend data
  const [tokenType, setTokenType] = useState<TokenType>((route.params as any)?.tokenType || 'cusd');
  const config = tokenConfig[tokenType];

  // Which rail this token rides. CONFIO joined cUSD+ on BSC when the token was
  // re-issued as a BEP-20 (phase-out, 2026-07-31); only legacy cUSD is still
  // an Algorand ASA. This drives the balance source, the preflight, and
  // whether a send to a non-user goes to the BSC escrow or the Algorand one.
  const isBscToken = tokenType === 'cusd_plus' || tokenType === 'confio';
  const isLinkSend = needsResolution && (resolution?.kind === 'NONE' || resolution?.kind === 'CLAIMED');
  const [recipientBusy, setRecipientBusy] = useState(false);
  const decideClaimed = async (confirm: boolean) => {
    if (recipientBusy) return;
    setRecipientBusy(true);
    try {
      const out = confirm && resolution?.publicRef
        ? await saveRecipient({ publicRef: resolution.publicRef })
        : await forgetRecipient(routePhone);
      if (!out?.success) throw new Error(out?.error || 'failed');
      setResolution(null);
      setResolveAttempt((n) => n + 1);
    } catch {
      setErrorMessage('No pudimos guardar tu respuesta. Inténtalo de nuevo.');
      setShowError(true);
    } finally {
      setRecipientBusy(false);
    }
  };
  const forgetAccount = () => {
    Alert.alert(
      'Olvidar esta cuenta',
      `Tus próximos envíos a ${routeFriend.name} irán por link de WhatsApp hasta que lo abra.`,
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Olvidar', style: 'destructive', onPress: () => { void decideClaimed(false); } },
      ],
    );
  };
  // The escrow must be told exactly which token it holds. A SEND must not be:
  // leaving bscTokenType unset for cUSD+ is what keeps it a dollar-value send,
  // where the server picks the funding leg (vault shares vs wallet USDT).
  // CONFIO has no such choice — it is always the BEP-20, amount = token count.
  const bscEscrowToken: 'CUSD_PLUS' | 'CONFIO' | undefined =
    tokenType === 'cusd_plus' ? 'CUSD_PLUS'
    : tokenType === 'confio' ? 'CONFIO'
    : undefined;
  const bscTokenType = tokenType === 'confio' ? 'CONFIO' as const : undefined;

  const [amount, setAmount] = useState('');
  // `amount` is what the user typed, with their country's decimal mark
  // ("12,5" in VE). Everything that computes or leaves the screen uses the
  // parsed value / canonical "12.5" string (utils/numberLocale).
  const amountValue = (() => { const v = parseAmountInput(amount); return Number.isFinite(v) ? v : 0; })();
  const amountCanonical = normalizeAmountInput(amount) ?? '';
  const [showError, setShowError] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [isProcessing, setIsProcessing] = useState(false);
  const navLock = React.useRef(false);

  // Balance snapshot + background refresh. The BSC dollar reads the savings
  // portfolio (vault position + raw wallet USDT — the server picks which
  // moves); Algorand tokens keep the accountBalance query.
  const savingsPortfolio = useSavingsPortfolio();
  const [balanceSnapshot, setBalanceSnapshot] = useState<string | null>(null);
  const [balanceLoading, setBalanceLoading] = useState<boolean>(false);

  // CONFIO-BSC balance via its OWN query (cusdPlusSummary.confioBalance is
  // newer than the shared money queries — bundling it into one of those would
  // invalidate the whole query against a server that doesn't serve it yet).
  // Same isolation as SendUsdtScreen. Any failure → 0, never a broken screen.
  const [confioBalance, setConfioBalance] = useState(0);
  const [confioLoading, setConfioLoading] = useState(tokenType === 'confio');
  useEffect(() => {
    if (tokenType !== 'confio') return;
    let alive = true;
    setConfioLoading(true);
    (async () => {
      try {
        const { gql } = await import('@apollo/client');
        const { data } = await apolloClient.query({
          query: gql`
            query ConfioBscBalance {
              cusdPlusSummary {
                confioBalance
              }
            }
          `,
          fetchPolicy: 'network-only',
        });
        if (alive) setConfioBalance(data?.cusdPlusSummary?.confioBalance ?? 0);
      } catch {
        // Older server: field not deployed yet — show 0, never break.
      } finally {
        if (alive) setConfioLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [tokenType]);

  useEffect(() => {
    if (isBscToken) return;
    let mounted = true;
    const tok = tokenType.toUpperCase();
    try {
      const cached = apolloClient.readQuery<{ accountBalance: string }>({
        query: GET_ACCOUNT_BALANCE,
        variables: { tokenType: tok }
      });
      if (cached?.accountBalance && mounted) setBalanceSnapshot(cached.accountBalance);
    } catch { }
    setBalanceLoading(true);
    apolloClient.query<{ accountBalance: string }>({
      query: GET_ACCOUNT_BALANCE,
      variables: { tokenType: tok },
      fetchPolicy: 'network-only'
    }).then(res => {
      if (!mounted) return;
      setBalanceSnapshot(res.data?.accountBalance ?? null);
    }).catch(() => { }).finally(() => mounted && setBalanceLoading(false));
    return () => { mounted = false; };
  }, [tokenType]);
  // Readiness must follow the BALANCE SOURCE, not one hardcoded query:
  // cusd_plus reads the savings portfolio and deliberately never fills
  // balanceSnapshot, so gating the button on that snapshot left it stuck on
  // "Cargando saldo…" forever.
  const balanceReady = tokenType === 'cusd_plus'
    ? !savingsPortfolio.loading
    : tokenType === 'confio'
    ? !confioLoading
    : balanceSnapshot != null;
  const availableBalance = React.useMemo(() => {
    if (tokenType === 'cusd_plus') {
      return (
        savingsPortfolio.savings.balanceUsd
        + savingsPortfolio.cusdBalanceUsd
      );
    }
    if (tokenType === 'confio') return confioBalance;
    return parseFloat(balanceSnapshot || '0');
  }, [tokenType, balanceSnapshot, confioBalance,
      savingsPortfolio.savings.balanceUsd, savingsPortfolio.cusdBalanceUsd]);

  // Prevent overstatement: floor display to 2 decimals
  const floorToDecimals = React.useCallback((value: number, decimals: number) => {
    if (!isFinite(value)) return 0;
    const m = Math.pow(10, decimals);
    return Math.floor(value * m) / m;
  }, []);

  const formatFixedFloor = React.useCallback((value: number, decimals = 2) => {
    const floored = floorToDecimals(value, decimals);
    return formatDecimal(floored, { decimals });
  }, [floorToDecimals]);

  // Mutations are now handled in TransactionProcessingScreen

  // Quick chips are canonical ("10.00"): show them with the user's mark.
  const handleQuickAmount = (val: string) => setAmount(toAmountInput(Number(val), 6));

  const handleSend = async () => {

    // Prevent double-clicks/rapid button presses
    if (isProcessing || navLock.current) {
      return;
    }

    if (resolving) return;
    if (resolutionError) {
      setErrorMessage('No pudimos revisar este contacto. Revisa tu conexión e inténtalo de nuevo.');
      setShowError(true);
      setResolveAttempt((n) => n + 1);
      return;
    }
    if (receivesByQrOnly) {
      setErrorMessage(LINK_SEND_ERRORS.recipient_receives_by_qr_only.replace('Tu cuenta', 'Esta cuenta')
        + ' Pídele su código de Cobrar para pagarle.');
      setShowError(true);
      return;
    }
    if (isLinkSend && tokenType !== 'cusd_plus') {
      setErrorMessage(LINK_SEND_ERRORS.link_token_not_supported);
      setShowError(true);
      return;
    }
    if (isLinkSend && amountValue > LINK_MAX_USD) {
      setErrorMessage(LINK_SEND_ERRORS.link_amount_over_limit);
      setShowError(true);
      return;
    }

    if (!amount || amountValue < config.minSend) {
      setErrorMessage(`El mínimo para enviar es ${config.minSend} ${config.name}`);
      setShowError(true);
      return;
    }

    const hasDirectConfioRecipientId = friend.isOnConfio && Boolean(friend.userId || friend.id);
    if (!hasDirectConfioRecipientId && !isVerifiedInternationalRecipientPhone(friendInternationalPhone)) {
      setErrorMessage('Este contacto no tiene un número internacional válido. Guárdalo con + y el código de país, sincroniza tus contactos e inténtalo de nuevo.');
      setShowError(true);
      return;
    }

    // Lock before awaiting the alert. Otherwise rapid taps can queue multiple
    // confirmations and start the same send flow more than once.
    navLock.current = true;
    try {
      if (!(await confirmInferredRecipient())) {
        navLock.current = false;
        return;
      }
    } catch {
      navLock.current = false;
      setErrorMessage('No pudimos confirmar el destinatario. Inténtalo de nuevo.');
      setShowError(true);
      return;
    }

    setIsProcessing(true);

    try {

      // For invites, prepare up front and use the invitation_id as the stable
      // retry key. That keeps repeated taps/navigation retries aligned with the
      // server-side idempotency guard.
      let invitePrepared: any | null = null;
      let idempotencyKey: string;
      const isBscInvite = isBscToken && friend.isOnConfio === false;
      if (isBscInvite) {
        // BSC invites prepare inside the processing screen — unlike the
        // Algorand rail there is nothing to sign until the escrow batch comes
        // back, and the server's own invite id is the retry key. Fall through
        // with a local key; the processing screen overwrites it with the
        // inviteId once prepare answers.
        idempotencyKey = `bscinvite_${friendInternationalPhone}_${amountCanonical.replace('.', '')}_${config.name}`;
      } else if (friend.isOnConfio === false && friend.phone) {
        const invitePhone = friend.normalizedPhones?.find(phone => phone.startsWith('+')) || friend.phone;
        const prep = await inviteSendService.prepareInvite(
          invitePhone,
          undefined,
          amountValue,
          (tokenType.toUpperCase() === 'CUSD' ? 'CUSD' : 'CONFIO'),
          '',
        );
        if (!prep.success || !prep.prepared) {
          throw new Error(prep.error || 'No se pudo preparar la invitación');
        }
        invitePrepared = prep.prepared;
        idempotencyKey = prep.prepared.invitationId;
      } else {
        const recipientIdentifier = friend.userId || friend.id || 'unknown';
        const timestamp = Date.now();
        const amountStr = amountCanonical.replace('.', '');
        idempotencyKey = `send_${recipientIdentifier}_${amountStr}_${config.name}_${timestamp}`;
      }

      // Navigate to processing screen with transaction data
      (navigation as any).replace('TransactionProcessing', {
        transactionData: {
          type: 'sent',
          // A BSC send and a BSC invite are different batches against
          // different contracts, so they are separate flags — never infer one
          // from the other.
          bscSend: isBscToken && !isBscInvite,
          bscInvite: isBscInvite,
          bscTokenType,
          bscInviteToken: isBscInvite ? bscEscrowToken : undefined,
          // A first send to a contact (resolve said NONE): escrow under a
          // one-time key and hand the link over WhatsApp (linkSend.ts).
          linkSend: isBscInvite && isLinkSend,
          // Paid through a pre-phone-less account: after the send, the
          // sender's choice is saved so later sends keep going direct.
          recipientSource,
          amount: amountCanonical,
          currency: config.name,
          recipient: friend.name,
          recipientPhone: friendInternationalPhone,
          recipientUserId: friend.userId || friend.id, // Pass user ID if available
          action: 'Enviando',
          isOnConfio: friend.isOnConfio,
          // recipientAddress removed - server will determine this
          memo: '', // Empty memo - user can add notes in a future feature
          idempotencyKey: idempotencyKey,
          preparedInvite: invitePrepared,
          senderName: userProfile?.firstName ? `${userProfile.firstName} ${userProfile.lastName || ''}`.trim() : (userProfile?.username || 'Usuario'),
          sender: userProfile?.firstName || 'Usuario',
          recipientStatusTier: (friend as any).statusTier || null,
          recipientIsReferralVerified: (friend as any).isReferralVerified || false,
        }
      });
    } catch (error) {
      const message = error instanceof Error && error.message ? error.message : 'Error al procesar la transacción. Inténtalo de nuevo.';
      setErrorMessage(message);
      setShowError(true);
    } finally {
      setTimeout(() => {
        setIsProcessing(false);
        navLock.current = false;
      }, 600);
    }
  };

  return (
    <View style={styles.container}>
      <ScrollView style={styles.content} contentContainerStyle={styles.contentContainer}>
        {/* Header — instrument brand field (emerald cUSD / violet CONFIO):
            gradient + coin ring, padding on headerInner (Yoga insets
            absolute children by parent padding). */}
        <SafeAreaView edges={['top']} style={{ backgroundColor: config.color }}>
          <View style={styles.header}>
            <Svg style={StyleSheet.absoluteFill}>
              <Defs>
                <SvgLinearGradient id={`sendField-${tokenType}`} x1="0" y1="0" x2="0" y2="1">
                  <Stop offset="0" stopColor={config.color} />
                  <Stop offset="1" stopColor={config.colorDark} />
                </SvgLinearGradient>
              </Defs>
              <Rect width="100%" height="100%" fill={`url(#sendField-${tokenType})`} />
              <Circle cx="105%" cy="24%" r="90" stroke={colors.white} strokeWidth="22" strokeOpacity="0.10" fill="none" />
            </Svg>
            <View style={styles.headerInner}>
              <View style={styles.headerContent}>
                <TouchableOpacity onPress={() => navigation.goBack()} style={styles.backButton} accessibilityRole="button" accessibilityLabel="Volver">
                  <Icon name="arrow-left" size={24} color={colors.white} />
                </TouchableOpacity>
                <Text style={styles.headerTitle}>Enviar</Text>
                <View style={styles.placeholder} />
              </View>
              <View style={styles.headerInfo}>
                <View style={styles.friendAvatarContainer}>
                  <Text style={[styles.friendAvatarText, { color: config.color }]}>{friend.avatar}</Text>
                </View>
                <Text style={styles.headerSubtitle}>{friend.name}</Text>
                {friend.isOnConfio && (confioProfileName || confioUsername) && (
                  <Text style={styles.headerIdentity}>
                    Cuenta Confío: {confioProfileName || `@${confioUsername}`}
                    {confioProfileName && confioUsername ? ` · @${confioUsername}` : ''}
                  </Text>
                )}
                {friend.phone && friend.phone !== friend.name && friend.phone.trim() !== '' && (
                  <Text style={styles.headerPhone}>{formatRecipientPhoneForDisplay(friend.phone)}</Text>
                )}
              </View>
            </View>
          </View>
        </SafeAreaView>

        {/* Available Balance */}
        <View style={styles.balanceCard}>
          <Text style={styles.balanceLabel}>Saldo disponible</Text>
          {balanceLoading ? (
            <ActivityIndicator size="small" color={config.color} style={{ marginVertical: 8 }} />
          ) : (
            <Text style={styles.balanceAmount}>
              {formatFixedFloor(availableBalance, 2)} {config.name}
            </Text>
          )}
          <Text style={styles.balanceMin}>Mínimo para enviar: {config.minSend} {config.name}</Text>
        </View>

        {/* Send Form */}
        <View style={styles.formCard}>
          {/* Amount Input */}
          <View style={styles.inputContainer}>
            <Text style={styles.inputLabel}>Cantidad a enviar</Text>
            <View style={styles.amountContainer}>
              <TextInput
                style={[styles.amountField, { flex: 1 }]}
                value={amount}
                onChangeText={(text) => setAmount((prev) => sanitizeAmountInput(text, 6, undefined, prev))}
                placeholder="0.00"
                keyboardType="numeric"
              />
              <View style={styles.currencyBadge}>
                <Image source={config.logo} style={styles.currencyBadgeLogo} />
                <Text style={styles.currencyBadgeText}>{config.name}</Text>
              </View>
            </View>
            <View style={styles.quickAmounts}>
              {config.quickAmounts.map((val) => (
                <TouchableOpacity
                  key={val}
                  onPress={() => handleQuickAmount(val)}
                  style={[styles.quickAmountButton, { backgroundColor: config.chipBg }]}
                  accessibilityRole="button"
                  accessibilityLabel={`Enviar ${val} ${config.name}`}
                >
                  {/* $ prefix only for the dollar token — CONFIO isn't dollars */}
                  <Text style={[styles.quickAmountText, { color: config.chipText }]}>
                    {tokenType === 'cusd' ? `$${val}` : val}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          </View>

          {/* Fee Breakdown */}
          <View style={styles.feeBreakdown}>
            <View style={styles.feeRow}>
              <Text style={styles.feeLabel}>Comisión de red</Text>
              <View style={{ flexDirection: 'row', alignItems: 'center' }}>
                <Text style={styles.feeValueFree}>Gratis</Text>
                <Text style={styles.feeValueNote}>• Cubierto por Confío</Text>
              </View>
            </View>
            <View style={styles.feeRow}>
              <Text style={styles.feeLabel}>Tiempo estimado</Text>
              <View style={styles.timeContainer}>
                <Icon name="clock" size={12} color={config.color} style={styles.timeIcon} />
                <Text style={styles.timeText}>3-5 segundos</Text>
              </View>
            </View>
            <View style={styles.feeDivider} />
            <View style={styles.feeRow}>
              <Text style={styles.feeTotalLabel}>Total a enviar</Text>
              <Text style={styles.feeTotalValue}>
                {formatNumber(amountValue)} {config.name}
              </Text>
            </View>
          </View>

          {resolution?.kind === 'CLAIMED' && resolution.user ? (
            <View style={styles.claimedCard}>
              <FioScene scene="wait" size={68} />
              <Text style={styles.claimedText}>
                {routeFriend.name} abrió tu link como {resolution.user.displayName} (@{resolution.user.username}).
                ¿Es esta persona?
              </Text>
              <IdentityStatusLine verified={Boolean(resolution.user.identityVerified)} />
              <Text style={styles.claimedHint}>Si dices que sí, tus próximos envíos le llegan directo y sin límite de link.</Text>
              <View style={styles.claimedButtons}>
                <TouchableOpacity style={styles.claimedNo} disabled={recipientBusy}
                  onPress={() => { void decideClaimed(false); }} accessibilityRole="button">
                  <Text style={styles.claimedNoText}>No es</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.claimedYes} disabled={recipientBusy}
                  onPress={() => { void decideClaimed(true); }} accessibilityRole="button">
                  <Text style={styles.claimedYesText}>Sí, es esta persona</Text>
                </TouchableOpacity>
              </View>
            </View>
          ) : null}

          {(resolution?.kind === 'SAVED' || resolution?.kind === 'LEGACY') ? (
            <TouchableOpacity onPress={forgetAccount} disabled={recipientBusy} accessibilityRole="button"
              style={{ alignSelf: 'flex-start', marginBottom: 12 }}>
              <Text style={styles.forgetText}>¿No es esta persona? Olvidar esta cuenta</Text>
            </TouchableOpacity>
          ) : null}

          {isLinkSend ? (
            <View style={styles.linkNotice}>
              <Icon name="link" size={14} color={colors.text.secondary} style={{ marginTop: 2 }} />
              <Text style={styles.linkNoticeText}>
                Primera vez: te abrimos WhatsApp con un link para que {friend.name} lo reciba en Confío.
                Máximo US${LINK_MAX_USD} esta vez. Si no lo abre en 7 días, vuelve a tu saldo.
              </Text>
            </View>
          ) : null}

          <Button
            title={resolving ? 'Revisando contacto…' :
              !balanceReady ? 'Cargando saldo…' :
              amountValue > availableBalance ? 'Saldo insuficiente' :
                isLinkSend ? 'Enviar por WhatsApp' : `Enviar a ${friend.name}`}
            onPress={handleSend}
            loading={isProcessing}
            disabled={resolving || !balanceReady || !amount || amountValue < config.minSend || amountValue > availableBalance}
            accessibilityLabel={`Enviar ${amount || ''} a ${friend.name}`}
            style={{ backgroundColor: config.color }}
          />

          {showError && <FioScene scene="failed" size={56} />}
          {showError && (
            <InlineBanner
              message={errorMessage}
              variant="error"
              onDismiss={() => setShowError(false)}
              style={{ marginTop: 16, marginBottom: 0 }}
            />
          )}
        </View>

        {/* Supportive footnote — the mission line, no fee marketing */}
        <Text style={styles.supportFootnote}>{supportCopy.transferLine}</Text>
      </ScrollView>
    </View>
  );
};

const styles = StyleSheet.create({
  linkNotice: {
    flexDirection: 'row', gap: 8, padding: 12, marginBottom: 12, borderRadius: 12,
    backgroundColor: colors.neutral,
  },
  linkNoticeText: { flex: 1, fontSize: 13, lineHeight: 18, color: colors.text.secondary },
  claimedCard: { padding: 14, gap: 8, marginBottom: 12, borderRadius: 12, borderWidth: 1, borderColor: colors.primaryLight },
  claimedText: { fontSize: 14, lineHeight: 20, color: colors.text.primary, fontWeight: '600' },
  claimedHint: { fontSize: 12, lineHeight: 17, color: colors.text.secondary },
  claimedButtons: { flexDirection: 'row', gap: 8, marginTop: 4 },
  claimedNo: { flex: 1, paddingVertical: 10, borderRadius: 20, alignItems: 'center', backgroundColor: colors.neutralDark },
  claimedNoText: { fontSize: 14, fontWeight: '600', color: colors.text.primary },
  claimedYes: { flex: 2, paddingVertical: 10, borderRadius: 20, alignItems: 'center', backgroundColor: colors.primaryDark },
  claimedYesText: { fontSize: 14, fontWeight: '700', color: colors.white },
  forgetText: { fontSize: 13, color: colors.text.secondary, textDecorationLine: 'underline' },
  container: {
    flex: 1,
    backgroundColor: colors.background,
  },
  content: {
    flex: 1,
  },
  contentContainer: {
    flexGrow: 1,
    paddingBottom: 32,
  },
  header: {
    overflow: 'hidden',
    marginBottom: 16,
  },
  headerInner: {
    paddingTop: 8,
    paddingBottom: 32,
    paddingHorizontal: 16,
  },
  headerContent: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 24,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: colors.white,
  },
  placeholder: {
    width: 40,
  },
  headerInfo: {
    alignItems: 'center',
  },
  friendAvatarContainer: {
    width: 64,
    height: 64,
    borderRadius: 32,
    backgroundColor: colors.white,
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 16,
  },
  friendAvatarText: {
    fontSize: 24,
    fontWeight: 'bold',
    color: colors.primary,
  },
  headerSubtitle: {
    fontSize: 20,
    fontWeight: 'bold',
    color: colors.white,
    marginBottom: 8,
  },
  headerPhone: {
    fontSize: 14,
    color: colors.white,
    opacity: 0.8,
  },
  headerIdentity: {
    fontSize: 14,
    color: colors.white,
    opacity: 0.95,
    marginBottom: 4,
  },
  balanceCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 16,
    marginHorizontal: 16,
    marginBottom: 16,
    borderWidth: 1,
    borderColor: colors.border,
  },
  balanceLabel: {
    flex: 1,
    fontSize: 16,
    fontWeight: '500',
    color: colors.text.primary,
  },
  balanceAmount: {
    fontSize: 20,
    fontWeight: 'bold',
    color: colors.text.primary,
  },
  balanceMin: {
    fontSize: 14,
    color: colors.text.secondary,
  },
  formCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 24,
    marginHorizontal: 16,
    marginBottom: 16,
    borderWidth: 1,
    borderColor: colors.border,
  },
  inputContainer: {
    marginBottom: 24,
  },
  inputLabel: {
    fontSize: 14,
    fontWeight: '500',
    color: colors.text.primary,
    marginBottom: 8,
  },
  amountContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.neutral,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 16,
    paddingHorizontal: 16,
    paddingVertical: 12,
    marginBottom: 8,
  },
  amountField: {
    fontSize: 24,
    fontWeight: 'bold',
    color: colors.text.primary,
    backgroundColor: 'transparent',
    borderWidth: 0,
  },
  currencyBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    marginLeft: 8,
  },
  currencyBadgeLogo: {
    width: 32,
    height: 32,
    resizeMode: 'contain',
    marginRight: 6,
  },
  currencyBadgeText: {
    fontSize: 18,
    fontWeight: '600',
    color: colors.text.primary,
  },
  supportFootnote: {
    fontSize: 12,
    color: colors.text.secondary,
    textAlign: 'center',
    lineHeight: 18,
    marginHorizontal: 32,
    marginBottom: 8,
  },
  quickAmounts: {
    flexDirection: 'row',
    marginTop: 12,
    gap: 8,
  },
  quickAmountButton: {
    paddingHorizontal: 14,
    paddingVertical: 6,
    borderRadius: 16,
  },
  quickAmountText: {
    fontSize: 13,
    fontWeight: '600',
  },
  feeBreakdown: {
    marginBottom: 24,
  },
  feeRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  feeLabel: {
    fontSize: 14,
    color: colors.text.secondary,
  },
  feeValueFree: {
    fontSize: 14,
    fontWeight: '500',
    color: colors.primaryDark,
  },
  feeValueNote: {
    fontSize: 12,
    color: colors.text.secondary,
  },
  timeContainer: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  timeIcon: {
    marginRight: 4,
  },
  timeText: {
    fontSize: 14,
    fontWeight: '500',
    color: colors.text.primary,
  },
  feeDivider: {
    height: 1,
    backgroundColor: colors.border,
    marginVertical: 12,
  },
  feeTotalLabel: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.primary,
  },
  feeTotalValue: {
    fontSize: 15,
    fontWeight: '700',
    color: colors.text.primary,
  },
}); 
