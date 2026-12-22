import React from 'react';
import {
  ActivityIndicator,
  AppState,
  RefreshControl,
  ScrollView,
  StyleSheet,
  TouchableOpacity,
  View,
} from 'react-native';
import { Text } from '../components/common/AppText';
import { CompositeNavigationProp, NavigationProp, RouteProp, useFocusEffect, useNavigation, useRoute } from '@react-navigation/native';
import { gql, useMutation, useQuery } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';

import { Header } from '../navigation/Header';
import { MainStackParamList, RootStackParamList } from '../types/navigation';
import { GET_BUSINESS_KYC_STATUS, GET_ME, GET_MY_IDENTITY_STATUS, GET_MY_PERSONAL_KYC_STATUS } from '../apollo/queries';
import { isRampBlockedCountry } from '../config/env';
import {
  CREATE_DIDIT_BROWSER_VERIFICATION_SESSION,
  CREATE_DIDIT_VERIFICATION_SESSION,
  RESUME_DIDIT_VERIFICATION,
  SYNC_DIDIT_VERIFICATION_SESSION,
} from '../apollo/mutations';
import { useAccount } from '../contexts/AccountContext';
import { getDiditErrorMessage, getDiditResultSessionId, openDiditSessionUrl, startDiditVerification } from '../services/diditService';
import { verificationReport } from '../services/verificationReport';
import { countryName } from '../config/localRails';
import { AnalyticsService } from '../services/analyticsService';
import { colors } from '../config/theme';
import { Button } from '../components/common/Button';
import { InlineBanner } from '../components/common/InlineBanner';
import { reportGuideTap, requestGuideRefresh, useGuideAnchor } from '../assistant/guidePointer';

// Its own document: an older server without the field fails only this list,
// and the screen falls back to the single verification status.
const MY_IDENTITY_DOCUMENTS = gql`
  query MyIdentityDocuments {
    myIdentityDocuments {
      id
      documentType
      issuingCountry
      status
      rejectedReason
      isAdditional
      verifiedAt
      localCountries
    }
  }
`;

// Its own document too: an older server without these fields keeps the list
// above working, and every document simply reads as under review.
const MY_IDENTITY_DOCUMENT_ACTIONS = gql`
  query MyIdentityDocumentActions {
    myIdentityDocuments {
      id
      actionRequired
      actionDetail
    }
  }
`;

const DIDIT_SESSION_ID = /^[A-Za-z0-9_-]+$/;

// The server's own message, never a raw GraphQL or transport error.
function userFacingMessage(error: any): string | null {
  return error?.graphQLErrors?.length || error?.networkError ? null : error?.message || null;
}

type NormalizedStatus = 'unverified' | 'pending' | 'verified' | 'rejected';
type DisplayStatus = NormalizedStatus | 'action';

type IdentityDocument = {
  id: string;
  documentType: string;
  issuingCountry: string;
  status: string;
  rejectedReason?: string | null;
  isAdditional: boolean;
  verifiedAt: string | null;
  localCountries: string[];
};

// The three things verification unlocks, explained once, in the same order
// every document card uses below.
const FEATURES = {
  rewards: {
    icon: 'gift',
    title: 'Recompensas',
    body: 'Reclama los $CONFIO que ya ganaste.',
  },
  ramps: {
    icon: 'repeat',
    title: 'Recargar y retirar',
    body: 'Recargar es comprar dólares digitales desde tu banco. Retirar es pasarlos de vuelta a tu banco.',
  },
  local: {
    icon: 'globe',
    title: 'Cuentas locales',
    body: 'Tu propia llave Bre-B, CLABE, Pix o CVU para recibir y enviar en moneda local.',
  },
} as const;
type FeatureKey = keyof typeof FEATURES;

// Local accounts the app can open today, in the order people look for them.
const LOCAL_ACCOUNTS = ['CO', 'MX', 'BR', 'AR'];

// What people call the ID in each country; a passport is a passport everywhere.
const ID_NAME: Record<string, string> = {
  AR: 'DNI', PE: 'DNI', MX: 'INE', BR: 'RG', CO: 'Cédula', VE: 'Cédula', EC: 'Cédula', PY: 'Cédula',
  UY: 'Cédula', CL: 'Cédula', BO: 'Cédula',
};

function documentLabel(doc: IdentityDocument): string {
  if (doc.documentType === 'passport') return 'Pasaporte';
  if (doc.documentType === 'drivers_license') return 'Licencia de conducir';
  if (doc.documentType === 'foreign_id') return 'Documento de extranjería';
  return ID_NAME[doc.issuingCountry] || 'Documento de identidad';
}

function normalizeStatus(value?: string | null): NormalizedStatus {
  const normalized = (value || '').trim().toLowerCase();
  if (['pending', 'submitted', 'in_review', 'in review', 'review required', 'in progress', 'awaiting user', 'resubmission requested', 'resubmission required', 'resub_requested', 'resubmitted', 'awaiting_user'].includes(normalized)) return 'pending';
  if (['verified', 'approved', 'completed', 'success'].includes(normalized)) return 'verified';
  if (['rejected', 'declined', 'failed', 'denied'].includes(normalized)) return 'rejected';
  return 'unverified';
}

