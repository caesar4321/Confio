import { dateLocale } from '../i18n/dates';
import { reportGuideTap, useGuideAnchor } from '../assistant/guidePointer';
import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  Pressable,
  Platform,
  Alert,
  ScrollView,
  Image,
  RefreshControl,
  Animated,
  Vibration,
  AppState,
  AppStateStatus,
} from 'react-native';
import { Text } from '../components/common/AppText';
import ConvertModal from '../components/ConvertModal';
import { AuthService } from '../services/authService';
import { useNavigation, useFocusEffect, useIsFocused, useRoute } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useAuth, useAuthReady } from '../contexts/AuthContext';
import { useHeader } from '../contexts/HeaderContext';
import cUSDLogo from '../assets/png/cUSD.png';
import cUSDPlusLogo from '../assets/png/cUSDPlus.png';
import CONFIOLogo from '../assets/png/CONFIO.png';
import Icon from 'react-native-vector-icons/Feather';
import Svg, { Defs, Stop, LinearGradient as SvgLinearGradient, Rect, Circle } from 'react-native-svg';
import InvestMark from '../components/svg/InvestMark';
import { useRememberExitTokens } from '../hooks/useRememberExitTokens';
import { useInvestmentsSummary } from '../hooks/useInvestmentsSummary';
import { colors } from '../config/theme';
import { BrandFieldBackground } from '../components/common/BrandFieldBackground';
import InviteClaimBanner from '../components/InviteClaimBanner';
import { HomeStatsSection } from '../components/HomeStatsSection';
import * as Keychain from 'react-native-keychain';
import { RootStackParamList, MainStackParamList } from '../types/navigation';
import { ProfileMenu } from '../components/ProfileMenu';
import { useAccount } from '../contexts/AccountContext';
import { useAtomicAccountSwitch } from '../hooks/useAtomicAccountSwitch';
import { usePendingNotificationSwitch } from '../hooks/usePendingNotificationSwitch';
import { AccountSwitchOverlay } from '../components/AccountSwitchOverlay';
import { WalletCardSkeleton } from '../components/SkeletonLoader';
import { useQuery, useMutation } from '@apollo/client';
import {
  GET_PRESALE_STATUS,
  GET_MY_BALANCES,
  GET_MY_CONFIO_BREAKDOWN,
  GET_ACTIVE_PRESALE,
  GET_ALL_PRESALE_PHASES,
  CHECK_REFERRAL_STATUS,
  GET_ACTIVE_HUMANITARIAN_CAMPAIGNS,
  GET_MY_BILLING_SUMMARY,
} from '../apollo/queries';
import { REFRESH_ACCOUNT_BALANCE, SET_REFERRER } from '../apollo/mutations';
import { HumanitarianHomeBanner } from '../components/HumanitarianHomeBanner';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { useCurrency } from '../hooks/useCurrency';
import { useExchangeRate } from '../hooks/useExchangeRate';
import { inviteSendService } from '../services/inviteSendService';
import { GET_PENDING_PAYROLL_ITEMS } from '../apollo/queries';
import { LoadingOverlay } from '../components/LoadingOverlay';
import { ReferralInputModal } from '../components/ReferralInputModal';
import { ReferralSuccessModal } from '../components/ReferralSuccessModal';
import { useModalTurn, useSpinnerLimit } from '../setup/modalTurns';
import AutoSwapModal from '../components/AutoSwapModal';
import { useAutoSwap } from '../hooks/useAutoSwap';
import { useBnbAutoConvert } from '../hooks/useBnbAutoConvert';
import { useSavingsResume } from '../hooks/useSavingsResume';
import { deepLinkHandler } from '../utils/deepLinkHandler';
import {
  consumeDeferredReferral,
  formatDeferredReferralError,
} from '../utils/deferredReferralRegistration';
import { describeTypes, logBreadcrumb, recordCrashError } from '../services/crashLog';
import { PendingIncomingCard, usePendingIncoming } from '../components/PendingIncomingCard';
import { usePolygonReturn } from '../hooks/usePolygonReturn';
import { HeroMonthSlot } from '../components/HeroMonthLine';
import { useMonthHeroLine } from '../hooks/useMonthHeroLine';
import { AnalyticsService } from '../services/analyticsService';
import { logDoorShown } from '../services/paidOffers';
import CuentaInteligenteMark from '../components/svg/CuentaInteligenteMark';
import { useSmartAccountEntry } from '../hooks/useSmartAccountEntry';
import { formatUsdAmount } from '../utils/numberLocale';
import { formatDecimal } from '../utils/numberLocale';
import { formatMinorMoney } from '../utils/currencies';
import { useNumberLocale } from '../contexts/NumberLocaleProvider';
import { BALANCE_VISIBILITY_KEY, loadSavedBalanceVisibility, PREFERENCES_KEYCHAIN_SERVICE } from '../utils/balanceVisibility';
import { useHomeMoneyStore, type HomeAccount, type HomeMoney } from '../home/homeMoneyStore';
import { isSwitcherAccount, smartSwitcherLabel } from '../utils/smartAccounts';
import { buildHomeMoney, type HomeMoneyInput } from '../home/buildHomeMoney';
import { useStableHeroMonth } from '../home/useStableHeroMonth';
import { logHomeNav } from '../services/homeNavAnalytics';
const INVITE_TS_SERVICE = 'com.confio.preferences.invite';
const INVITE_TS_KEY = 'invite_banner_last_ts';


interface Account {
  id: string;
  name: string;
  type: 'personal' | 'business';
  phone?: string;
  category?: string;
  avatar: string;
  isEmployee?: boolean;
  employeeRole?: 'cashier' | 'manager' | 'admin';
  employeePermissions?: {
    acceptPayments: boolean;
    viewTransactions: boolean;
    viewBalance: boolean;
    sendFunds: boolean;
    manageEmployees: boolean;
    viewBusinessAddress: boolean;
    viewAnalytics: boolean;
    manageP2p?: boolean;
  };
}

type HomeScreenNavigationProp = NativeStackNavigationProp<MainStackParamList>;

interface QuickAction {
  id: string;
  label: string;
  icon: string;
  color: string;
  route: () => void;
}

