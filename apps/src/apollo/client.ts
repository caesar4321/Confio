import { ApolloClient, InMemoryCache, createHttpLink, from, FetchResult, ApolloLink } from '@apollo/client';
import { createQueryTimeoutLink } from './queryTimeoutLink';
// Register and replace carry the passed Face check they spend and the bot's proof; revoke is listed so its
// error text is redacted alike.
import { AGENT_API_KEY_OPERATIONS } from '../services/agentApiKey';
import { FUTUROS_AGENT_OPERATIONS } from '../services/futurosAgent';
import { onError, ErrorResponse } from '@apollo/client/link/error';
import { setContext } from '@apollo/client/link/context';
import * as Keychain from 'react-native-keychain';
import { jwtDecode } from 'jwt-decode';
import { getApiUrl } from '../config/env';
import { appCheckDiagnosticCode } from '../utils/appCheckDiagnostics';
import { Observable as ApolloObservable } from '@apollo/client/utilities';
import appCheckService from '../services/appCheckService';
import { shouldSkipStoredJwt, shouldNeverMutateSession } from './authPolicy';
// RN-free module — safe to import statically (heavier emergencyExit modules
// like the keychain store stay behind dynamic imports).
import { successProvesUnbanned } from '../services/emergencyExit/banSignal';
import { mobileClientHeaders } from '../services/mobileClientHeaders';

import { AUTH_KEYCHAIN_SERVICE, AUTH_KEYCHAIN_USERNAME, getSessionCredentials } from '../services/sessionStore';

// Re-exported: most of the app imports the session constants from here.
export { AUTH_KEYCHAIN_SERVICE, AUTH_KEYCHAIN_USERNAME };

interface CustomJwtPayload {
  user_id: number;
  username: string;
  exp: number;
  origIat: number;
  auth_token_version: number;
  type: 'access' | 'refresh';
  account_type?: string;
  account_index?: number;
  business_id?: string;
}

const httpLink = createHttpLink({
  uri: getApiUrl(),
});

type SessionTokens = { accessToken: string; refreshToken: string };
// Coalesce requests only for the same session AND account context.
const refreshPromises = new Map<string, Promise<string>>();

// Only an explicit rejection of the refresh credential ends the session.
// Transport failures, App Check errors and server outages are retryable.
class InvalidRefreshTokenError extends Error {}
class SessionChangedError extends Error {
  constructor() { super('Session changed during token refresh'); }
}

const INVALID_REFRESH_MESSAGES = new Set([
  'Signature has expired',
  'Invalid payload',
  'Invalid refresh token',
  'Token has been invalidated',
  'Token version mismatch',
  'User not found',
  'User account is inactive',
]);

// Below the 20s query deadline so a query that waited on a hung refresh can
// succeed on retry: the timed-out refresh rejects, leaves refreshPromises, and
// the next attempt starts a fresh request. A timeout is a transport failure —
// retryable, never a sign-out.
export const REFRESH_TIMEOUT_MS = 15_000;

export function refreshAccessToken(tokens: SessionTokens): Promise<string> {
  const key = JSON.stringify(tokens);
  let promise = refreshPromises.get(key);
  if (!promise) {
    promise = performRefreshWithFetch(tokens).finally(() => {
      // A rejected promise must not poison all subsequent refresh attempts.
      refreshPromises.delete(key);
    });
    refreshPromises.set(key, promise);
  }
  return promise;
}

async function getStoredTokens(): Promise<SessionTokens | null> {
  try {
    // The in-memory session (services/sessionStore.ts), not a keystore read:
    // this runs once more on every request, to catch a sign-out or account
    // switch that landed while the request was being prepared.
    const credentials = await getSessionCredentials();
    if (!credentials) return null;
    const parsed = JSON.parse((credentials as any).password || '{}');
    if (typeof parsed.accessToken !== 'string' || typeof parsed.refreshToken !== 'string') return null;
    return { accessToken: parsed.accessToken, refreshToken: parsed.refreshToken };
  } catch (e) {
    return null;
  }
}