const STATUS_META: Record<DisplayStatus, { label: string; color: string; bg: string; icon: string }> = {
  verified: { label: 'Verificado', color: colors.success, bg: colors.successLight, icon: 'check-circle' },
  pending: { label: 'En revisión', color: colors.warning.icon, bg: colors.warningLight, icon: 'clock' },
  action: { label: 'Falta un paso', color: colors.warning.icon, bg: colors.warningLight, icon: 'alert-circle' },
  rejected: { label: 'Rechazado', color: colors.danger, bg: colors.dangerLight, icon: 'x-circle' },
  unverified: { label: 'Sin verificar', color: colors.info, bg: colors.infoLight, icon: 'shield' },
};

const joinNames = (names: string[]) =>
  names.length > 1 ? `${names.slice(0, -1).join(', ')} y ${names[names.length - 1]}` : names[0] || '';

function StatusPill({ status }: { status: DisplayStatus }) {
  const meta = STATUS_META[status];
  return (
    <View style={[styles.statusPill, { backgroundColor: meta.bg }]}>
      <Icon name={meta.icon} size={13} color={meta.color} />
      <Text style={[styles.statusPillText, { color: meta.color }]}>{meta.label}</Text>
    </View>
  );
}

type Capability = { feature: FeatureKey; allowed: boolean; detail: string };

/**
 * What one verified document opens, feature by feature, described the same
 * way whichever country issued it. Recargar/Retirar follow the document's
 * own country (the server's verifiedDocumentCountries: a document issued by
 * the order's country, a passport only where the rail takes one), never the
 * phone's country.
 */
function capabilities(doc: IdentityDocument, rampCountries: string[]): Capability[] {
  const issuer = (doc.issuingCountry || '').toUpperCase();
  const issuerName = issuer ? countryName(issuer) : '';
  // Per document, like the server's rail_accepts_document: a passport opens
  // Recargar/Retirar only in Colombia, even when another document from the
  // same country does.
  const passportBlocked = doc.documentType === 'passport' && issuer !== 'CO';
  const ramps: Capability = isRampBlockedCountry(issuer)
    ? { feature: 'ramps', allowed: false, detail: `Aún no disponible${issuerName ? ` en ${issuerName}` : ''}.` }
    : rampCountries.includes(issuer) && !passportBlocked
    ? { feature: 'ramps', allowed: true, detail: issuerName ? `Con bancos de ${issuerName}.` : 'Con bancos de tu país.' }
    : doc.documentType === 'passport'
      ? { feature: 'ramps', allowed: false, detail: 'Con pasaporte, solo en Colombia. Agrega tu documento nacional.' }
      : { feature: 'ramps', allowed: false, detail: `Aún no disponible${issuerName ? ` en ${issuerName}` : ''}.` };
  const open = LOCAL_ACCOUNTS.filter(country => doc.localCountries.includes(country)).map(countryName);
  const local: Capability = open.length
    ? { feature: 'local', allowed: true, detail: `En ${joinNames(open)}.` }
    : {
      feature: 'local', allowed: false,
      detail: doc.issuingCountry === 'VE'
        ? 'No se aceptan con este documento. Agrega un pasaporte o un documento de otro país.'
        : 'No disponibles con este documento.',
    };
  return [
    { feature: 'rewards', allowed: true, detail: 'Incluidas.' },
    ramps,
    local,
  ];
}