// `embedded`: mounted inside the conversation home, drawing only its dialogs
// (docs/designs/ai-assistant-first-redesign.md 7.4). Same balances, same
// background work; the figures are published for the home's header and menu,
// which is where the person's money is shown.
export const HomeScreen = ({ embedded = false }: { embedded?: boolean } = {}) => {
  const sendAnchor = useGuideAnchor('home_send');
  const receiveAnchor = useGuideAnchor('home_receive');
  // Re-render when the user's country (number format) resolves after mount.
  useNumberLocale();
  const navigation = useNavigation<HomeScreenNavigationProp>();
  const route = useRoute<any>();
  const { setCurrentAccountAvatar, profileMenu } = useHeader();
  const { signOut, userProfile, isAuthenticated, profileData } = useAuth() as any;
  const isAuthReady = useAuthReady();
  const { currency, formatAmount, exchangeRate } = useCurrency();
  const { rate: marketRate, loading: rateLoading } = useExchangeRate(currency.code, 'USD');
  const [algorandAddress, setAlgorandAddress] = React.useState<string>('');
  // Start in USD; a local display requires both user preference and a valid rate.
  const [preferLocalCurrency, setShowLocalCurrency] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [statsRefreshNonce, setStatsRefreshNonce] = useState(0);
  const [showBalance, setShowBalance] = useState(true);
  // Invite receipt banner removed; self-claim card state
  const [showInviteClaimCard, setShowInviteClaimCard] = useState(false);
  const [claimingInvite, setClaimingInvite] = useState(false);
  const [claimInviteMessage, setClaimInviteMessage] = useState<string | null>(null);
  const [claimInviteError, setClaimInviteError] = useState<string | null>(null);
  const [inviteReceiptId, setInviteReceiptId] = useState<string | undefined>(undefined);
  const autoClaimedInviteIds = useRef<Set<string>>(new Set());

  const [showReferralInput, setShowReferralInput] = useState(false);


  // New UX State
  // const [showConvertModal, setShowConvertModal] = useState(false); // Removed for auto-swap

  const fadeAnim = useRef(new Animated.Value(0)).current;
  const scaleAnim = useRef(new Animated.Value(1)).current; // Start at 1 to avoid scale-induced layout shift
  const balanceAnim = useRef(new Animated.Value(0)).current;
  const entranceAnimRef = useRef<Animated.CompositeAnimation | null>(null);
  const balanceTransitionRef = useRef<Animated.CompositeAnimation | null>(null);
  const fadeTranslateY20 = useMemo(
    () =>
      fadeAnim.interpolate({
        inputRange: [0, 1],
        outputRange: [20, 0],
      }),
    [fadeAnim]
  );
  const fadeTranslateY30 = useMemo(
    () =>
      fadeAnim.interpolate({
        inputRange: [0, 1],
        outputRange: [30, 0],
      }),
    [fadeAnim]
  );
  const fadeTranslateY40 = useMemo(
    () =>
      fadeAnim.interpolate({
        inputRange: [0, 1],
        outputRange: [40, 0],
      }),
    [fadeAnim]
  );

  // Use account context
  const {
    activeAccount,
    accounts,
    refreshAccounts,
    isLoading: accountLoading,
  } = useAccount();

  // Use atomic account switching
  const {
    switchAccount: atomicSwitchAccount,
    state: switchState,
    isAccountSwitchInProgress
  } = useAtomicAccountSwitch();

  // Fetch all balances in a single call to avoid flicker.
  // Skip until auth is fully ready (JWT refreshed + synced to correct account context)
  // to prevent fetching with a stale/wrong-context token.
  const { data: myBalancesData, loading: myBalancesLoading, error: myBalancesError, refetch: refetchMyBalances } = useQuery(GET_MY_BALANCES, {
    fetchPolicy: 'network-only',
    nextFetchPolicy: 'network-only',
    notifyOnNetworkStatusChange: true,
    skip: !isAuthReady,
  });
  // $CONFIO by unlock event. Isolated from GET_MY_BALANCES on purpose: that
  // query feeds every row on this screen and must not fail over a field an
  // older server doesn't know.
  const { data: confioBreakdownData } = useQuery(GET_MY_CONFIO_BREAKDOWN, {
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'all',
    skip: !isAuthReady,
  });
  const [refreshAccountBalance] = useMutation(REFRESH_ACCOUNT_BALANCE);
  // Ahorros e Inversiones portfolio total for the wallet-row entry (stubbed
  // until the cUSD+/stocks backend lands; single wiring point in the hook).
  const savingsPortfolio = useSavingsPortfolio();
  // Stocks + Bitcoin + gold: one row, one term in the total.
  const investments = useInvestmentsSummary();
  // The Emergency Exit remembers every token seen held here (covers stocks
  // listed after this build).
  useRememberExitTokens();
  // Cuenta inteligente (docs/designs/cuenta-inteligente-spec.md 8.1): always
  // shown to personal, non-employee viewers, and always a real screen: a
  // subscriber's row shows the account's balance and opens the account; a
  // named beneficiary gets their invitation or claim; everyone else gets the
  // real offer, where the server says whether they may sign. Never the old
  // waitlist probe and never gated on a server flag (founder, 2026-11-21).
  const smartAccountRow = activeAccount?.type === 'personal' && !activeAccount?.isEmployee;
  const smartEntry = useSmartAccountEntry(smartAccountRow);
  useEffect(() => {
    if (smartAccountRow) {
      logDoorShown('smart_account', 'billeteras');
    }
  }, [smartAccountRow]);
  // Reached through a ref so focus/pull-to-refresh can refresh the BSC
  // dollar row without either callback taking a dependency on it. Null
  // until auth is ready — refetch would bypass the hook's own gate.
  const refetchSavingsPortfolioRef = useRef<(() => Promise<unknown>) | null>(null);
  refetchSavingsPortfolioRef.current = isAuthReady ? savingsPortfolio.refetch : null;
  const [checkReferralStatus, { data: referralStatusData }] = useMutation(CHECK_REFERRAL_STATUS);
  const [setReferrerMutation] = useMutation(SET_REFERRER);

  // BSC mirror of the auto-swap: sweep mis-deposited BNB → USDT (silent,
  // server-gated; no-op until CUSD_PLUS_BNB_AUTOCONVERT_ENABLED flips on).
  useBnbAutoConvert(isAuthenticated);

  // Same contract for dollars a refund left on the person's address on
  // another network: returned to the balance silently, on mount + foreground.
  usePolygonReturn(isAuthenticated, activeAccount?.id);

  // Finish any cUSD+ mint whose USDT already arrived. Home carries it for the
  // same reason it carries the USDC→cUSD auto-swap: this is where users land,
  // and a deposit shouldn't wait for them to open the savings account.
  // The polled raw-USDT balance is the arrival trigger: mount and
  // re-foreground only fire when the user arrives, so a deposit landing while
  // they were already sitting here used to wait for them to open the savings
  // account before anything swept it.
  const { mintSpinner } = useSavingsResume(
    isAuthenticated,
    savingsPortfolio.usdtBalanceUsd,
  );

  // The mutation alone leaves the balances on screen as they were.
  const refreshConvertedBalance = useCallback(async () => {
    await refreshAccountBalance();
    await refetchMyBalances();
  }, [refreshAccountBalance, refetchMyBalances]);

  // Use the auto-swap hook for both ALGO and USDC detection
  const { swapModalAsset, walletRecoveryRequired, dismissWalletRecovery } = useAutoSwap({
    isAuthenticated,
    myBalancesLoading,
    usdcBalanceStr: (myBalancesData as any)?.myBalances?.usdc || '0',
    algoBalanceStr: (myBalancesData as any)?.myBalances?.algo || '0',
    refreshAccountBalance: refreshConvertedBalance,
    activeAccount
  });

  // Check if presale is globally active / claims unlocked
  const { data: presaleStatusData } = useQuery(GET_PRESALE_STATUS, {
    fetchPolicy: 'cache-and-network',
  });
  const { data: activePresaleData } = useQuery(GET_ACTIVE_PRESALE, {
    fetchPolicy: 'cache-first',
  });
  const { data: allPresalePhasesData } = useQuery(GET_ALL_PRESALE_PHASES, {
    fetchPolicy: 'cache-first',
  });
  const isBusinessAccount = (activeAccount?.type || '').toLowerCase() === 'business';
  const isPersonalAccount = (activeAccount?.type || '').toLowerCase() === 'personal';
  const isEmployeeDelegate = !!activeAccount?.isEmployee;
  // "Tu mes" hero line — owners only (employees never see the month view).
  // Owners only, and only CONFIRMED owners: a personal account is always the
  // user's own; a business one only once its role is known (a fallback
  // account without role data must not count as owner access).
  const isConfirmedOwner = activeAccount?.type === 'personal' || activeAccount?.isEmployee === false;
  const heroMonth = useMonthHeroLine(
    activeAccount?.id,
    Boolean(isConfirmedOwner),
    accountLoading || switchState.isLoading,
  );
  const { data: billingSummaryData, refetch: refetchBillingSummary } = useQuery(GET_MY_BILLING_SUMMARY, {
    skip: !isAuthReady || !isPersonalAccount,
    fetchPolicy: 'cache-and-network',
  });
  useFocusEffect(useCallback(() => {
    if (isAuthReady && isPersonalAccount) refetchBillingSummary().catch(() => undefined);
  }, [isAuthReady, isPersonalAccount, refetchBillingSummary]));
  const { data: pendingPayrollData, refetch: refetchPendingPayroll } = useQuery(GET_PENDING_PAYROLL_ITEMS, {
    skip: !activeAccount,
    fetchPolicy: 'cache-and-network',
  });
  const { data: humanitarianCampaignData } = useQuery(GET_ACTIVE_HUMANITARIAN_CAMPAIGNS, {
    fetchPolicy: 'cache-and-network',
  });
  const pendingPayrollCount = (isBusinessAccount || isPersonalAccount || isEmployeeDelegate)
    ? (pendingPayrollData?.pendingPayrollItems?.length || 0)
    : 0;
  const activeHumanitarianCampaign = humanitarianCampaignData?.activeHumanitarianCampaigns?.[0];
  const isPresaleClaimsUnlocked = presaleStatusData?.isPresaleClaimsUnlocked === true;
  const [presaleDismissed, setPresaleDismissed] = useState(false);
  const showPayrollCard = (isBusinessAccount || isEmployeeDelegate || isPersonalAccount) && pendingPayrollCount > 0;

  const { waiting: pendingIncoming, unresolved: unresolvedIncoming, refresh: refreshPendingIncoming } =
    usePendingIncoming(activeAccount?.id, !!isPersonalAccount);

  // F-005: single promo slot. Only the highest-priority pending item renders on Home,
  // instead of stacking every banner between the balance and the quick actions.
  // Priority: bank money awaiting Confío Face (expires) > user's unclaimed money > payroll needing signatures
  // > unclaimed presale tokens > campaigns.
  const homePromo: 'pendingIncoming' | 'inviteClaim' | 'payroll' | 'presaleClaim' | 'humanitarian' | null =
    // Bank money waiting for Confío Face goes back to the payer in 24h: first.
    pendingIncoming.length > 0 || unresolvedIncoming.length > 0 ? 'pendingIncoming'
      : showInviteClaimCard ? 'inviteClaim'
      : showPayrollCard ? 'payroll'
        : (isPresaleClaimsUnlocked && !presaleDismissed) ? 'presaleClaim'
          : activeHumanitarianCampaign ? 'humanitarian'
            : null;

  // Hunting ReadableNativeArray.getString crash: confirm we reach Home mount,
  // and timestamp it relative to any subsequent crash in Crashlytics.
  useEffect(() => {
    logBreadcrumb('HomeScreen.mount');
    return () => {
      logBreadcrumb('HomeScreen.unmount');
    };
  }, []);

  // Refetch when the active account changes (skip initial mount — useQuery
  // already fetches). EVERY account-scoped query on this screen, not just
  // cUSD: the BSC dollar row, its Confío Dollar / Confío Dollar+ name (a
  // per-USER eligibility flag that still arrives inside this per-account
  // payload) and the payroll card are all read under the JWT's account, so
  // refetching one of the six left the rest showing the account the user
  // just left. Belt to the account-switch machinery's braces — this also
  // covers switch paths that don't go through useAtomicAccountSwitch.
  const prevAccountIdRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    const currentId = activeAccount?.id;
    if (currentId && prevAccountIdRef.current !== undefined && prevAccountIdRef.current !== currentId) {
      refetchMyBalances();
      refetchPendingPayroll();
      refetchSavingsPortfolioRef.current?.().catch(() => {});
    }
    prevAccountIdRef.current = currentId;
  }, [activeAccount?.id, refetchMyBalances, refetchPendingPayroll]);

  // Re-foreground refresh. Home never remounts and never loses focus while
  // the app is backgrounded, so without this the screen shows whatever it
  // read before the phone went in a pocket — including a stale
  // Confío Dollar / Confío Dollar+ name after a server-side eligibility
  // change. The portfolio's 60s poll gets there eventually; a user coming
  // back to the app should not have to wait for it.
  const appStateRef = useRef(AppState.currentState);
  useEffect(() => {
    const sub = AppState.addEventListener('change', (next: AppStateStatus) => {
      if (appStateRef.current.match(/inactive|background/) && next === 'active') {
        refetchMyBalances();
        refetchSavingsPortfolioRef.current?.().catch(() => {});
      }
      appStateRef.current = next;
    });
    return () => sub.remove();
  }, [refetchMyBalances]);

  // Force refresh balances when navigating BACK to this screen (not on initial mount)
  const isMountedRef = useRef(false);
  useFocusEffect(
    useCallback(() => {
      logBreadcrumb(`HomeScreen.focus | firstFocus=${!isMountedRef.current}`);
      if (!isMountedRef.current) {
        // Skip the very first focus — useQuery's network-only already fires on mount
        isMountedRef.current = true;
        return;
      }
      refetchMyBalances();
      refetchPendingPayroll();
      // The BSC dollar row lives in its own query (JWT-scoped, 60s poll).
      // Home never remounts, so without this the slot keeps whatever it
      // read a minute ago while the legacy cUSD row updates instantly —
      // coming back from a deposit/receive, the money looks missing.
      refetchSavingsPortfolioRef.current?.().catch(() => {});
    }, [refetchMyBalances, refetchPendingPayroll])
  );

  // State for deferred referral success modal
  const [showDeferredReferralSuccess, setShowDeferredReferralSuccess] = useState(false);
  // Under another screen iOS shows nothing: the recovery would wait for it.
  const isFocused = useIsFocused();
  const referralSuccessShown = useModalTurn(showDeferredReferralSuccess && isFocused);
  const claimingShown = useModalTurn(useSpinnerLimit(claimingInvite) && isFocused);
  const deferredReferralProcessingRef = useRef(false);
  const deferredReferralCheckPendingRef = useRef(false);

  // Check for deferred referral link and register automatically
  useEffect(() => {
    const checkDeferredReferral = async () => {
      if (!isAuthenticated) return;
      if (deferredReferralProcessingRef.current) {
        deferredReferralCheckPendingRef.current = true;
        return;
      }
      deferredReferralProcessingRef.current = true;
      deferredReferralCheckPendingRef.current = false;

      try {
        // Wait for cold-start URL / Play Install Referrer / IP fallback capture.
        // Without this handshake Home can read Keychain before attribution has
        // finished and never retry, leaving the qualifying deposit orphaned.
        const outcome = await consumeDeferredReferral({
          init: () => deepLinkHandler.init(),
          getDeferredLink: () => deepLinkHandler.getDeferredLink(),
          clearDeferredLink: link => deepLinkHandler.clearDeferredLink(link),
          setReferrer: variables => setReferrerMutation({ variables }),
          alert: (title, message) => Alert.alert(title, message, [{ text: 'Entendido' }]),
        });

        if (outcome === 'success') {
            // Refetch balances to show the locked reward
            refetchMyBalances();
            checkReferralStatus();
            // Show success modal
            setShowDeferredReferralSuccess(true);
        }
      } catch (err: any) {
        // Try to extract a meaningful error message
        const errorMessage = err?.graphQLErrors?.[0]?.message || err?.message;
        if (errorMessage) {
          const friendly = String(formatDeferredReferralError(errorMessage) || 'Error desconocido');
          Alert.alert('Error', friendly, [{ text: 'Entendido', onPress: () => { } }]);
        } else {
          Alert.alert('Error', 'Error de conexión. Intenta de nuevo.', [{ text: 'Entendido', onPress: () => { } }]);
        }
      } finally {
        deferredReferralProcessingRef.current = false;
        if (deferredReferralCheckPendingRef.current) {
          deferredReferralCheckPendingRef.current = false;
          void checkDeferredReferral();
        }
      }
    };

    // Cold-start attribution is consumed by the initial check. A listener also
    // covers invite links opened while an authenticated Home screen is already
    // mounted, when the authentication dependency would otherwise not change.
    const unsubscribe = deepLinkHandler.addReferralListener(() => {
      void checkDeferredReferral();
    });
    void checkDeferredReferral();

    return unsubscribe;
  }, [isAuthenticated, setReferrerMutation, refetchMyBalances, checkReferralStatus]);

  // Check referral status on mount to determine if ghost field should show
  useEffect(() => {
    if (isAuthenticated) {
      checkReferralStatus();
    }
  }, [isAuthenticated, checkReferralStatus]);

  // Log any errors and data for debugging


  // Parse balances safely - memoized for performance
  const cUSDBalance = React.useMemo(() =>
    parseFloat(myBalancesData?.myBalances?.cusd || '0'),
    [myBalancesData?.myBalances?.cusd]
  );
  const usdcBalance = React.useMemo(() =>
    parseFloat(myBalancesData?.myBalances?.usdc || '0'),
    [myBalancesData?.myBalances?.usdc]
  );
  const confioLive = React.useMemo(() =>
    parseFloat(myBalancesData?.myBalances?.confio || '0'),
    [myBalancesData?.myBalances?.confio]
  );
  const confioPresaleLocked = React.useMemo(() =>
    parseFloat(myBalancesData?.myBalances?.confioPresaleLocked || '0'),
    [myBalancesData?.myBalances?.confioPresaleLocked]
  );



  const confioPriceUsd = React.useMemo(() => {
    // Preferred: the live BSC curve price (server-cached ~60s). The curve
    // moves with every purchase, unlike the static phase price below.
    const rawCurve = presaleStatusData?.confioCurrentPrice;
    const curvePrice = rawCurve ? parseFloat(rawCurve) : NaN;
    if (Number.isFinite(curvePrice) && curvePrice > 0) {
      return curvePrice;
    }

    const rawActive = activePresaleData?.activePresalePhase?.pricePerToken;
    const activeStatus = (activePresaleData?.activePresalePhase?.status || '').toLowerCase();
    const activePrice = rawActive ? parseFloat(rawActive) : NaN;

    // Only use active presale data if status is valid
    if (
      Number.isFinite(activePrice) &&
      activePrice > 0 &&
      ['active', 'completed', 'paused', 'coming_soon'].includes(activeStatus)
    ) {
      return activePrice;
    }

    const phases = allPresalePhasesData?.allPresalePhases || [];

    if (phases.length) {
      const sorted = [...phases].sort(
        (a, b) => Number(b?.phaseNumber || 0) - Number(a?.phaseNumber || 0),
      );

      const lastPhase = sorted.find((phase) => {
        const status = (phase?.status || '').toLowerCase();
        return ['active', 'completed', 'paused', 'coming_soon'].includes(status);
      });

      if (lastPhase?.pricePerToken) {
        const parsed = parseFloat(lastPhase.pricePerToken);
        if (Number.isFinite(parsed) && parsed > 0) {
          return parsed;
        }
      }
    }
    return 0.2;
  }, [presaleStatusData, activePresaleData, allPresalePhasesData]);

  const confioLocked = React.useMemo(() =>
    parseFloat(myBalancesData?.myBalances?.confioLocked || myBalancesData?.myBalances?.confioPresaleLocked || '0'),
    [myBalancesData?.myBalances?.confioLocked, myBalancesData?.myBalances?.confioPresaleLocked]
  );

  // What the user OWNS: available + presale + earned bonuses. Bonuses still
  // waiting on a deposit are excluded — the home number is my money, and this
  // row used to count CONFIO that had not been earned yet, which also inflated
  // the portfolio headline below.
  //
  // NULL when the breakdown hasn't answered, and there is deliberately NO
  // fallback to confioLive + confioLocked: myBalances.confioLocked still
  // includes the unearned pending rewards on purpose (older builds depend on
  // it), so falling back would silently put ~101K CONFIO of money nobody
  // earned back into this row and into the portfolio headline. An unknown
  // balance renders as "—"; a wrong one gets spent against. Apollo's cache
  // keeps the last good read, so this only shows before the first success.
  const confioTotal = React.useMemo<number | null>(() => {
    const b = confioBreakdownData?.myConfioBreakdown;
    if (!b) return null;
    const num = (v: string | null | undefined) => {
      const parsed = parseFloat(v ?? '0');
      return isFinite(parsed) ? parsed : 0;
    };
    return num(b.available) + num(b.presaleLocked) + num(b.earnedBonuses);
  }, [confioBreakdownData]);

  // Unknown contributes nothing to the portfolio total. Understating is the
  // safe direction: it can't make someone think they have money they don't.
  const confioUsdValue = React.useMemo(() => (confioTotal ?? 0) * confioPriceUsd, [confioTotal, confioPriceUsd]);



  // Display helpers to avoid overstating balances (flooring instead of rounding)
  const floorToDecimals = React.useCallback((value: number, decimals: number) => {
    if (!isFinite(value)) return 0;
    const m = Math.pow(10, decimals);
    return Math.floor(value * m) / m;
  }, []);

  const formatFixedFloor = React.useCallback((value: number, decimals = 2) => {
    const floored = floorToDecimals(value, decimals);
    // Use toLocaleString for grouping but preserve exact decimals
    return formatDecimal(floored, { decimals });
  }, [floorToDecimals]);

  // Calculate portfolio value including CONFIO marked to current presale
  // price plus the cUSD+ savings position AND raw wallet USDT (Mercado Pago
  // model: the spendable AND yielding dollars are one headline number, and
  // money must never vanish between transient USDT landing and the silent
  // cUSD/cUSD+ conversion), plus the Inversiones row's known value
  // (stocks, Bitcoin, gold) as exactly one term. Deltas and red days
  // still live one tap away in Invertir, never on Home.
  // The person's own Cuenta inteligente is their money too: its known total
  // (the same number its row shows) is one more term. Unknown adds nothing.
  const smartAccountUsd = React.useMemo(() => {
    const n = smartEntry.totalUsd === null ? NaN : Number(smartEntry.totalUsd);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }, [smartEntry.totalUsd]);
  const totalUSDValue = React.useMemo(
    () =>
      cUSDBalance + usdcBalance + confioUsdValue +
      savingsPortfolio.savings.balanceUsd + savingsPortfolio.cusdBalanceUsd +
      savingsPortfolio.usdtBalanceUsd + investments.totalUsd + smartAccountUsd,
    [cUSDBalance, usdcBalance, confioUsdValue,
     savingsPortfolio.savings.balanceUsd, savingsPortfolio.cusdBalanceUsd,
     savingsPortfolio.usdtBalanceUsd, investments.totalUsd, smartAccountUsd]
  );

  // Use real exchange rate from API only - no fallbacks
  const localExchangeRate = marketRate || 1;
  const totalLocalValue = totalUSDValue * localExchangeRate;

  // Don't show local currency option if exchange rate is not available
  const canShowLocalCurrency = marketRate !== null && Number.isFinite(marketRate) && marketRate > 0 && currency.code !== 'USD';
  const showLocalCurrency = preferLocalCurrency && canShowLocalCurrency;

  // Track initialization state — wait for essential data before showing content
  const [isInitialized, setIsInitialized] = useState(false);
  // Only show loading during the initial pass; do not toggle back after first render
  const isLoading = !isInitialized;

  // Gate initialization on activeAccount + first balance data to prevent layout shake
  const initializedRef = useRef(false);
  useEffect(() => {
    if (initializedRef.current) return;
    if (activeAccount && !myBalancesLoading && myBalancesData) {
      initializedRef.current = true;
      setIsInitialized(true);
    }
  }, [activeAccount, myBalancesLoading, myBalancesData]);

  // A first balances load that fails (a timed-out or dropped request) used to
  // leave the skeleton up for good: nothing asked again. Ask again, backing
  // off, until the first answer arrives. The skeleton stays meanwhile: a
  // balance that is not known is never drawn as $0.
  const balancesRetryRef = useRef(0);
  useEffect(() => {
    if (isInitialized || !isAuthReady || !myBalancesError || myBalancesLoading) return;
    const attempt = balancesRetryRef.current;
    const delayMs = Math.min(2000 * 2 ** attempt, 15000);
    let waitingForActive: { remove: () => void } | null = null;
    const retry = () => {
      balancesRetryRef.current = attempt + 1;
      refetchMyBalances().catch(() => undefined);
    };
    const timer = setTimeout(() => {
      if (AppState.currentState === 'active') {
        retry();
        return;
      }
      // Not from the background; but do not count on another refresh to
      // pick this up either (the state can be 'unknown' at launch, or
      // 'background' in split-screen with Home still on show). Ask as soon
      // as the app is active again.
      waitingForActive = AppState.addEventListener('change', (next: AppStateStatus) => {
        if (next !== 'active') return;
        waitingForActive?.remove();
        waitingForActive = null;
        retry();
      });
    }, delayMs);
    return () => {
      clearTimeout(timer);
      waitingForActive?.remove();
    };
  }, [isInitialized, isAuthReady, myBalancesError, myBalancesLoading, refetchMyBalances]);

  // Auto-Swap logic has been refactored into the useAutoSwap hook

  // No more mock accounts - we fetch from server

  // Accounts as ProfileMenu shows them. A personal account shows no phone:
  // signup no longer asks for one and it is not how friends find you.
  const accountMenuItems = React.useMemo(() => (
    accounts.map(acc => (acc.type === 'personal' ? { ...acc, phone: undefined } : acc))
  ), [accounts]);

  // Display accounts — useAccountManager already handles placeholders, no need
  // for a separate bootstrap effect that causes extra re-renders.
  const displayAccounts = React.useMemo(() => {
    if (accountMenuItems.length > 0) {
      return accountMenuItems;
    }

    // Fallback: derive from profile data (rare, only if useAccountManager is still loading)
    const bp = profileData?.businessProfile;
    if (bp && bp.id && bp.name) {
      return [{
        id: `business_${bp.id}_0`,
        name: bp.name,
        type: 'business' as const,
        phone: undefined,
        category: bp.category,
        avatar: (bp.name || 'N').charAt(0).toUpperCase(),
        isEmployee: false,
      }];
    }

    if (userProfile) {
      return [{
        id: 'personal_0',
        name: userProfile.firstName || userProfile.username || 'Personal',
        type: 'personal' as const,
        phone: undefined,
        category: undefined,
        avatar: (userProfile.firstName || userProfile.username || 'P').charAt(0).toUpperCase(),
        isEmployee: false,
      }];
    }

    return [];
  }, [accountMenuItems, profileData?.businessProfile, userProfile]);

  // Save balance visibility preference to Keychain
  const saveBalanceVisibility = async (isVisible: boolean) => {
    const server = String(PREFERENCES_KEYCHAIN_SERVICE);
    const username = String(BALANCE_VISIBILITY_KEY);
    const password = String(isVisible);
    logBreadcrumb(
      `Home.saveBalanceVisibility | ${describeTypes({ server, username, password })}`
    );
    try {
      await Keychain.setInternetCredentials(server, username, password);
    } catch (error) {
      recordCrashError(error);
    }
  };

  // Load balance visibility preference from Keychain
  const loadBalanceVisibility = async () => {
    const server = String(PREFERENCES_KEYCHAIN_SERVICE);
    logBreadcrumb(`Home.loadBalanceVisibility | ${describeTypes({ server })}`);
    try {
      const saved = await loadSavedBalanceVisibility();
      if (saved !== null) setShowBalance(saved);
    } catch (error) {
      // No saved preference, default to showing balance
      recordCrashError(error);
    }
  };

  // Load last shown invite timestamp
  const loadLastInviteTimestamp = async (): Promise<number | null> => {
    const server = String(INVITE_TS_SERVICE);
    logBreadcrumb(`Home.loadLastInviteTimestamp | ${describeTypes({ server })}`);
    try {
      const creds = await Keychain.getInternetCredentials(server);
      if (creds && creds.username === INVITE_TS_KEY && creds.password) {
        const ts = parseInt(creds.password, 10);
        return isNaN(ts) ? null : ts;
      }
    } catch (error) {
      recordCrashError(error);
    }
    return null;
  };

  // Save last shown invite timestamp
  const saveLastInviteTimestamp = async (ts: number) => {
    const server = String(INVITE_TS_SERVICE);
    const username = String(INVITE_TS_KEY);
    const password = String(ts);
    logBreadcrumb(
      `Home.saveLastInviteTimestamp | ${describeTypes({ server, username, password })}`
    );
    try {
      await Keychain.setInternetCredentials(server, username, password);
    } catch (e) {
      recordCrashError(e);
    }
  };

  // Toggle balance visibility and save preference
  const toggleBalanceVisibility = () => {
    const newVisibility = !showBalance;
    setShowBalance(newVisibility);
    saveBalanceVisibility(newVisibility);
  };

  const currentAccount = React.useMemo(() => {
    if (activeAccount) {
      return {
        ...activeAccount,
        phone: activeAccount.type === 'personal' ? undefined : activeAccount.phone,
      };
    }

    return displayAccounts.length > 0 ? displayAccounts[0] : null;
  }, [activeAccount, displayAccounts, userProfile]);

  const canViewBalance = !activeAccount?.isEmployee || !!activeAccount?.employeePermissions?.viewBalance;
  const displayedPortfolioBalance = canViewBalance
    ? showBalance
      ? (showLocalCurrency
        ? formatAmount.plain(floorToDecimals(totalLocalValue, 2))
        : formatFixedFloor(totalUSDValue, 2))
      : '••••••'
    : '••••••';


  // Pull to refresh handler
  const onRefresh = useCallback(async (quiet?: unknown) => {
    setRefreshing(true);
    // Add haptic feedback (a pull by the person; never the menu's own refresh)
    if (Platform.OS === 'ios' && quiet !== true) {
      Vibration.vibrate(10);
    }

    try {
      // Force refresh balances from blockchain (bypass cache)
      await Promise.all([
        refreshAccounts(),
        refreshAccountBalance(), // Force blockchain sync
      ]);
      await Promise.all([
        refetchMyBalances(),
        isAuthReady && isPersonalAccount ? refetchBillingSummary() : Promise.resolve(),
        // Pull-to-refresh has to move the BSC dollar row too, otherwise the
        // gesture visibly does nothing for the balance most users came to
        // check. (Server-side read cache is 30s, so this is as fresh as the
        // server will serve.)
        refetchSavingsPortfolioRef.current?.() ?? Promise.resolve(),
        // Money waiting for Confío Face is on a 24h clock: the gesture must show it.
        refreshPendingIncoming(),
      ]);
      setStatsRefreshNonce((nonce) => nonce + 1);
    } catch (error) {
    } finally {
      setRefreshing(false);
    }
  }, [isAuthReady, isPersonalAccount, refreshAccounts, refetchBillingSummary, refetchMyBalances, refreshPendingIncoming]);

  const handleClaimInvite = useCallback(async () => {
    if (claimingInvite) return;
    setClaimInviteError(null);
    setClaimInviteMessage(null);
    setClaimingInvite(true);
    try {
      const authService = AuthService.getInstance();
      const address = await authService.getAlgorandAddress();
      if (!address) {
        setClaimInviteError('No se encontró tu dirección Algorand');
        return;
      }
      // Claim ALL pending invites at once
      const res = await inviteSendService.claimAllPendingInvites(
        userProfile?.phoneNumber,
        userProfile?.phoneCountry,
        address
      );
      if (res.totalClaimed === 0 && res.totalFailed === 0) {
        setClaimInviteError('No se encontraron invitaciones pendientes');
      } else if (res.totalFailed > 0 && res.totalClaimed === 0) {
        setClaimInviteError(res.errors[0] || 'No se pudieron reclamar las invitaciones');
      } else if (res.totalClaimed > 0) {
        const msg = res.totalClaimed === 1
          ? 'Invitación reclamada. Revisa tu billetera.'
          : `${res.totalClaimed} invitaciones reclamadas. Revisa tu billetera.`;
        setClaimInviteMessage(msg);
        setShowInviteClaimCard(false);
      }
    } catch (e: any) {
      setClaimInviteError(e?.message || 'No se pudieron reclamar las invitaciones');
    } finally {
      setClaimingInvite(false);
    }
  }, [claimingInvite, userProfile?.phoneNumber, userProfile?.phoneCountry]);

  // Two verbs, nothing else. Recargar is "receive from my own bank" and
  // lives inside Recibir; Retirar is "send to my own bank" inside Enviar;
  // Pagar is the QR tab; the cash directory is the fallback row inside both
  // wherever no ramp provider operates.
  //
  // Positions never swap (muscle memory). Only the emphasis moves: with
  // nothing to send, the useful door is Recibir, so it is the filled one.
  // Known once the first answer is in, and kept while a refresh is out (the
  // menu asks again each time it opens): a refetch must not take the wallets
  // away and put them back, nor move the filled verb.
  const balancesLoaded = !!myBalancesData && !savingsPortfolio.loading;
  const primaryAction: 'send' | 'receive' =
    // Cuenta inteligente money is not sent from this wallet's Enviar.
    balancesLoaded && totalUSDValue - smartAccountUsd < 0.01 ? 'receive' : 'send';

  const quickActions = React.useMemo(() => {
    const send = {
      id: 'send' as const,
      label: 'Enviar',
      icon: 'arrow-up-right',
      route: () => navigation.navigate('Send' as any),
    };
    const receive = {
      id: 'receive' as const,
      label: 'Recibir',
      icon: 'arrow-down-left',
      route: () => navigation.navigate('Receive' as any),
    };
    // Employees move the business's money only as far as their permissions
    // allow, and never to or from a bank: that is the owner's alone
    // (CreateRampOrder refuses employees server-side, _employee_ramp_denial).
    // Recibir is mostly bank rails and the owner's own number, so employees
    // get Enviar alone — cobrar is the Cobrar tab.
    if (activeAccount?.isEmployee) {
      return activeAccount.employeePermissions?.sendFunds === true ? [send] : [];
    }
    return [send, receive];
  }, [activeAccount, navigation]);

  // Entrance animation - only run after initialization
  React.useEffect(() => {
    if (isInitialized) {
      // No delay needed — skeleton overlay handles the transition
      entranceAnimRef.current?.stop();
      entranceAnimRef.current = Animated.timing(fadeAnim, {
        toValue: 1,
        duration: 250,
        useNativeDriver: true,
      });
      entranceAnimRef.current.start();
    }
    return () => {
      entranceAnimRef.current?.stop();
    };
  }, [fadeAnim, isInitialized]);

  // Balance animation when value changes
  React.useEffect(() => {
    balanceTransitionRef.current?.stop();
    balanceTransitionRef.current = Animated.timing(balanceAnim, {
      toValue: showLocalCurrency ? 1 : 0,
      duration: 300,
      useNativeDriver: true,
    });
    balanceTransitionRef.current.start();
    return () => {
      balanceTransitionRef.current?.stop();
    };
  }, [showLocalCurrency, balanceAnim]);

  React.useEffect(() => {
    return () => {
      entranceAnimRef.current?.stop();
      balanceTransitionRef.current?.stop();
      fadeAnim.stopAnimation();
      balanceAnim.stopAnimation();
      scaleAnim.stopAnimation();
    };
  }, [balanceAnim, fadeAnim, scaleAnim]);

  // Reset to USD if exchange rate is not available
  React.useEffect(() => {
    if (!canShowLocalCurrency && preferLocalCurrency) {
      setShowLocalCurrency(false);
    }
  }, [canShowLocalCurrency, preferLocalCurrency]);

  // Surface self-claim card only when pending invites exist
  React.useEffect(() => {
    let cancelled = false;
    const checkInvite = async () => {
      if (!userProfile?.phoneNumber) {
        setShowInviteClaimCard(false);
        setInviteReceiptId(undefined);
        return;
      }
      try {
        // Check if there are ANY pending invites to claim
        const pendingInvites = await inviteSendService.getAllPendingInvites(userProfile.phoneNumber, userProfile.phoneCountry);
        if (!cancelled) {
          const hasPendingInvites = pendingInvites.length > 0;
          setShowInviteClaimCard(hasPendingInvites);
          // Store the first invitation ID for backwards compatibility (if needed elsewhere)
          setInviteReceiptId(hasPendingInvites ? pendingInvites[0].invitationId : undefined);
          const untriedInvites = pendingInvites.filter(invite => !autoClaimedInviteIds.current.has(invite.invitationId));
          if (untriedInvites.length > 0 && !claimingInvite) {
            untriedInvites.forEach(invite => autoClaimedInviteIds.current.add(invite.invitationId));
            void handleClaimInvite();
          }
        }
      } catch (e) {
        if (!cancelled) {
          setShowInviteClaimCard(false);
          setInviteReceiptId(undefined);
        }
      }
    };
    checkInvite();
    return () => {
      cancelled = true;
    };
  }, [userProfile?.phoneNumber, userProfile?.phoneCountry, claimingInvite, handleClaimInvite]);





  // Route hint to surface claim card (e.g., after verification)
  useEffect(() => {
    const anyRoute: any = route as any;
    if (anyRoute?.params?.checkInviteReceipt) {
      setShowInviteClaimCard(true);
      try { (navigation as any).setParams({ checkInviteReceipt: undefined }); } catch { }
    }
  }, [route, navigation]);

  // Combined initialization effect
  React.useEffect(() => {
    let mounted = true;

    const initializeHomeScreen = async () => {
      if (!mounted) return;
      // Initialization is now gated by activeAccount + balances arriving (above)

      try {
        // Load balance visibility preference first
        await loadBalanceVisibility();

        // Initialize auth service
        const authService = AuthService.getInstance();
        await authService.initialize();

        if (!mounted) return;

        const address = await authService.getAlgorandAddress();
        setAlgorandAddress(address);

      } catch (error) {
      }
    };

    initializeHomeScreen();

    return () => {
      mounted = false;
    };
  }, []);

  // Invite receipt banner removed

  // Update header when account changes or user profile updates
  useEffect(() => {
    if (currentAccount) {
      setCurrentAccountAvatar(currentAccount.avatar);
    }
  }, [currentAccount, setCurrentAccountAvatar]);

  // FIX: Refresh Algorand address when active account changes (critical for post-migration update)
  useEffect(() => {
    let mounted = true;
    const { DeviceEventEmitter } = require('react-native');

    const fetchAddress = async () => {
      const authService = AuthService.getInstance();
      try {
        const address = await authService.getAlgorandAddress();
        if (mounted) {
          setAlgorandAddress(address);
        }
      } catch (e) {
      }
    };

    fetchAddress();

    // Listen for direct address updates (e.g. from migration)
    const subscription = DeviceEventEmitter.addListener('ALGORAND_ADDRESS_UPDATED', (newAddress: string) => {
      if (mounted) {
        setAlgorandAddress(newAddress);
        // FORCE REFETCH OF BALANCES
        // Now that the backend has the new address (via migrationService Update),
        // we must trigger a fresh query to resolve_my_balances to see the funds.
        refetchMyBalances();
        refetchPendingPayroll();
      }
    });

    return () => {
      mounted = false;
      subscription.remove();
    };
  }, [activeAccount?.id, activeAccount?.type, activeAccount?.index]);

  // Memoized navigation handlers for better performance
  const navigateToCUSDAccount = useCallback(() => {
    navigation.navigate('AccountDetail', {
      accountType: 'cusd',
      accountName: savingsPortfolio.savings.cusdDepositsPaused
        ? 'Antiguo Confío Dollar'
        : 'Confío Dollar',
      accountSymbol: '$cUSD',
      accountBalance: cUSDBalance.toFixed(2),
      // Fix: Use local state algorandAddress if available, fall back to context
      accountAddress: algorandAddress || activeAccount?.algorandAddress || ''
    });
  }, [navigation, cUSDBalance, activeAccount?.algorandAddress, algorandAddress,
      savingsPortfolio.savings.cusdDepositsPaused]);

  const navigateToConfioAccount = useCallback(() => {
    navigation.navigate('AccountDetail', {
      accountType: 'confio',
      accountName: 'Confío',
      accountSymbol: '$CONFIO',
      // Route param is only a first-paint hint; the detail screen reads the
      // breakdown itself. Empty when unknown rather than a guessed number.
      accountBalance: confioTotal !== null ? confioTotal.toFixed(2) : '',
      // Fix: Use local state algorandAddress if available, fall back to context
      accountAddress: algorandAddress || activeAccount?.algorandAddress || ''
    });
  }, [navigation, confioTotal, activeAccount?.algorandAddress, algorandAddress]);

  // Use refs for unstable dependencies so handleAccountSwitch identity is stable
  const atomicSwitchAccountRef = useRef(atomicSwitchAccount);
  atomicSwitchAccountRef.current = atomicSwitchAccount;
  const refetchMyBalancesRef = useRef(refetchMyBalances);
  refetchMyBalancesRef.current = refetchMyBalances;

  const handleAccountSwitch = useCallback(async (accountId: string): Promise<boolean> => {
    try {

      // Close the profile menu immediately to provide feedback
      profileMenu.closeProfileMenu();

      // All accounts are now real accounts from the server

      // Use atomic account switching (via ref to avoid dep instability)
      const success = await atomicSwitchAccountRef.current(accountId);

      if (success) {
        // Refresh balances after successful switch
        await refetchMyBalancesRef.current();
        return true;
      } else {
        return false;
      }
    } catch (error) {
      Alert.alert(
        'Error',
        'No se pudo cambiar la cuenta. Por favor intenta nuevamente.',
        [{ text: 'Entendido', onPress: () => { } }]
      );
      return false;
    }
  }, [profileMenu.closeProfileMenu]);

  const handleCreateBusinessAccount = () => {
    profileMenu.closeProfileMenu();
    // Navigate to business account creation screen
    navigation.navigate('CreateBusiness');
  };

  // Check for pending account switch from push notification when screen gains focus
  usePendingNotificationSwitch(handleAccountSwitch);

  // One dollar sign across the conversation home: in much of Latin America
  // a bare "$" reads as pesos.
  const usdSign = embedded ? 'US$' : '$';
  const openSmartEntry = () => {
    const target = smartEntry.target;
    if (target.screen === 'SmartAccountHome') {
      navigation.navigate('SmartAccountHome');
    } else if (target.screen === 'SmartAccountOffer') {
      navigation.navigate('SmartAccountOffer', target.params);
    } else if (target.screen === 'BeneficiaryDesignations') {
      navigation.navigate('BeneficiaryDesignations');
    } else {
      navigation.navigate(target.screen, target.params);
    }
  };

  // ── Conversation home: publish what its header and drawer show. ──
  // Handlers go through a ref so the snapshot only changes when a figure does.
  const masked = !(canViewBalance && showBalance);
  const billingEntry = isAuthReady && isPersonalAccount && billingSummaryData?.myBillingSummary?.linked
    ? billingSummaryData?.myBillingSummary?.entry : null;
  const moneyHandlers = useRef<Record<string, () => void | Promise<void>>>({});
  moneyHandlers.current = {
    toggleBalance: toggleBalanceVisibility,
    toggleCurrency: () => setShowLocalCurrency(!showLocalCurrency),
    refresh: () => { void onRefresh(true); },
    // A pull by the person in the menu: with the haptic, and awaited there.
    pull: () => onRefresh(),
    createBusiness: handleCreateBusinessAccount,
    openMonth: () => {
      AnalyticsService.logFunnelEvent('hero_cashflow_tapped', { state: heroMonth.kind === 'month' ? 'month' : 'invite' });
      navigation.navigate('MonthSummary', heroMonth.kind === 'month'
        ? { year: heroMonth.summary.year, month: heroMonth.summary.month, masked }
        : { masked });
    },
    dollar: () => navigation.navigate('AccountDetail', {
      accountType: 'cusd_plus',
      accountName: savingsPortfolio.savings.enabled ? 'Confío Dollar+' : 'Confío Dollar',
      accountSymbol: '$cUSD+',
      accountBalance: '0.00',
    }),
    legacy: navigateToCUSDAccount,
    confio: navigateToConfioAccount,
    // No segment bar in the conversation home: ask for Invertir by name.
    invest: () => navigation.navigate('BottomTabs', { screen: 'Invest', params: { segment: 'invest', at: Date.now() } }),
    smart: openSmartEntry,
    send: () => quickActions.find((a) => a.id === 'send')?.route(),
    receive: () => quickActions.find((a) => a.id === 'receive')?.route(),
    pendingIncoming: () => navigation.navigate('PendingIncoming'),
    inviteClaim: () => { void handleClaimInvite(); },
    payroll: () => navigation.navigate('PayrollPending'),
    presaleClaim: () => navigation.navigate('ConfioPresale'),
    dues: () => { if (billingEntry) navigation.navigate('Memberships', { obligationId: billingEntry.id }); },
    humanitarian: () => {
      if (activeHumanitarianCampaign) navigation.navigate('HumanitarianAid', { slug: activeHumanitarianCampaign.slug });
    },
  };
  const dollarUsd = savingsPortfolio.savings.balanceUsd + savingsPortfolio.cusdBalanceUsd + savingsPortfolio.usdtBalanceUsd;
  const balancesKnown = balancesLoaded;
  const showLegacyDollar = !savingsPortfolio.savings.cusdDepositsPaused || cUSDBalance > 0;
  const actionIds = quickActions.map((a) => a.id).join(',');
  const noticeKey: HomeMoneyInput['noticeKey'] = homePromo === 'pendingIncoming' || homePromo === 'inviteClaim'
    || homePromo === 'payroll' || (homePromo === 'presaleClaim' && confioPresaleLocked > 0)
    ? homePromo
    : billingEntry && billingEntry.status !== 'paid' && billingEntry.status !== 'payment_pending'
      && !billingEntry.applicationStatus ? 'dues'
      : activeHumanitarianCampaign ? 'humanitarian' : null;
  const campaignTitle: string | null = activeHumanitarianCampaign?.title || null;
  const legacyDollarUsd = showLegacyDollar ? cUSDBalance : null;
  // The menu's account switcher: every account, the current one marked,
  // each with the words the old switcher used for its kind.
  const selectedAccountId = activeAccount?.id || displayAccounts[0]?.id || '';
  const menuAccounts = useMemo<HomeAccount[]>(() => displayAccounts
    .filter((account: any) => isSwitcherAccount(account))
    .map((account: any) => {
    const type = String(account.type || '').toLowerCase();
    const role = account.employeeRole === 'cashier' ? 'Cajero' : account.employeeRole === 'manager' ? 'Gerente' : 'Admin';
    return {
      id: account.id,
      name: account.name,
      kind: type === 'personal' ? 'Personal'
        : type === 'smart' ? smartSwitcherLabel(account)
        : account.isEmployee ? `Empleado · ${role}` : 'Negocio',
      avatar: account.avatar || String(account.name || '?').charAt(0).toUpperCase(),
      selected: account.id === selectedAccountId,
    };
  }), [displayAccounts, selectedAccountId]);
  // The total in the currency the person chose with the menu's switch.
  const totalText = showLocalCurrency
    ? `${currency.symbol} ${formatAmount.plain(floorToDecimals(totalLocalValue, 2))}`
    : `US$${formatFixedFloor(totalUSDValue, 2)}`;
  const currencyCode: string | null = canShowLocalCurrency ? (showLocalCurrency ? currency.code : 'USD') : null;
  const currencyHint = showLocalCurrency ? 'Mostrar en dólares' : `Mostrar en ${currency.name}`;
  // One object per state and per summary: see useStableHeroMonth for why.
  const publishedMonth = useStableHeroMonth(heroMonth);
  const homeMoney = useMemo<HomeMoney>(() => buildHomeMoney({
    ready: isInitialized && balancesLoaded,
    incomplete: !balancesLoaded || (investments.visible && !investments.totalKnown) ||
      (!!smartAccountRow && (!smartEntry.known || (smartEntry.subscriber && smartEntry.totalUsd == null))),
    masked,
    canToggle: canViewBalance,
    totalText,
    currencyCode,
    currencyHint,
    accounts: menuAccounts,
    month: publishedMonth,
    balancesKnown,
    dollar: { plus: savingsPortfolio.savings.enabled, usd: dollarUsd },
    legacyDollarUsd,
    investments: { visible: investments.visible, totalKnown: investments.totalKnown, totalUsd: investments.totalUsd },
    confioTotal,
    smart: smartAccountRow
      ? { known: smartEntry.known, subscriber: smartEntry.subscriber, totalUsd: smartEntry.totalUsd, canSubscribe: smartEntry.canSubscribe }
      : null,
    actionIds: actionIds.split(',').filter(Boolean) as ('send' | 'receive')[],
    primaryAction,
    noticeKey,
    pendingPayrollCount,
    campaignTitle,
  }, (key: string) => () => {
    if (key.startsWith('switchAccount:')) {
      void handleAccountSwitch(key.slice('switchAccount:'.length));
      return undefined;
    }
    // Returned so the menu's pull can wait for the refresh to end.
    return moneyHandlers.current[key]?.();
  }),
  [masked, canViewBalance, isInitialized, totalText, currencyCode, currencyHint, menuAccounts, handleAccountSwitch, publishedMonth, balancesKnown, dollarUsd, legacyDollarUsd,
   investments.visible, investments.totalKnown, investments.totalUsd, confioTotal, smartAccountRow,
   smartEntry.known, smartEntry.subscriber, smartEntry.totalUsd, smartEntry.canSubscribe, savingsPortfolio.savings.enabled,
   actionIds, primaryAction, noticeKey, pendingPayrollCount, campaignTitle]);
  // Into this home shell's own store (there can be more than one shell).
  const moneyStore = useHomeMoneyStore();
  useEffect(() => {
    if (embedded) moneyStore.publish(homeMoney);
  }, [embedded, homeMoney, moneyStore]);
  useEffect(() => () => {
    if (embedded) moneyStore.reset();
  }, [embedded, moneyStore]);

  // Modals this screen owns in either layout (the account switcher, the
  // swap and referral dialogs).
  const overlays = (
    <>
        {/* Profile Menu */}
        <ProfileMenu
          visible={profileMenu.showProfileMenu}
          onClose={profileMenu.closeProfileMenu}
          accounts={displayAccounts}
          selectedAccount={activeAccount?.id || displayAccounts[0]?.id || ''}
          onAccountSwitch={handleAccountSwitch}
          onCreateBusinessAccount={handleCreateBusinessAccount}
        />

        {/* Account Switch Overlay */}
        <AccountSwitchOverlay
          visible={switchState.isLoading}
          progress={switchState.progress}
        />

        {/* Referral Input Modal */}
        <ReferralInputModal
          visible={showReferralInput}
          onClose={() => setShowReferralInput(false)}
          onSuccess={() => {
            setShowReferralInput(false);
            // Refresh balances
            setTimeout(() => {
              refetchMyBalances();
            }, 500);
          }}
        />

        <LoadingOverlay
          visible={claimingShown}
          message="Reclamando tu invitación..."
        />

        <ReferralSuccessModal
          visible={referralSuccessShown}
          onClose={() => setShowDeferredReferralSuccess(false)}
        />

        {/* The Algorand auto-swaps take priority: they carry the
            wallet-recovery mode. The savings mint reuses the same spinner. */}
        <AutoSwapModal
          visible={swapModalAsset !== null || walletRecoveryRequired || mintSpinner}
          assetType={swapModalAsset ?? (mintSpinner ? 'USDT' : null)}
          mode={walletRecoveryRequired ? 'wallet_recovery_required' : 'processing'}
          onClose={dismissWalletRecovery}
        />
    </>
  );

  // ── The conversation home: nothing of this screen is drawn. It stays
  // mounted for what Inicio always did in the background (arrivals, swaps,
  // the account switcher) and for the figures it publishes; the menu is
  // where the person sees their money. ──
  if (embedded) {
    return overlays;
  }

  return (
    <View style={styles.container}>
      {/* Skeleton overlay — rendered on top while loading, then removed */}
      {isLoading && (
        <View style={[StyleSheet.absoluteFillObject, { zIndex: 1, backgroundColor: colors.neutral }]} pointerEvents="none">
          <View style={styles.balanceCard}>
            <View style={styles.balanceCardInner}>
              <View style={styles.portfolioHeader}>
                <View style={styles.portfolioTitleContainer}>
                  {embedded ? null : <Text style={styles.portfolioLabel}>Mi Saldo Total</Text>}
                  {embedded ? null : <Text style={styles.portfolioSubLabel}>En Dólares</Text>}
                </View>
              </View>
              <View style={styles.balanceContainer}>
                <Text style={styles.currencySymbol}>{usdSign}</Text>
                <Text style={styles.balanceAmount}>••••••</Text>
              </View>
            </View>
          </View>
          <View style={styles.walletsSection}>
            <Text style={styles.walletsTitle}>Mis Billeteras</Text>
            <WalletCardSkeleton />
            <WalletCardSkeleton />
          </View>
        </View>
      )}
      <ScrollView
        style={styles.scrollView}
        contentContainerStyle={styles.scrollContent}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={onRefresh}
            tintColor={colors.white}
            colors={[colors.primary]}
          />
        }
        showsVerticalScrollIndicator={false}
      >
        {/* Enhanced Balance Card Section — brand field: same gradient + coin
            ring family as Auth/splash/Biometric. Vertical gradient so the top
            edge is exactly colors.heroField and meets the flat nav header with
            no seam. Padding lives on the inner view, never on the SVG's
            parent (Yoga insets absolute children by the parent's padding). */}
        <Animated.View
          style={[
            styles.balanceCard,
            {
              opacity: fadeAnim,
              transform: [{ scale: scaleAnim }],
            }
          ]}
        >
          <BrandFieldBackground id="homeField" ringCx="100%" ringCy="58%" ringR={96} ringWidth={22} />
          <View style={styles.balanceCardInner}>
          <View style={styles.portfolioHeader}>
            <View style={styles.portfolioTitleContainer}>
              {embedded ? null : <Text style={styles.portfolioLabel}>Mi Saldo Total</Text>}
              {/* Under "Mi dinero" with "US$" beside the figure, "En Dólares"
                  says nothing new; the local currency's name still does. */}
              {embedded && !showLocalCurrency ? null : (
                <Text style={styles.portfolioSubLabel}>
                  {showLocalCurrency ? `En ${currency.name}` : 'En Dólares'}
                </Text>
              )}
            </View>
            <View style={styles.portfolioActions}>
              {/* Only show eye toggle if employee has viewBalance permission or not an employee */}
              {(!activeAccount?.isEmployee || activeAccount?.employeePermissions?.viewBalance) && (
                <TouchableOpacity
                  style={styles.eyeToggle}
                  onPress={toggleBalanceVisibility}
                  activeOpacity={0.7}
                  hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                  accessibilityRole="button"
                  accessibilityLabel={showBalance ? 'Ocultar saldo' : 'Mostrar saldo'}
                >
                  <Icon name={showBalance ? 'eye' : 'eye-off'} size={18} color={colors.white} />
                </TouchableOpacity>
              )}
              {canShowLocalCurrency && (
                <TouchableOpacity
                  style={styles.currencyToggle}
                  onPress={() => setShowLocalCurrency(!showLocalCurrency)}
                  activeOpacity={0.7}
                  hitSlop={{ top: 8, bottom: 8, left: 4, right: 4 }}
                  accessibilityRole="button"
                  accessibilityLabel={showLocalCurrency ? 'Mostrar en dólares' : `Mostrar en ${currency.name}`}
                >
                  <Text style={styles.currencyToggleText}>
                    {showLocalCurrency ? currency.code : 'USD'}
                  </Text>
                  <Icon name="chevron-down" size={14} color={colors.white} />
                </TouchableOpacity>
              )}
            </View>
          </View>

          <Animated.View
          style={[
            styles.balanceContainer,
            {
              opacity: 1,
            }
          ]}
          >
            <Text style={styles.currencySymbol}>
              {showLocalCurrency ? currency.symbol : usdSign}
            </Text>
                    <Text style={styles.balanceAmount}>
              {displayedPortfolioBalance}
            </Text>
          </Animated.View>

          {/* Month strip (design C): always in US$ whatever the balance
              toggle shows, masked with the balance; one fixed footprint for
              every state so the verbs below never jump. Owners only. */}
          {heroMonth.kind !== 'hidden' && (
            <View style={styles.heroMonthWrap}>
              <HeroMonthSlot
                state={heroMonth}
                masked={!showBalance || !canViewBalance}
                onPress={(month) => {
                  AnalyticsService.logFunnelEvent('hero_cashflow_tapped', { state: month ? 'month' : 'invite' });
                  // Early in the month the line can be last month's: open that one.
                  navigation.navigate('MonthSummary', month
                    ? { year: month.year, month: month.month, masked: !showBalance || !canViewBalance }
                    : { masked: !showBalance || !canViewBalance });
                }}
              />
            </View>
          )}

          {/* The two verbs sit ON the brand field, where the coin ring runs
              behind them — part of the hero, not a white slab under it. The
              emphasised one is solid white (the strongest mark on emerald);
              the other is glass. Positions never swap. */}
          {quickActions.length > 0 && (
            <View style={styles.heroActions}>
              {quickActions.map((action) => {
                const filled = action.id === primaryAction || quickActions.length === 1;
                return (
                  <TouchableOpacity
                    key={action.id}
                    ref={action.id === 'send' ? sendAnchor : receiveAnchor}
                    style={[styles.heroAction, filled ? styles.heroActionFilled : styles.heroActionGlass]}
                    onPress={() => {
                      reportGuideTap(action.id === 'send' ? 'home_send' : 'home_receive');
                      logHomeNav('home', action.id);
                      action.route();
                    }}
                    activeOpacity={0.85}
                    accessibilityRole="button"
                    accessibilityLabel={action.label}
                  >
                    <Icon name={action.icon} size={20} color={filled ? colors.primaryDeep : colors.white} />
                    <Text style={[styles.heroActionLabel, filled && styles.heroActionLabelFilled]}>{action.label}</Text>
                  </TouchableOpacity>
                );
              })}
            </View>
          )}
          </View>
        </Animated.View>


        {homePromo === 'pendingIncoming' && (
          <PendingIncomingCard waiting={pendingIncoming} unresolved={unresolvedIncoming}
            onPress={() => navigation.navigate('PendingIncoming')} />
        )}

        {homePromo === 'inviteClaim' && (
          <View style={styles.inviteClaimCard}>
            <View style={styles.inviteClaimHeader}>
              <View style={styles.inviteClaimBadge}>
                <Text style={styles.inviteClaimBadgeText}>INVITACIÓN</Text>
              </View>
              <Text style={styles.inviteClaimTitle}>Reclama fondos pendientes</Text>
              <Text style={styles.inviteClaimSubtitle}>
                Completa el reclamo para mover el dinero a tu billetera y empezar a usarlo.
              </Text>
            </View>
            {claimInviteError ? <Text style={styles.inviteClaimError}>{claimInviteError}</Text> : null}
            {claimInviteMessage ? <Text style={styles.inviteClaimSuccess}>{claimInviteMessage}</Text> : null}
            <TouchableOpacity
              style={[styles.inviteClaimButton, claimingInvite && { opacity: 0.7 }]}
              onPress={handleClaimInvite}
              activeOpacity={0.85}
              disabled={claimingInvite}
            >
              <Text style={styles.inviteClaimButtonText}>{claimingInvite ? 'Reclamando...' : 'Reclamar ahora'}</Text>
              <Icon name="arrow-right" size={16} color={colors.white} />
            </TouchableOpacity>
          </View>
        )}

        {/* Payroll quick action */}
        {homePromo === 'payroll' && (
          <TouchableOpacity
            style={[styles.payrollCard, { marginHorizontal: 16, marginBottom: 12 }]}
            onPress={() => navigation.navigate('PayrollPending')}
            activeOpacity={0.9}
          >
            <View style={styles.payrollIconWrap}>
              <Icon name="briefcase" size={20} color={colors.white} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.payrollTitle}>Pagos de nómina</Text>
              <Text style={styles.payrollSubtitle}>
                {pendingPayrollCount > 0
                  ? `Tienes ${pendingPayrollCount} pagos para firmar`
                  : 'Revisa y ejecuta tus pagos de nómina'}
              </Text>
            </View>
            <Icon name="chevron-right" size={18} color={colors.text.light} />
          </TouchableOpacity>
        )}

        {homePromo === 'humanitarian' && activeHumanitarianCampaign && (
          <HumanitarianHomeBanner
            campaign={activeHumanitarianCampaign}
            onPress={() => navigation.navigate('HumanitarianAid', { slug: activeHumanitarianCampaign.slug })}
            style={{ marginHorizontal: 16, marginBottom: 12 }}
          />
        )}

        {isAuthReady && isPersonalAccount && billingSummaryData?.myBillingSummary?.linked && billingSummaryData?.myBillingSummary?.entry && (
          <TouchableOpacity
            style={[styles.payrollCard, { marginHorizontal: 16, marginBottom: 12, backgroundColor: colors.white, elevation: 0, shadowOpacity: 0 }]}
            onPress={() => navigation.navigate('Memberships', { obligationId: billingSummaryData.myBillingSummary.entry.id })}
            activeOpacity={0.9}
            accessibilityRole="button"
          >
            <View style={[styles.payrollIconWrap, { backgroundColor: colors.primary }]}>
              <Icon name="award" size={20} color={colors.white} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.payrollTitle}>{billingSummaryData.myBillingSummary.entry.institutionName} · Cuota de {new Date(`${billingSummaryData.myBillingSummary.entry.periodStart}T12:00:00`).toLocaleDateString(dateLocale('es-PE'), { month: 'long', year: 'numeric' })}</Text>
              <Text style={styles.payrollSubtitle}>
                {billingSummaryData.myBillingSummary.entry.applicationStatus
                  ? 'Pago confirmado · Actualización de tu institución pendiente. No necesitas pagar nuevamente.'
                  : billingSummaryData.myBillingSummary.entry.status === 'payment_pending'
                    ? 'Pago en proceso · Revisa su estado antes de intentar nuevamente.'
                    : `${formatMinorMoney(Number(billingSummaryData.myBillingSummary.entry.amountRemainingMinor), billingSummaryData.myBillingSummary.entry.currency)} · Vence ${new Date(billingSummaryData.myBillingSummary.entry.dueAt).toLocaleDateString(dateLocale('es-PE'))}`}
              </Text>
              <Text style={styles.payrollSubtitle}>{billingSummaryData.myBillingSummary.entry.status === 'paid' || billingSummaryData.myBillingSummary.entry.status === 'payment_pending' ? 'Ver estado' : 'Ver cuota'}</Text>
            </View>
            <Icon name="chevron-right" size={18} color={colors.text.light} />
          </TouchableOpacity>
        )}

        {/* CONFIO Presale Banner - claims unlocked */}
        {homePromo === 'presaleClaim' && (
          <Animated.View
            style={[
              styles.presaleBanner,
              {
                opacity: fadeAnim,
                transform: [
                  {
                    translateY: fadeTranslateY20
                  }
                ],
              }
            ]}
          >
            <View style={styles.presaleBannerContent}>
              <View style={styles.presaleBannerLeft}>
                <View style={[styles.presaleBadge, { backgroundColor: colors.primaryDark }]}>
                  <Text style={styles.presaleBadgeText}>RECLAMO</Text>
                </View>
                <Text style={styles.presaleBannerTitle}>¡Reclama tus $CONFIO!</Text>
                <Text style={styles.presaleBannerSubtitle}>
                  Tus monedas ya están disponibles. Reclámalas en segundos.
                </Text>
                <TouchableOpacity
                  onPress={() => {
                    // Use confioPresaleLocked to check if user has anything to claim
                    const canClaim = confioPresaleLocked > 0;
                    if (!canClaim) {
                      Alert.alert(
                        "Aviso",
                        "No tienes tokens disponibles para reclamar o ya fueron reclamados.",
                        [{ text: "OK", onPress: () => { } }]
                      );
                      return;
                    }
                    navigation.navigate('ConfioPresale');
                  }}
                  activeOpacity={0.7}
                  style={{ marginTop: 8 }}
                >
                  <Text style={[styles.presaleDetailsLink, { color: colors.primaryDark }]}>Ir a reclamar</Text>
                </TouchableOpacity>
              </View>
              <View style={styles.presaleBannerRight}>
                <TouchableOpacity onPress={() => setPresaleDismissed(true)} hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }} style={{ position: 'absolute', top: -6, right: -6 }}>
                  <Icon name="x" size={18} color={colors.primaryDark} />
                </TouchableOpacity>
                <TouchableOpacity onPress={() => navigation.navigate('ConfioPresale')} activeOpacity={0.9} style={{ alignItems: 'center' }}>
                  <Image source={CONFIOLogo} style={styles.presaleBannerLogo} />
                  <Icon name="chevron-right" size={20} color={colors.primaryDark} />
                </TouchableOpacity>
              </View>
            </View>
          </Animated.View>
        )}
        {/* Employees with nothing to send get a welcome card where the
            verbs would be (the verbs themselves live inside the hero). */}
        {activeAccount?.isEmployee && quickActions.length === 0 && (
          <Animated.View
            style={[
              styles.employeeWelcomeSlot,
              { opacity: fadeAnim, transform: [{ translateY: fadeTranslateY30 }] },
            ]}
          >
            <View style={styles.employeeWelcomeContainer}>
              <View style={styles.employeeWelcomeIcon}>
                <Icon name="briefcase" size={32} color={colors.secondaryDark} />
              </View>
              <Text style={styles.employeeWelcomeTitle}>
                ¡Hola, equipo {activeAccount?.business?.name}!
              </Text>
              <Text style={styles.employeeWelcomeText}>
                Como {activeAccount?.employeeRole === 'cashier' ? 'cajero' :
                  activeAccount?.employeeRole === 'manager' ? 'gerente' :
                    activeAccount?.employeeRole === 'admin' ? 'administrador' : 'parte del equipo'},{' '}
                {activeAccount?.employeePermissions?.acceptPayments
                  ? 'estás listo para recibir pagos y atender a nuestros clientes.'
                  : 'eres una parte importante de nuestro equipo.'}
              </Text>
              {/* The old Efectivo quick action had no permission gate: it is
                  a directory, not a transfer. Keep it reachable here. */}
              <TouchableOpacity
                style={styles.employeeCashLink}
                onPress={() => navigation.navigate('Financieras' as any)}
                accessibilityRole="button"
                accessibilityLabel="Efectivo con un agente"
              >
                <Icon name="map-pin" size={16} color={colors.primaryDark} />
                <Text style={styles.employeeCashLinkText}>Efectivo con un agente</Text>
              </TouchableOpacity>
            </View>
          </Animated.View>
        )}

        {/* Crecimiento Confío stats. In the conversation home they sit at
            the top of Comunidad instead. */}
        {!embedded && (
          <HomeStatsSection
            refreshNonce={statsRefreshNonce}
            stocksEnabled={savingsPortfolio.stocks.enabled}
          />
        )}

        {/* Wallets Section */}
        <View style={styles.walletsSection}>
          <Text style={styles.walletsTitle}>Mis Billeteras</Text>

          {/* Both queries feed rows here, so wait for both: a $0.00 dollar
              row that fills in a beat later reads as "my money is gone". */}
          {!balancesLoaded ? (
            <>
              <WalletCardSkeleton />
              <WalletCardSkeleton />
            </>
          ) : (
            <Animated.View
              style={{
                opacity: fadeAnim,
                transform: [
                  {
                    translateY: fadeTranslateY40
                  }
                ]
              }}
            >
              {/* Primary dollar row (IA inversion, 2026-07-30: cUSD phases
                  out, ALL deposits land as USDT-BSC). Eligible users see
                  "Confío Dollar+" (vault + landed-not-yet-minted USDT);
                  geo-ineligible users see plain "Confío Dollar" — same money
                  minus the yield, USDT never marketed by name. ONE calm
                  entry, deliberately NO day-change here; stocks now live in
                  their own row. Principle: home shows calm balances. */}
              {/* Row rule (Julian, 07-31): "Confío Dollar+" and the new
                  "Confío Dollar" are the SAME slot — eligibility picks
                  which one appears, exactly one always shows. Neither
                  cares about the legacy row below, which is an
                  independent overlay driven only by cUSD-Algorand
                  balance. */}
              {/* Shown to employees too. Balance VISIBILITY is a permission
                  (viewBalance) and it hides the NUMBER — it does not remove
                  the wallet from the account. Hiding the whole card here was
                  the outlier: the legacy row below, and every other balance
                  surface, mask the figure and keep the row. */}
              <Pressable
                  style={({ pressed }) => [
                    styles.walletCard,
                    pressed && { opacity: 0.7 }
                  ]}
                  onPress={() => { logHomeNav('home', 'wallet_dollar'); navigation.navigate('AccountDetail', {
                    accountType: 'cusd_plus',
                    // Same rule as the row title: an ineligible user must not
                    // land on a screen headed "Confío Dollar+".
                    accountName: savingsPortfolio.savings.enabled
                      ? 'Confío Dollar+' : 'Confío Dollar',
                    accountSymbol: '$cUSD+',
                    // Live figures come from the portfolio inside the screen;
                    // this is only the first paint.
                    accountBalance: '0.00',
                  }); }}
                >
                  <View style={styles.walletCardContent}>
                    <View style={[styles.walletLogoContainer, { backgroundColor: colors.white }]}>
                      <Image source={cUSDPlusLogo} style={styles.walletLogo} />
                    </View>
                    <View style={styles.walletInfo}>
                      <Text style={styles.walletName}>
                        {/* ELIGIBILITY ALONE names the row (Julian, 08-02).
                            It used to also say "Confío Dollar+" whenever a
                            vault balance existed — "someone who cannot mint
                            can still be holding cUSD+" — but that made the
                            name a property of the balance instead of the
                            product: a blocked user kept the + title over a
                            "Dólar digital" subtitle, and it never changed
                            back, not even across a restart. An ineligible
                            user reads "Confío Dollar / Dólar digital",
                            always. The BALANCE below still includes the
                            vault position — what you hold is untouched, only
                            what we call it changed. */}
                        {savingsPortfolio.savings.enabled ? 'Confío Dollar+' : 'Confío Dollar'}
                      </Text>
                      <Text style={styles.walletSymbol}>
                        {/* Ticker in the subtitle like every other row
                            (CONFIO / cUSD). Ineligible variant stays
                            ticker-less: that money is cUSD, not cUSD+ — no
                            dishonest yield badge. */}
                        {savingsPortfolio.savings.enabled ? 'cUSD+ · Ahorro que rinde' : 'Dólar digital'}
                      </Text>
                    </View>
                    <View style={styles.walletBalanceContainer}>
                      <Text style={styles.walletBalanceText}>
                        {/* Eligible: vault + cUSD + landed-not-yet-converted
                            USDT. Ineligible: the row is universal cUSD plus
                            any transient arrival, with no yield claim. */}
                        {/* Same rule as the legacy row: an employee without
                            viewBalance sees the wallet, not the figure. */}
                        {/* ALWAYS include the vault balance. Dropping it when
                            savings is disabled meant an ineligible holder saw
                            $0.00 over real cUSD+ — money the portfolio total
                            below was counting all along. Eligibility gates
                            MINTING, never what you already hold. */}
                        {(canViewBalance && showBalance)
                          ? `${usdSign}${formatFixedFloor(
                              savingsPortfolio.savings.balanceUsd + savingsPortfolio.cusdBalanceUsd +
                              savingsPortfolio.usdtBalanceUsd,
                              2,
                            )}`
                          : '••••'}
                      </Text>
                      <Icon name="chevron-right" size={20} color={colors.text.light} />
                    </View>
                  </View>
                </Pressable>

              {/* Legacy cUSD — demoted row. While deposits are paused the
                  row exists only to drain (send/pay/retirar), so hide it
                  entirely once the balance reaches zero. */}
              {(!savingsPortfolio.savings.cusdDepositsPaused || cUSDBalance > 0) && (
                <Pressable
                  style={({ pressed }) => [
                    styles.walletCard,
                    pressed && { opacity: 0.7 }
                  ]}
                  onPress={() => { logHomeNav('home', 'wallet_legacy'); navigateToCUSDAccount(); }}
                >
                  <View style={styles.walletCardContent}>
                    <View style={[styles.walletLogoContainer, { backgroundColor: colors.white }]}>
                      <Image source={cUSDLogo} style={styles.walletLogo} />
                    </View>
                    <View style={styles.walletInfo}>
                      {/* Legacy lives in the NAME (prefix), not the
                          subtitle — the subtitle keeps what you can DO. */}
                      <Text style={styles.walletName}>
                        {savingsPortfolio.savings.cusdDepositsPaused
                          ? 'Antiguo Confío Dollar'
                          : 'Confío Dollar'}
                      </Text>
                      <Text style={styles.walletSymbol}>
                        {savingsPortfolio.savings.cusdDepositsPaused
                          ? 'Solo retiros y pagos'
                          : 'cUSD'}
                      </Text>
                    </View>
                    <View style={styles.walletBalanceContainer}>
                      <Text style={styles.walletBalanceText}>
                        {/* Hide balance for employees without viewBalance permission */}
                        {(activeAccount?.isEmployee && !activeAccount?.employeePermissions?.viewBalance)
                          ? '••••'
                          : showBalance ? `${usdSign}${formatFixedFloor(cUSDBalance, 2)}` : '••••'}
                      </Text>
                      <Icon name="chevron-right" size={20} color={colors.text.light} />
                    </View>
                  </View>
                </Pressable>
              )}

              {/* Cuenta inteligente: only a subscriber's row has a number (the
                  account's own total); for everyone else the balance slot stays
                  empty, never a zero (eng review D8). */}
              {smartAccountRow && (
                <Pressable
                  style={({ pressed }) => [
                    styles.walletCard,
                    pressed && { opacity: 0.7 }
                  ]}
                  onPress={() => { logHomeNav('home', 'wallet_smart'); openSmartEntry(); }}
                  accessibilityRole="button"
                  accessibilityLabel={smartEntry.subscriber
                    ? 'Cuenta inteligente, ' + ((canViewBalance && showBalance && smartEntry.totalUsd !== null)
                      ? formatUsdAmount(smartEntry.totalUsd) : 'saldo oculto')
                    : 'Cuenta inteligente, pagos e inversión automáticos'}
                >
                  <View style={styles.walletCardContent}>
                    <View
                      style={[styles.walletLogoContainer, { backgroundColor: colors.white }]}
                      accessibilityElementsHidden
                      importantForAccessibility="no-hide-descendants"
                    >
                      <CuentaInteligenteMark size={44} />
                    </View>
                    <View style={styles.walletInfo}>
                      <Text style={styles.walletName} numberOfLines={1}>Cuenta inteligente</Text>
                      <Text style={styles.walletSymbol} numberOfLines={2}>
                        {!smartEntry.subscriber && !smartEntry.canSubscribe && smartEntry.designation
                          ? (smartEntry.designation.state === 'pending_acceptance'
                            ? 'Te eligieron como beneficiario' : 'Eres beneficiario')
                          : !smartEntry.subscriber && !smartEntry.canSubscribe && smartEntry.offlineDesignation
                            ? 'Eres beneficiario'
                            : 'Pagos e inversión automáticos'}
                      </Text>
                    </View>
                    <View style={styles.walletBalanceContainer}>
                      {/* Only a subscriber has a number here, and it is the
                          account's own total: a dash while unknown, never zero. */}
                      {smartEntry.subscriber ? (
                        <Text style={styles.walletBalanceText}>
                          {!(canViewBalance && showBalance) ? '••••'
                            : smartEntry.totalUsd === null ? '—'
                            : usdSign + formatFixedFloor(Number(smartEntry.totalUsd), 2)}
                        </Text>
                      ) : null}
                      <Icon name="chevron-right" size={20} color={colors.text.light} />
                    </View>
                  </View>
                </Pressable>
              )}

              {/* CONFIO Wallet */}
              <Pressable
                style={({ pressed }) => [
                  styles.walletCard,
                  pressed && { opacity: 0.7 }
                ]}
                onPress={() => { logHomeNav('home', 'wallet_confio'); navigateToConfioAccount(); }}
              >
                <View style={styles.walletCardContent}>
                  <View style={[styles.walletLogoContainer, { backgroundColor: colors.secondary }]}>
                    <Image source={CONFIOLogo} style={styles.walletLogo} />
                  </View>
                  <View style={styles.walletInfo}>
                    <Text style={styles.walletName}>Confío</Text>
                    <Text style={styles.walletSymbol}>CONFIO</Text>
                  </View>
                  <View style={styles.walletBalanceContainer}>
                    <Text style={styles.walletBalanceText}>
                      {/* Hide balance for employees without viewBalance permission.
                          "—" when the breakdown hasn't answered: unknown, not zero,
                          and never the pending-inclusive legacy number. */}
                      {(activeAccount?.isEmployee && !activeAccount?.employeePermissions?.viewBalance)
                        ? '••••'
                        : !showBalance ? '••••'
                        : confioTotal === null ? '—'
                        : formatFixedFloor(confioTotal, 2)}
                    </Text>
                    <Icon name="chevron-right" size={20} color={colors.text.light} />
                  </View>
                </View>
              </Pressable>

              {/* Inversiones — ONE row for U.S. stocks, Bitcoin and gold
                  (founder 2026-10-19): investments have red days and sit
                  apart from the payment dollar; the breakdown and the
                  deltas live in the Invertir tab. Shown when any surface is
                  enabled or anything is held. Stock eligibility stays
                  authoritative inside the summary (cached holdings never
                  resurrect stocks for a blocked geo). */}
              {investments.visible && (
                <Pressable
                  style={({ pressed }) => [
                    styles.walletCard,
                    pressed && { opacity: 0.7 }
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="Inversiones"
                  accessibilityHint="Abre Invertir"
                  onPress={() => {
                    logHomeNav('home', 'wallet_invest');
                    navigation.navigate('BottomTabs', embedded
                      ? { screen: 'Invest', params: { segment: 'invest', at: Date.now() } } : { screen: 'Invest' });
                  }}
                >
                  <View style={styles.walletCardContent}>
                    {/* A category mark, not a token logo: the row holds
                        stocks, metal and coins (design review 12, S1). */}
                    <View style={[styles.walletLogoContainer, { backgroundColor: colors.white }]}>
                      <InvestMark size={44} />
                    </View>
                    <View style={styles.walletInfo}>
                      <Text style={styles.walletName}>Inversiones</Text>
                      <Text style={styles.walletSymbol} numberOfLines={1}>{investments.subtitle}</Text>
                    </View>
                    <View style={styles.walletBalanceContainer}>
                      <Text style={styles.walletBalanceText}>
                        {!(canViewBalance && showBalance)
                          ? '••••'
                          : !investments.totalKnown ? '—'
                          : `${usdSign}${formatFixedFloor(investments.totalUsd, 2)}`}
                      </Text>
                      <Icon name="chevron-right" size={20} color={colors.text.light} />
                    </View>
                  </View>
                </Pressable>
              )}
            </Animated.View>
          )}
        </View>

        {/* Ghost Input for Referral */}
        {!embedded && referralStatusData?.checkReferralStatus?.canSetReferrer !== false && (
          <View style={styles.ghostInputContainer}>
            <TouchableOpacity onPress={() => setShowReferralInput(true)} style={styles.ghostButton}>
              <Text style={styles.ghostButtonText}>¿Quién te invitó?</Text>
            </TouchableOpacity>
          </View>
        )}
      </ScrollView>


      {overlays}
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.neutral,
  },
  scrollView: {
    flex: 1,
  },
  scrollContent: {
    paddingBottom: 100,
  },
  // Enhanced balance card styles. backgroundColor stays as the flat fallback
  // (skeleton overlay reuses this style without the SVG); overflow hidden
  // clips the gradient/ring to the rounded corners.
  balanceCard: {
    backgroundColor: colors.heroField,
    borderBottomLeftRadius: 32,
    borderBottomRightRadius: 32,
    overflow: 'hidden',
  },
  balanceCardInner: {
    paddingTop: 20,
    paddingBottom: 30,
    paddingHorizontal: 20,
  },
  portfolioHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  portfolioTitleContainer: {
    flex: 1,
  },
  portfolioLabel: {
    fontSize: 16,
    color: 'rgba(255,255,255,0.95)',
    fontWeight: '500',
  },
  portfolioSubLabel: {
    fontSize: 12,
    color: 'rgba(255,255,255,0.7)',
    marginTop: 2,
  },
  portfolioActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  eyeToggle: {
    padding: 6,
    borderRadius: 20,
    backgroundColor: 'rgba(255,255,255,0.15)',
  },
  currencyToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: 'rgba(255,255,255,0.2)',
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 20,
  },
  currencyToggleText: {
    color: colors.white,
    fontSize: 14,
    fontWeight: '600',
    marginRight: 4,
  },
  balanceContainer: {
    flexDirection: 'row',
    alignItems: 'baseline',
    marginBottom: 12,
  },
  currencySymbol: {
    fontSize: 24,
    color: colors.white,
    marginRight: 6,
    fontWeight: '500',
  },
  balanceAmount: {
    fontSize: 42,
    fontWeight: 'bold',
    color: colors.white,
    letterSpacing: -1,
  },
  // Quick actions styles
  heroMonthWrap: {
    marginTop: 14,
    marginBottom: 10,
  },
  heroActions: {
    flexDirection: 'row',
    gap: 12,
    marginTop: 6,
  },
  heroAction: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    height: 52,
    borderRadius: 16,
  },
  heroActionFilled: {
    backgroundColor: colors.white,
    shadowColor: '#064E3B',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.18,
    shadowRadius: 10,
    elevation: 4,
  },
  heroActionGlass: {
    backgroundColor: 'rgba(255,255,255,0.16)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.45)',
  },
  heroActionLabel: {
    fontSize: 16,
    fontWeight: '700',
    color: colors.white,
  },
  heroActionLabelFilled: {
    color: colors.primaryDeep,
  },
  employeeWelcomeSlot: {
    backgroundColor: colors.white,
    marginHorizontal: 20,
    marginTop: -20,
    borderRadius: 20,
    padding: 16,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.08,
    shadowRadius: 12,
    elevation: 5,
  },
  employeeCashLink: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
    paddingVertical: 6,
  },
  employeeCashLinkText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.primaryDark,
  },
  // Wallets section styles
  walletsSection: {
    paddingHorizontal: 20,
    marginTop: 16,
  },
  walletsTitle: {
    fontSize: 20,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 16,
  },
  walletCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    marginBottom: 12,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.04,
    shadowRadius: 6,
    elevation: 2,
  },
  walletCardContent: {
    flexDirection: 'row',
    alignItems: 'center',
    padding: 16,
  },
  walletLogoContainer: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: colors.primaryDark,
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 16,
  },
  ghostInputContainer: {
    marginHorizontal: 20,
    marginBottom: 20,
  },
  ghostButton: {
    padding: 12,
    alignItems: 'center',
  },
  ghostButtonText: {
    color: colors.primary, // Brand green
    fontWeight: '600',
  },


  walletLogo: {
    width: 44,
    height: 44,
    borderRadius: 22,
  },
  walletInfo: {
    flex: 1,
  },
  walletName: {
    fontSize: 17,
    fontWeight: '600',
    color: colors.text.primary,
  },
  walletSymbol: {
    fontSize: 14,
    color: colors.text.secondary,
    marginTop: 2,
  },
  walletBalanceContainer: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  walletBalanceText: {
    fontSize: 18,
    fontWeight: '700',
    color: colors.text.primary,
    marginRight: 8,
  },
  inviteClaimCard: {
    marginHorizontal: 20,
    marginTop: 16,
    marginBottom: 8,
    backgroundColor: '#f0fdf4',
    borderRadius: 16,
    borderWidth: 1,
    borderColor: '#bbf7d0',
    padding: 16,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.05,
    shadowRadius: 8,
    elevation: 2,
  },
  inviteClaimHeader: {
    marginBottom: 12,
  },
  inviteClaimBadge: {
    alignSelf: 'flex-start',
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 12,
    backgroundColor: colors.primary,
    marginBottom: 8,
  },
  inviteClaimBadgeText: {
    color: colors.white,
    fontWeight: 'bold',
    fontSize: 12,
    letterSpacing: 0.3,
  },
  inviteClaimTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 4,
  },
  inviteClaimSubtitle: {
    fontSize: 13,
    color: colors.text.secondary,
    lineHeight: 18,
  },
  inviteClaimButton: {
    marginTop: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    backgroundColor: colors.primary,
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 12,
    shadowColor: colors.primary,
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.2,
    shadowRadius: 4,
    elevation: 3,
  },
  inviteClaimButtonText: {
    color: colors.white,
    fontWeight: 'bold',
    fontSize: 14,
    letterSpacing: 0.3,
  },
  inviteClaimError: {
    color: colors.error.icon,
    marginTop: 8,
    fontSize: 13,
    textAlign: 'center',
  },
  inviteClaimSuccess: {
    color: colors.primaryDark,
    marginTop: 8,
    fontSize: 13,
    textAlign: 'center',
  },
  payrollCard: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#EEF2FF',
    borderRadius: 12,
    paddingVertical: 12,
    paddingHorizontal: 12,
    borderWidth: 1,
    borderColor: colors.border,
    shadowColor: '#0F172A',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.05,
    shadowRadius: 8,
    elevation: 2,
  },
  payrollIconWrap: {
    width: 40,
    height: 40,
    borderRadius: 14,
    backgroundColor: colors.secondary,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 12,
  },
  payrollTitle: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  payrollSubtitle: { fontSize: 13, color: colors.text.secondary, marginTop: 2 },
  // Loading state
  loadingText: {
    color: colors.white,
    fontSize: 18,
    textAlign: 'center',
    marginTop: 40,
  },
  // Employee welcome styles
  employeeWelcomeContainer: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: 16,
  },
  employeeWelcomeIcon: {
    width: 56,
    height: 56,
    borderRadius: 28,
    backgroundColor: '#f3e8ff',
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 12,
  },
  employeeWelcomeTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 8,
    textAlign: 'center',
  },
  employeeWelcomeText: {
    fontSize: 14,
    color: colors.text.secondary,
    textAlign: 'center',
    paddingHorizontal: 20,
    lineHeight: 20,
  },
  // CONFIO Presale Banner styles
  presaleBanner: {
    marginHorizontal: 20,
    marginTop: 16,
    marginBottom: 8,
  },
  presaleBannerContent: {
    backgroundColor: colors.neutral,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.border,
    padding: 16,
    flexDirection: 'row',
    alignItems: 'center',
    shadowColor: colors.secondary,
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.1,
    shadowRadius: 8,
    elevation: 3,
  },
  presaleBannerLeft: {
    flex: 1,
    marginRight: 12,
  },
  presaleBadge: {
    backgroundColor: colors.secondary,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 12,
    alignSelf: 'flex-start',
    marginBottom: 8,
  },
  presaleBadgeText: {
    color: colors.white,
    fontSize: 12,
    fontWeight: 'bold',
  },
  presaleBannerTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 4,
  },
  presaleBannerSubtitle: {
    fontSize: 13,
    color: colors.text.secondary,
    lineHeight: 18,
  },
  presaleBannerRight: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  presaleBannerLogo: {
    width: 32,
    height: 32,
    borderRadius: 16,
  },
  presaleDetailsLink: {
    color: colors.secondary,
    fontWeight: '600',
    fontSize: 13,
  },
  // Legacy styles kept for compatibility
  content: {
    flex: 1,
  },
  header: {
    paddingTop: 56,
    paddingBottom: 32,
    paddingHorizontal: 20,
    borderBottomLeftRadius: 32,
    borderBottomRightRadius: 32,
    width: '100%',
  },
}); 