async function assertCurrentSession(expected: SessionTokens): Promise<void> {
  const current = await getStoredTokens();
  if (current?.accessToken !== expected.accessToken || current?.refreshToken !== expected.refreshToken) {
    throw new SessionChangedError();
  }
}

async function clearRejectedSession(expected: SessionTokens): Promise<void> {
  await assertCurrentSession(expected);
  await Keychain.resetGenericPassword({ service: AUTH_KEYCHAIN_SERVICE });
}

async function performRefreshWithFetch(tokens: SessionTokens): Promise<string> {
  const decoded = jwtDecode<CustomJwtPayload>(tokens.accessToken);
  const body = {
    operationName: 'RefreshToken',
    query: `mutation RefreshToken($refreshToken: String!, $accountType: String, $accountIndex: Int, $businessId: ID) {
      refreshToken(refreshToken: $refreshToken, accountType: $accountType, accountIndex: $accountIndex, businessId: $businessId) {
        token
      }
    }`,
    variables: {
      refreshToken: tokens.refreshToken,
      accountType: decoded.account_type || 'personal',
      accountIndex: decoded.account_index ?? 0,
      businessId: decoded.business_id,
    },
  };
  // The deadline covers the network exchange only; the keychain write below
  // must never be interrupted halfway.
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), REFRESH_TIMEOUT_MS);
  let json: any;
  try {
    const res = await fetch(getApiUrl(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' }, // no Authorization
      body: JSON.stringify(body),
      signal: controller.signal,
    } as any);
    if (res.status === 403) {
      // Raw fetch bypasses the error link; catch the security middleware's
      // ban response here too (it 403s token refresh like everything else).
      const text = await res.text();
      import('../services/emergencyExit/banSignal').then(async ({ looksLikeBanResponse, markBanSignal }) => {
        if (looksLikeBanResponse(403, text)) {
          // Same decoupling as the error link: route first (screen-aware, so
          // it never yanks a user already on the ban surface), persist after.
          const { routeToBlockedAccount } = await import('../navigation/RootNavigation');
          routeToBlockedAccount();
          const { emergencyStore } = await import('../services/emergencyExit/store');
          await markBanSignal(emergencyStore);
        }
      }).catch(() => {});
      throw new Error('Failed to refresh token');
    }
    if (!res.ok) throw new Error('Failed to refresh token');
    json = await res.json();
  } finally {
    clearTimeout(deadline);
  }
  const newAccess = json?.data?.refreshToken?.token;
  if (typeof newAccess !== 'string' || !newAccess) {
    const rejected = json?.errors?.some((error: { message?: string }) =>
      INVALID_REFRESH_MESSAGES.has(error.message || '') ||
      error.message?.startsWith('Invalid token payload'),
    );
    if (rejected) throw new InvalidRefreshTokenError('Invalid refresh token');
    throw new Error('Failed to refresh token');
  }
  // Sign-out, fresh login and account switching may happen during fetch.
  // Never restore or overwrite the credentials that replaced this pair.
  await assertCurrentSession(tokens);
  await Keychain.setGenericPassword(
    AUTH_KEYCHAIN_USERNAME,
    JSON.stringify({ accessToken: newAccess, refreshToken: tokens.refreshToken }),
    {
      service: AUTH_KEYCHAIN_SERVICE,
      accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
    }
  );
  return newAccess as string;
}