const VerificationScreen = () => {
  const navigation = useNavigation<CompositeNavigationProp<NavigationProp<MainStackParamList>, NavigationProp<RootStackParamList>>>();
  const route = useRoute<RouteProp<MainStackParamList, 'Verification'>>();
  const { activeAccount } = useAccount();
  const isBusinessAccount = (activeAccount?.type || '').toLowerCase() === 'business';
  // Where each document opens Recargar/Retirar (by its own country).
  const { data: identityData, refetch: refetchIdentity } = useQuery(GET_MY_IDENTITY_STATUS, { fetchPolicy: 'network-only' });
  const rampCountries: string[] = (identityData?.myIdentityStatus?.verifiedDocumentCountries || [])
    .map((code: string) => String(code || '').toUpperCase());

  const { data: meData, refetch: refetchMe, loading: meLoading } = useQuery(GET_ME, { fetchPolicy: 'network-only' });
  const { data: personalKycData, refetch: refetchPersonalKyc, loading: personalLoading } = useQuery(GET_MY_PERSONAL_KYC_STATUS, { fetchPolicy: 'network-only' });
  const { data: bizKycData, refetch: refetchBizKyc, loading: businessLoading } = useQuery(
    GET_BUSINESS_KYC_STATUS,
    {
      variables: { businessId: activeAccount?.business?.id || '' },
      skip: !isBusinessAccount || !activeAccount?.business?.id,
      fetchPolicy: 'network-only',
    },
  );
  const documentsQuery = useQuery(MY_IDENTITY_DOCUMENTS, {
    skip: isBusinessAccount, fetchPolicy: 'network-only', errorPolicy: 'all',
  });
  const refetchDocuments = documentsQuery.refetch;
  const documents: IdentityDocument[] | null = documentsQuery.data?.myIdentityDocuments || null;
  const actionsQuery = useQuery(MY_IDENTITY_DOCUMENT_ACTIONS, {
    skip: isBusinessAccount, fetchPolicy: 'network-only', errorPolicy: 'all',
  });
  const refetchActions = actionsQuery.refetch;
  // Document id → what it asks of the person; absent when Didit is not waiting for them.
  const documentActions = new Map<string, string>(
    (actionsQuery.data?.myIdentityDocuments || [])
      .filter((doc: any) => doc?.actionRequired)
      .map((doc: any) => [doc.id, doc.actionDetail || 'Necesitamos que repitas un paso de tu verificación.']),
  );

  const [createDiditSession] = useMutation(CREATE_DIDIT_VERIFICATION_SESSION);
  const [syncDiditSession] = useMutation(SYNC_DIDIT_VERIFICATION_SESSION);
  const [createDiditBrowserSession] = useMutation(CREATE_DIDIT_BROWSER_VERIFICATION_SESSION);
  const [resumeDiditVerification] = useMutation(RESUME_DIDIT_VERIFICATION);
  // True while the user verifies on Didit's page in the browser: the next return
  // to the app refreshes once. Didit's redirect back is synced separately below.
  const awaitingBrowserRef = React.useRef(false);
  // The active account is null until AccountContext loads; a redirect that
  // cold-started the app must wait for it to know personal from business.
  const accountReady = !!activeAccount;

  const [isLaunchingDidit, setIsLaunchingDidit] = React.useState(false);
  const [isRefreshing, setIsRefreshing] = React.useState(false);
  const [isSyncingRedirect, setIsSyncingRedirect] = React.useState(false);
  const [banner, setBanner] = React.useState<{ message: string; variant: 'error' | 'success' | 'info' | 'warning' } | null>(null);
  const dismissBanner = React.useCallback(() => setBanner(null), []);

  const personalStatus = normalizeStatus(personalKycData?.myPersonalKycStatus?.status || meData?.me?.verificationStatus);
  const businessStatus = normalizeStatus(bizKycData?.businessKycStatus?.status);
  const effectiveStatus = isBusinessAccount
    ? businessStatus
    : personalStatus;
  const effectiveDetail = isBusinessAccount
    ? bizKycData?.businessKycStatus?.statusDetail
    : personalKycData?.myPersonalKycStatus?.statusDetail;
  const isBusy = isLaunchingDidit || isRefreshing || isSyncingRedirect;
  const isInitialLoading = meLoading || personalLoading || businessLoading
    || (!isBusinessAccount && documentsQuery.loading && !documents);

  // Resolves to the refreshed documents (null when unknown).
  const refreshStatuses = React.useCallback(async (): Promise<IdentityDocument[] | null> => {
    setIsRefreshing(true);
    try {
      const [, , , docs] = await Promise.all([
        refetchMe(),
        refetchPersonalKyc(),
        isBusinessAccount && refetchBizKyc ? refetchBizKyc() : Promise.resolve(),
        isBusinessAccount ? Promise.resolve(undefined) : refetchDocuments().catch(() => undefined),
        isBusinessAccount ? Promise.resolve(undefined) : refetchActions().catch(() => undefined),
        // Where each document works: its own failure (an older server) never
        // stops the rest of the refresh.
        refetchIdentity().catch(() => undefined),
      ]);
      requestGuideRefresh();
      return (docs as any)?.data?.myIdentityDocuments || null;
    } finally {
      setIsRefreshing(false);
    }
  }, [isBusinessAccount, refetchBizKyc, refetchMe, refetchPersonalKyc, refetchDocuments, refetchActions, refetchIdentity]);

  useFocusEffect(
    React.useCallback(() => {
      refreshStatuses().catch(() => {});
    }, [refreshStatuses]),
  );

  const syncSessionAndRefresh = React.useCallback(async (sessionId: string) => {
    const { data } = await syncDiditSession({ variables: { sessionId } });
    const result = data?.syncDiditVerificationSession;
    if (!result?.success) {
      throw new Error(result?.error || 'No se pudo sincronizar la decisión de Didit.');
    }
    const docs = await refreshStatuses();
    const normalized = normalizeStatus(result.verificationStatus);
    // A document of another country, back from the browser: not the user's
    // identity verification, so neither its copy nor its conversion events.
    const verificationId = result.verification?.id;
    const synced = verificationId ? docs?.find(doc => doc.id === String(verificationId)) : undefined;
    const additional = synced?.isAdditional ? synced : undefined;
    if (additional) {
      if (normalized === 'verified') {
        setBanner({ variant: 'success', message: 'Listo: tu documento quedó verificado.' });
      } else if (normalized === 'rejected') {
        setBanner({ variant: 'error', message: additional.rejectedReason || 'No pudimos verificar este documento.' });
      } else {
        setBanner({ variant: 'info', message: 'Estamos revisando tu documento. Te avisaremos apenas termine.' });
      }
      return;
    }
    const detail = result.statusDetail || result.verification?.statusDetail;
    // Identity copy and conversion events only when the refreshed documents
    // confirm the primary one; an unknown document (refetch failed) is neither.
    if (normalized === 'verified' && !isBusinessAccount && !synced) {
      setBanner({ variant: 'success', message: 'Listo: tu verificación quedó registrada.' });
    } else if (normalized === 'verified') {
      const analyticsParams = { method: 'didit', provider: 'didit', verification_status: 'verified', session_id: sessionId };
      void AnalyticsService.logEvent('generate_lead', analyticsParams);
      void AnalyticsService.logEvent('didit_verified', analyticsParams);
      setBanner({ variant: 'success', message: detail || (isBusinessAccount ? 'Tu negocio quedó verificado correctamente.' : 'Tu identidad quedó verificada correctamente.') });
    } else if (normalized === 'pending') {
      setBanner({ variant: 'info', message: detail || 'Didit recibió tu sesión. Te avisaremos cuando termine la revisión.' });
    } else if (normalized === 'rejected') {
      setBanner({ variant: 'error', message: detail || 'La sesión fue rechazada. Puedes intentar nuevamente.' });
    } else {
      setBanner({ variant: 'info', message: detail || 'La sesión se creó, pero Didit todavía no devolvió un resultado final.' });
    }
  }, [isBusinessAccount, refreshStatuses, syncDiditSession]);

  React.useEffect(() => {
    const listener = AppState.addEventListener('change', state => {
      if (state !== 'active' || !(isBusinessAccount || awaitingBrowserRef.current)) return;
      awaitingBrowserRef.current = false;
      refreshStatuses().catch(() => {});
    });
    return () => listener.remove();
  }, [isBusinessAccount, refreshStatuses]);

  // Didit's redirect back (confio://verification?verificationSessionId=…)
  // reaches this screen as route params through the navigation linking config,
  // warm or cold start alike. Sync the session it names; the server checks it
  // belongs to this user. Business keeps its webhook + refresh.
  const redirectedSessionId = route.params?.verificationSessionId;
  const handledRedirectRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    // The active account is unknown until AccountContext loads.
    if (!redirectedSessionId) {
      // Params cleared: a later redirect for the same session is new again.
      handledRedirectRef.current = null;
      return;
    }
    if (!accountReady || handledRedirectRef.current === redirectedSessionId) return;
    handledRedirectRef.current = redirectedSessionId;
    navigation.setParams({ verificationSessionId: undefined, status: undefined } as any);
    if (isBusinessAccount || !DIDIT_SESSION_ID.test(redirectedSessionId)) return;
    awaitingBrowserRef.current = false;
    setIsSyncingRedirect(true);
    // A redirect the server will not sync here (e.g. a business KYB session
    // while the personal account is active) is not the user's to fix: refresh
    // quietly and let the webhook record the decision.
    syncSessionAndRefresh(redirectedSessionId)
      .catch(() => {
        setBanner(null);
        refreshStatuses().catch(() => {});
      })
      .finally(() => setIsSyncingRedirect(false));
  }, [accountReady, isBusinessAccount, navigation, redirectedSessionId, refreshStatuses, syncSessionAndRefresh]);

  // A browser session belongs to the account that started it.
  React.useEffect(() => { awaitingBrowserRef.current = false; }, [isBusinessAccount]);

  // Business verification resumes its pending hosted session; personal
  // verification starts a new native session.
  const guideAnchor = useGuideAnchor('verify_start');
  // Counts blurs and unmounts, so a start can tell the user left meanwhile,
  // even if they came back (or the screen was torn down without a blur). A
  // layout effect: its cleanup runs during the unmount commit itself, not later.
  const blurCountRef = React.useRef(0);
  React.useLayoutEffect(() => {
    const unsubscribe = navigation.addListener('blur', () => { blurCountRef.current += 1; });
    return () => {
      unsubscribe();
      blurCountRef.current += 1;
    };
  }, [navigation]);
  const handleStartDidit = React.useCallback(async () => {
    const blursAtStart = blurCountRef.current;
    setIsLaunchingDidit(true);
    awaitingBrowserRef.current = false;
    // Personal checks only: a business continues on Didit's page, not in the SDK.
    const report = isBusinessAccount ? null : verificationReport();
    try {
      const { data } = await createDiditSession();
      const result = data?.createDiditVerificationSession;
      if (!result?.success || !result?.session?.sessionId) {
        throw new Error(result?.error || 'No se pudo crear la sesión de Didit.');
      }
      const createdSessionId = result.session.sessionId;
      if (isBusinessAccount) {
        await openDiditSessionUrl(result.session.sessionUrl, 'No se recibió un enlace seguro para verificar tu negocio.');
        setBanner({ variant: 'info', message: 'Completa los datos del negocio, sus documentos y las verificaciones de sus representantes en Didit. Al volver, actualiza esta pantalla para ver el resultado.' });
        await refreshStatuses();
        return;
      }
      // Left while the session was being created (even if back by now): never
      // open Didit over another screen, nor unasked after a return.
      if (!navigation.isFocused() || blurCountRef.current !== blursAtStart) {
        report?.end('failed');
        return;
      }
      const sdkResult = await startDiditVerification(result.session.sessionToken, report?.launched);
      if (sdkResult?.type === 'cancelled') {
        report?.end('cancelled');
        setBanner({ variant: 'warning', message: 'Cancelaste la verificación antes de terminarla.' });
        return;
      }
      if (sdkResult?.type === 'failed') {
        throw new Error(getDiditErrorMessage(sdkResult) || 'No se pudo completar la verificación con Didit.');
      }
      const resolvedSessionId = getDiditResultSessionId(sdkResult, createdSessionId);
      if (!resolvedSessionId) {
        throw new Error('Didit no devolvió el identificador de sesión.');
      }
      report?.end('completed');
      await syncSessionAndRefresh(resolvedSessionId);
    } catch (error: any) {
      report?.end('failed');
      setBanner({ variant: 'error', message: error?.message || 'No se pudo completar la verificación con Didit.' });
    } finally {
      setIsLaunchingDidit(false);
    }
  }, [createDiditSession, isBusinessAccount, navigation, refreshStatuses, syncSessionAndRefresh]);

  // Fallback for devices where the in-app camera stays black: the same
  // verification on Didit's page, using the browser's camera.
  const handleStartDiditInBrowser = React.useCallback(async () => {
    setIsLaunchingDidit(true);
    try {
      const { data } = await createDiditBrowserSession();
      const result = data?.createDiditVerificationSession;
      const sessionId = result?.session?.sessionId;
      if (!result?.success || !sessionId) {
        throw new Error(result?.error || 'No se pudo crear la sesión de Didit.');
      }
      awaitingBrowserRef.current = true;
      await openDiditSessionUrl(result.session.sessionUrl, 'No se recibió un enlace seguro para verificarte en el navegador.');
      setBanner({ variant: 'info', message: 'Termina la verificación en tu navegador. Al volver, actualizaremos tu estado.' });
    } catch (error: any) {
      awaitingBrowserRef.current = false;
      // A server without `inBrowser` rejects the document (HTTP 400, surfaced by
      // Apollo as a network error).
      setBanner({ variant: 'error', message: userFacingMessage(error) || 'No se pudo abrir la verificación en el navegador.' });
    } finally {
      setIsLaunchingDidit(false);
    }
  }, [createDiditBrowserSession]);

  // A reviewer sent this document back: Didit's page reopens the same session
  // with only the requested steps, so nothing starts over.
  const handleResumeDidit = React.useCallback(async (verificationId: string) => {
    setIsLaunchingDidit(true);
    try {
      const { data } = await resumeDiditVerification({ variables: { verificationId } });
      const result = data?.resumeDiditVerification;
      if (!result?.success) {
        await refreshStatuses().catch(() => null);
        throw new Error(result?.error || 'No se pudo abrir la verificación.');
      }
      awaitingBrowserRef.current = true;
      await openDiditSessionUrl(result.sessionUrl, 'No se recibió un enlace seguro para continuar tu verificación.');
      setBanner({ variant: 'info', message: 'Termina la verificación en tu navegador. Al volver, actualizaremos tu estado.' });
    } catch (error: any) {
      awaitingBrowserRef.current = false;
      setBanner({ variant: 'error', message: userFacingMessage(error) || 'No se pudo abrir la verificación.' });
    } finally {
      setIsLaunchingDidit(false);
    }
  }, [refreshStatuses, resumeDiditVerification]);

  const browserFallback = (
    <TouchableOpacity onPress={handleStartDiditInBrowser} disabled={isBusy} accessibilityRole="button" style={styles.inlineAction}>
      <Icon name="globe" size={15} color={colors.primaryDark} />
      <Text style={styles.inlineActionText}>¿La cámara no se abre? Verifícate en el navegador</Text>
    </TouchableOpacity>
  );

  const openOtherDocument = () => (navigation as any).navigate('AdditionalDocument', { idCountry: '', documentTypes: ['P', 'ID', 'DL'] });

  const list = documents || [];
  const verifiedCount = list.filter(doc => doc.status === 'verified').length;
  const hasPending = list.some(doc => doc.status === 'pending');
  const needsAction = list.some(doc => documentActions.has(doc.id));
  const hasCountryAttempt = list.some(doc => !doc.isAdditional);
  // One browser fallback per screen: on the first country document not yet
  // verified. Under review too: "¿Te equivocaste?" already starts a second
  // session there, and a camera that will not open needs the same way out.
  const browserFallbackDocId = list.find(doc => !doc.isAdditional
    && normalizeStatus(doc.status) !== 'verified' && !documentActions.has(doc.id))?.id;

  // ─── Pieces ───

  const summary = (() => {
    const status: DisplayStatus = verifiedCount ? 'verified' : needsAction ? 'action' : hasPending ? 'pending' : effectiveStatus;
    const title = verifiedCount
      ? (verifiedCount === 1 ? 'Tienes 1 documento verificado' : `Tienes ${verifiedCount} documentos verificados`)
      : needsAction ? 'Falta un paso en tu verificación'
        : hasPending ? 'Estamos revisando tu documento' : 'Verifica tu identidad';
    // The last attempt ended without a result: say why (the session timed
    // out, it was left unfinished, or the document expired).
    const ended = !isBusinessAccount
      && (personalKycData?.myPersonalKycStatus?.status || '').toLowerCase() === 'expired'
      ? effectiveDetail
      : null;
    const body = verifiedCount
      ? 'Abajo ves qué habilita cada uno. Puedes agregar otro documento cuando quieras.'
      : needsAction
        ? 'Repite solo lo que te pedimos. No tienes que empezar de nuevo.'
      : hasPending
        ? 'Suele tardar pocos minutos. Mientras tanto, puedes enviar otra verificación si te equivocaste.'
        : ended || 'Con un documento verificado desbloqueas recompensas, recargas y retiros, y cuentas locales.';
    return (
      <View style={styles.summaryCard}>
        <View style={styles.summaryTop}>
          <View style={styles.summaryIcon}>
            <Icon name="shield" size={22} color={colors.primaryDark} />
          </View>
          <StatusPill status={status} />
        </View>
        <Text style={styles.summaryTitle}>{title}</Text>
        <Text style={styles.summaryBody}>{body}</Text>
      </View>
    );
  })();

  const featureGuide = (
    <View style={styles.section}>
      <Text style={styles.sectionLabel}>Qué desbloqueas</Text>
      <View style={styles.card}>
        {(Object.keys(FEATURES) as FeatureKey[]).map((key, index) => (
          <View key={key} style={[styles.guideRow, index > 0 && styles.divided]}>
            <View style={styles.featureIcon}>
              <Icon name={FEATURES[key].icon} size={18} color={colors.primaryDark} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.featureTitle}>{FEATURES[key].title}</Text>
              <Text style={styles.featureBody}>{FEATURES[key].body}</Text>
            </View>
          </View>
        ))}
      </View>
    </View>
  );

  const renderDocument = (doc: IdentityDocument) => {
    const status = normalizeStatus(doc.status);
    const actionDetail = documentActions.get(doc.id);
    const country = doc.issuingCountry ? countryName(doc.issuingCountry) : '';
    const retry = doc.isAdditional ? openOtherDocument : handleStartDidit;
    return (
      <View key={doc.id} style={styles.card}>
        <View style={styles.documentHeader}>
          <View style={styles.documentIcon}>
            <Icon name={doc.documentType === 'passport' ? 'book' : 'credit-card'} size={18} color={colors.primaryDark} />
          </View>
          <View style={{ flex: 1 }}>
            <Text style={styles.documentTitle}>
              {country || status === 'verified' ? `${documentLabel(doc)}${country ? ` · ${country}` : ''}` : 'Tu documento'}
            </Text>
          </View>
          <StatusPill status={actionDetail ? 'action' : status} />
        </View>

        {status === 'verified' ? (
          <View style={styles.capabilityList}>
            {capabilities(doc, rampCountries).map(item => (
              <View key={item.feature} style={styles.capabilityRow}>
                <View style={[styles.capabilityMark, item.allowed ? styles.markYes : styles.markNo]}>
                  <Icon name={item.allowed ? 'check' : 'minus'} size={14} color={item.allowed ? colors.white : colors.textSecondary} />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={[styles.capabilityTitle, !item.allowed && styles.muted]}>{FEATURES[item.feature].title}</Text>
                  <Text style={styles.capabilityDetail}>{item.detail}</Text>
                </View>
              </View>
            ))}
          </View>
        ) : actionDetail ? (
          <>
            <Text style={styles.note}>{actionDetail}</Text>
            <Button
              title="Continuar verificación"
              onPress={() => handleResumeDidit(doc.id)}
              loading={isLaunchingDidit}
              disabled={isBusy}
              icon={<Icon name="arrow-up-right" size={18} color={colors.white} />}
            />
            <TouchableOpacity onPress={retry} disabled={isBusy} accessibilityRole="button" style={styles.inlineAction}>
              <Icon name="refresh-cw" size={15} color={colors.primaryDark} />
              <Text style={styles.inlineActionText}>¿Prefieres empezar de nuevo? Envía otra verificación</Text>
            </TouchableOpacity>
          </>
        ) : status === 'pending' ? (
          <>
            <Text style={styles.note}>Estamos revisando este documento. Te avisaremos apenas termine.</Text>
            <TouchableOpacity onPress={retry} disabled={isBusy} accessibilityRole="button" style={styles.inlineAction}>
              <Icon name="refresh-cw" size={15} color={colors.primaryDark} />
              <Text style={styles.inlineActionText}>¿Te equivocaste? Envía otra verificación</Text>
            </TouchableOpacity>
          </>
        ) : (
          <>
            <Text style={styles.note}>
              {doc.rejectedReason || 'No pudimos verificar este documento. Inténtalo de nuevo o contacta a soporte si el problema continúa.'}
            </Text>
            <TouchableOpacity onPress={retry} disabled={isBusy} accessibilityRole="button" style={styles.inlineAction}>
              <Icon name="refresh-cw" size={15} color={colors.primaryDark} />
              <Text style={styles.inlineActionText}>Intentar de nuevo</Text>
            </TouchableOpacity>
          </>
        )}
        {doc.id === browserFallbackDocId ? browserFallback : null}
      </View>
    );
  };

  const addDocument = (
    <View style={styles.section}>
      <Text style={styles.sectionLabel}>{verifiedCount ? 'Agregar otro documento' : 'Elige tu documento'}</Text>
      {/* One way in, whatever country issued the document. The first
          verification starts the account's own session; later ones are added
          alongside it (the server keeps that distinction, the person never
          needs to). */}
      <Text style={styles.hint}>Ten tu documento a mano: toma unos 2 minutos.</Text>
      <TouchableOpacity ref={guideAnchor} style={styles.optionCard} onPress={() => {
        reportGuideTap('verify_start');
        (hasCountryAttempt ? openOtherDocument : handleStartDidit)();
      }}
        disabled={isBusy} accessibilityRole="button">
        <View style={styles.documentIcon}>
          {isLaunchingDidit
            ? <ActivityIndicator color={colors.primaryDark} />
            : <Icon name="credit-card" size={18} color={colors.primaryDark} />}
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.optionTitle}>Documento de identidad o pasaporte</Text>
          <Text style={styles.optionBody}>
            De cualquier país. Recompensas, recargar y retirar donde tu documento se acepte, y cuentas locales.
          </Text>
        </View>
        <Icon name="chevron-right" size={20} color={colors.textSecondary} />
      </TouchableOpacity>
      {/* Not before the documents load: a first document under review must not race a new session. */}
      {!hasCountryAttempt && !isInitialLoading ? browserFallback : null}
      <Text style={styles.hint}>Tus datos deben coincidir en todos tus documentos: mismo nombre y fecha de nacimiento.</Text>
      {/* Consent for Confío's own use of the selfie (Didit's screen covers only Didit). */}
      <Text style={styles.consent}>
        Al continuar, aceptas que usemos tu selfie para verificar tu identidad y, más adelante, para confirmar con
        tu rostro que eres tú.{' '}
        <Text style={styles.consentLink} accessibilityRole="link"
          onPress={() => navigation.navigate('LegalDocument', { docType: 'privacy' })}>
          Política de privacidad
        </Text>
      </Text>
    </View>
  );

  const howItWorks = (
    <View style={styles.section}>
      <Text style={styles.sectionLabel}>Cómo funciona</Text>
      <View style={styles.card}>
        {[
          'Abres una verificación segura dentro de la app.',
          'Tomas una foto de tu documento y una selfie. Son unos 2 minutos.',
          'Te avisamos cuando termine la revisión.',
        ].map((text, index) => (
          <View key={text} style={[styles.stepRow, index > 0 && styles.divided]}>
            <View style={styles.stepNumber}>
              <Text style={styles.stepNumberText}>{index + 1}</Text>
            </View>
            <Text style={styles.stepText}>{text}</Text>
          </View>
        ))}
      </View>
    </View>
  );

  // Business accounts: the company's verification, as before.
  const businessView = (
    <View style={styles.card}>
      <View style={styles.documentHeader}>
        <View style={styles.documentIcon}>
          <Icon name="briefcase" size={18} color={colors.primaryDark} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.documentTitle}>{activeAccount?.business?.name || 'Tu negocio'}</Text>
          <Text style={styles.documentSubtitle}>Verificación del negocio (KYB)</Text>
        </View>
        <StatusPill status={effectiveStatus} />
      </View>
      <Text style={styles.note}>
        {effectiveStatus === 'verified'
          ? 'Tu negocio está verificado.'
          : effectiveStatus === 'rejected'
            ? effectiveDetail || 'No pudimos verificar tu negocio. Contacta a soporte si necesitas ayuda antes de volver a intentarlo.'
          : effectiveStatus === 'pending'
            ? effectiveDetail || 'Continúa la verificación de tu negocio o espera el resultado de la revisión.'
            : 'Completa los datos de la empresa, sus documentos y la verificación de sus representantes y propietarios.'}
      </Text>
      {effectiveStatus !== 'verified' ? (
        <Button
          title={effectiveStatus === 'pending' ? 'Continuar verificación del negocio' : 'Verificar mi negocio'}
          onPress={handleStartDidit}
          loading={isLaunchingDidit}
          disabled={isBusy}
          icon={<Icon name="arrow-up-right" size={18} color={colors.white} />}
        />
      ) : null}
    </View>
  );

  // An older server without the documents list: the single status, unchanged.
  const fallbackView = (
    <View style={styles.card}>
      <View style={styles.documentHeader}>
        <View style={styles.documentIcon}>
          <Icon name="shield" size={18} color={colors.primaryDark} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.documentTitle}>Tu identidad</Text>
          <Text style={styles.documentSubtitle}>Verificación con Didit</Text>
        </View>
        <StatusPill status={effectiveStatus} />
      </View>
      {effectiveStatus === 'rejected' ? (
        <Text style={styles.note}>{effectiveDetail || 'No pudimos verificar tu identidad. Inténtalo de nuevo o contacta a soporte.'}</Text>
      ) : null}
      {effectiveStatus !== 'verified' ? (
        <Button
          title={effectiveStatus === 'pending' ? 'Enviar otra verificación' : 'Verificar con Didit'}
          onPress={handleStartDidit}
          loading={isLaunchingDidit}
          disabled={isBusy}
          icon={<Icon name="arrow-up-right" size={18} color={colors.white} />}
        />
      ) : null}
      {(effectiveStatus === 'unverified' || effectiveStatus === 'rejected') && !isInitialLoading ? browserFallback : null}
    </View>
  );

  return (
    <View style={styles.container}>
      <Header title="Verificación" navigation={navigation} backgroundColor={colors.heroField} isLight={true} />
      <ScrollView
        style={styles.scrollView}
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={isRefreshing} onRefresh={refreshStatuses} tintColor={colors.primaryDark} />}
      >
        {banner && (
          <InlineBanner
            message={banner.message}
            variant={banner.variant}
            onDismiss={dismissBanner}
            autoHideMs={banner.variant === 'success' ? 3500 : undefined}
            style={{ marginBottom: 0 }}
          />
        )}

        {isBusinessAccount ? businessView : documents === null && !documentsQuery.loading ? fallbackView : (
          <>
            {summary}
            {featureGuide}
            {list.length ? (
              <View style={styles.section}>
                <Text style={styles.sectionLabel}>Tus documentos</Text>
                {list.map(renderDocument)}
              </View>
            ) : null}
            {addDocument}
            {howItWorks}
          </>
        )}

        <View style={styles.section}>
          <Text style={styles.sectionLabel}>Pagos locales</Text>
          <TouchableOpacity
            style={styles.optionCard}
            onPress={() => navigation.navigate('LocalLimitIncrease')}
            accessibilityRole="button"
          >
            <View style={styles.documentIcon}>
              <Icon name="trending-up" size={18} color={colors.primaryDark} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.optionTitle}>Aumentar mi límite de pagos locales</Text>
              <Text style={styles.optionBody}>
                {isBusinessAccount
                  ? 'El límite inicial de pagos locales para empresas es de US$100,000 al mes. Para superar ese monto, solicita una revisión con soporte.'
                  : 'El límite inicial de pagos locales es de US$10,000 al mes. Para superar ese monto, completa una verificación del origen de tus fondos y solicita un límite mayor.'}
              </Text>
            </View>
            <Icon name="chevron-right" size={20} color={colors.textSecondary} />
          </TouchableOpacity>
          <Text style={styles.hint}>Este límite mensual solo aplica a pagos locales. No aplica a Recargar ni Retirar.</Text>
        </View>

        {isInitialLoading ? (
          <View style={styles.loadingBlock}>
            <ActivityIndicator color={colors.primaryDark} />
            <Text style={styles.loadingText}>Cargando tu verificación…</Text>
          </View>
        ) : null}
      </ScrollView>
    </View>
  );
};

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.surfaceMuted },
  scrollView: { flex: 1 },
  content: { padding: 20, gap: 22, paddingBottom: 40 },

  summaryCard: {
    backgroundColor: colors.surface, borderRadius: 22, padding: 20, borderWidth: 1, borderColor: colors.primaryLight,
    gap: 10,
  },
  summaryTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  summaryIcon: {
    width: 44, height: 44, borderRadius: 14, backgroundColor: colors.primaryLight, alignItems: 'center',
    justifyContent: 'center',
  },
  summaryTitle: { fontSize: 22, fontWeight: '800', color: colors.dark, marginTop: 4 },
  summaryBody: { fontSize: 15, lineHeight: 22, color: colors.textSecondary },

  section: { gap: 10 },
  sectionLabel: {
    fontSize: 13, fontWeight: '800', letterSpacing: 0.6, textTransform: 'uppercase', color: colors.textSecondary,
    marginLeft: 4,
  },
  card: {
    backgroundColor: colors.surface, borderRadius: 18, padding: 16, borderWidth: 1, borderColor: colors.border, gap: 12,
  },
  divided: { borderTopWidth: 1, borderTopColor: colors.border, paddingTop: 12 },

  guideRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 12 },
  featureIcon: {
    width: 36, height: 36, borderRadius: 11, backgroundColor: colors.primaryLight, alignItems: 'center',
    justifyContent: 'center',
  },
  featureTitle: { fontSize: 15, fontWeight: '800', color: colors.dark },
  featureBody: { fontSize: 13, lineHeight: 19, color: colors.textSecondary, marginTop: 2 },

  documentHeader: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  documentIcon: {
    width: 40, height: 40, borderRadius: 12, backgroundColor: colors.primaryLight, alignItems: 'center',
    justifyContent: 'center',
  },
  documentTitle: { fontSize: 16, fontWeight: '800', color: colors.dark },
  documentSubtitle: { fontSize: 13, color: colors.textSecondary, marginTop: 2 },
  statusPill: { flexDirection: 'row', alignItems: 'center', gap: 5, paddingHorizontal: 10, paddingVertical: 5, borderRadius: 999 },
  statusPillText: { fontSize: 12, fontWeight: '700' },

  capabilityList: { gap: 10, backgroundColor: colors.surfaceMuted, borderRadius: 14, padding: 12 },
  capabilityRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
  capabilityMark: { width: 22, height: 22, borderRadius: 11, alignItems: 'center', justifyContent: 'center', marginTop: 1 },
  markYes: { backgroundColor: colors.primaryDark },
  markNo: { backgroundColor: colors.border },
  capabilityTitle: { fontSize: 14, fontWeight: '700', color: colors.dark },
  capabilityDetail: { fontSize: 13, lineHeight: 18, color: colors.textSecondary, marginTop: 1 },
  muted: { color: colors.textSecondary },

  note: { fontSize: 14, lineHeight: 20, color: colors.textSecondary },
  inlineAction: { flexDirection: 'row', alignItems: 'center', gap: 8, alignSelf: 'flex-start' },
  inlineActionText: { fontSize: 14, fontWeight: '700', color: colors.primaryDark },

  optionCard: {
    backgroundColor: colors.surface, borderRadius: 18, padding: 16, borderWidth: 1, borderColor: colors.primaryLight,
    flexDirection: 'row', alignItems: 'center', gap: 12,
  },
  optionTitle: { fontSize: 15, fontWeight: '800', color: colors.dark },
  optionBody: { fontSize: 13, lineHeight: 19, color: colors.textSecondary, marginTop: 2 },
  hint: { fontSize: 13, lineHeight: 19, color: colors.textSecondary, marginHorizontal: 4 },
  consent: { fontSize: 12, lineHeight: 17, color: colors.textSecondary, marginHorizontal: 4, marginTop: 10 },
  consentLink: { color: colors.primaryDark, fontWeight: '600' },

  stepRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  stepNumber: {
    width: 26, height: 26, borderRadius: 13, backgroundColor: colors.primaryLight, alignItems: 'center',
    justifyContent: 'center',
  },
  stepNumberText: { fontSize: 13, fontWeight: '800', color: colors.primaryDark },
  stepText: { flex: 1, fontSize: 14, lineHeight: 20, color: colors.dark },

  loadingBlock: { paddingVertical: 24, alignItems: 'center', gap: 10 },
  loadingText: { color: colors.textSecondary, fontSize: 14 },
});

export default VerificationScreen;