function stringifyHeaderValue(value: unknown): string | undefined {
  if (value == null) return undefined;
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function sanitizeHeaders(headers: Record<string, unknown> = {}): Record<string, string> {
  const sanitized: Record<string, string> = {};
  Object.entries(headers || {}).forEach(([key, value]) => {
    const stringValue = stringifyHeaderValue(value);
    if (stringValue !== undefined) {
      sanitized[key] = stringValue;
    }
  });
  return sanitized;
}

// Un-ban detection: a successful AUTHENTICATED round-trip proves the
// security middleware let us through, so a previously flagged ban is over.
// "Authenticated" is read off the request's own headers (this link sits
// downstream of authLink, so the operation context already carries what
// authLink attached) — see successProvesUnbanned for why anonymous 200s
// must never clear: each false clear re-armed the once-per-episode ban
// navigation and the next 403 yanked the user from EmergencyExit back to
// BlockedAccount.
const banClearLink = new ApolloLink((operation, forward) =>
  forward(operation).map((result) => {
    // Read-only operations prove nothing about the CURRENT identity: wallet
    // recovery telemetry can land after a sign-out carrying the previous
    // session's token, and clearing the flag re-arms the ban navigation for
    // whoever is signed in now. A real request will clear it honestly.
    if (
      !shouldNeverMutateSession(operation.operationName) &&
      successProvesUnbanned(operation.getContext().headers)
    ) {
      import('../services/emergencyExit/banSignal').then(async ({ clearBanSignal }) => {
        const { emergencyStore } = await import('../services/emergencyExit/store');
        await clearBanSignal(emergencyStore);
      }).catch(() => {});
    }
    return result;
  }),
);

// Apollo 3's error-link teardown does not reliably unsubscribe an async
// retry. Track the original request so cancellation also prevents replay.
const requestLifetimeLink = new ApolloLink((operation, forward) =>
  new ApolloObservable((observer) => {
    let active = true;
    operation.setContext({ authRequestIsActive: () => active });
    const subscription = forward(operation).subscribe(observer);
    return () => {
      active = false;
      subscription.unsubscribe();
    };
  }),
);

// Venezuelan top-up: bank payment keys (OTP), payer cédula and phone, and
// bank references. An error body can echo them back, so both the variables
// and the error text are redacted.
const VE_PAGOMOVIL_SENSITIVE_OPERATIONS = ['RecoverPagoMovil', 'CreateVePagoMovilTopUp', 'ConfirmVePagoMovilTopUpKey', 'VerifyVePagoMovilTopUp', 'CreateVePagoMovilSend'];

// Operations that carry a recipient's phone number, or the person's contact
// numbers: never echoed into error logs.
const RECIPIENT_PHONE_OPERATIONS = [
  'ResolveRecipientForPhone', 'PrepareLinkInvite', 'SaveRecipient', 'ForgetRecipient',
  'PrepareBscSend', 'PrepareBscInvite', 'GetSendTransactionsWithFriend',
  'GetUnifiedTransactionsWithFriend', 'CheckUsersByPhones', 'InviteContactsToTeam',
  // A card's request (a Pago Móvil phone), an exact Pago Móvil send, an Agenda entry, a Cuenta inteligente payee.
  'PreparePaymentIntent', 'CreateVePagoMovilExactSend', 'SaveVePagomovilAgendaEntry',
  'SaveSmartAccountPagoMovilDestination',
];

const errorLink = onError(({ graphQLErrors, networkError, operation, forward }: ErrorResponse): void | ApolloObservable<FetchResult> => {
  // Sensitive location evidence must never enter error/telemetry logs.
  const isMembershipClaim = ['ClaimInstitutionMembership', 'ApplyCobreBreb', 'BrebLocationChallenge', 'VerifyBrebLocation'].includes(operation.operationName);
  // Confio Assistant traffic carries message text, voice notes, pet photos,
  // and transcripts: never log its variables.
  // Gmail pilot: questions, drafts, one-time codes.
  const isAssistantMail = operation.operationName?.includes('AssistantMail');
  const redactVariables = isMembershipClaim || isAssistantMail || [
    'AskAssistant', 'SendSupportMessage', 'CreateAssistantPet',
    // A store's sign-in and its one-time code (agentTasks/api.ts).
    'SignInAgentStore', 'GiveAgentCode',
    'StartAssistantVoice', 'ConnectAssistantVoice', 'RunAssistantVoiceTool', 'LogAssistantVoice',
    'UpdateAssistantProfile', 'UseAssistantPet', 'DeleteAssistantPet',
    // Calendar titles the person ticked.
    'AnalyzeAssistantCalendar',
    // WhatsApp replies the person writes, and the number they type to link (assistant/whatsapp/api.ts).
    'CreateWhatsAppDraft', 'SendWhatsAppDraft', 'StartWhatsAppLink', 'PrepareWhatsAppReply', 'UpdateWhatsAppDraft',
    // Wallet recovery diagnostics describe a user's backup files. Shapes
    // only by construction, but never echo them into error logs.
    'ReportWalletRecoveryDiagnostic',
    // The passed Face check an API key operation spends (services/agentApiKey.ts), and the
    // grading call that carries the same session id (services/faceStepUp.ts).
    ...AGENT_API_KEY_OPERATIONS, ...FUTUROS_AGENT_OPERATIONS, 'CompleteFaceCheck',
    ...VE_PAGOMOVIL_SENSITIVE_OPERATIONS,
    ...RECIPIENT_PHONE_OPERATIONS,
  ].includes(operation.operationName);
  // An error body can echo the request back: a proxy or gateway that quotes
  // the payload it rejected turns this log into a copy of what the line
  // above just redacted. Extensions carry server-side detail for the same
  // reason, so they go with it.
  const redactErrorText = isMembershipClaim || shouldNeverMutateSession(operation.operationName)
    || operation.operationName === 'AnalyzeAssistantCalendar' || isAssistantMail
    || ['SignInAgentStore', 'GiveAgentCode'].includes(operation.operationName)
    || AGENT_API_KEY_OPERATIONS.includes(operation.operationName) || FUTUROS_AGENT_OPERATIONS.includes(operation.operationName)
    || operation.operationName === 'CompleteFaceCheck'
    || VE_PAGOMOVIL_SENSITIVE_OPERATIONS.includes(operation.operationName)
    || RECIPIENT_PHONE_OPERATIONS.includes(operation.operationName);
  if (graphQLErrors) {
    for (const err of graphQLErrors) {
      console.error('[GraphQL error]:', {
        message: isMembershipClaim ? 'Membership claim failed'
          : redactErrorText ? '[redacted]' : err.message,
        // path echoes the ALIASES the request used, and a modified client
        // can name an alias after anything it likes. Locations are offsets
        // into that same text. Neither survives redaction on its own.
        locations: redactVariables ? undefined : err.locations,
        path: redactVariables ? undefined : err.path,
        extensions: redactVariables ? undefined : err.extensions,
        operation: operation.operationName,
        variables: redactVariables ? '[REDACTED]' : operation.variables
      });

      // Handle specific error codes. A code is supposed to be a short
      // token, but it arrives from the server, so for a redacted operation
      // it is just more unvetted text going to the same log the line above
      // took care to empty.
      if (err.extensions?.code && !redactVariables) {
        console.error(`[GraphQL error code]: ${err.extensions.code}`);
      }

      const context = operation.getContext();
      // Pinned requests must never change identity. Public auth operations
      // establish their own identity and must not refresh/replay another one.
      // Read-only operations must not refresh or clear the session either:
      // an unpinned caller would otherwise rewrite Keychain from telemetry.
      if (
        context.pinnedAuthToken ||
        shouldNeverMutateSession(operation.operationName) ||
        shouldSkipStoredJwt(operation.operationName, !!context.skipAuth)
      ) {
        continue;
      }
      const tokens = context.sessionTokens as SessionTokens | undefined;
      const invalidated = err.message === 'Token has been invalidated' ||
        err.message === 'Token version mismatch' || err.message.startsWith('Invalid token payload');
      const expired = err.message === 'Signature has expired' || err.message === 'Invalid payload';
      if (tokens && (invalidated || expired)) {
        return new ApolloObservable<FetchResult>((observer) => {
          let cancelled = false;
          const isCancelled = () => cancelled || context.authRequestIsActive?.() === false;
          let retry: { unsubscribe: () => void } | undefined;
          void (async () => {
            try {
              await assertCurrentSession(tokens);
              if (isCancelled()) return;
              if (invalidated) throw new InvalidRefreshTokenError(err.message);
              const newToken = await refreshAccessToken(tokens);
              if (isCancelled()) return;
              const refreshedTokens = { ...tokens, accessToken: newToken };
              await assertCurrentSession(refreshedTokens);
              if (isCancelled()) return;
              // forward starts downstream of authLink, so replace the header.
              operation.setContext(({ headers = {} }: { headers?: Record<string, string> }) => ({
                headers: { ...headers, Authorization: `JWT ${newToken}` },
                sessionTokens: refreshedTokens,
              }));
              retry = forward(operation).subscribe(observer);
            } catch (error) {
              if (error instanceof InvalidRefreshTokenError) {
                try { await clearRejectedSession(tokens); }
                catch (storageError) { console.warn('[Auth] Could not clear rejected session:', storageError); }
              }
              if (!isCancelled()) observer.error(error);
            }
          })();
          return () => {
            cancelled = true;
            retry?.unsubscribe();
          };
        });
      }
    }
  }
  if (networkError) {
    const ne = networkError as any;
    console.error('[Network error]:', {
      message: isMembershipClaim ? 'Membership claim request failed'
        : redactErrorText ? '[redacted]' : networkError.message,
      name: networkError.name,
      stack: redactVariables ? undefined : networkError.stack,
      statusCode: ne.statusCode,
      operation: operation.operationName,
      variables: redactVariables ? '[REDACTED]' : operation.variables
    });

    // Ban detection. Real-device ground truth (2026-07-22): the middleware's
    // text/html 403 surfaces as an Apollo ServerError with statusCode 403;
    // the body may or may not be reachable via .result/.bodyText depending
    // on the parse path. So: prefer the "suspended" text when present, but
    // FALL BACK to statusCode 403 itself — in this app every GraphQL 403
    // originates from SecurityMiddleware (ban or IP block), never a resolver,
    // so a 403 is a reliable "you're locked out, here's your exit" signal.
    const banBody = [
      typeof ne.bodyText === 'string' ? ne.bodyText : '',
      typeof ne.result === 'string' ? ne.result : (ne.result ? JSON.stringify(ne.result) : ''),
      networkError.message || '',
    ].join(' ').toLowerCase();
    // A read-only operation must not change what the user sees either.
    // Wallet-recovery telemetry rides along a failing sign-in; a 403 from a
    // proxy in front of it would route the user to BlockedAccount and
    // persist the ban flag on the strength of a request they never made.
    // A genuinely banned user still learns it from their next real call.
    if (
      !shouldNeverMutateSession(operation.operationName) &&
      (banBody.includes('suspended') || ne.statusCode === 403)
    ) {
      // Loud, greppable marker so a device log proves this path ran.
      console.warn('[BanSignal] 403 lockout detected on', operation.operationName, '→ routing to BlockedAccount');
      // Route IMMEDIATELY and INDEPENDENTLY of keychain persistence. The
      // old code gated navigate() on markBanSignal() succeeding, so any
      // throw in the keychain write (or its import chain) was swallowed by
      // .catch and the user never left HomeScreen. Per-403 firing is fine
      // ONLY through routeToBlockedAccount: a bare navigate is not
      // idempotent from EmergencyExit (it pops back to the announcement,
      // so every background poll's 403 yanked the user out of their exit).
      import('../navigation/RootNavigation')
        .then(({ routeToBlockedAccount }) => routeToBlockedAccount())
        .catch((e) => console.warn('[BanSignal] nav import failed', e));
      // Persist the flag best-effort (cold-start routing) — decoupled.
      import('../services/emergencyExit/banSignal')
        .then(async ({ markBanSignal }) => {
          const { emergencyStore } = await import('../services/emergencyExit/store');
          const newlyMarked = await markBanSignal(emergencyStore);
          console.warn('[BanSignal] markBanSignal newlyMarked =', newlyMarked);
        })
        .catch((e) => console.warn('[BanSignal] mark failed', e));
    }

    // Handle specific network error codes
    if (ne.statusCode === 400) {
      console.error('[400 Bad Request]: The server could not understand the request');
    } else if (ne.statusCode === 401) {
      console.error('[401 Unauthorized]: Authentication required');
    } else if (ne.statusCode === 403) {
      console.error('[403 Forbidden]: Access denied');
    } else if (ne.statusCode === 404) {
      console.error('[404 Not Found]: The requested resource was not found');
    } else if ((networkError as any).statusCode === 500) {
      console.error('[500 Internal Server Error]: Server error occurred');
    }
  }
});

const authLink = setContext(async (operation, previousContext) => {
  // Extract headers from previous context
  const { headers = {} } = previousContext || {};

  // No per-request account override: JWT must always match active account context

  // Initialize headers object
  const nextHeaders: Record<string, string> = {
    ...sanitizeHeaders(headers),
    'Content-Type': 'application/json',
    ...mobileClientHeaders(),
    'X-Fio-Onboarding': '2',
    // Capability, not authorization. Legacy builds omit it and remain
    // operational with their old gross-output withdrawal semantics.
    'X-Confio-Fee-Capable': '1',
    'X-Confio-VE-Recovery': '1',
  };

  // 1. ALWAYS Try to attach Firebase App Check header (Public or Private)
  try {
    const appCheckToken = await appCheckService.getTokenForHeader();
    if (appCheckToken) {
      nextHeaders['X-Firebase-AppCheck'] = appCheckToken;
    } else {
      const appCheckDebugError = appCheckService.getLastErrorForDebug();
      if (appCheckDebugError) {
        nextHeaders['X-AppCheck-Debug-Error'] = appCheckDiagnosticCode(appCheckDebugError);
      }
    }
  } catch (acError: any) {
    // DEBUG: Send error to backend to see why it failed
    nextHeaders['X-AppCheck-Debug-Error'] = appCheckDiagnosticCode(acError?.message);
  }

  // Session-establishing operations must be independent of any stale JWT
  // left in Keychain. App Check above still applies to these requests.
  if (shouldSkipStoredJwt(operation.operationName, !!previousContext?.skipAuth)) {
    return { headers: nextHeaders };
  }

  // Pinned token: send exactly the JWT the caller verified, with no Keychain
  // reread and no proactive refresh.
  //
  // For most operations, rereading is right — it picks up the freshest token.
  // For an operation whose effect is bound to the token's ACCOUNT and cannot be
  // undone, it is wrong: this link awaits App Check above, and an account
  // switch landing in that window swaps the token between the caller's check
  // and this read. updateAccountBscAddress writes to the JWT's account and
  // refuses corrections forever, so it pins instead. Opt-in — nothing else
  // changes behaviour.
  const pinnedToken = previousContext?.pinnedAuthToken;
  if (pinnedToken) {
    nextHeaders['Authorization'] = `JWT ${pinnedToken}`;
    return { headers: nextHeaders };
  }

  // Read-only operations attach whatever token is already stored and
  // otherwise leave the session exactly as they found it: no refresh, no
  // reset, no clear. An unusable token simply costs them the request.
  const readOnlySession = shouldNeverMutateSession(operation.operationName);

  try {
    let credentials;
    try {
      credentials = await getSessionCredentials();
    } catch (keychainError: any) {
      if (keychainError?.message?.includes('No entry found')) {
        credentials = false;
      } else {
        console.error('Keychain error:', keychainError?.message);
        credentials = false;
      }
    }

    if (!credentials) {
      return { headers: nextHeaders };
    }

    // Type assertion to handle the false | UserCredentials type
    const userCredentials = credentials as any;

    let token: string;
    let refreshToken: string;

    try {
      // Parse tokens from JSON
      const tokens = JSON.parse(userCredentials.password);
      if (!tokens.accessToken || !tokens.refreshToken) {
        throw new Error('Invalid token format');
      }
      token = tokens.accessToken;
      refreshToken = tokens.refreshToken;
    } catch (error) {
      console.error('Error parsing tokens:', error);
      if (!readOnlySession) {
        await Keychain.resetGenericPassword({
          service: AUTH_KEYCHAIN_SERVICE
        });
      }
      return { headers: nextHeaders };
    }

    const tokens: SessionTokens = { accessToken: token, refreshToken };
    let decoded: CustomJwtPayload;
    try {
      decoded = jwtDecode<CustomJwtPayload>(token);
    } catch (error) {
      if (!readOnlySession) await clearRejectedSession(tokens);
      return { headers: nextHeaders };
    }
    if (!decoded.user_id || decoded.type !== 'access') {
      if (!readOnlySession) await clearRejectedSession(tokens);
      return { headers: nextHeaders };
    }

    const skipProactive = readOnlySession
      || operation.operationName === 'GetUserAccounts'
      || !!previousContext?.skipProactiveRefresh;
    const expiresSoon = !decoded.exp || decoded.exp <= Date.now() / 1000 + 5 * 60;
    if (!skipProactive && expiresSoon) {
      try {
        token = await refreshAccessToken(tokens);
      } catch (error) {
        if (error instanceof SessionChangedError) throw error;
        if (error instanceof InvalidRefreshTokenError) {
          await clearRejectedSession(tokens);
          throw error;
        }
        // Temporary refresh failures do not invalidate the existing token.
        // Check that an intervening sign-out/account switch did not replace it.
        await assertCurrentSession(tokens);
        console.error('Token refresh failed:', error);
      }
    }
    const activeTokens = { ...tokens, accessToken: token };
    await assertCurrentSession(activeTokens);
    nextHeaders['Authorization'] = `JWT ${token}`;
    return { headers: nextHeaders, sessionTokens: activeTokens };

  } catch (error) {
    console.error('Error in authLink:', error);
    throw error;
  }
});

export const apolloClient = new ApolloClient({
  // The query deadline wraps the whole chain, so a read stuck waiting on a
  // token refresh or an expired-token replay also ends in an error.
  link: from([createQueryTimeoutLink(), requestLifetimeLink, authLink, errorLink, banClearLink, httpLink]),
  cache: new InMemoryCache({
    typePolicies: {
      ContentPollOptionType: { keyFields: false },
      // cusdPlusSummary is an id-less singleton queried with DIFFERENT field
      // subsets (portfolio hub vs the APY split card). Without merge, the
      // smaller result REPLACES the cached object, the hub loses
      // stocksEnabled/netApyPct/balanceUsd, and renders 0% with the GM
      // section fail-closed hidden.
      Query: {
        fields: {
          // Multiple consumers query different subsets of this id-less singleton.
          cusdPlusConvertParams: {
            merge: true,
          },
          cusdPlusSummary: {
            merge: true,
          },
          // Home's stock tile reads it in two queries (count/holdings, and
          // the traded volume on its own): neither may erase the other.
          gmHomeTile: {
            merge: true,
          },
          // Profile/Achievements (useFeeReferralSummary) and Mis comisiones
          // read different fields of it: neither may erase the other.
          feeReferralSummary: {
            merge: true,
          },
        },
      },
      MessageInboxType: {
        keyFields: false,
      },
      MessageChannelType: {
        keyFields: false,
      },
      MessageThreadItemType: {
        keyFields: false,
      },
    },
  }),
  defaultOptions: {
    watchQuery: {
      fetchPolicy: 'network-only',
    },
  },
});

export default apolloClient;
