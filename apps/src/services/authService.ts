import {
  GoogleSignin,
  isCancelledResponse,
  isErrorWithCode,
  isSuccessResponse,
  statusCodes,
} from '@react-native-google-signin/google-signin';
import { jwtDecode } from 'jwt-decode';
import {
  RecoveryEvidenceSink, WalletRecoveryError, walletRecoveryMessage, withSupportCode,
} from './walletRecoveryErrors';
import { reconcileSignInWallet } from './signInWalletReconciliation';
import { persistSignInSession } from './signInSessionStorage';
import { canReplaceAfterRecoveryFailure, collisionRefusalMessage } from './walletReenrollmentDecision';
import { inspectLegacyWalletBalance } from './legacyWalletBalance';
import * as Keychain from 'react-native-keychain';
import { GOOGLE_CLIENT_IDS, API_URL, CONFIO_ASSET_ID, CUSD_ASSET_ID, USDC_ASSET_ID } from '../config/env';
import { getAuth, GoogleAuthProvider, AppleAuthProvider, signInWithCredential, getIdToken, signOut } from '@react-native-firebase/auth';
import { Platform } from 'react-native';
// Using Web3Auth mutations from mutations.ts
import { apolloClient, AUTH_KEYCHAIN_SERVICE, AUTH_KEYCHAIN_USERNAME } from '../apollo/client';
import { invalidateSessionCache, onSessionReset } from './sessionStore';
import { gql } from '@apollo/client';
import { Buffer } from 'buffer';
import { sha256 } from '@noble/hashes/sha256';
import { base64ToBytes, bytesToBase64, stringToUtf8Bytes, bufferToHex } from '../utils/encoding';
import { ApolloClient } from '@apollo/client';
import { AccountManager, AccountContext, requireKeyedAccountType } from '../utils/accountManager';
import { DeviceFingerprint } from '../utils/deviceFingerprint';
import algorandService from './algorandService';
import { forgetCalendarOnSignOut } from '../assistant/calendar/signOut';
import {
  decideWalletReenrollmentAfterRestore,
  selectRestoredAddressForCollision,
  selectLegacyAddressForServer,
} from './walletReenrollmentDecision';
import {
  assertMatchingGoogleAccount,
  driveSupportCode,
  GoogleDriveAccountMismatchError,
  GoogleDriveScopeMissingError,
  GoogleDriveUnansweredError,
  GooglePlayServicesUnavailableError,
  isDriveAuthorizationFailure,
  runWithDriveAuthorizationRetry,
  isDriveStorageQuotaError,
} from './googleDriveAuthPolicy';

const LEGACY_ALGOD_INSPECTION_TIMEOUT_MS = 8_000;

const COMPLETE_WALLET_REENROLLMENT = gql`
  mutation CompleteWalletReenrollment(
    $bscAddress: String!
    $reenrollmentGrant: String!
    $bscSignature: String!
  ) {
    completeWalletReenrollment(
      bscAddress: $bscAddress
      reenrollmentGrant: $reenrollmentGrant
      bscSignature: $bscSignature
    ) {
      success
      error
    }
  }
`;

const PREPARE_WALLET_REENROLLMENT = gql`
  mutation PrepareWalletReenrollment($preparationToken: String!) {
    prepareWalletReenrollment(preparationToken: $preparationToken) {
      success
      error
      walletReenrollmentAllowed
      walletReenrollmentChallenge
      walletReenrollmentGrant
    }
  }
`;

// Best-effort, SELF-HEALING registration of the BSC (savings chain)
// address. Fires at sign-in, on every authenticated app open
// (completeAuthenticatedEntry), after account switches, and from savings
// surfaces — so existing accounts converge in the background instead of
// waiting for a savings screen. A success marker (keyed by address) makes
// retries free; failures leave no marker and retry later.
// Never blocks sign-in or rendering.
// Head+tail only. Enough for a human to match an address they already have,
// not enough to be an identifier sitting in a log file. Production silences
// NOTHING — setup/silenceLogs.ts only takes effect under __DEV__ — so every
// console call here ships to release logs exactly as written.
export function redactAddress(address?: string | null): string {
  const value = String(address || '');
  return value.length > 14 ? `${value.slice(0, 6)}…${value.slice(-4)}` : '(none)';
}

// Register the derived Algorand address with the server AND actually read the
// answer. The mutation reports refusals in `success`/`error` — a rejected
// registration resolves the promise normally, so a bare `await mutate()` in a
// try/catch treats "the server said no" as "done". That is how a device whose
// keychain was wiped (MIUI invalidates the Android Keystore on first
// screen-lock enrollment) ends up derivating a new wallet, being refused by the
// reassignment guard, and pointing at a different address than the server
// forever, with nothing logged anywhere. Callers decide whether a refusal is
// fatal; none of them may assume it didn't happen.
export async function registerAlgorandAddressChecked(
  algorandAddress: string,
  opts?: {
    isV2Wallet?: boolean; context?: string; pinnedAuthToken?: string;
    /** Refused by the server unless this is still the registered address; empty for none. */
    expectedCurrentAddress?: string;
    /** The same for the BSC address. */
    expectedCurrentBscAddress?: string;
  },
): Promise<{ success: boolean; error?: string; payload?: any }> {
  const context = opts?.context || 'unknown';
  const conditional = opts?.expectedCurrentAddress !== undefined || opts?.expectedCurrentBscAddress !== undefined;
  const reportFailure = async (reason: string) => {
    try {
      const { AnalyticsService } = await import('./analyticsService');
      void AnalyticsService.logEvent('wallet_address_registration_failed', {
        context,
        reason: String(reason).slice(0, 100),
      });
    } catch (_e) {
      // Telemetry must never mask the failure it is reporting.
    }
  };

  try {
    const { UPDATE_ACCOUNT_ALGORAND_ADDRESS, REPLACE_ACCOUNT_ALGORAND_ADDRESS } = await import('../apollo/queries');
    const { apolloClient } = await import('../apollo/client');
    const res = await apolloClient.mutate({
      mutation: conditional ? REPLACE_ACCOUNT_ALGORAND_ADDRESS : UPDATE_ACCOUNT_ALGORAND_ADDRESS,
      variables: conditional
        ? {
          algorandAddress, expectedCurrentAddress: opts?.expectedCurrentAddress,
          expectedCurrentBscAddress: opts?.expectedCurrentBscAddress,
        }
        : opts?.isV2Wallet === undefined
          ? { algorandAddress }
          : { algorandAddress, isV2Wallet: opts.isV2Wallet },
      // The server files the address under the JWT's account: a caller that
      // may run after a later switch pins the token of the account it means.
      context: opts?.pinnedAuthToken
        ? { pinnedAuthToken: opts.pinnedAuthToken, skipProactiveRefresh: true }
        : undefined,
    });
    const payload = res?.data?.updateAccountAlgorandAddress;
    if (payload?.success) {
      return { success: true, payload };
    }
    const error = payload?.error || 'unknown_error';
    console.error(
      `[AuthService] Server REFUSED Algorand address registration (${context}):`,
      error,
      { address: redactAddress(algorandAddress) },
    );
    await reportFailure(error);
    return { success: false, error, payload };
  } catch (e: any) {
    console.error(`[AuthService] Algorand address registration failed (${context}):`, e);
    await reportFailure(e?.message || 'exception');
    return { success: false, error: e?.message || 'exception' };
  }
}

/**
 * True when the JWT we are about to send names the SAME account as the local
 * active context. updateAccountBscAddress writes to the JWT-context account and
 * the write is permanent (a different address is refused forever), so a
 * mismatch here is unrecoverable: it burns the wrong account's slot AND the
 * address, since one address may belong to only one account.
 *
 * The mismatch is reachable. checkAuthState aligns the token to a business
 * context inside a try/catch and falls through on failure (or when the mutation
 * returns no token at all), and it performs NO alignment for personal contexts
 * when the access token is still valid — so a business JWT left behind by an
 * interrupted switch survives into a personal cold start. Unknown alignment is
 * NOT alignment: fail closed and let the next entry retry.
 */
async function verifiedTokenForContext(ctx: AccountContext): Promise<string | null> {
  try {
    const creds = await Keychain.getGenericPassword({
      service: AUTH_KEYCHAIN_SERVICE,
    });
    if (!creds || !creds.password) return null;
    const accessToken = JSON.parse(creds.password)?.accessToken;
    if (!accessToken) return null;
    const claims = jwtDecode<CustomJwtPayload>(accessToken);

    // Refuse a token Apollo is about to replace. The auth link proactively
    // refreshes anything within 5 minutes of expiry using ONLY the refresh
    // token, and switching accounts keeps the ORIGINAL personal-context
    // refresh token — so the replacement can silently carry a different
    // account than the one we just verified. That block does not honour
    // `skipProactiveRefresh`, so checking the claims cannot help; the only
    // safe move is to require a token that will still be current at send
    // time. Registration is best-effort and marker-gated, so skipping a
    // round costs nothing but the next app entry.
    const nowSec = Math.floor(Date.now() / 1000);
    const REFRESH_WINDOW_SEC = 6 * 60; // 5-minute link window + 1-minute margin
    if (!claims?.exp || claims.exp - nowSec < REFRESH_WINDOW_SEC) {
      console.log('[AuthService] JWT is inside the proactive-refresh window; deferring');
      return null;
    }

    const jwtType = String(claims?.account_type ?? 'personal');
    const jwtIndex = Number(claims?.account_index ?? 0);
    const jwtBusiness = claims?.business_id ?? claims?.businessId ?? null;

    const ctxType = ctx.type === 'business' ? 'business' : 'personal';
    if (jwtType !== ctxType) return null;

    // Compared as strings: the claim's type differs by codepath, and the
    // client's stored context always holds a string.
    const ctxBusiness = ctx.businessId ? String(ctx.businessId) : null;
    const tokenBusiness = jwtBusiness === null || jwtBusiness === undefined
      ? null
      : String(jwtBusiness);
    if (ctxBusiness !== tokenBusiness) return null;

    // account_index is deliberately NOT compared when a real business_id is
    // present on both sides. The client keys every business at index 0
    // (useAccountManager builds `business_<id>_0`), while SwitchAccountToken
    // normalizes the claim to the business's ACTUAL row index — 1 for an
    // owner's second business. Those legitimately disagree, so comparing them
    // would gate second-and-later businesses out of registration forever.
    //
    // A NON-NULL business_id is what makes that safe, because it identifies
    // the account on its own. Two null business_ids identify nothing: a
    // business token for index 1 with no business_id would otherwise authorize
    // an address derived for index 0. Fall through to the index comparison.
    if (ctxType === 'business' && ctxBusiness !== null) return accessToken;
    return jwtIndex === (ctx.index ?? 0) ? accessToken : null;
  } catch (e) {
    console.log('[AuthService] Could not verify JWT/account alignment:', e);
    return null;
  }
}

/**
 * Registers the account's BSC address, retrying once if the session token
 * rotated mid-flight.
 *
 * The retry is for liveness, not safety. A business cold start aligns the JWT
 * in checkAuthState and then aligns it AGAIN from the profile effect, so a
 * legitimate round can abort purely because the token was rewritten between
 * the two verifications. One retry picks up the settled token. Attempts are
 * bounded because every other abort reason is sticky, and a genuine mismatch
 * must not spin.
 */
export async function ensureBscAddressRegistered(addressOverride?: string): Promise<boolean> {
  for (let attempt = 0; attempt < 2; attempt++) {
    const outcome = await attemptBscRegistration(addressOverride);
    if (outcome !== 'token_rotated') return outcome === 'registered';
  }
  return false;
}

// 'registered' = the server holds this account's address; 'done' = nothing
// more to try now, and it may not.
type BscRegistrationOutcome = 'registered' | 'done' | 'token_rotated';

/**
 * True when two access tokens were issued to the same user.
 *
 * Both claims must be canonical positive integer ids — Django issues
 * `user_id: user.id`. Stringifying first and comparing after would call
 * degenerate pairs equal ("" vs "", false vs false, the string "undefined" vs
 * a missing claim), and a value that is not an identity must never establish
 * sameness.
 */
/** The token's user id, or null when it carries none we can trust. */
function jwtUserId(token: string): string | null {
  const canonicalId = (v: unknown): string | null => {
    // Numbers get the safe-integer check because Django uses BigAutoField and
    // serializes user_id numerically: 9007199254740992 and ...93 decode to the
    // SAME JavaScript number, so two distinct users would compare equal.
    if (typeof v === 'number') {
      return Number.isSafeInteger(v) && v > 0 ? String(v) : null;
    }
    // Not trimmed: " 42" is not a canonical id, and treating it as one would
    // let a padded variant match the real thing.
    if (typeof v === 'string') {
      return /^[1-9][0-9]*$/.test(v) ? v : null;
    }
    return null;
  };
  try {
    return canonicalId(jwtDecode<CustomJwtPayload>(token)?.user_id);
  } catch {
    return null;
  }
}

function sameTokenSubject(a: string, b: string): boolean {
  const ua = jwtUserId(a);
  return ua !== null && ua === jwtUserId(b);
}

async function attemptBscRegistration(addressOverride?: string): Promise<BscRegistrationOutcome> {
  // Set once the token is proven to be the active account's: a failure is
  // reported under it or not at all.
  let reportToken: string | undefined;
  try {
    const Keychain = await import('react-native-keychain');
    const { getActiveEvmWallet } = await import('./secureDeterministicWallet');
    // Resolve BY ACTIVE ACCOUNT: the mutation writes to the JWT-context
    // account, so the unkeyed "last derived" wallet slot could register a
    // personal address onto a business account (or vice versa) after a
    // switch — and the server refuses corrections (immutability guard).
    const ctx = await AuthService.getInstance().getActiveAccountContext();
    if (ctx.type === 'smart') {
      // A Cuenta inteligente's address is its contract, reported by the
      // server. Registering the owner's wallet under a smart JWT would point
      // the account at the wrong address, permanently.
      return 'done';
    }
    const signingCtx = { type: ctx.type, index: ctx.index, businessId: ctx.businessId };
    const tokenAtStart = await verifiedTokenForContext(ctx);
    if (!tokenAtStart) {
      console.log('[AuthService] Skipping BSC registration: JWT does not match the active account');
      return 'done';
    }
    reportToken = tokenAtStart;

    // DERIVE, never trust a cached address. getEvmAddressForDisplay reads a
    // keychain slot keyed only by account shape ("personal_0") — not by OAuth
    // identity — and sign-out does not clear it. Trusting it would let a
    // legacy V1 user on a shared device register the PREVIOUS user's address:
    // no master secret, a BSC sibling they cannot sign for, and one more
    // permanent wrong-address write. Deriving proves ownership by
    // construction, because getActiveEvmWallet passes allowGenerate:false and
    // throws when this identity has no master secret — which is exactly the
    // V1 behaviour we want (register NOTHING until migration makes them V2).
    //
    // Derived from the CAPTURED ctx, not by letting getActiveEvmWallet re-read
    // the active one. switchAccount persists the new active context BEFORE it
    // writes the replacement JWT, so a re-read could hand back account B's
    // address while the verified token still names account A — and the write
    // is permanent.
    const address = (await getActiveEvmWallet(signingCtx)).address;
    if (!address) return 'done';
    if (addressOverride && addressOverride.toLowerCase() !== address.toLowerCase()) {
      console.log('[AuthService] Skipping BSC registration: caller address does not match the derived wallet');
      return 'done';
    }
    // Keyed by the USER too, not the address alone. One Google identity
    // derives the same address forever, so after deleting an account and
    // signing up again on this device the stale marker said "already
    // registered" and the NEW account never got its BSC address at all -
    // an account with no wallet the server knows about.
    const registeredUserId = jwtUserId(tokenAtStart);
    if (!registeredUserId) {
      console.log('[AuthService] Skipping BSC registration: token carries no user id');
      return 'done';
    }
    const markerService = `confio_bsc_registered_v2_${registeredUserId}_${address.toLowerCase()}`;
    const marker = await Keychain.getGenericPassword({ service: markerService }).catch(() => null);
    if (marker) return 'registered'; // already registered for THIS account from this device
    const { UPDATE_ACCOUNT_BSC_ADDRESS } = await import('../apollo/queries');
    const { apolloClient } = await import('../apollo/client');
    // Re-check BOTH halves immediately before sending. The gate above and this
    // send are separated by a derivation and a keychain read; an account switch
    // in that window moves the active context and the JWT independently, and
    // ctx/address/JWT must still describe one account at send time.
    const ctxNow = await AuthService.getInstance().getActiveAccountContext();
    const sameCtx =
      (ctxNow.type === 'business' ? 'business' : 'personal') ===
        (ctx.type === 'business' ? 'business' : 'personal') &&
      String(ctxNow.businessId ?? '') === String(ctx.businessId ?? '') &&
      (ctxNow.index ?? 0) === (ctx.index ?? 0);
    const verifiedToken = sameCtx ? await verifiedTokenForContext(ctx) : null;
    // Byte-identical to the token verified BEFORE derivation, not merely
    // another token that satisfies the same claims. Account shape is not an
    // identity: every user's personal context is {personal, 0, no business},
    // so a sign-out/sign-in to a DIFFERENT user mid-flow produces a token that
    // passes every claim check while the address still belongs to the previous
    // user. Requiring the same token makes the whole sequence one session.
    if (!verifiedToken || verifiedToken !== tokenAtStart) {
      console.log('[AuthService] BSC registration deferred: session or account moved after derivation');
      // Only the SAME user's token being reissued is a rotation worth retrying
      // (the duplicate business alignment on cold start). The claim check above
      // compares account shape, and every user's personal context is
      // {personal, 0, no business} — so without comparing user_id, a
      // sign-out/sign-in as a different user would look like a rotation. That
      // is a new session, not a retryable blip; stop and let the next app entry
      // start it cleanly.
      return verifiedToken && sameTokenSubject(tokenAtStart, verifiedToken)
        ? 'token_rotated'
        : 'done';
    }
    const res = await apolloClient.mutate({
      mutation: UPDATE_ACCOUNT_BSC_ADDRESS,
      variables: { bscAddress: address },
      // SEND EXACTLY THE TOKEN WE VERIFIED. Checking the Keychain and then
      // letting the auth link read it again is not the same thing: the link
      // awaits App Check first, and an account switch landing in that window
      // would swap the token underneath a write the server never lets us undo.
      // Pinning also bypasses both proactive-refresh blocks, so a refresh
      // cannot substitute a personal-context token either.
      context: { pinnedAuthToken: verifiedToken, skipProactiveRefresh: true },
    });
    if (res?.data?.updateAccountBscAddress?.success) {
      await Keychain.setGenericPassword('ok', '1', { service: markerService }).catch(() => {});
      console.log('Registered BSC (savings) address');
      return 'registered';
    }
    console.log('BSC registration not accepted:', res?.data?.updateAccountBscAddress?.error);
    return 'done';
  } catch (e) {
    console.log('BSC address registration skipped (non-fatal, will retry):', e);
    await reportBscRegistrationFailure(e, reportToken);
    return 'done';
  }
}

/**
 * Tell the server why. An account without its address shows no balance and
 * cannot receive, and until 2026-12 the only trace was a line in this phone's
 * console.
 */
async function reportBscRegistrationFailure(cause: unknown, token?: string): Promise<void> {
  if (!token) return;
  try {
    const { bscRegistrationFailure, reportWalletRecoveryDiagnostic } = await import('./secureDeterministicWallet');
    await reportWalletRecoveryDiagnostic(bscRegistrationFailure(cause), {}, token);
  } catch { /* a report never breaks the app */ }
}

type WalletReplacementBackup = {
  assertReady?: () => void;
  protect: () => Promise<void>;
  signOwnership: (challenge: string, wallet: { address: string; privKeyHex: string }) => Promise<string>;
};

/** Google's half of replaceUnusedWallet: a verified Drive upload. */
export function driveWalletBackup({ subject, driveToken, sessionToken, onProgress, onCloudSyncResult }: {
  subject: string;
  driveToken: () => string | undefined;
  sessionToken: string;
  onProgress?: (message: string) => void;
  onCloudSyncResult: (synced: boolean) => void;
}): WalletReplacementBackup {
  return {
    assertReady: () => {
      if (!driveToken()) {
        throw new Error(
          'Para recuperar esta cuenta de forma segura, vuelve a iniciar sesión y activa el respaldo en Google Drive.'
        );
      }
    },
    protect: async () => {
      onProgress?.('Protegiendo tu nueva billetera en Google Drive...');
      const { getOrCreateMasterSecret } = await import('./secureDeterministicWallet');
      let synced = false;
      onCloudSyncResult(false);
      await getOrCreateMasterSecret(subject, driveToken(), {
        allowGenerate: true,
        provider: 'google',
        // Reenrollment is the one path where a local secret is not enough:
        // the old server anchor is about to be retired, so force a real
        // Drive upload even when the local-secret fast path could return.
        requireCloudSync: true,
        // This JWT stays request-scoped until reenrollment commits. The
        // backup reporter is fire-and-forget, so it must not consult the
        // intentionally invalidated Keychain session and later clear the
        // fresh JWT persisted below.
        backupReportAuthToken: sessionToken,
        onCloudSyncResult: (result) => { synced = result; onCloudSyncResult(result); },
      });
      if (!synced) {
        throw new Error(
          'No pudimos verificar el respaldo de tu nueva billetera en Google Drive. Inténtalo de nuevo antes de continuar.'
        );
      }
    },
    signOwnership: async (challenge, wallet) => {
      const { createWalletReenrollmentDriveAttestation } = await import('./secureDeterministicWallet');
      const { ownershipSignature } = await createWalletReenrollmentDriveAttestation(
        driveToken()!, challenge, wallet.address, wallet.privKeyHex,
      );
      return ownershipSignature;
    },
  };
}

async function registerBscAddressBestEffort(): Promise<boolean> {
  return ensureBscAddressRegistered();
}


const LEGACY_CONFIO_ASSET_ID = '3198568509';
const GOOGLE_DRIVE_APPDATA_SCOPE = 'https://www.googleapis.com/auth/drive.appdata';
const ga4SignUpServiceForUser = (userId: string) => `com.confio.analytics.sign_up.${userId}`;
const pendingGa4SignUps = new Set<string>();

async function emitNewUserSignupOnce(userId: unknown, method: 'google' | 'apple'): Promise<void> {
  if (!userId) return;
  const normalizedUserId = String(userId);
  const service = ga4SignUpServiceForUser(normalizedUserId);
  if (pendingGa4SignUps.has(service)) return;
  pendingGa4SignUps.add(service);
  try {
    const existing = await Keychain.getGenericPassword({ service });
    if (existing) return;

    // Claim the user-level dedupe marker before emitting. The login flow can
    // re-enter quickly; writing after Firebase allows duplicate sign_up events.
    await Keychain.setGenericPassword('ga4_sign_up', new Date().toISOString(), { service });

    const { AnalyticsService } = await import('./analyticsService');
    void AnalyticsService.logEvent('sign_up', {
      method,
      user_id: normalizedUserId,
    });
  } catch (_e) {
    // Analytics must not block authentication.
  } finally {
    pendingGa4SignUps.delete(service);
  }
}

// Import OAuth storage - handle gracefully if module not found
let oauthStorage: any = null;
try {
  const module = require('./oauthStorageService');
  oauthStorage = module.oauthStorage;
} catch (error) {
  console.warn('OAuth storage service not available:', error);
}

// Debug logging for environment variables
console.log('Environment variables loaded:');
console.log('GOOGLE_CLIENT_IDS:', GOOGLE_CLIENT_IDS);
console.log('API_URL:', API_URL);

// Type for storing JWT tokens
type TokenStorage = {
  accessToken: string;
  refreshToken: string;
};

// Type for decoded JWT payloads
type CustomJwtPayload = {
  type: string;
  [key: string]: any;
};

type LegacyMigrationInspection = {
  legacyAddress: string | null;
  derivedLegacyAddress: string | null;
  inspectionSucceeded: boolean;
};


/**
 * Report a lockout that happened after authentication succeeded.
 *
 * `sessionToken` is the token THIS sign-in was issued, never one read back
 * out of storage, so there is no question whose failure it describes. A
 * failure before authentication has no session and no diagnostic: it is
 * not a wallet lockout.
 */
async function reportSignInWalletLockout(
  error: unknown,
  sessionToken: string | undefined,
  evidence: RecoveryEvidenceSink,
): Promise<void> {
  if (!sessionToken) return;
  try {
    const { reportTerminalRecoveryFailure } = await import('./secureDeterministicWallet');
    await reportTerminalRecoveryFailure(error, sessionToken, evidence);
  } catch (reportError) {
    console.warn('[AuthService] Could not report the sign-in wallet failure:', reportError);
  }
}

/**
 * NOTE ON IDENTITY: recovery diagnostics are only sent from SIGN-IN, where
 * the session token comes from the sign-in response itself and is
 * unambiguously the identity the recovery belongs to.
 *
 * There used to be a helper here that read the stored token for callers
 * that are already signed in (backup setup, migration). It could not work:
 * sign-in writes the OAuth subject before the JWT, so mid-sign-in the two
 * stores describe different people, and a token refresh or account switch
 * landing afterwards reopens the same gap. Re-reading, timestamps and
 * transition windows all narrow it without closing it, and the failure
 * mode is filing one user's lockout against another. Those callers now
 * send nothing rather than something wrong.
 */

export class AccountDeactivatedError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AccountDeactivatedError';
  }
}



const within = <T>(work: Promise<T>, ms: number, unanswered: () => Error): Promise<T> => {
  let late: ReturnType<typeof setTimeout>;
  return Promise.race([work, new Promise<never>((_resolve, reject) => {
    late = setTimeout(() => reject(unanswered()), ms);
  })]).finally(() => clearTimeout(late));
};

const SESSION_READ_MS = 15000;
const GOOGLE_TOKENS_TURN_MS = 15000;
// Longer: Android may show its own permission screen before it answers.
const GOOGLE_TOKENS_ANSWER_MS = 60000;

export class AuthService {
  private static instance: AuthService;
  private auth = getAuth();
  private firebaseIsInitialized = false;
  private apolloClient: ApolloClient<any> | null = null;
  private token: string | null = null;
  private cachedDriveToken: string | null = null;
  /** The Google account whose Drive it opens. */
  private driveTokenOwner: string | null = null;
  /** Google can hand two sessions the same token: only this tells whose it is. */
  private driveTokenWrites = 0;
  private get driveAccessToken(): string | null { return this.cachedDriveToken; }
  private set driveAccessToken(token: string | null) {
    this.cachedDriveToken = token;
    this.driveTokenOwner = null;
    this.driveTokenWrites += 1;
  }

  private constructor() {
    onSessionReset(() => { this.sessionResets += 1; });
  }

  /** Set when Google never answered this sign-in's token request: only a restart helps. */
  driveUnanswered = false;

  /** Only this Google account's: another's would put one person's wallet in someone else's Drive. */
  getCachedDriveAccessToken(googleSubject: string): string | null {
    return this.driveTokenOwner === googleSubject ? this.driveAccessToken : null;
  }

  private getGoogleSignInErrorMessage(error: unknown): string {
    if (isErrorWithCode(error)) {
      switch (error.code) {
        case statusCodes.SIGN_IN_CANCELLED:
          return 'Cancelaste el inicio de sesión con Google.';
        case statusCodes.IN_PROGRESS:
          return 'Ya hay un inicio de sesión de Google en progreso.';
        case statusCodes.PLAY_SERVICES_NOT_AVAILABLE:
          return 'Google Play Services no está disponible o necesita actualización.';
        case statusCodes.SIGN_IN_REQUIRED:
          return 'Google no completó el inicio de sesión. Intenta nuevamente.';
        default:
          break;
      }
    }

    // Re-wrapping keeps only the message, so carry the support code across
    // now - the dialog is the one place a user can show it to us.
    return error instanceof Error && error.message
      ? withSupportCode(error.message, error)
      : 'No se pudo completar el inicio de sesión con Google.';
  }

  private getPublicAlgodServer(): string {
    const safeUrl = API_URL || '';
    return safeUrl.includes('confio.lat') || safeUrl.includes('mainnet')
      ? 'https://mainnet-api.algonode.cloud'
      : 'https://testnet-api.algonode.cloud';
  }

  private async getLegacyAddressIfMigrationPending(
    iss: string,
    oauthSubject: string,
    aud: string,
    provider: 'google' | 'apple',
    accountContext: AccountContext,
    expectedServerAddress?: string | null,
    pinnedAuthToken?: string,
  ): Promise<LegacyMigrationInspection> {
    if (accountContext.type !== 'personal') {
      return { legacyAddress: null, derivedLegacyAddress: null, inspectionSucceeded: true };
    }

    try {
      const { SecureDeterministicWalletService } = await import('./secureDeterministicWallet');
      const secureDeterministicWallet = SecureDeterministicWalletService.getInstance();
      const legacyWallet = await secureDeterministicWallet.restoreLegacyV1Wallet(
        iss,
        oauthSubject,
        aud,
        provider,
        accountContext.type,
        accountContext.index,
        accountContext.businessId,
        pinnedAuthToken,
      );

      // A reproducible server anchor is already the answer: there is no
      // collision and therefore no replacement to authorize. Avoid putting an
      // Algod request back on the ordinary matching-wallet login path.
      if (expectedServerAddress && legacyWallet.address === expectedServerAddress) {
        return {
          legacyAddress: legacyWallet.address,
          derivedLegacyAddress: legacyWallet.address,
          inspectionSucceeded: true,
        };
      }

      const algosdk = await import('algosdk');
      const algod = new algosdk.Algodv2('', this.getPublicAlgodServer(), '');

      let info: import('algosdk').modelsv2.Account;
      let inspectionTimeout: ReturnType<typeof setTimeout> | undefined;
      try {
        info = await Promise.race([
          algod.accountInformation(legacyWallet.address).do(),
          new Promise<never>((_, reject) => {
            inspectionTimeout = setTimeout(
              () => reject(new Error('Legacy Algod inspection timed out')),
              LEGACY_ALGOD_INSPECTION_TIMEOUT_MS,
            );
          }),
        ]);
      } catch {
        // Algod unreachable: we could NOT verify whether the legacy wallet
        // still holds value, so this must count as a failed inspection —
        // callers guard V2 derivation on it for unmigrated accounts.
        return {
          legacyAddress: null,
          derivedLegacyAddress: legacyWallet.address,
          inspectionSucceeded: false,
        };
      } finally {
        if (inspectionTimeout) clearTimeout(inspectionTimeout);
      }

      const { relevantAssets, spendableAlgo, hasMaterialValue } = inspectLegacyWalletBalance(
        info, [CONFIO_ASSET_ID, LEGACY_CONFIO_ASSET_ID, CUSD_ASSET_ID, USDC_ASSET_ID],
      );
      if (hasMaterialValue) {
        console.log('[AuthService] Legacy V1 wallet still holds value; preserving active address until migration completes.', {
          legacyAddress: legacyWallet.address,
          relevantAssetIds: relevantAssets.filter(asset => asset.amount > BigInt(0)).map(asset => asset.assetId),
          spendableAlgo: spendableAlgo.toString(),
        });
        return {
          legacyAddress: legacyWallet.address,
          derivedLegacyAddress: legacyWallet.address,
          inspectionSucceeded: true,
        };
      }

      return {
        legacyAddress: null,
        derivedLegacyAddress: legacyWallet.address,
        inspectionSucceeded: true,
      };
    } catch (error) {
      console.warn('[AuthService] Failed to inspect legacy migration state; blocking direct V2 derivation until migration state is verified:', error);
      return { legacyAddress: null, derivedLegacyAddress: null, inspectionSucceeded: false };
    }
  }

  public static getInstance(): AuthService {
    if (!AuthService.instance) {
      AuthService.instance = new AuthService();
    }
    return AuthService.instance;
  }

  public async initialize(): Promise<void> {
    try {
      console.log('AuthService - initialize() called');

      // Only initialize Firebase once
      if (!this.firebaseIsInitialized) {
        console.log('AuthService - Initializing Firebase');
        await this.initializeFirebase();
        this.firebaseIsInitialized = true;
        console.log('AuthService - Firebase initialized');
      } else {
        console.log('AuthService - Firebase already initialized');
      }


      // Check if we need to initialize a default account
      console.log('AuthService - Checking for default account initialization');
      await this.initializeDefaultAccountIfNeeded();
      console.log('AuthService - Default account check completed');
    } catch (error) {
      console.error('AuthService - Failed to initialize:', error);
      throw error;
    }
  }

  private async initializeFirebase() {
    try {
      await this.configureGoogleSignIn();
    } catch (error) {
      console.error('Firebase initialization error:', error);
      throw error;
    }
  }

  private async configureGoogleSignIn(enableDrive: boolean = false) {
    // perfLog is not defined here, it's defined within signInWithGoogle.
    // If perfLog is needed here, it should be passed as an argument or defined globally.
    // For now, removing the perfLog call as it would cause a lint error.
    // perfLog('Before GoogleSignin.configure()');
    try {
      // Build scopes dynamically based on user backup preference
      // NOTE: post_refund_status scope was removed as it was causing ApiException 12500
      const scopes = [
        'email',
        'profile',
      ];

      // Only add Drive scope if user consented to backup
      if (enableDrive) {
        scopes.push('https://www.googleapis.com/auth/drive.appdata');
        console.log('[AuthService] Drive scope ADDED to configuration');
      } else {
        console.log('[AuthService] Drive scope SKIPPED (user rejected backup)');
      }

      const clientIds = GOOGLE_CLIENT_IDS[__DEV__ ? 'development' : 'production'];

      const config: any = {
        scopes: scopes,
        webClientId: clientIds.web, // ALWAYS use the Web Client ID for Backend Verification
        offlineAccess: true,
        forceCodeForRefreshToken: true,
      };

      // Only add optional params if they are defined/needed
      // Empty strings can cause 'A non-recoverable sign in failure occurred' (12500) on Android
      // config.hostedDomain = ''; 
      // config.loginHint = '';
      // config.accountName = '';

      await GoogleSignin.configure(config);
      console.log('Google Sign-In configuration successful');
    } catch (error) {
      console.error('Error configuring Google Sign-In:', error);
      throw error;
    }
  }

  /**
   * Check if the user has granted Google Drive backup permission (scope).
   */
  async checkDriveBackupEnabled(): Promise<boolean> {
    try {
      await this.googleTokens();
      // On Android, scopes might not be directly inspectable from tokens in all versions,
      // but let's check current user scopes if available or assume based on successful configure.
      // A more reliable way is to check the currentUser object from GoogleSignin
      const currentUser = await GoogleSignin.getCurrentUser();
      if (currentUser && currentUser.scopes) {
        return currentUser.scopes.includes('https://www.googleapis.com/auth/drive.appdata');
      }
      return false;
    } catch (error) {
      console.warn('[AuthService] Failed to check Drive status', error);
      return false;
    }
  }

  /**
   * Get a Google Drive access token WITHOUT signing into Firebase.
   * This is used when an Apple Sign-In user wants to backup to Google Drive.
   * It gets the Drive access token but preserves the existing user's JWT.
   */
  async getDriveAccessTokenOnly(options?: {
    forceFreshSignIn?: boolean;
    expectedGoogleSubject?: string;
    /** Asked before the Google session is touched: false once it is someone else's. */
    stillWanted?: () => Promise<boolean>;
    /** Told each account this call's own Google sheet returned. */
    onGoogleUser?: (id: string) => void;
    /** The caller explains a missing Play Services itself: Google's own dialog would lie under it. */
    explainsPlayServices?: boolean;
    /** Hand the token to the caller only, not to the app-wide cache. */
    privateToken?: boolean;
  }): Promise<string | null> {
    const wanted = async () => !options?.stillWanted || options.stillWanted();
    try {
      console.log('[AuthService] Getting Drive access token only (preserving current user)...');

      if (!await wanted()) return null;
      // Configure Google Sign-In with Drive scope
      await this.configureGoogleSignIn(true);

      // Check Play Services
      try {
        await GoogleSignin.hasPlayServices({ showPlayServicesUpdateDialog: !options?.explainsPlayServices });
      } catch (error) {
        throw options?.explainsPlayServices && (error as any)?.code === statusCodes.PLAY_SERVICES_NOT_AVAILABLE
          ? new GooglePlayServicesUnavailableError() : error;
      }
      if (!await wanted()) return null;

      if (options?.forceFreshSignIn) {
        try {
          await GoogleSignin.signOut();
        } catch (signOutError) {
          console.warn('[AuthService] Local Google sign-out before fresh Drive authorization failed:', signOutError);
        }
        if (!await wanted()) return null;
      }

      let currentUser = GoogleSignin.getCurrentUser();
      let hasDriveScope = currentUser?.scopes?.includes(GOOGLE_DRIVE_APPDATA_SCOPE);
      if (currentUser && options?.expectedGoogleSubject
          && currentUser.user?.id !== options.expectedGoogleSubject) {
        // Left open from before, not chosen now: asking it for the permission,
        // or refusing it, would never offer theirs.
        await GoogleSignin.signOut().catch(() => {});
        if (!await wanted()) return null;
        currentUser = null;
        hasDriveScope = false;
      }
      if (!hasDriveScope) {
        const driveScopeResponse = currentUser
          ? await this.googleSheet(() => GoogleSignin.addScopes({ scopes: [GOOGLE_DRIVE_APPDATA_SCOPE] }))
          : await this.googleSheet(() => GoogleSignin.signIn());

        if (!driveScopeResponse || !isSuccessResponse(driveScopeResponse)) {
          if (driveScopeResponse && isCancelledResponse(driveScopeResponse)) {
            console.log('[AuthService] Drive access sign-in cancelled by user');
            return null;
          }

          console.warn('[AuthService] Drive access sign-in returned a non-success response');
          return null;
        }
        if (driveScopeResponse.data?.user?.id) options?.onGoogleUser?.(driveScopeResponse.data.user.id);
      }

      let driveScopedUser = GoogleSignin.getCurrentUser();
      if (!driveScopedUser?.scopes?.includes(GOOGLE_DRIVE_APPDATA_SCOPE)) {
        if (!await wanted()) return null;
        console.warn('[AuthService] Drive scope missing after scope request; forcing fresh Google sign-in');
        try {
          await GoogleSignin.signOut();
        } catch (signOutError) {
          console.log('[AuthService] Local Google sign-out before Drive retry ignored:', signOutError);
        }
        if (!await wanted()) return null;

        const freshSignInResponse = await this.googleSheet(() => GoogleSignin.signIn());
        if (!isSuccessResponse(freshSignInResponse)) {
          if (isCancelledResponse(freshSignInResponse)) {
            console.log('[AuthService] Fresh Drive access sign-in cancelled by user');
            return null;
          }

          console.warn('[AuthService] Fresh Drive access sign-in returned a non-success response');
          return null;
        }
        if (freshSignInResponse.data?.user?.id) options?.onGoogleUser?.(freshSignInResponse.data.user.id);

        driveScopedUser = GoogleSignin.getCurrentUser();
      }

      if (!driveScopedUser?.scopes?.includes(GOOGLE_DRIVE_APPDATA_SCOPE)) {
        throw new GoogleDriveScopeMissingError();
      }

      assertMatchingGoogleAccount(
        options?.expectedGoogleSubject,
        driveScopedUser.user?.id,
      );

      // Get the access token for Drive
      const { accessToken } = await this.googleTokens(driveScopedUser.user?.id, wanted);
      // Not for whoever opened Google while this one was being answered.
      if (!options?.privateToken && GoogleSignin.getCurrentUser()?.user?.id === driveScopedUser.user?.id) {
        this.driveAccessToken = accessToken || null;
        this.driveTokenOwner = driveScopedUser.user?.id || null;
      }

      console.log('[AuthService] Got Drive access token:', accessToken ? 'obtained' : 'failed');

      return accessToken || null;
    } catch (error) {
      if (
        error instanceof GoogleDriveScopeMissingError
        || error instanceof GoogleDriveAccountMismatchError
      ) {
        // Leave no mismatched/under-scoped Google session behind. The next
        // tap must reopen account selection instead of deterministically
        // failing against the same cached account again.
        if (!await wanted().catch(() => false)) throw error;
        try {
          await GoogleSignin.signOut();
        } catch (signOutError) {
          console.warn('[AuthService] Failed to clear unusable Google Drive session:', signOutError);
        }
        // A private one was never put there: by now it can be the next person's.
        if (!options?.privateToken) this.driveAccessToken = null;
        throw error;
      }
      if (error instanceof GoogleDriveUnansweredError || error instanceof GooglePlayServicesUnavailableError) throw error;
      if (isErrorWithCode(error)) {
        console.error('[AuthService] Failed to get Drive access token:', error.code, error.message);
      }
      console.error('[AuthService] Failed to get Drive access token:', error);
      return null;
    }
  }

  private async syncCurrentWalletToDrive(
    oauthData: { subject: string; provider: 'google' | 'apple' },
    accessToken: string,
    // Captured by the caller before it awaited anything, so a sign-in that
    // lands mid-flight cannot retag this user's failure as someone else's.
  ): Promise<void> {
      // Fetch the server's authoritative Algorand address so the restore
      // path can filter Drive candidates by expectedAddress. Without this,
      // findOldestRestorableDriveBackup returns the OLDEST decryptable
      // backup unconditionally — which is the wrong choice for users whose
      // Drive contains multiple V2 secrets (e.g. an older pre-migration
      // backup and a newer one from a V1->V2 migration). That manifested as
      // user 4662 (pebe): server expects VYHV..., but Drive also had the
      // older IADJP... blob, and the unfiltered restore handed back IADJP
      // every time the user tapped "Reintentar respaldo" or "Respaldo en
      // la Nube". Signature errors followed because the local secret no
      // longer derived to the server's address.
      let expectedAddress: string | null = null;
      let expectedEvmAddress: string | null = null;

      // PREFERRED: both anchors in ONE read, from a self-only resolver.
      // Two separate reads let the anchors come from different wallet
      // generations if a migration landed between them, which could either
      // resurrect a stale backup or deny a valid one.
      let anchorsResolved = false;
      try {
        const { GET_MY_WALLET_ANCHORS } = await import('../apollo/queries');
        const { data } = await apolloClient.query({
          query: GET_MY_WALLET_ANCHORS,
          fetchPolicy: 'network-only',
        });
        if (data?.myWalletAnchors) {
          expectedAddress = data.myWalletAnchors.algorandAddress || null;
          expectedEvmAddress = data.myWalletAnchors.bscAddress || null;
          anchorsResolved = true;
        }
      } catch (anchorErr) {
        console.warn('[AuthService] myWalletAnchors unavailable (older server?); falling back to the migration-status query:', anchorErr);
      }

      // FALLBACK for the deploy window, when the server predates
      // myWalletAnchors. Algorand-only: BSC-only accounts stay unanchored, and
      // that case is held safe on the client (an unanchored restore may not
      // REPLACE an existing local secret).
      if (!anchorsResolved) {
        try {
          const { GET_MY_MIGRATION_STATUS } = await import('../apollo/queries');
          const { data } = await apolloClient.query({
            query: GET_MY_MIGRATION_STATUS,
            fetchPolicy: 'network-only',
          });
          const personalAccount = (data?.userAccounts || []).find(
            (a: any) => a?.accountType === 'personal' && (a?.accountIndex ?? 0) === 0
          );
          expectedAddress = personalAccount?.algorandAddress || null;
        } catch (meErr) {
          console.warn('[AuthService] Failed to fetch expectedAddress before Drive sync (proceeding without filter):', meErr);
        }
      }

      if (expectedAddress || expectedEvmAddress) {
        console.log('[AuthService] enableDriveBackup anchors fetched from server:', {
          expectedAddress: redactAddress(expectedAddress),
          expectedEvmAddress: redactAddress(expectedEvmAddress),
        });
      } else {
        console.log('[AuthService] enableDriveBackup: no server-side anchor available; proceeding without filter');
      }

      // Sync to Drive using the access token. If Drive already contains V2
      // backups, getOrCreateMasterSecret restores the oldest valid backup
      // whose address matches expectedAddress (when provided). Without
      // expectedAddress it would return the oldest decryptable blob
      // regardless of address — the bug we are closing here.
      const { getOrCreateMasterSecret, reportBackupStatus } = await import('./secureDeterministicWallet');
      await getOrCreateMasterSecret(oauthData.subject, accessToken, {
        provider: oauthData.provider,
        requireCloudSync: true,
        expectedAddress,
        expectedEvmAddress,
        // Reported once, below.
        backupReportSession: async () => null,
      });
      console.log('[AuthService] Master secret synced to Drive');

      // Theirs alone, though Google and Drive can outlast their session. Any
      // answer renews a token that expired meanwhile: a pinned one cannot.
      await this.registeredPersonalWallet().catch(() => null);
      const token = await this.sessionTokenFor(oauthData.subject);
      if (!token) throw new Error('Tu sesión expiró. Vuelve a iniciar sesión.');
      // Unconfirmed, a phone that lost its key would never be sent to Drive.
      if (!await reportBackupStatus('google_drive', token)) {
        throw new Error('Tu respaldo se guardó, pero no pudimos confirmarlo. Revisa tu conexión e inténtalo de nuevo.');
      }
      console.log('[AuthService] Backup status reported for current user');
  }

  private openGoogleSheet: Promise<void> | null = null;

  /**
   * One sheet at a time: Android answers the latest caller with whichever sheet
   * closes first, so one left open by the person before could sign them in as
   * the next. Refused rather than queued: that sheet is in front of the app.
   */
  private async googleSheet<T>(open: () => Promise<T>): Promise<T> {
    if (Platform.OS === 'android' && this.openGoogleSheet) throw new GoogleDriveUnansweredError();
    const request = open();
    const closed: Promise<void> = request.then(() => undefined, () => undefined).then(() => {
      if (this.openGoogleSheet === closed) this.openGoogleSheet = null;
    });
    this.openGoogleSheet = closed;
    return request;
  }

  private googleTokensTurn: Promise<unknown> = Promise.resolve();

  /**
   * One request at a time: Android answers the latest caller with whichever
   * request ends first, so a slow one could hand its person's token to the next.
   */
  private googleTokens(googleUser?: string, wanted?: () => Promise<boolean>) {
    const before = this.googleTokensTurn;
    const unanswered = () => new GoogleDriveUnansweredError();
    let asked: Promise<unknown> = Promise.resolve();
    const tokens = within(before, GOOGLE_TOKENS_TURN_MS, unanswered).then(async () => {
      // Android may ask for permission on screen: not on the next person's.
      if (wanted && !await wanted()) throw new Error('The Google token is no longer wanted');
      // Changed while waiting: not a wrong choice, and no longer this caller's
      // to close.
      if (googleUser && GoogleSignin.getCurrentUser()?.user?.id !== googleUser) {
        throw new Error('The Google account changed before its token was requested');
      }
      const request = GoogleSignin.getTokens();
      asked = request.then(() => undefined, () => undefined);
      return within(request, GOOGLE_TOKENS_ANSWER_MS, unanswered);
    });
    // Giving up does not free the turn: the phone is still busy with it.
    this.googleTokensTurn = tokens.then(() => undefined, () => undefined).then(() => Promise.all([before, asked]))
      .then(() => undefined); // the tokens themselves are not kept
    return tokens;
  }

  /** With `writes`, a token the cache got since is left there: it is another session's. */
  private async clearRejectedDriveToken(rejectedToken = this.driveAccessToken, writes?: number): Promise<void> {
    if (!rejectedToken) return;
    try {
      await GoogleSignin.clearCachedAccessToken(rejectedToken);
    } catch (clearTokenError) {
      console.warn('[AuthService] Failed to clear rejected Drive token:', clearTokenError);
    } finally {
      if (this.driveAccessToken === rejectedToken && (writes === undefined || writes === this.driveTokenWrites)) {
        this.driveAccessToken = null;
      }
    }
  }

  /** Counts sign-outs and sign-ins as they start, so a pending restore can tell without waiting. */
  private sessionChanges = 0;
  /** Counts sessions cleared, by the server too: the app hears of those only a second later. */
  private sessionResets = 0;
  /** Differs once a sign-out or sign-in has started, or the session was cleared, since it was read. */
  get sessionMark(): number { return this.sessionChanges + this.sessionResets; }
  private signingOut = 0;
  /** Whose Google token was rejected too late to renew: iOS hands the same one out again. */
  private freshGoogleFor: string | null = null;
  /** Google sign-in sheets open or completed: whatever Google account is open afterwards is theirs. */
  private googleSignIns = 0;

  /** The session's token and whose it is, or null when there is none we can trust. */
  private async storedSession(): Promise<{ token: string; userId: string } | null> {
    const creds = await Keychain.getGenericPassword({ service: AUTH_KEYCHAIN_SERVICE });
    const token = creds && creds.password ? JSON.parse(creds.password)?.accessToken : null;
    const userId = token ? jwtUserId(token) : null;
    return userId ? { token, userId } : null;
  }

  /** Identities stored before 2026-12 do not say whose they are: those pass. */
  private isIdentityOf(identity: { userId?: string } | null | undefined, session: { userId: string } | null): boolean {
    return !!identity && !!session && (!identity.userId || identity.userId === session.userId);
  }

  /**
   * The open session's token, only while it is this identity's. The token is
   * read first: a sign-in stores the identity before its token, and with the
   * user it signed in as, so one left from the session before is refused.
   */
  async sessionTokenFor(subject: string): Promise<string | null> {
    const mark = this.sessionMark;
    const session = await this.storedSession();
    const { oauthStorage } = await import('./oauthStorageService');
    const identity = await oauthStorage.getOAuthSubject();
    // A sign-out in progress has already cleared, or is about to clear, what
    // its caller would write. Nor is a token still theirs whose session ended
    // while the identity, which stays stored, was being read.
    return !this.signingOut && mark === this.sessionMark && session && identity?.subject === subject && this.isIdentityOf(identity, session)
      ? session.token : null;
  }

  /**
   * True when this phone holds no key for a wallet that has a Drive backup.
   *
   * Drive is the durable copy and the phone's is only a cache, but the app
   * reads Drive at sign-in alone: a phone that lost its cache stayed without a
   * wallet for good. Only a CONFIRMED absence counts: an unreadable or corrupt
   * keystore throws, and so does an unanswered query, so the caller asks again
   * later. A V1 account has no such key and is migration's business.
   */
  async needsDriveReconnect(): Promise<boolean> {
    const { oauthStorage } = await import('./oauthStorageService');
    const identity = await oauthStorage.getOAuthSubject();
    // A failed read says null too, and the caller just saw a session.
    if (!identity?.subject) throw new Error('Identity unavailable');
    // A sign-in cut short leaves its identity beside the session before.
    if (!this.isIdentityOf(identity, await this.storedSession())) throw new Error('Identity is not the session\'s');
    if (identity.provider !== 'google') return false;
    const { getExistingLocalV2MasterSecret } = await import('./secureDeterministicWallet');
    if (await getExistingLocalV2MasterSecret(identity.subject)) return false;
    const { GET_ME, GET_MY_MIGRATION_STATUS } = await import('../apollo/queries');
    // The answer is kept for this app start, so it is never an old one.
    const now = { fetchPolicy: 'network-only' as const, context: { queryDeduplication: false } };
    const [me, status] = await Promise.all([
      apolloClient.query({ query: GET_ME, ...now }),
      apolloClient.query({ query: GET_MY_MIGRATION_STATUS, ...now }),
    ]);
    const personal = (status.data?.userAccounts || []).find((row: any) =>
      String(row?.accountType).toLowerCase() === 'personal' && (row?.accountIndex ?? 0) === 0);
    if (!me.data?.me || !personal) throw new Error('Wallet status unavailable');
    if (!personal.isKeylessMigrated
      || String(me.data.me.backupProvider || '').toLowerCase() !== 'google_drive') return false;
    // A backup is only taken against a registered address: with none, every
    // attempt would fail.
    const registered = await this.registeredPersonalWallet();
    return !!(registered.algorandAddress || registered.bscAddress);
  }

  private async registeredPersonalWallet() {
    const { GET_MY_WALLET_ANCHORS } = await import('../apollo/queries');
    const { data } = await apolloClient.query({
      query: GET_MY_WALLET_ANCHORS, fetchPolicy: 'network-only',
      context: { queryDeduplication: false }, // never another session's answer
    });
    // Null is a request the server did not recognise, not an account without
    // addresses.
    if (!data?.myWalletAnchors) throw new WalletRecoveryError('unexpected');
    return {
      accountType: 'personal' as const, accountIndex: 0,
      algorandAddress: data.myWalletAnchors.algorandAddress || null,
      bscAddress: data.myWalletAnchors.bscAddress || null,
    };
  }

  /**
   * Bring the registered wallet back from Drive without signing out.
   *
   * Never generates a wallet, overwrites a backup or changes a registration: the
   * backup must derive the personal addresses the server has. The Google sheet
   * can outlive the session that opened it, so nothing is kept unless the same
   * person is still signed in. Resolves false when Drive access was not given,
   * the session changed or stillAsked says no; throws when the backup could not
   * be used.
   */
  async reconnectDriveWallet(
    onReading?: (reading: boolean) => void | Promise<void>, stillAsked: () => boolean = () => true,
    /** Resolves when Google may show its screens: they open above the app's lock. */
    inFront?: () => Promise<void>,
  ): Promise<boolean> {
    const sessionChangesBefore = this.sessionChanges;
    const googleSignInsBefore = this.googleSignIns;
    // The cached token is theirs from before. This restore's own never enter the
    // shared cache, where a late one could replace the next person's.
    const tokenWritesBefore = this.driveTokenWrites;
    if (this.signingOut) return false;
    const { oauthStorage } = await import('./oauthStorageService');
    const { WalletRecoveryError } = await import('./walletRecoveryErrors');
    // A phone that never answers these would keep the recovery's turn, and
    // Google's, for good.
    const read = <T>(work: Promise<T>) => within(work, SESSION_READ_MS, () => new WalletRecoveryError('unexpected'));
    const readIdentity = () => read(oauthStorage.getOAuthSubject());
    const readSession = () => read(this.storedSession());
    const identity = await readIdentity();
    const session = await readSession();
    if (identity?.provider !== 'google' || !identity.subject || !session || !this.isIdentityOf(identity, session)) return false;
    const subject: string = identity.subject;
    const sameSession = async () => {
      const [identityNow, sessionNow] = [await readIdentity(), await readSession()];
      return this.sessionChanges === sessionChangesBefore
        && identityNow?.provider === 'google' && identityNow.subject === subject && this.isIdentityOf(identityNow, sessionNow)
        && sessionNow?.userId === session.userId ? sessionNow : null;
    };
    const {
      getSignInWalletCandidate, reportBackupStatus,
    } = await import('./secureDeterministicWallet');
    const { candidateMatchesRegistration } = await import('./signInWalletReconciliation');
    let sessionEnded = false;
    // Without the keystore, which is too slow to ask before every file.
    const stopped = () => sessionEnded || this.sessionChanges !== sessionChangesBefore || !stillAsked();
    const stillWanted = async () => !!await sameSession() && !stopped();
    // The Google accounts this restore opened: theirs, and a wrong one chosen.
    const ownGoogleUsers = new Set([subject]);
    const authorization = {
      expectedGoogleSubject: subject, privateToken: true, explainsPlayServices: true,
      // In front last: reading the session takes long enough for the lock to
      // come back. A session that ended under the lock counts as stopped.
      stillWanted: async () => {
        if (!await stillWanted()) return false;
        await inFront?.();
        return !stopped();
      },
      onGoogleUser: (id: string) => { ownGoogleUsers.add(id); },
    };
    // The rest of the app hears of a session the server ended only a second
    // later. A token is renewed without clearing it, so nothing more of their
    // Drive is read, nor asked of Google; if it was still there, they can retry.
    const unwatch = onSessionReset(() => { sessionEnded = true; });
    let usedToken: string | null = null;
    // Google keeps handing out a token it has rejected until it is cleared,
    // also when nobody waits for this restore any more.
    const dropIfRejected = async (error: any) => {
      if (!usedToken || !isDriveAuthorizationFailure(error)) return;
      // A refused permission as well: the same authorization is refused again.
      this.freshGoogleFor = subject;
      if (error.status !== 401) return;
      await this.clearRejectedDriveToken(usedToken, tokenWritesBefore);
    };
    try {
      const driveToken = await this.getDriveAccessTokenOnly(
        this.freshGoogleFor === subject ? { ...authorization, forceFreshSignIn: true } : authorization);
      if (!driveToken || !await stillWanted()) return false;
      this.freshGoogleFor = null;
      await onReading?.(true);
      // Not pinned: a token may expire behind Google's sheet, and whose
      // session it is gets checked again before anything is kept.
      const registered = await this.registeredPersonalWallet();
      if (!registered.algorandAddress && !registered.bscAddress) throw new WalletRecoveryError('unexpected');
      // Stopped or signed out meanwhile: their Drive is not opened any more.
      if (!await stillWanted()) return false;
      usedToken = driveToken;
      const candidate = await runWithDriveAuthorizationRetry(driveToken, async token => {
        usedToken = token;
        if (!await stillWanted()) return null;
        try {
          return await getSignInWalletCandidate(subject, token, { anchors: [registered], stopped });
        } catch (error) {
          if (!await stillWanted()) {
            await dropIfRejected(error);
            return null;
          }
          // Backups from before the manifest, checked against the same addresses.
          if (!(error instanceof WalletRecoveryError) || error.code !== 'missing') throw error;
          try {
            let refused: WalletRecoveryError;
            try {
              return await getSignInWalletCandidate(subject, token, { legacyRegistrations: [registered], stopped });
            } catch (legacyError) {
              if (!(legacyError instanceof WalletRecoveryError)
                || !['missing', 'unreadable', 'mismatch'].includes(legacyError.code)) throw legacyError;
              refused = legacyError;
            }
            // Then any file left unlisted, checked the same way: a damaged or
            // foreign older one must not hide it.
            if (stopped()) throw refused;
            return await getSignInWalletCandidate(subject, token, { anchors: [registered], stopped, searchUnlisted: true })
              .catch(lastError => {
                throw lastError instanceof WalletRecoveryError && lastError.code === 'missing' ? refused : lastError;
              });
          } catch (lastError) {
            if (await stillWanted()) throw lastError;
            await dropIfRejected(lastError);
            return null;
          }
        }
      }, async () => {
        await this.clearRejectedDriveToken(driveToken, tokenWritesBefore);
        if (!await stillWanted()) return null;
        await onReading?.(false); // Google's sheet comes back
        if (!await stillWanted()) return null;
        const fresh = await this.getDriveAccessTokenOnly({ ...authorization, forceFreshSignIn: true });
        if (fresh) await onReading?.(true);
        return fresh;
      });
      if (!await stillWanted()) return false;
      // The wait goes on, so this was one failed look at who is signed in.
      if (!candidate) throw new WalletRecoveryError('unexpected');
      if (!candidateMatchesRegistration(candidate.forAccount(registered), registered)) {
        throw new WalletRecoveryError('mismatch');
      }
      // Reading Drive can take minutes; another phone may have changed it.
      const askStillRegistered = async () => {
        const latest = await this.registeredPersonalWallet();
        // One added since is fine when it is this wallet's own; one gone is not.
        if (!candidateMatchesRegistration(candidate.forAccount(latest), latest)
          || (registered.algorandAddress && latest.algorandAddress !== registered.algorandAddress)
          || (registered.bscAddress && !latest.bscAddress)) throw new WalletRecoveryError('mismatch');
        return latest;
      };
      const confirmRegistered = async () => {
        if (stopped()) return false; // the key's lock is not held for an answer nobody needs
        await askStillRegistered();
        return !stopped();
      };
      if (!await confirmRegistered()) return false;
      const now = await sameSession();
      if (!now) return false;
      if (!await candidate.persist({ onlyIfAbsent: true, stillWanted, confirmRegistered })) return false;
      // Saved. Only another session makes that nobody's news.
      if (this.sessionChanges !== sessionChangesBefore) return false;
      // The receive screens read it from this phone, and the check that would
      // bring it does not get there while Algorand cannot be reached. Without
      // it the wallet is back all the same.
      const stillTheirs = () => !sessionEnded && this.sessionChanges === sessionChangesBefore;
      // Saving took its time: money sent to an address another phone replaced
      // meanwhile would be lost to them. Unanswered counts as replaced; the
      // checks that follow bring the address and settle which wallet is right.
      const latest = await askStillRegistered().catch(() => {
        console.warn('[AuthService] Recovered wallet not confirmed as registered.');
        return null;
      });
      if (latest?.bscAddress && stillTheirs()) {
        await candidate.publish(stillTheirs).catch(() =>
          console.warn('[AuthService] Could not keep the recovered receiving address.'));
      }
      if (this.sessionChanges !== sessionChangesBefore) return false;
      // Not awaited: the wallet is back, and a stalled connection must not hold
      // the person. An unanswered report stays pending for the next sign-in.
      if (latest) void reportBackupStatus('google_drive', now.token)
        .then(reported => (reported ? candidate.clearPendingBackupReport() : undefined))
        .catch(() => {});
      return true;
    } catch (error: any) {
      // The renewed one too, or while a key found in Drive's history was
      // uploaded again.
      await dropIfRejected(error);
      throw error;
    } finally {
      unwatch();
      // Never leave this person's Google access for whoever is next, nor take
      // away the access the next person already got.
      const openedHere = () => {
        const id = GoogleSignin.getCurrentUser()?.user?.id;
        return id && ownGoogleUsers.has(id) && this.googleSignIns === googleSignInsBefore ? id : null;
      };
      if (await sameSession().catch(() => null)) {
        // Still theirs, but a wrong account chosen here must not stay open. The
        // authorization leaves that to us once nobody waits for it.
        const chosen = openedHere();
        if (chosen && chosen !== subject) await GoogleSignin.signOut().catch(() => {});
      } else {
        if (this.driveTokenWrites === tokenWritesBefore) this.driveAccessToken = null;
        // The next person's sheet closes before their session is stored, so an
        // account this restore did not open, or one that has been authorized
        // again since, is left alone. A session the server ended keeps its
        // identity: only one still open entitles anyone to this account.
        const sessionNow = this.signingOut ? null : await readSession().catch(() => null);
        const identityNow = sessionNow && await readIdentity().catch(() => null);
        const googleUser = openedHere();
        if (googleUser && !this.driveAccessToken
            && !(googleUser === identityNow?.subject && this.isIdentityOf(identityNow, sessionNow))) {
          await GoogleSignin.signOut().catch(() => {});
        }
      }
    }
  }

  private async renewSignInDriveAccess(rejectedToken: string, subject: string): Promise<string | null> {
    await this.clearRejectedDriveToken(rejectedToken);
    return this.getDriveAccessTokenOnly({ forceFreshSignIn: true, expectedGoogleSubject: subject });
  }

  /**
   * Enable Google Drive backup for the CURRENT user (works for Apple Sign-In users too).
   * This gets a Drive access token, syncs the master secret to Drive, and reports the backup
   * status to the CURRENT user (not a new Google user).
   *
   * A Drive 401/403 gets one clean Google reauthorization and one retry. We
   * never loop beyond that: repeated consent prompts are both confusing and
   * incapable of fixing project policy/quota errors.
   */
  async enableDriveBackup(): Promise<{
    success: boolean;
    error?: string;
    supportCode?: string;
    /** Google storage is full: only the user can fix it by freeing space. */
    storageFull?: boolean;
  }> {
    console.log('[AuthService] Enabling Drive backup for current user...');

    try {
      // Read the Confío identity before opening Google's account chooser. A
      // Google-backed Confío session must use that SAME Google subject for
      // Drive; email text is mutable and is therefore not an identity anchor.
      const { oauthStorage } = await import('./oauthStorageService');
      const oauthData = await oauthStorage.getOAuthSubject();
      if (!oauthData?.subject) {
        console.error('[AuthService] No OAuth subject found for backup');
        return { success: false, error: 'No se encontró información de la cuenta' };
      }

      const expectedGoogleSubject = oauthData.provider === 'google'
        ? oauthData.subject
        : undefined;

      const accessToken = await this.getDriveAccessTokenOnly({ expectedGoogleSubject });
      if (!accessToken) {
        console.error('[AuthService] Failed to get Drive access token');
        return { success: false, error: 'No se pudo obtener acceso a Google Drive' };
      }

      // No recovery diagnostic from here. This is backup SETUP, run by an
      // already-signed-in user from Profile: cancelling the consent sheet
      // is not a lockout, the wallet on this device still works, and a row
      // filed here would spend the hourly allowance a real lockout needs.
      await runWithDriveAuthorizationRetry(
        accessToken,
        token => this.syncCurrentWalletToDrive(oauthData, token),
        async firstError => {
          console.warn('[AuthService] Drive rejected authorization; retrying once with a fresh Google session:', {
            status: firstError.status,
            supportCode: driveSupportCode(firstError),
          });
          await this.clearRejectedDriveToken();
          return this.getDriveAccessTokenOnly({
            forceFreshSignIn: true,
            expectedGoogleSubject,
          });
        },
      );

      return { success: true };
    } catch (error: any) {
      console.error('[AuthService] Failed to enable Drive backup:', error);
      if (isDriveAuthorizationFailure(error)) {
        await this.clearRejectedDriveToken();
      }
      return {
        success: false,
        error: error?.message || 'Error desconocido',
        supportCode: driveSupportCode(error),
        storageFull: isDriveStorageQuotaError(error),
      };
    }
  }

  /**
   * Restore wallet from a specific backup in Google Drive.
   * This OVERWRITES the current local wallet with the backup.
   * 
   * @param walletId - The wallet ID to restore (from manifest entry)
   * @param lastBackupAt - Optional timestamp to help identify file if ID is null
   * @returns Object with success flag or error
   */
  async restoreFromDriveBackup(walletId?: string, lastBackupAt?: string): Promise<{ success: boolean; error?: string }> {
    try {
      console.log('[AuthService] Restoring from Drive backup:', walletId, 'timestamp:', lastBackupAt);

      // Get Drive access token
      const accessToken = await this.getDriveAccessTokenOnly();
      if (!accessToken) {
        return { success: false, error: 'No se pudo obtener acceso a Google Drive' };
      }

      // Get OAuth subject
      const { oauthStorage } = await import('./oauthStorageService');
      const oauthData = await oauthStorage.getOAuthSubject();
      if (!oauthData?.subject) {
        return { success: false, error: 'No se encontró información de la cuenta' };
      }

      // Restore from backup
      const { restoreFromBackup } = await import('./secureDeterministicWallet');
      const success = await restoreFromBackup(accessToken, walletId, oauthData.subject, lastBackupAt);

      if (success) {
        console.log('[AuthService] Wallet restored successfully');

        // AUTO-RELOAD: Force the wallet service to refresh its memory cache
        // This prevents the user from needing to restart the app or re-login
        try {
          // 4. Update Local Address Cache & Backend
          // We use computeAndStoreAlgorandAddress because it:
          // A) Re-derives the wallet (updating in-memory seeds)
          // B) Updates the Backend (UPDATE_ACCOUNT_ALGORAND_ADDRESS)
          // C) KEYCHAIN CACHE: Updates the stored address cache (Fixes DepositScreen stale data)
          const { AccountManager } = await import('../utils/accountManager');
          const accountManager = AccountManager.getInstance();
          const context = await accountManager.getActiveAccountContext();

          console.log('[AuthService] Restore complete. auto-refreshing address cache for context:', context);
          await this.computeAndStoreAlgorandAddress(context);

          console.log('[AuthService] Wallet restore & address sync complete.');
        } catch (reloadErr) {
          console.warn('[AuthService] Failed to auto-reload wallet state:', reloadErr);
          // Non-fatal, user might just need to restart if this fails
        }

        // Report backup status to track in dashboard
        try {
          const { reportBackupStatus } = await import('./secureDeterministicWallet');
          await reportBackupStatus('google_drive');
          console.log('[AuthService] Backup status reported for restored user');
        } catch (reportErr) {
          console.warn('[AuthService] Failed to report backup status:', reportErr);
        }

        return { success: true };
      } else {
        return { success: false, error: 'No se pudo restaurar la billetera' };
      }
    } catch (error: any) {
      console.error('[AuthService] Failed to restore from Drive backup:', error);
      return { success: false, error: error?.message || 'Error desconocido' };
    }
  }

  async signInWithGoogle(
    onProgress?: (message: string) => void,
    enableDrive: boolean = true
  ): Promise<{
    userInfo: {
      email: string | null;
      firstName: string;
      lastName: string;
      photoURL: string | null;
    };
    walletData: {
      algorandAddress: string | null;
      isPhoneVerified: boolean;
    };
    requiresBackupCompletion: boolean;
  }> {
    this.sessionChanges += 1;
    const attempt = this.sessionChanges;
    this.driveUnanswered = false;
    const startTime = Date.now();
    const perfLog = (step: string) => {
      console.log(`[PERF] ${step}: ${Date.now() - startTime}ms`);
    };
    // Set the moment this sign-in is authenticated, and used only by the
    // catch at the end of this method. Recovery fills the sink as it goes.
    let signInSession: string | undefined;
    const walletEvidence: RecoveryEvidenceSink = {};

    try {
      console.log(`Starting Google Sign-In process (Drive Scope: ${enableDrive})...`);

      // Configure with appropriate scopes based on user's backup choice
      // NOTE: This is safe now that we removed the post_refund_status scope
      await this.configureGoogleSignIn(enableDrive);

      perfLog('Start');
      // Don't show progress during Google modal



      // 1) Sign in with Google first
      console.log('Checking Play Services...');
      perfLog('Before Play Services check');
      await GoogleSignin.hasPlayServices();
      perfLog('After Play Services check');
      console.log('Play Services check passed');

      console.log('Attempting Google Sign-In...');

      // CRITICAL FIX: Force sign-out to ensure we get a fresh token (avoid stale ID token errors)
      try {
        await GoogleSignin.signOut();
        console.log('Forced local sign-out to ensure fresh token');
      } catch (e) {
        // Ignore if already signed out
        console.log('Local sign-out ignored (not signed in)');
      }

      perfLog('Before GoogleSignin.signIn()');
      this.googleSignIns += 1;
      const mine = this.googleSignIns;
      const userInfo = await this.googleSheet(() => GoogleSignin.signIn()).catch(error => error);
      if (!isSuccessResponse(userInfo)) {
        // It opened no account. One open now was chosen on a sheet from before,
        // which left it alone while this one was up.
        if (this.googleSignIns === mine) await GoogleSignin.signOut().catch(() => {});
        this.googleSignIns -= 1;
        if (userInfo instanceof Error) throw userInfo;
      }
      perfLog('After GoogleSignin.signIn()');
      console.log('Google Sign-In response received');

      if (!isSuccessResponse(userInfo)) {
        if (isCancelledResponse(userInfo)) {
          throw new Error('Cancelaste el inicio de sesión con Google.');
        }

        throw new Error('No se pudo completar el inicio de sesión con Google.');
      }

      // 2) Use the ID token directly from the successful sign-in payload.
      // `getTokens()` is less reliable on some Android devices even after a
      // successful sign-in, so we only call it when we actually need Drive access.
      perfLog('Google Sign-In complete');
      // NOW show loading - Google modal is closed
      onProgress?.('Verificando tu cuenta...');
      const idToken = userInfo.data.idToken;
      let accessToken: string | undefined;

      if (enableDrive) {
        try {
          console.log('Getting Google access token for Drive...');
          const tokenResponse = await this.googleTokens(userInfo.data.user?.id);
          accessToken = tokenResponse.accessToken;
          console.log('Got Drive access token:', {
            hasAccessToken: !!accessToken,
          });
        } catch (tokenError) {
          if (isErrorWithCode(tokenError)) {
            console.warn('[AuthService] Could not get Google Drive token:', tokenError.code, tokenError.message);
          } else {
            console.warn('[AuthService] Could not get Google Drive token:', tokenError);
          }
          // Nobody needs Drive to sign in; a wallet still to be moved does.
          this.driveUnanswered = tokenError instanceof GoogleDriveUnansweredError;
          accessToken = undefined;
        }
      }
      perfLog('Resolved Google sign-in tokens');

      // Use the accessToken for Drive sync if user chose "Accept"
      let driveAccessToken = enableDrive ? accessToken : undefined;
      this.driveAccessToken = driveAccessToken || null;
      this.driveTokenOwner = userInfo.data.user?.id || null;
      console.log(`[AuthService] enableDrive=${enableDrive}, driveAccessToken=${driveAccessToken ? 'obtained' : 'skipped'}`);

      // Debug: Check what's in the userInfo from Google Sign-In
      console.log('[AuthService] Google Sign-In userInfo - parsed:', {
        type: userInfo?.type,
        userId: userInfo?.data?.user?.id,
        userEmail: userInfo?.data?.user?.email,
        userName: userInfo?.data?.user?.name,
        idToken: userInfo?.data?.idToken ? '***REDACTED***' : undefined,
        serverAuthCode: userInfo?.data?.serverAuthCode ? '***REDACTED***' : undefined,
      });

      if (!idToken) {
        throw new Error('No ID token received from Google Sign-In');
      }

      // 3) Sign in with Firebase using the Google credential
      onProgress?.('Autenticando tu cuenta...');
      console.log('Creating Firebase credential...');
      const firebaseCred = GoogleAuthProvider.credential(idToken);
      console.log('Signing in with Firebase...');
      const { user } = await signInWithCredential(this.auth, firebaseCred);
      console.log('Firebase sign-in response:', user ? 'User received' : 'No user');
      perfLog('Firebase sign-in complete');

      if (!user) {
        throw new Error('No user returned from Firebase sign-in');
      }

      console.log('Getting Firebase ID token...');
      const firebaseToken = await getIdToken(user);
      console.log('Firebase token received');

      // 4) Collect device fingerprint
      console.log('Collecting device fingerprint...');
      let deviceFingerprint = null;
      try {
        deviceFingerprint = await DeviceFingerprint.generateFingerprint();
        console.log('Device fingerprint collected successfully');
      } catch (error) {
        console.error('Error collecting device fingerprint:', error);
        // Continue without fingerprint rather than failing authentication
      }

      // 5) Capture OAuth subject. Master secret creation is intentionally
      // deferred until after backend auth tells us whether this identity already
      // has a registered Algorand address.
      const googleSubject = userInfo?.data?.user?.id;
      if (!googleSubject) {
        throw new Error('No OAuth subject found in Google sign-in response.');
      }
      let driveSyncSucceeded = false;

      // Use OAuth subject directly from Google Sign-In response
      // (googleSubject is already retrieved and verified above)

      // 6) Authenticate with backend using Web3Auth (derive wallet after JWT is stored)
      console.log('Authenticating with backend...');
      perfLog('Starting backend authentication');
      onProgress?.('Verificando seguridad del dispositivo...');
      const { appCheckService } = await import('./appCheckService');
      // Missing attestation must reach the server for policy and diagnostics.
      // This does not bypass Firebase authentication or server enforcement.
      await appCheckService.primeTokenForAuth();
      const { WEB3AUTH_LOGIN } = await import('../apollo/mutations');
      const { data: { web3AuthLogin: loginResponse } } = await apolloClient.mutate({
        mutation: WEB3AUTH_LOGIN,
        variables: {
          firebaseIdToken: firebaseToken,
          algorandAddress: null,
          deviceFingerprint: deviceFingerprint ? JSON.stringify(deviceFingerprint) : null,
          platformOs: Platform.OS
        }
      });
      // Apollo results may be frozen; reconciliation updates only this sign-in's copy.
      const authData = loginResponse ? { ...loginResponse, user: { ...loginResponse.user } } : null;
      signInSession = authData?.accessToken;
      console.log('Backend authentication response:', authData ? 'Data received' : 'No data');
      perfLog('Backend authenticated');

      if (!authData || !authData.success) {
        const backendError = authData?.error || 'Backend authentication failed';
        const normalizedError = backendError.toLowerCase();
        if (normalizedError.includes('desactivada') || normalizedError.includes('deleted')) {
          throw new AccountDeactivatedError(backendError);
        }
        throw new Error(backendError);
      }
      if (authData.isNewUser) {
        void emitNewUserSignupOnce(authData.user?.id, 'google');
      }

      // For later wallet derivation. Only now, with the user it belongs to: a
      // session left from before is never taken for this identity's.
      const { oauthStorage } = await import('./oauthStorageService');
      await oauthStorage.storeOAuthSubject(googleSubject, 'google', jwtUserId(authData.accessToken) ?? undefined);

      const invalidateBackendSession = (reason: string) => this.invalidateSignInSession(reason);

      // Authentication itself is deliberately DB-only. The server normally
      // returns a background-precomputed grant; this branch only supports a
      // transitional server that explicitly requests the separate preflight.
      if (authData.walletReenrollmentRequired) {
        try {
          if (!authData.walletReenrollmentPreparationToken || !authData.accessToken) {
            throw new Error(
              'No pudimos iniciar la recuperación segura de tu billetera. Vuelve a iniciar sesión.'
            );
          }
          onProgress?.('Verificando tu billetera anterior...');
          perfLog('Starting wallet reenrollment preflight');
          const { data: preparationData } = await apolloClient.mutate({
            mutation: PREPARE_WALLET_REENROLLMENT,
            variables: {
              preparationToken: authData.walletReenrollmentPreparationToken,
            },
            context: {
              pinnedAuthToken: authData.accessToken,
              skipProactiveRefresh: true,
            },
          });
          const preparation = preparationData?.prepareWalletReenrollment;
          perfLog('Wallet reenrollment preflight completed');
          if (!preparation?.success) {
            throw new Error(
              preparation?.error ||
              'No pudimos verificar tu billetera anterior. Inténtalo de nuevo.'
            );
          }
          authData.walletReenrollmentAllowed = !!preparation.walletReenrollmentAllowed;
          if (authData.walletReenrollmentAllowed) {
            authData.walletReenrollmentChallenge = preparation.walletReenrollmentChallenge;
            authData.walletReenrollmentGrant = preparation.walletReenrollmentGrant;
          }
        } catch (preparationError) {
          throw preparationError;
        }
      }

      // This is only a safety offer. It must never trigger wallet creation by
      // itself. Normal restoration below first has to prove an actual address
      // collision before the offer may be consumed.
      let walletReenrollmentOfferAvailable = !!authData.walletReenrollmentAllowed;

      let backendTokensPersisted = false;
      const persistBackendTokens = async () => {
        if (backendTokensPersisted) return;
        await persistSignInSession(authData.accessToken, authData.refreshToken);
        backendTokensPersisted = true;
      };

      // Keep every fresh JWT request-scoped until sign-in reconciliation has
      // finished, including funded/unknown wallets without a reenrollment
      // offer. A hard kill cannot run catch-based session cleanup.

      // Historical self-heal: a small set of Google accounts generated a V2
      // wallet locally but were stored as V1 after Drive sync failed. The
      // server only offers this path after proving that the old Algorand
      // address contains sponsor funding + zero-value opt-ins and no user
      // activity. Do not retire it until the replacement has a verified Drive
      // backup and its BSC address is ready to bind atomically.
      const completeWalletReenrollmentAfterCollision = async (): Promise<string> => {
        if (!walletReenrollmentOfferAvailable) {
          throw new Error('Wallet reenrollment was not authorized for this account.');
        }
        return this.replaceUnusedWallet({
          authData,
          invalidateSession: invalidateBackendSession,
          persistSession: persistBackendTokens,
          backup: driveWalletBackup({
            subject: googleSubject,
            driveToken: () => driveAccessToken,
            sessionToken: authData.accessToken,
            onProgress,
            onCloudSyncResult: (synced) => { driveSyncSucceeded = synced; },
          }),
        });
      };

      // ----------------------------------------------------------------------
      // NATIVE V2 CHECK:
      // Ordinary V2 setup generates only for new/unregistered identities.
      // Sign-in reconciliation may restore or durably provision a replacement
      // under its recovery checks before ordinary setup runs.
      // ----------------------------------------------------------------------
      try {
        const reconciled = await reconcileSignInWallet({
          evidenceSink: walletEvidence,
          provider: 'google', subject: googleSubject, firebaseToken, authData,
          client: apolloClient,
          beforeWalletChange: () => invalidateBackendSession('before sign-in wallet reconciliation'),
          getLegacyV1Address: async account => {
            const { SecureDeterministicWalletService } = await import('./secureDeterministicWallet');
            const wallet = await SecureDeterministicWalletService.getInstance().restoreLegacyV1Wallet(
              'https://accounts.google.com', googleSubject, GOOGLE_CLIENT_IDS.production.web, 'google',
              account.accountType, account.accountIndex, account.businessId || undefined, authData.accessToken,
            );
            return wallet.address;
          },
          getGoogleDriveToken: async () => {
            driveAccessToken = driveAccessToken || await this.getDriveAccessTokenOnly({ expectedGoogleSubject: googleSubject }) || undefined;
            return driveAccessToken || null;
          },
          reauthorizeGoogleDrive: async rejectedToken => {
            driveAccessToken = undefined;
            onProgress?.('Renovando el acceso a Google Drive...');
            const freshToken = await this.renewSignInDriveAccess(rejectedToken, googleSubject);
            driveAccessToken = freshToken || undefined;
            return freshToken;
          },
        });
        // Inventory can revoke a legacy primary-only offer when owned
        // siblings exist. All later recovery closures must see that decision.
        walletReenrollmentOfferAvailable = !!authData.walletReenrollmentAllowed;
        if (reconciled || !walletReenrollmentOfferAvailable) await persistBackendTokens();
      } catch (error) {
        if (isDriveAuthorizationFailure(error as any)) {
          await this.clearRejectedDriveToken(driveAccessToken);
          driveAccessToken = undefined;
        }
        await invalidateBackendSession('after sign-in wallet reconciliation failure');
        throw error;
      }
      let serverAlgorandAddress = authData.user?.algorandAddress || null;
      // BSC-only returning users have no Algorand address. Reconciliation above
      // may update these anchors; ordinary setup must use the resulting
      // registration and must not generate another replacement.
      const serverBscAddress = authData.user?.bscAddress || null;
      const allowV2SecretGeneration = !!authData.isNewUser || (!serverAlgorandAddress && !serverBscAddress);
      let verifiedV2AlgorandAddress: string | null = null;
      let walletReenrollmentCompleted = false;
      if (authData.isKeylessMigrated) {
        console.log('[AuthService] ⚡️ User is V2 Native/Migrated. Verifying Master Secret...', {
          isNewUser: !!authData.isNewUser,
          hasServerAlgorandAddress: !!serverAlgorandAddress,
          allowV2SecretGeneration,
        });
        const { deriveV2AddressPure, getOrCreateMasterSecret } = await import('./secureDeterministicWallet');
        // A brand-new account has no Drive wallet to restore. Create its local
        // secret immediately and move the network upload to BackupCompletion;
        // making an empty Drive scan/upload part of authentication made first
        // login take seconds (or hang on a poor connection). Returning users
        // still receive Drive here when it may be needed for recovery.
        const tokenForDrive = enableDrive && !authData.isNewUser
          ? driveAccessToken
          : undefined;
        try {
          const verifiedSecret = await getOrCreateMasterSecret(googleSubject, tokenForDrive || undefined, {
            evidenceSink: walletEvidence,
            allowGenerate: allowV2SecretGeneration,
            provider: 'google',
            expectedAddress: serverAlgorandAddress,
            expectedEvmAddress: serverBscAddress,
            // Token presence is not proof of upload: the sync can fail (or be
            // skipped by the verified-local fast path) and the server must not
            // be told the backup is verified in that case.
            onCloudSyncResult: (synced) => { driveSyncSucceeded = synced; },
          });
          verifiedV2AlgorandAddress = deriveV2AddressPure(verifiedSecret, {
            accountType: 'personal',
            accountIndex: 0,
          });
          console.log('[AuthService] ✅ V2 Master Secret verified/restored.');
        } catch (v2Err) {
          console.error('[AuthService] ⚠️ Failed to verify/restore V2 Master Secret:', v2Err);
          if (!allowV2SecretGeneration) {
            onProgress?.('Recuperando tu billetera con Google Drive...');
            // Pinned to this session's Google account. Without it the
            // consent sheet accepts any account: recovery would then scan a
            // STRANGER's Drive, reject every candidate against this user's
            // anchors, and describe that stranger's files in this user's
            // diagnostic. The guidance below already says "the same Google
            // account"; this is what enforces it.
            const recoveryDriveToken = tokenForDrive
              || await this.getDriveAccessTokenOnly({ expectedGoogleSubject: googleSubject });
            if (!recoveryDriveToken) {
              // Reported here rather than at the boundary below, which
              // could only call this 'unexpected': the user-facing message
              // is specific guidance and must not change.
              await reportSignInWalletLockout(
                new WalletRecoveryError('drive_access'), signInSession, walletEvidence);
              throw new Error('Para entrar a esta cuenta necesitamos recuperar tu billetera. Toca Continuar con Google y elige la misma cuenta de Google donde guardaste tu respaldo.');
            }

            try {
              const recoveredSecret = await getOrCreateMasterSecret(googleSubject, recoveryDriveToken, {
                evidenceSink: walletEvidence,
                allowGenerate: false,
                provider: 'google',
                expectedAddress: serverAlgorandAddress,
                expectedEvmAddress: serverBscAddress,
                onCloudSyncResult: (synced) => { driveSyncSucceeded = synced; },
              });
              verifiedV2AlgorandAddress = deriveV2AddressPure(recoveredSecret, {
                accountType: 'personal',
                accountIndex: 0,
              });
              console.log('[AuthService] ✅ Google V2 wallet recovered from Drive.');
            } catch (driveRecoveryErr: any) {
              console.error('[AuthService] Failed to recover Google V2 wallet from Drive:', driveRecoveryErr);
              if (canReplaceAfterRecoveryFailure(driveRecoveryErr, walletReenrollmentOfferAvailable, !!serverAlgorandAddress, !!serverBscAddress)) {
                // Also preserve any different legacy wallet this identity can
                // derive. Server permission covers only its registered anchor.
                const legacy = await this.getLegacyAddressIfMigrationPending(
                  'https://accounts.google.com', googleSubject, GOOGLE_CLIENT_IDS.production.web,
                  'google', { type: 'personal', index: 0 }, serverAlgorandAddress || undefined,
                  authData.accessToken,
                );
                if (!legacy.inspectionSucceeded) {
                  throw new Error('No pudimos verificar tu billetera anterior. Inténtalo de nuevo. Código: RECOVERY-LEGACY-CHECK.');
                }
                if (legacy.legacyAddress && legacy.derivedLegacyAddress !== serverAlgorandAddress) {
                  throw new Error(collisionRefusalMessage(true));
                }
                driveAccessToken = recoveryDriveToken;
                await completeWalletReenrollmentAfterCollision();
                walletReenrollmentCompleted = true;
                serverAlgorandAddress = null;
              } else {
              // A Drive API/permission/network failure is NOT "backup missing":
              // telling the user to try another Google account sends them away
              // from the account that actually holds their backup.
              // Report BEFORE wrapping: walletRecoveryMessage turns a
              // classified failure into guidance prose, and the boundary
              // below could then only call it 'unexpected'.
              await reportSignInWalletLockout(driveRecoveryErr, signInSession, walletEvidence);
              throw new Error(withSupportCode(walletRecoveryMessage(driveRecoveryErr), driveRecoveryErr));
              }
            }
          } else {
            // Generation was allowed, so this is a NEW user — but "allowed to
            // generate" is not "allowed to fail". A throw here means the master
            // secret was never created or was rejected as corrupt, and
            // continuing sign-in would hand the user an account with no usable
            // wallet while the guard that stopped it reports nothing. Apple's
            // equivalent path already rethrows; match it.
            driveSyncSucceeded = false;
            throw v2Err;
          }
        }
      }
      // ----------------------------------------------------------------------



      // 7) Algorand wallet (LEGACY): only derived for accounts that already
      // have a server-registered Algorand address, so they can access/migrate
      // their funds to BSC. Algorand is deprecated — new users are BSC-only
      // and never generate an Algorand address.
      let algorandAddress: string | null = null;
      if (serverAlgorandAddress) {
        const googleContext: AccountContext = { type: 'personal', index: 0 };
        const googleIss = 'https://accounts.google.com';
        const googleAud = GOOGLE_CLIENT_IDS.production.web;
        // An existing local V2 wallet is the normal client wallet even when a
        // legacy server row was never marked migrated. Probe it without cloud
        // I/O or generation so a real V2/server collision cannot be hidden by
        // a reproducible V1 fallback.
        if (!verifiedV2AlgorandAddress) {
          const {
            deriveV2AddressPure,
            getExistingLocalV2MasterSecret,
          } = await import('./secureDeterministicWallet');
          const existingV2Secret = await getExistingLocalV2MasterSecret(googleSubject);
          if (existingV2Secret) {
            verifiedV2AlgorandAddress = deriveV2AddressPure(existingV2Secret, {
              accountType: 'personal',
              accountIndex: 0,
            });
          }
        }

        const v2AlreadyMatchesServer = verifiedV2AlgorandAddress === serverAlgorandAddress;
        const legacyInspection = v2AlreadyMatchesServer
          ? {
              legacyAddress: null,
              derivedLegacyAddress: null,
              inspectionSucceeded: true,
            }
          : await this.getLegacyAddressIfMigrationPending(
              googleIss,
              googleSubject,
              googleAud,
              'google',
              googleContext,
              serverAlgorandAddress,
              authData.accessToken,
            );
        const legacyAddressWithValue =
          legacyInspection.derivedLegacyAddress === serverAlgorandAddress
            ? null
            : legacyInspection.legacyAddress;
        const legacyAddress = selectLegacyAddressForServer(
          serverAlgorandAddress,
          legacyInspection.derivedLegacyAddress,
          legacyAddressWithValue,
        );

        if (!legacyInspection.inspectionSucceeded && !authData.isKeylessMigrated) {
          throw new Error('No pudimos verificar el estado de migración de tu billetera anterior. Vuelve a intentar para evitar usar una dirección nueva antes de completar la migración.');
        }

        const algorandService = (await import('./algorandService')).default;
        let restoredAlgorandAddress = selectRestoredAddressForCollision({
          serverAlgorandAddress,
          existingV2Address: verifiedV2AlgorandAddress,
          selectedLegacyAddress: legacyAddress,
          derivedLegacyAddress: legacyInspection.derivedLegacyAddress,
          reenrollmentOffered: walletReenrollmentOfferAvailable,
        });
        if (!restoredAlgorandAddress) {
          // Every safe path above is read-only and must yield either an
          // existing V2 address or the explicit V1 derivation. Never fall back
          // to a stateful cache-writing restore before the collision decision.
          throw new Error(
            'No pudimos reproducir la billetera registrada de esta cuenta. Vuelve a intentarlo.',
          );
        }
        console.log('Algorand wallet restored:', restoredAlgorandAddress);
        perfLog('Algorand wallet restored');

        const reenrollmentDecision = decideWalletReenrollmentAfterRestore({
          serverAlgorandAddress,
          restoredAlgorandAddress,
          legacyAddressWithValue,
          reenrollmentOffered: walletReenrollmentOfferAvailable,
        });
        if (reenrollmentDecision === 'refuse_collision') {
          console.warn('[AuthService] Refusing mismatched V2 wallet for existing account', {
            serverAlgorandAddress,
            localAlgorandAddress: restoredAlgorandAddress,
          });
          throw new Error(collisionRefusalMessage(!!legacyAddressWithValue));
        }
        if (reenrollmentDecision === 'repair_collision') {
          console.log('[AuthService] Verified server/client wallet collision; consuming safe reenrollment offer.');
          await completeWalletReenrollmentAfterCollision();
          walletReenrollmentCompleted = true;
          algorandAddress = null;
        } else {
          // Do not publish a candidate address before the collision decision.
          // If repair prerequisites or completion fail, the prior valid session
          // must remain paired with its previously accepted local wallet state.
          algorandAddress = restoredAlgorandAddress;
          await algorandService.setCurrentAddress(restoredAlgorandAddress);
        }

        if (!walletReenrollmentCompleted) {
          // Matching wallets take the ordinary path. Persist only after the
          // address comparison so a server offer can never trigger repair by
          // itself, while authenticated registration still has its JWT.
          await persistBackendTokens();

          // Update server with derived address
          const registration = await this.registerSignInAddress(restoredAlgorandAddress, {
            algorandAddress: serverAlgorandAddress, bscAddress: authData.user?.bscAddress,
          }, {
            context: 'google_sign_in', subject: googleSubject, session: authData.accessToken, attempt, evidenceSink: walletEvidence,
          });
          try {
            if (registration.success) {
              console.log('Updated server with Algorand address');
            }
            registerBscAddressBestEffort();
            // If server prepared opt-in transactions (CONFIO/cUSD), sign and submit now
            try {
              const payload = registration.payload;
              const needsOptIn = payload?.needsOptIn as number[] | undefined;
              const txns = payload?.optInTransactions as string | any[] | undefined;
              if (needsOptIn && needsOptIn.length > 0 && txns) {
                const groups = typeof txns === 'string' ? JSON.parse(txns) : txns;
                console.log('Processing server-prepared opt-in transactions...', { assets: needsOptIn });
                await algorandService.processSponsoredOptIn(groups);
                console.log('Server-prepared asset opt-ins submitted');
              }
            } catch (e) {
              console.error('Opt-in post-update handling failed (non-fatal):', e);
            }
          } catch (e) {
            console.error('Failed updating server with Algorand address:', e);
          }

          // Now that tokens are stored, process any required opt-ins for PERSONAL accounts only
          // Business accounts handle opt-ins separately during payment flow
          const accountManager = AccountManager.getInstance();
          const activeContext = await accountManager.getActiveAccountContext();
          if (activeContext.type === 'personal' && authData.needsOptIn && authData.needsOptIn.length > 0) {
            console.log('Personal account needs to opt-in to assets:', authData.needsOptIn);
            if (authData.optInTransactions && authData.optInTransactions.length > 0) {
              console.log('Processing opt-in transactions for personal account...');
              try {
                const optInTxns = typeof authData.optInTransactions === 'string'
                  ? JSON.parse(authData.optInTransactions)
                  : authData.optInTransactions;
                const ok = await algorandService.processSponsoredOptIn(optInTxns);
                if (ok) {
                  console.log('Successfully processed opt-in transactions for personal account');
                } else {
                  console.error('Opt-in transactions were not confirmed');
                }
              } catch (optInError) {
                console.error('Failed to process opt-in transactions:', optInError);
                // Don't fail login if opt-in fails - user can retry later
              }
            }
          }
        }
      } else {
        console.log('No server Algorand address — skipping Algorand wallet generation (deprecated, BSC-only)');
        perfLog('Algorand wallet skipped');
        registerBscAddressBestEffort();
      }

      // Defensive fallback for inconsistent/older server responses. Every
      // successful sign-in must persist the fresh JWT, but never before an
      // offered reenrollment has either observed no collision or completed.
      await persistBackendTokens();

      // 8) Set default personal account context
      console.log('Setting default personal account context...');
      try {
        const accountManager = AccountManager.getInstance();
        await accountManager.setActiveAccountContext({
          type: 'personal',
          index: 0
        });
        console.log('Set default personal account context (personal_0)');

        if (algorandAddress) {
          // Store the legacy Algorand address for the personal account
          const defaultAccountContext: AccountContext = {
            type: 'personal',
            index: 0
          };
          await this.storeAlgorandAddress(algorandAddress, defaultAccountContext);
        }
      } catch (accountError) {
        console.error('Error creating default account:', accountError);
        // Don't throw here - account creation failure shouldn't break the sign-in flow
      }

      // 9) Get user info for return
      const [firstName, ...lastNameParts] = user.displayName?.split(' ') || [];
      const lastName = lastNameParts.join(' ');
      const isPhoneVerified = authData.user?.isPhoneVerified || false;
      console.log('Phone verification status from backend:', isPhoneVerified);

      // 10) Return user info with Algorand address
      // The login mutation already owns this state. Avoid a second
      // network-only profile query on every sign-in just to read it again.
      let requiresBackupCompletion = !!authData.requiresBackupCompletion
        || (!!authData.isNewUser && enableDrive && !driveSyncSucceeded);

      // Report backup status only if Drive was enabled AND sync actually succeeded.
      // Backup is mandatory, so Android stays blocked in BackupCompletion until the
      // server confirms the backup requirement has been cleared.
      if (enableDrive && driveSyncSucceeded) {
        try {
          const { reportBackupStatus } = await import('./secureDeterministicWallet');
          const reportSucceeded = await reportBackupStatus('google_drive');
          if (reportSucceeded) {
            requiresBackupCompletion = false;
          }
          console.log('[AuthService] Backup status reported for Google sign-in:', reportSucceeded);
        } catch (e) {
          console.warn('[AuthService] Failed to report backup status:', e);
        }
      }

      console.log('[AuthService] Post-login backup checkpoint:', {
        requiresBackupCompletion,
        driveRequested: enableDrive,
        driveSyncSucceeded,
      });

      const result = {
        userInfo: {
          email: user.email,
          firstName: firstName || '',
          lastName: lastName || '',
          photoURL: user.photoURL
        },
        walletData: {
          algorandAddress: null,
          isPhoneVerified
        },
        requiresBackupCompletion,
      };
      perfLog('Total sign-in time');
      console.log('Sign-in process completed successfully:', result);

      return result;
    } catch (error) {
      if (isErrorWithCode(error)) {
        console.error('Error signing in with Google:', error.code, error.message);
      } else {
        console.error('Error signing in with Google:', error);
      }
      // Sign-in does not end at reconciliation. Verifying or restoring the
      // secret, writing it to this device, resolving a legacy collision
      // and registering the address all still gate the user, and a failure
      // in any of them stops them at the same door. This is the one place
      // that sees all of it, and the only identity it uses is the token
      // this sign-in was issued - never one read back out of storage.
      await reportSignInWalletLockout(error, signInSession, walletEvidence);
      throw new Error(this.getGoogleSignInErrorMessage(error));
    }
  }


  /**
   * Confirms the wallet this sign-in verified, only while both its addresses
   * are still the registered ones. Minutes can pass since then, and another
   * phone may have registered another wallet: that one stays, and this sign-in
   * ends. Any other failure is left for the next start, as ever.
   */
  private async registerSignInAddress(address: string, registered: {
    algorandAddress: string; bscAddress?: string | null;
  }, options: {
    context: string; subject: string; session: string; attempt: number; evidenceSink: RecoveryEvidenceSink;
  }) {
    const registration = await registerAlgorandAddressChecked(address, {
      context: options.context, pinnedAuthToken: options.session,
      expectedCurrentAddress: registered.algorandAddress, expectedCurrentBscAddress: registered.bscAddress || '',
    });
    if (registration.success || !registration.error?.startsWith('La billetera cambió')) return registration;
    // Another phone with this same wallet may only have added its BSC address.
    if (await this.isStillThisWallet(address, registered.bscAddress || '', options).catch(() => false)) {
      return { success: true, payload: undefined };
    }
    // Someone who signed in or out since has a session of their own there.
    if (this.sessionChanges === options.attempt) {
      await this.invalidateSignInSession('after the registered wallet changed', options.attempt);
    }
    const { WalletRecoveryError } = await import('./walletRecoveryErrors');
    await reportSignInWalletLockout(new WalletRecoveryError('mismatch'), options.session, options.evidenceSink);
    throw new Error('Tu billetera registrada cambió mientras iniciabas sesión. Vuelve a iniciar sesión. Código: RECOVERY-REGISTRATION-CHANGED.');
  }

  private async isStillThisWallet(address: string, bscBefore: string, { subject, session }: { subject: string; session: string }) {
    const { GET_MY_WALLET_ANCHORS } = await import('../apollo/queries');
    const { data } = await apolloClient.query({
      query: GET_MY_WALLET_ANCHORS, fetchPolicy: 'network-only',
      context: { pinnedAuthToken: session, skipProactiveRefresh: true, queryDeduplication: false },
    });
    if (data?.myWalletAnchors?.algorandAddress !== address) return false;
    const bscNow = (data.myWalletAnchors.bscAddress || '').toLowerCase();
    if (bscNow === bscBefore.toLowerCase()) return true;
    if (bscBefore || !bscNow) return false;
    const { getExistingLocalV2MasterSecret } = await import('./secureDeterministicWallet');
    const { deriveEvmKeyFromMasterSecret } = await import('./evmWallet');
    const secret = await getExistingLocalV2MasterSecret(subject);
    return !!secret
      && deriveEvmKeyFromMasterSecret(secret, { accountType: 'personal', accountIndex: 0 }).address.toLowerCase() === bscNow;
  }

  // Apple Sign-In
  private async invalidateSignInSession(reason: string, attempt = this.sessionChanges) {
    let cleared = false;
    try {
      cleared = await Keychain.resetGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });
    } catch (clearError) {
      console.error(`[AuthService] Failed to clear session ${reason}:`, clearError);
    }
    // The deletion can stall: whoever signed in meanwhile keeps their session.
    if (!cleared && this.sessionChanges === attempt) {
      // Some Keychain implementations transiently fail deletion. An
      // invalid payload prevents cold start from accepting a partial JWT.
      const invalidated = await Keychain.setGenericPassword(
        AUTH_KEYCHAIN_USERNAME,
        JSON.stringify({ accessToken: '', refreshToken: '' }),
        {
          service: AUTH_KEYCHAIN_SERVICE,
          accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK,
        },
      );
      if (invalidated === false) throw new Error('Could not invalidate the previous session');
    }
  }

  /**
   * The one way a registered wallet is replaced, for Google and Apple alike.
   * The server offers it only for a wallet it proved was never used, and
   * rechecks at completion; `backup` is what differs between the providers.
   * Callers have already proven the registered wallet cannot be recovered.
   */
  private async replaceUnusedWallet({ authData, invalidateSession, persistSession, backup }: {
    authData: any;
    invalidateSession: (reason: string) => Promise<void>;
    persistSession: () => Promise<void>;
    backup: WalletReplacementBackup;
  }): Promise<string> {
    let sessionInvalidated = false;
    try {
      // Do not discard a valid prior session until normal wallet recovery
      // has already demonstrated the collision and all local prerequisites
      // for the repair are present.
      backup.assertReady?.();
      if (!authData.walletReenrollmentChallenge || !authData.walletReenrollmentGrant) {
        throw new Error(
          'No pudimos autorizar la recuperación segura de tu billetera. Vuelve a iniciar sesión.'
        );
      }
      await invalidateSession('before wallet reenrollment');
      sessionInvalidated = true;

      await backup.protect();

      const { getActiveEvmWallet } = await import('./secureDeterministicWallet');
      const replacementWallet = await getActiveEvmWallet({ type: 'personal', index: 0 });
      const ownershipSignature = await backup.signOwnership(authData.walletReenrollmentChallenge, replacementWallet);

      const { data: reenrollmentData } = await apolloClient.mutate({
        mutation: COMPLETE_WALLET_REENROLLMENT,
        variables: {
          bscAddress: replacementWallet.address,
          reenrollmentGrant: authData.walletReenrollmentGrant,
          bscSignature: ownershipSignature,
        },
        context: {
          pinnedAuthToken: authData.accessToken,
          skipProactiveRefresh: true,
        },
      });
      const reenrollment = reenrollmentData?.completeWalletReenrollment;
      if (!reenrollment?.success) {
        throw new Error(
          reenrollment?.error ||
          'No pudimos terminar la recuperación segura de tu billetera. Inténtalo de nuevo.'
        );
      }

      // Keep the remainder of this sign-in on the state the server just
      // committed. A lost response is safe: the mutation is idempotent and
      // the same backed-up secret will be reused on retry.
      authData.isKeylessMigrated = true;
      if (authData.user) {
        authData.user.algorandAddress = null;
        authData.user.bscAddress = replacementWallet.address;
      }
      await persistSession();
      console.log('[AuthService] Wallet reenrollment completed with a verified backup.');
      return replacementWallet.address;
    } catch (reenrollmentError) {
      // The fresh JWT remains request-scoped until completion. Do not leave
      // any partial or older session available to the cold-start path: it
      // could enter Main and skip collision handling on restart.
      if (sessionInvalidated) {
        try {
          await invalidateSession('after wallet reenrollment failure');
        } catch (invalidateError) {
          console.error('[AuthService] Failed to invalidate partial reenrollment session:', invalidateError);
        }
      }
      throw reenrollmentError;
    }
  }

  public async signInWithApple(onProgress?: (message: string) => void) {
    if (Platform.OS !== 'ios') {
      throw new Error('Apple Sign In is only supported on iOS');
    }
    this.sessionChanges += 1;
    const attempt = this.sessionChanges;
    // A session the server ended leaves its Google account open, and this
    // person's Drive backup would go there without asking.
    this.driveAccessToken = null;
    try {
      await GoogleSignin.signOut();
    } catch { /* never a reason to refuse an Apple sign-in */ }

    // Same contract as the Google path: the token this sign-in was issued,
    // and a sink recovery fills as it goes.
    let signInSession: string | undefined;
    const walletEvidence: RecoveryEvidenceSink = {};

    try {
      // Don't show progress during Apple modal
      if (!apolloClient) {
        throw new Error('Apollo client not initialized');
      }

      // Apple Sign In flow
      console.log('Starting Apple Sign In...');
      const { appleAuth } = await import('@invertase/react-native-apple-authentication');

      // Perform Apple auth (nonce will be auto-generated by the library)
      const appleAuthResponse = await appleAuth.performRequest({
        requestedOperation: appleAuth.Operation.LOGIN,
        requestedScopes: [appleAuth.Scope.EMAIL, appleAuth.Scope.FULL_NAME]
      });

      if (!appleAuthResponse.identityToken) {
        throw new Error('No identity token received from Apple');
      }

      // NOW show loading - Apple modal is closed
      onProgress?.('Verificando tu identidad con Apple...');

      // Sign in with Firebase
      const appleCredential = AppleAuthProvider.credential(appleAuthResponse.identityToken, appleAuthResponse.nonce);
      const userCredential = await signInWithCredential(this.auth, appleCredential);
      const firebaseToken = await getIdToken(userCredential.user);

      console.log('Firebase sign-in successful');

      // Collect device fingerprint
      console.log('Collecting device fingerprint (Apple)...');
      let deviceFingerprint = null;
      try {
        deviceFingerprint = await DeviceFingerprint.generateFingerprint();
        console.log('Device fingerprint collected successfully (Apple)');
      } catch (error) {
        console.error('Error collecting device fingerprint (Apple):', error);
      }

      // Defer Algorand wallet derivation until after backend JWT is obtained
      onProgress?.('Preparando tu cuenta segura...');
      console.log('Deferring Algorand wallet derivation until after backend auth...');

      // Use Apple user ID directly from the auth response
      let appleSub = appleAuthResponse.user;
      if (!appleSub) {
        // Fallback: decode the token if user field is not available (happens on subsequent sign-ins)
        const decodedAppleToken = jwtDecode<{ sub: string }>(appleAuthResponse.identityToken);
        appleSub = decodedAppleToken.sub;
      }

      // Authenticate with backend using Web3Auth (no address yet)
      console.log('Authenticating with backend (Apple)...');
      onProgress?.('Verificando seguridad del dispositivo...');
      const { appCheckService } = await import('./appCheckService');
      // Keep Apple and Google login under the same server-side policy.
      await appCheckService.primeTokenForAuth();
      const { WEB3AUTH_LOGIN } = await import('../apollo/mutations');
      const { data: { web3AuthLogin: loginResponse } } = await apolloClient.mutate({
        mutation: WEB3AUTH_LOGIN,
        variables: {
          firebaseIdToken: firebaseToken,
          algorandAddress: null,
          deviceFingerprint: deviceFingerprint ? JSON.stringify(deviceFingerprint) : null,
          platformOs: Platform.OS
        }
      });

      const authData = loginResponse ? { ...loginResponse, user: { ...loginResponse.user } } : null;
      signInSession = authData?.accessToken;
      if (!authData || !authData.success) {
        const backendError = authData?.error || 'Backend authentication failed';
        const normalizedError = backendError.toLowerCase();
        if (normalizedError.includes('desactivada') || normalizedError.includes('deleted')) {
          throw new AccountDeactivatedError(backendError);
        }
        throw new Error(backendError);
      }
      if (authData.isNewUser) {
        void emitNewUserSignupOnce(authData.user?.id, 'apple');
      }

      // As in the Google path: with the user it belongs to.
      const { oauthStorage } = await import('./oauthStorageService');
      await oauthStorage.storeOAuthSubject(appleSub, 'apple', jwtUserId(authData.accessToken) ?? undefined);

      try {
        await reconcileSignInWallet({
          evidenceSink: walletEvidence,
          provider: 'apple', subject: appleSub, firebaseToken, authData,
          client: apolloClient,
          beforeWalletChange: async () => {
            const invalidated = await Keychain.setGenericPassword(AUTH_KEYCHAIN_USERNAME, JSON.stringify({
              accessToken: '', refreshToken: '',
            }), { service: AUTH_KEYCHAIN_SERVICE });
            if (invalidated === false) throw new Error('Could not invalidate the previous session');
          },
          getGoogleDriveToken: async () => null, // Apple recovery stays in Keychain.
        });
      } catch (error) {
        // No partial sign-in may cold-start into Main after a failed commit.
        await Keychain.setGenericPassword(AUTH_KEYCHAIN_USERNAME, JSON.stringify({
          accessToken: '', refreshToken: '',
        }), { service: AUTH_KEYCHAIN_SERVICE });
        throw error;
      }

      // Reconciliation may have suspended the previous session. Never report
      // successful login until the new credentials survive a Keychain read.
      await persistSignInSession(authData.accessToken, authData.refreshToken);



      // Algorand wallet (LEGACY): only derived for accounts that already have
      // a server-registered Algorand address, so they can access/migrate their
      // funds to BSC. Algorand is deprecated — new users are BSC-only and
      // never generate an Algorand address (the master secret is still
      // created below because the BSC wallet derives from it).
      const serverAlgorandAddressEarly = authData.user?.algorandAddress || null;
      if (!serverAlgorandAddressEarly) {
        console.log('No server Algorand address — skipping Algorand wallet generation (Apple, deprecated, BSC-only)');
        // The registered BSC address is the wallet anchor for BSC-only users:
        // it is immutable server-side, so silently minting a replacement
        // master secret would strand funds on the original address.
        const serverBscAddressApple = authData.user?.bscAddress || null;
        const allowAppleSecretGeneration = !!authData.isNewUser || !serverBscAddressApple;
        const { getOrCreateMasterSecret } = await import('./secureDeterministicWallet');
        try {
          await getOrCreateMasterSecret(appleSub, undefined, {
            allowGenerate: allowAppleSecretGeneration,
            provider: 'apple',
            expectedEvmAddress: serverBscAddressApple,
            evidenceSink: walletEvidence,
          });
        } catch (v2Err) {
          console.error('[AuthService] Failed to verify/restore Apple master secret (BSC-only):', v2Err);
          if (allowAppleSecretGeneration) {
            throw v2Err;
          }
          // Same reason as the Algorand branch below: report before the
          // guidance replaces the error, or a corrupt key and a missing one
          // both arrive as 'unexpected'.
          await reportSignInWalletLockout(v2Err, signInSession, walletEvidence);
          throw new Error('No pudimos recuperar tu billetera desde el llavero de Apple. Verifica iCloud y vuelve a intentarlo. No desinstales Confío. Código: RECOVERY-APPLE-KEYCHAIN.');
        }
        console.log('Master secret checked/created for Apple user (BSC-only)');
        registerBscAddressBestEffort();
        return await this.finishAppleSignIn(userCredential, authData, null);
      }

      const appleContext: AccountContext = { type: 'personal', index: 0 };
      const appleIss = 'https://appleid.apple.com';
      const appleAud = 'com.confio.app';
      // Pass the registered address, as the Google path does. Without it an
      // unmigrated account whose V1 holds only empty opt-ins got no legacy
      // address back, so sign-in demanded a V2 secret that derives to that
      // V1 address — which none can — and always ended in
      // RECOVERY-APPLE-KEYCHAIN (App Review, user 2176, 2026-10-20).
      const legacyInspection = await this.getLegacyAddressIfMigrationPending(
        appleIss,
        appleSub,
        appleAud,
        'apple',
        appleContext,
        serverAlgorandAddressEarly,
        authData.accessToken,
      );
      const legacyAddress = legacyInspection.legacyAddress;

      if (!legacyInspection.inspectionSucceeded && !authData.isKeylessMigrated) {
        throw new Error('No pudimos verificar el estado de migración de tu billetera anterior. Vuelve a intentar para evitar usar una dirección nueva antes de completar la migración.');
      }

      // Now derive Algorand wallet (pepper fetch requires JWT)
      let algorandAddress: string;
      const algorandService = (await import('./algorandService')).default;
      if (legacyAddress) {
        algorandAddress = legacyAddress;
        await algorandService.setCurrentAddress(legacyAddress);
        console.log('Using legacy Algorand wallet during pending migration (Apple):', algorandAddress);
      } else {
        // V2 MIGRATION: Existing identities with a server-side address must not
        // silently mint a replacement V2 wallet if local Keychain is empty.
        const { getOrCreateMasterSecret } = await import('./secureDeterministicWallet');
        const serverAlgorandAddress = authData.user?.algorandAddress || null;
        const allowV2SecretGeneration = !!authData.isNewUser || !serverAlgorandAddress;
        try {
          await getOrCreateMasterSecret(appleSub, undefined, {
            allowGenerate: allowV2SecretGeneration,
            provider: 'apple',
            expectedAddress: serverAlgorandAddress,
            evidenceSink: walletEvidence,
          });
        } catch (v2Err) {
          console.error('[AuthService] Failed to verify/restore Apple V2 Master Secret:', v2Err);
          if (!allowV2SecretGeneration) {
            // Reaching here means no V1 wallet with value (legacyAddress is
            // null), so a wallet the server proved unused is the only thing
            // left between this person and their account.
            if (legacyInspection.inspectionSucceeded && canReplaceAfterRecoveryFailure(
              v2Err, !!authData.walletReenrollmentAllowed, !!serverAlgorandAddress, !!authData.user?.bscAddress,
            )) {
              await this.replaceUnusedWallet({
                authData,
                invalidateSession: reason => this.invalidateSignInSession(reason),
                persistSession: () => persistSignInSession(authData.accessToken, authData.refreshToken),
                backup: {
                  // getActiveEvmWallet then reads this secret back from Keychain.
                  protect: async () => {
                    onProgress?.('Protegiendo tu nueva billetera en tu llavero de iCloud...');
                    await getOrCreateMasterSecret(appleSub, undefined, {
                      allowGenerate: true,
                      provider: 'apple',
                      backupReportAuthToken: authData.accessToken,
                    });
                  },
                  signOwnership: async (challenge, wallet) => {
                    const { signEip191Message } = await import('./evmWallet');
                    return signEip191Message(challenge, wallet.privKeyHex);
                  },
                },
              });
              return await this.finishAppleSignIn(userCredential, authData, null);
            }
            // Report the real failure before the guidance replaces it: the
            // boundary at the end of this method would otherwise only ever
            // see 'unexpected', and a corrupt key reads nothing like a
            // missing one.
            await reportSignInWalletLockout(v2Err, signInSession, walletEvidence);
            throw new Error('No pudimos recuperar tu billetera desde el llavero de Apple. Verifica iCloud y vuelve a intentarlo. No desinstales Confío. Código: RECOVERY-APPLE-KEYCHAIN.');
          }
          if (allowV2SecretGeneration) {
            throw v2Err;
          }
        }
        console.log('Master secret checked/created for Apple user');

        algorandAddress = await algorandService.createOrRestoreWallet(firebaseToken, appleSub);
      }
      console.log('Algorand wallet created (Apple):', algorandAddress);

      const serverAlgorandAddressForApple = authData.user?.algorandAddress || null;
      if (!legacyAddress && serverAlgorandAddressForApple && algorandAddress !== serverAlgorandAddressForApple) {
        console.warn('[AuthService] Refusing mismatched Apple V2 wallet for existing account', {
          serverAlgorandAddress: redactAddress(serverAlgorandAddressForApple),
          localAlgorandAddress: redactAddress(algorandAddress),
        });
        const { WalletRecoveryError: MismatchError } = await import('./walletRecoveryErrors');
        await reportSignInWalletLockout(
          new MismatchError('mismatch'), signInSession, walletEvidence);
        throw new Error('Esta cuenta ya tiene una billetera registrada. Recupera la billetera correcta antes de continuar.');
      }

      // Update server with derived address
      const registration = await this.registerSignInAddress(algorandAddress, {
        algorandAddress: serverAlgorandAddressEarly, bscAddress: authData.user?.bscAddress,
      }, {
        context: 'apple_sign_in', subject: appleSub, session: authData.accessToken, attempt, evidenceSink: walletEvidence,
      });
      try {
        if (registration.success) {
          console.log('Updated server with Algorand address (Apple)');
        }
        registerBscAddressBestEffort();
        // If server prepared opt-in transactions (CONFIO/cUSD), sign and submit now
        try {
          const payload = registration.payload;
          const needsOptIn = payload?.needsOptIn as number[] | undefined;
          const txns = payload?.optInTransactions as string | any[] | undefined;
          if (needsOptIn && needsOptIn.length > 0 && txns) {
            const groups = typeof txns === 'string' ? JSON.parse(txns) : txns;
            console.log('Processing server-prepared opt-in transactions (Apple)...', { assets: needsOptIn });
            await algorandService.processSponsoredOptIn(groups);
            console.log('Server-prepared asset opt-ins submitted (Apple)');
          }
        } catch (e) {
          console.error('Opt-in post-update handling (Apple) failed (non-fatal):', e);
        }
      } catch (e) {
        console.error('Failed updating server with Algorand address (Apple):', e);
      }


      // Tokens already stored above for Apple flow

      // Check if PERSONAL account needs to opt-in to assets (Apple Sign-In)
      // Business accounts handle opt-ins separately during payment flow
      const accountMgr = AccountManager.getInstance();
      const activeCtx = await accountMgr.getActiveAccountContext();
      if (activeCtx.type === 'personal' && authData.needsOptIn && authData.needsOptIn.length > 0) {
        console.log('Personal account needs to opt-in to assets (Apple):', authData.needsOptIn);
        if (authData.optInTransactions && authData.optInTransactions.length > 0) {
          console.log('Processing opt-in transactions for personal account (Apple)...');
          try {
            // Parse the opt-in transactions (it's a JSONString from GraphQL)
            const optInTxns = typeof authData.optInTransactions === 'string'
              ? JSON.parse(authData.optInTransactions)
              : authData.optInTransactions;
            console.log('Parsed opt-in transactions (Apple):', JSON.stringify(optInTxns, null, 2));
            // Process the opt-in transactions using the updated method
            const ok = await algorandService.processSponsoredOptIn(optInTxns);
            if (ok) {
              console.log('Successfully processed opt-in transactions for personal account (Apple)');
            } else {
              console.error('Opt-in transactions were not confirmed (Apple)');
            }
          } catch (optInError) {
            console.error('Failed to process opt-in transactions (Apple):', optInError);
            // Don't fail login if opt-in fails - user can retry later
          }
        }
      }

      return await this.finishAppleSignIn(userCredential, authData, algorandAddress);
    } catch (error) {
      console.error('Apple Sign In Error:', error);
      // Apple sign-in keeps verifying and restoring the secret after
      // reconciliation too, and those failures gate the user identically.
      await reportSignInWalletLockout(error, signInSession, walletEvidence);
      throw error;
    }
  }

  // Shared tail of the Apple sign-in flow. algorandAddress is null for
  // BSC-only users (Algorand deprecated — no address is ever generated for
  // new users) and the legacy/restored address for existing Algorand users.
  private async finishAppleSignIn(userCredential: any, authData: any, algorandAddress: string | null) {
    // Set default personal account context
    console.log('Setting default personal account context (Apple)...');
    try {
      const accountManager = AccountManager.getInstance();
      await accountManager.setActiveAccountContext({
        type: 'personal',
        index: 0
      });
      console.log('Set default personal account context (personal_0)');

      if (algorandAddress) {
        // Store the legacy Algorand address for the personal account
        const defaultAccountContext: AccountContext = {
          type: 'personal',
          index: 0
        };
        await this.storeAlgorandAddress(algorandAddress, defaultAccountContext);
      }
    } catch (accountError) {
      console.error('Error creating default account (Apple):', accountError);
      // Don't throw here - account creation failure shouldn't break the sign-in flow
    }

    // Get user info for return
    const [firstName, ...lastNameParts] = userCredential.user.displayName?.split(' ') || [];
    const lastName = lastNameParts.join(' ');
    const isPhoneVerified = authData.user?.isPhoneVerified || false;
    console.log('Phone verification status from backend (Apple):', isPhoneVerified);

    // Return user info with Algorand address
    const result = {
      userInfo: {
        email: userCredential.user.email,
        firstName: firstName || '',
        lastName: lastName || '',
        photoURL: userCredential.user.photoURL
      },
      walletData: {
        algorandAddress: null,
        isPhoneVerified // Use the actual value from backend
      },
      algorandAddress: algorandAddress // Also store at top level for compatibility
    };
    console.log('Apple sign-in process completed successfully:', result);

    // Report iCloud backup status for iOS users (Apple Sign-In uses iCloud Keychain)
    if (Platform.OS === 'ios') {
      try {
        const { reportBackupStatus } = await import('./secureDeterministicWallet');
        await reportBackupStatus('icloud');
        console.log('[AuthService] iCloud backup status reported for Apple sign-in');
      } catch (e) {
        console.warn('[AuthService] Failed to report iCloud backup status:', e);
      }
    }

    return result;
  }




  // Get the user's Algorand address (renamed from Sui/Aptos address)
  public async getAlgorandAddress(context?: AccountContext): Promise<string> {
    if (!this.firebaseIsInitialized) {
      await this.initialize();
    }

    // Get current account context - prefer explicit context, fallback to stored
    const accountManager = AccountManager.getInstance();
    let accountContext: AccountContext;

    if (context) {
      accountContext = context;
    } else {
      accountContext = await accountManager.getActiveAccountContext();
    }

    if (accountContext.type === 'smart') {
      // A Cuenta inteligente has no derived address on any chain.
      return '';
    }

    console.log('🔎 getAlgorandAddress - Account context:', {
      type: accountContext.type,
      index: accountContext.index,
      businessId: accountContext.businessId,
      source: context ? 'explicit' : 'stored'
    });

    // Generate cache key for this account
    let cacheKey: string;
    if (accountContext.type === 'business' && accountContext.businessId) {
      cacheKey = `algo_address_business_${accountContext.businessId}_${accountContext.index}`;
    } else {
      cacheKey = `algo_address_${accountContext.type}_${accountContext.index}`;
    }

    // Use a unique service per account to avoid overwrites
    const serviceName = `com.confio.algorand.addresses.${cacheKey}`;
    console.log('🔑 getAlgorandAddress - Using service:', serviceName);

    // Try to get the stored address for this account from Keychain (per-service entry)
    try {
      const credentials = await Keychain.getGenericPassword({ service: serviceName });

      if (credentials && credentials.password) {
        const address = credentials.password;
        console.log('Retrieved stored Algorand address for account:', {
          accountType: accountContext.type,
          accountIndex: accountContext.index,
          businessId: accountContext.businessId,
          address: address
        });
        return address;
      }
    } catch (error) {
      console.log('No stored address found, will need to regenerate during sign-in');
    }

    // No stored address for this account - compute it now
    console.log('No Algorand address found in keychain, computing it now:', {
      accountType: accountContext.type,
      accountIndex: accountContext.index,
      businessId: accountContext.businessId,
      cacheKey: cacheKey
    });

    // Compute and store the address (this will also cache it in Keychain)
    try {
      const computedAddress = await this.computeAndStoreAlgorandAddress(accountContext);
      if (computedAddress) {
        console.log('Successfully computed and stored address:', computedAddress);
        return computedAddress;
      }
    } catch (error) {
      console.error('Failed to compute address:', error);
    }

    // Only return empty if we truly can't derive the address
    return ''; // Return empty string to indicate no address yet
  }

  /**
   * Algorand deprecation gate: returns the server-registered account state
   * for the given account context ({ algorandAddress: null } means the server
   * definitively has no Algorand wallet — BSC-only, never derive/generate
   * one), or 'unknown' when the lookup failed. Callers must treat 'unknown'
   * as "do not mint" too: derivation is only a restore when the server truth
   * is known.
   */
  private async getServerAccountForContext(
    accountContext: AccountContext
  ): Promise<{ algorandAddress: string | null; isKeylessMigrated: boolean } | 'unknown'> {
    try {
      const { GET_MY_MIGRATION_STATUS } = await import('../apollo/queries');
      const { data } = await apolloClient.query({
        query: GET_MY_MIGRATION_STATUS,
        fetchPolicy: 'network-only',
      });
      const accounts = data?.userAccounts;
      if (!Array.isArray(accounts)) return 'unknown';
      const match = accounts.find((a: any) => {
        if (accountContext.type === 'business') {
          return a?.accountType?.toLowerCase() === 'business'
            && accountContext.businessId
            && String(a?.business?.id) === String(accountContext.businessId);
        }
        return a?.accountType?.toLowerCase() === 'personal'
          && (a?.accountIndex ?? 0) === (accountContext.index ?? 0);
      });
      return {
        algorandAddress: match?.algorandAddress || null,
        isKeylessMigrated: !!match?.isKeylessMigrated,
      };
    } catch (e) {
      console.warn('[AuthService] Could not check server Algorand address (treating as unknown, no derivation):', e);
      return 'unknown';
    }
  }

  /**
   * Store Algorand address for a specific account context
   */
  async computeAndStoreAlgorandAddress(accountContext: AccountContext): Promise<string> {
    try {
      console.log('🔐 Computing Algorand address for account context:', accountContext);

      // Ensure we have JWT tokens before attempting pepper-protected derivation.
      // The pepper and the registration both answer for the JWT's account, so
      // this runs only for the active account and pins the token read here:
      // a switch while it waits (it can wait long, on Firebase) must not mix
      // another account's pepper or file this address under another account.
      let pinnedAuthToken: string | undefined;
      try {
        if (!(await this.isActiveContext(accountContext))) {
          console.log('Not the active account; skipping wallet derivation for it');
          return '';
        }
        const creds = await Keychain.getGenericPassword({
          service: AUTH_KEYCHAIN_SERVICE,
        });
        if (!creds || !creds.password) {
          console.log('No JWT found in Keychain; skipping wallet derivation until after login');
          return '';
        }
        try {
          pinnedAuthToken = JSON.parse(creds.password)?.accessToken || undefined;
        } catch { }
        if (pinnedAuthToken) pinnedAuthToken = await this.freshPinnedToken(pinnedAuthToken);
        if (!pinnedAuthToken) {
          console.log('No access token in Keychain; skipping wallet derivation until after login');
          return '';
        }
      } catch (_) {
        console.log('Keychain not ready for JWT; skipping wallet derivation until after login');
        return '';
      }

      // Get the Firebase ID token (should be present post-login)
      const currentUser = this.auth.currentUser;
      if (!currentUser) {
        console.error('No authenticated Firebase user; skipping derivation');
        return '';
      }
      const firebaseIdToken = await getIdToken(currentUser);

      // Get OAuth subject from keychain
      const { oauthStorage } = await import('./oauthStorageService');
      const oauthData = await oauthStorage.getOAuthSubject();

      if (!oauthData || !oauthData.subject) {
        console.error('No OAuth subject found in keychain');
        return '';
      }

      const oauthSubject = oauthData.subject;
      const provider = oauthData.provider;

      // Algorand deprecation: only RESTORE wallets the server already knows
      // about. Accounts without a server-registered address are BSC-only and
      // must never mint a fresh Algorand address; when the server can't be
      // reached we also refuse (derivation without server truth could mint).
      const serverAccount = await this.getServerAccountForContext(accountContext);
      if (serverAccount === 'unknown') {
        console.log('Server wallet state unknown — refusing Algorand derivation this attempt:', accountContext);
        return '';
      }
      if (!serverAccount.algorandAddress) {
        console.log('No server Algorand address for context — skipping derivation (deprecated, BSC-only):', accountContext);
        return '';
      }

      // Use the secure deterministic wallet service to generate address for this account
      const { SecureDeterministicWalletService } = await import('./secureDeterministicWallet');
      const secureDeterministicWallet = SecureDeterministicWalletService.getInstance();

      console.log('🔐 Calling createOrRestoreWallet with:', {
        accountType: accountContext.type,
        accountIndex: accountContext.index,
        businessId: accountContext.businessId,
        provider: provider,
        oauthSubject: oauthSubject.substring(0, 20) + '...'
      });

      // Determine issuer and audience consistently (same as switchAccount)
      const GOOGLE_WEB_CLIENT_ID = GOOGLE_CLIENT_IDS.production.web;
      const iss = provider === 'google' ? 'https://accounts.google.com' : 'https://appleid.apple.com';
      const aud = provider === 'google' ? GOOGLE_WEB_CLIENT_ID : 'com.confio.app';

      // With the registered address, a V1 that reproduces it is the answer
      // even when it looks empty on chain (see signInWithApple).
      const legacyInspection = await this.getLegacyAddressIfMigrationPending(
        iss,
        oauthSubject,
        aud,
        provider,
        accountContext,
        serverAccount.algorandAddress,
        pinnedAuthToken,
      );
      if (!legacyInspection.inspectionSucceeded && !serverAccount.isKeylessMigrated) {
        // Same rule as the login flows: a V1-pending user must not get a V2
        // address derived while we can't verify their migration state.
        console.warn('[AuthService] Legacy migration inspection failed for unmigrated account — aborting derivation');
        return '';
      }
      const legacyAddress = legacyInspection.legacyAddress;

      const walletAddress = legacyAddress || (await (async () => {
        const wallet = await secureDeterministicWallet.createOrRestoreWallet(
          iss,                    // OAuth issuer
          oauthSubject,           // OAuth subject
          aud,                    // OAuth audience
          provider,               // Provider
          requireKeyedAccountType(accountContext.type),
          accountContext.index,
          accountContext.businessId,
          undefined,
          pinnedAuthToken,
        );
        return wallet.address;
      })());

      console.log('🎯 Generated Algorand address for account:', {
        accountType: accountContext.type,
        accountIndex: accountContext.index,
        businessId: accountContext.businessId,
        algorandAddress: walletAddress,
      });

      // Store the address for this account
      await this.storeAlgorandAddress(walletAddress, accountContext);
      if (await this.isActiveContext(accountContext)) {
        await (await import('./algorandService')).default.setCurrentAddress(walletAddress);
      }

      // Also update on server
      // This is the self-heal path a wiped keychain lands on. A refusal here is
      // precisely the split-brain condition, so it must not pass silently.
      const registerToken = pinnedAuthToken ? await this.freshPinnedToken(pinnedAuthToken) : undefined;
      if (!registerToken) {
        console.log('No token for this account to register its address; next time');
        return walletAddress;
      }
      const registration = await registerAlgorandAddressChecked(walletAddress, {
        context: 'compute_and_store',
        pinnedAuthToken: registerToken,
      });
      if (registration.success) {
        console.log('Updated server with new address');
      }

      return walletAddress;
    } catch (error) {
      console.error('Error computing Algorand address:', error);
      return '';
    }
  }

  private async storeAlgorandAddress(address: string, accountContext: AccountContext): Promise<void> {
    // Generate cache key for this account
    let cacheKey: string;
    if (accountContext.type === 'business' && accountContext.businessId) {
      cacheKey = `algo_address_business_${accountContext.businessId}_${accountContext.index}`;
    } else {
      cacheKey = `algo_address_${accountContext.type}_${accountContext.index}`;
    }

    // Use a unique service per account to avoid overwrites
    const serviceName = `com.confio.algorand.addresses.${cacheKey}`;

    console.log('📝 STORING Algorand address:', {
      service: serviceName,
      cacheKey: cacheKey,
      address: address,
      accountType: accountContext.type,
      accountIndex: accountContext.index,
      businessId: accountContext.businessId
    });

    try {
      await Keychain.setGenericPassword(
        cacheKey,  // username (informational)
        address,   // password - the actual data to store
        {
          service: serviceName,
          accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
        }
      );
      console.log('✅ Successfully stored Algorand address for account');
    } catch (error) {
      console.error('❌ Error storing Algorand address:', error);
    }
  }

  /**
   * Force update the local stored Algorand address for synchronization with backend.
   * Storing takes a moment: with stillWanted, nothing is shown, and the result
   * is false, when it says no afterwards.
   */
  public async forceUpdateLocalAlgorandAddress(
    address: string, accountContext: AccountContext, stillWanted?: () => Promise<boolean>, onlyIfNew = false,
  ): Promise<boolean> {
    // Every listener loads the balances again: a routine check that finds the
    // address already here tells nobody.
    const known = onlyIfNew && await this.getStoredAlgorandAddress(accountContext) === address;
    // Asked after that read: a sign-out during it cleared the address, which
    // must not come back, and another phone may have registered its own.
    if (stillWanted && !await stillWanted()) return false;
    if (!known) await this.storeAlgorandAddress(address, accountContext);
    if (stillWanted && !await stillWanted()) return false;
    if (known) return true;
    const { DeviceEventEmitter } = require('react-native');
    DeviceEventEmitter.emit('ALGORAND_ADDRESS_UPDATED', address);
    console.log('📢 Emitted ALGORAND_ADDRESS_UPDATED event');
    return true;
  }

  private async getStoredAlgorandAddress(accountContext: AccountContext): Promise<string | null> {
    // Generate cache key for this account
    let cacheKey: string;
    if (accountContext.type === 'business' && accountContext.businessId) {
      cacheKey = `algo_address_business_${accountContext.businessId}_${accountContext.index}`;
    } else {
      cacheKey = `algo_address_${accountContext.type}_${accountContext.index}`;
    }

    const serviceName = `com.confio.algorand.addresses.${cacheKey}`;
    console.log('🔍 RETRIEVING Algorand address from service:', serviceName);

    try {
      const credentials = await Keychain.getGenericPassword({ service: serviceName });

      if (credentials && credentials.password) {
        console.log('✅ Found stored Algorand address:', {
          service: serviceName,
          cacheKey: cacheKey,
          address: credentials.password,
          accountType: accountContext.type,
          accountIndex: accountContext.index,
          businessId: accountContext.businessId
        });
        return credentials.password;
      }

      console.log('⚠️ No stored address found for service:', serviceName);
      return null;
    } catch (error) {
      console.error('❌ Error retrieving stored Algorand address:', error);
      return null;
    }
  }

  // Debug utility to clear all Algorand addresses
  async debugClearAllAddresses(): Promise<void> {
    const { clearAllAlgorandAddresses, listStoredAlgorandAddresses } = await import('../utils/clearAlgorandAddresses');
    await listStoredAlgorandAddresses();
    await clearAllAlgorandAddresses();
  }

  // Sign out
  async signOut() {
    // Closes the session for a Drive restore at once: what identifies it is
    // cleared last, long after Google was closed.
    this.sessionChanges += 1;
    this.signingOut += 1;
    try {
      await this.clearSession();
    } finally {
      this.signingOut -= 1;
    }
  }

  private async clearSession() {
    try {
      console.log('Starting sign out process...');
      this.driveAccessToken = null;
      // First: a later step that throws must not leave the agenda behind.
      await forgetCalendarOnSignOut();

      // 1. Sign out from Firebase (if there's a current user)
      const currentUser = this.auth.currentUser;
      if (currentUser) {
        await signOut(this.auth);
        console.log('Firebase sign out complete');
      } else {
        console.log('No Firebase user to sign out');
      }

      // 2. Sign out from Google (if applicable)
      try {
        await GoogleSignin.signOut();
        console.log('Google sign out complete');
      } catch (error) {
        console.log('Google sign out skipped or failed:', error);
      }


      // 4. Get accounts before clearing (for efficient address cleanup)
      const accountManager = AccountManager.getInstance();
      const accounts = await accountManager.getStoredAccounts();

      // 5. Clear Algorand wallet data (including encrypted seed cache and stored addresses)
      try {
        const algorandService = (await import('./algorandService')).default;
        await algorandService.clearWallet();
        console.log('Algorand wallet cleared');

        // Clear stored Algorand addresses - pass accounts for efficient cleanup
        const { clearAllStoredAlgorandAddresses } = await import('../utils/clearStoredAddresses');
        // StoredAccount names these type/index; a Cuenta inteligente has no
        // address of its own to clear.
        await clearAllStoredAlgorandAddresses(accounts
          .filter((a) => a.type === 'personal' || a.type === 'business')
          .map((a) => ({
            accountType: a.type as 'personal' | 'business',
            accountIndex: a.index,
            business: a.business?.id ? { id: String(a.business.id) } : undefined,
          })));
      } catch (error) {
        console.error('Error clearing Algorand wallet:', error);
        // Continue with sign out even if Algorand clearing fails
      }

      // 6. Clear account data
      await accountManager.clearAllAccounts();

      // 7. Clear stored OAuth subject
      try {
        const { oauthStorage } = await import('./oauthStorageService');
        await oauthStorage.clearOAuthSubject();
        console.log('Cleared stored OAuth subject');
      } catch (error) {
        console.error('Error clearing OAuth subject:', error);
      }

      // 8. Clear business opt-in cache
      try {
        const businessOptInService = (await import('./businessOptInService')).default;
        await businessOptInService.clearOptInStatus(); // Clear all businesses
        console.log('Cleared business opt-in cache');
      } catch (error) {
        console.error('Error clearing business opt-in cache:', error);
      }

      // 9. Clear local state
      this.firebaseIsInitialized = false;
      console.log('Local state cleared');

      // 10. Clear all stored credentials from Keychain
      try {
        // Check tokens before clearing
        const preReset = await Keychain.getGenericPassword({
          service: AUTH_KEYCHAIN_SERVICE,
        });
        if (preReset === false) {
          console.log('JWT before reset: No credentials');
        } else {
          console.log('JWT before reset:', {
            hasCredentials: true,
            hasPassword: !!preReset.password,
            passwordLength: preReset.password.length
          });
        }


        // Clear auth tokens (cover both API variants: with and without username)
        // Pass username explicitly to ensure the exact entry is removed
        try {
          await Keychain.resetGenericPassword({
            service: AUTH_KEYCHAIN_SERVICE,
          });
          console.log('Cleared auth tokens with service+username');
        } catch (e) {
          console.log('Reset with service+username not supported or failed, will try service-only:', e);
        }
        try {
          await Keychain.resetGenericPassword({
            service: AUTH_KEYCHAIN_SERVICE
          });
          console.log('Cleared auth tokens with service-only');
        } catch (e) {
          console.log('Reset with service-only not supported or failed:', e);
        }

        // Verify tokens are cleared
        const postReset = await Keychain.getGenericPassword({
          service: AUTH_KEYCHAIN_SERVICE,
        });
        if (postReset === false) {
          console.log('JWT after reset: No credentials');
        } else {
          console.log('JWT after reset:', {
            hasCredentials: true,
            hasPassword: !!postReset.password,
            passwordLength: postReset.password.length
          });
          if (postReset.password) {
            console.warn('Auth tokens still present after reset, attempting explicit overwrite');
            try {
              // Overwrite with empty payload to ensure credential entry is invalidated
              await Keychain.setGenericPassword(
                AUTH_KEYCHAIN_USERNAME,
                '',
                {
                  service: AUTH_KEYCHAIN_SERVICE,
                  accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
                }
              );
              await Keychain.resetGenericPassword({
                service: AUTH_KEYCHAIN_SERVICE,
              });
              console.log('Successfully overwrote and cleared lingering tokens');
            } catch (overwriteError) {
              console.error('Failed to overwrite lingering tokens:', overwriteError);
            }
          }
        }

        // Final sanity check: also try service-only read
        try {
          const postResetServiceOnly = await Keychain.getGenericPassword({ service: AUTH_KEYCHAIN_SERVICE } as any);
          if (postResetServiceOnly && (postResetServiceOnly as any).password) {
            console.warn('Service-only credential still present; forcing service-only reset');
            await Keychain.resetGenericPassword({ service: AUTH_KEYCHAIN_SERVICE } as any);
          }
        } catch (_) { /* ignore */ }
      } catch (keychainError) {
        console.error('Error clearing Keychain:', keychainError);
        // Continue with sign out even if Keychain clearing fails
      }

      console.log('Sign out process completed successfully');
    } catch (error) {
      console.error('Sign Out Error:', error);
      // Don't throw the error, just log it and continue with cleanup
      console.log('Continuing with cleanup despite error...');

      // Ensure we still clear local state and credentials even if sign out fails
      this.firebaseIsInitialized = false;

      // Attempt to clear all Keychain data even if previous operations failed
      // v10 API: resetGenericPassword accepts options object
      try {
        await Keychain.resetGenericPassword({
          service: AUTH_KEYCHAIN_SERVICE
        });
      } catch (keychainError) {
        console.error('Error clearing Keychain during error recovery:', keychainError);
      }
    }
  }





  async getOrCreateSuiAddress(userData: any): Promise<string> {
    try {
      // First, check if user already has a Sui address
      const existingAddress = await this.getUserSuiAddress(userData.uid);
      if (existingAddress) {
        return existingAddress;
      }

      // If no address exists, generate a new one
      const newAddress = await this.generateSuiAddress(userData);

      // Store the new address
      await this.storeUserSuiAddress(userData.uid, newAddress);

      return newAddress;
    } catch (error) {
      console.error('Error in getOrCreateSuiAddress:', error);
      throw error;
    }
  }

  private async getUserSuiAddress(userId: string): Promise<string | null> {
    // TODO: Implement fetching from your backend
    return null;
  }

  private async generateSuiAddress(userData: any): Promise<string> {
    // TODO: Implement Sui address generation
    // This should use the Sui SDK to generate a new address
    return '0x' + Math.random().toString(16).substring(2, 42); // Placeholder
  }

  private async storeUserSuiAddress(userId: string, address: string): Promise<void> {
    // TODO: Implement storing in your backend
    console.log(`Storing Sui address ${address} for user ${userId}`);
  }



  private async storeTokens(tokens: TokenStorage): Promise<void> {
    try {
      console.log('Storing tokens:', {
        hasAccessToken: !!tokens.accessToken,
        hasRefreshToken: !!tokens.refreshToken,
        accessTokenLength: tokens.accessToken?.length,
        refreshTokenLength: tokens.refreshToken?.length
      });

      // First verify the tokens before storing
      if (!tokens.accessToken || !tokens.refreshToken) {
        throw new Error('Invalid token format: missing access or refresh token');
      }

      // Verify token types
      try {
        const accessDecoded = jwtDecode<CustomJwtPayload>(tokens.accessToken);
        const refreshDecoded = jwtDecode<CustomJwtPayload>(tokens.refreshToken);

        if (accessDecoded.type !== 'access' || refreshDecoded.type !== 'refresh') {
          throw new Error('Invalid token types');
        }
      } catch (error) {
        console.error('Error verifying token types:', error);
        throw new Error('Invalid token format or type');
      }

      // Store the tokens
      const result = await Keychain.setGenericPassword(
        AUTH_KEYCHAIN_USERNAME,
        JSON.stringify(tokens),
        {
          service: AUTH_KEYCHAIN_SERVICE,
          accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
        }
      );

      console.log('Token storage result:', result);

      // Verify the tokens were stored correctly
      const stored = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });

      if (stored === false) {
        throw new Error('Failed to verify token storage');
      } else {
        const storedTokens = JSON.parse(stored.password);
        if (!storedTokens.accessToken || !storedTokens.refreshToken) {
          throw new Error('Invalid token format in storage');
        }
        console.log('Tokens stored and verified successfully:', {
          hasAccessToken: !!storedTokens.accessToken,
          hasRefreshToken: !!storedTokens.refreshToken,
          accessTokenLength: storedTokens.accessToken.length,
          refreshTokenLength: storedTokens.refreshToken.length
        });
      }
    } catch (error) {
      console.error('Error storing tokens:', error);
      // Whatever the write reported, the read-back did not confirm it: the
      // in-memory session must not keep a session the keychain may not hold.
      invalidateSessionCache();
      throw error;
    }
  }

  private async getStoredTokens(): Promise<TokenStorage | null> {
    try {
      console.log('Attempting to retrieve tokens from Keychain');

      const credentials = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });

      if (credentials === false) {
        console.log('No credentials found in Keychain');
        return null;
      } else {
        const { password } = credentials;
        console.log('Found credentials in Keychain:', {
          hasPassword: !!password,
          passwordLength: password.length
        });

        const tokens = JSON.parse(password);

        console.log('Parsed tokens:', {
          hasAccessToken: !!tokens.accessToken,
          hasRefreshToken: !!tokens.refreshToken,
          accessTokenLength: tokens.accessToken?.length,
          refreshTokenLength: tokens.refreshToken?.length
        });

        if (!tokens.accessToken || !tokens.refreshToken) {
          console.error('Invalid token format: missing access or refresh token');
          return null;
        }

        // Verify token types
        try {
          const accessDecoded = jwtDecode<CustomJwtPayload>(tokens.accessToken);
          const refreshDecoded = jwtDecode<CustomJwtPayload>(tokens.refreshToken);

          if (accessDecoded.type !== 'access' || refreshDecoded.type !== 'refresh') {
            console.error('Invalid token types:', {
              accessType: accessDecoded.type,
              refreshType: refreshDecoded.type
            });
            return null;
          }

          console.log('Tokens verified successfully');
          return tokens;
        } catch (error) {
          console.error('Error verifying token types:', error);
          return null;
        }
      }
    } catch (error) {
      console.error('Error retrieving tokens:', error);
      return null;
    }
  }

  public async getToken(): Promise<string | null> {
    try {
      const credentials = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });

      if (credentials === false) {
        return null;
      }

      const tokens = JSON.parse(credentials.password);
      return tokens.accessToken || null;
    } catch (error) {
      console.error('Error getting token:', error);
      return null;
    }
  }

  // Account Management Methods

  /**
   * Get the currently active account context
   */
  public async getActiveAccountContext(): Promise<AccountContext> {
    const accountManager = AccountManager.getInstance();
    try {
      return await accountManager.getActiveAccountContext();
    } catch (error) {
      console.error('Error getting active account context, returning default (persisting storage):', error);
      // Do NOT reset corrupted active account data on read error
      // This prevents transient keychain errors from wiping user preference

      // Return default context temporarily
      return accountManager.getDefaultAccountContext();
    }
  }

  /**
   * Set the active account context
   */
  public async setActiveAccountContext(context: AccountContext): Promise<void> {
    const accountManager = AccountManager.getInstance();
    await accountManager.setActiveAccountContext(context);
  }

  /**
   * Get all stored accounts
   */
  public async getStoredAccounts(): Promise<any[]> {
    const accountManager = AccountManager.getInstance();
    return await accountManager.getStoredAccounts();
  }

  /**
   * Create a new account
   * NOTE: This method is deprecated. Account creation should be done through server mutations.
   * This method is kept for backward compatibility but should not be used for new business accounts.
   */
  public async createAccount(
    name: string,
    avatar: string,
    phone?: string,
    category?: string
  ): Promise<any> {
    console.warn('AuthService.createAccount is deprecated. Use server mutations for account creation.');

    // For backward compatibility, return a mock account
    // This should not be used for actual account creation
    return {
      id: 'deprecated_method',
      type: 'business',
      index: 0,
      name: name,
      avatar: avatar,
      phone: phone,
      category: category
    };
  }

  /**
   * Switch to a different account
   * Note: Wallet data is user-level, not account-level, so we don't clear it
   */
  public async switchAccount(accountId: string, apolloClient?: any): Promise<void> {
    const accountManager = AccountManager.getInstance();

    console.log('AuthService - switchAccount called with accountId:', accountId);

    // A Cuenta inteligente (smart_0) or an inherited one (smart_1..) is a
    // contract: nothing below applies to it (no derivation, no address
    // registration, no Algorand restore).
    if (accountId.startsWith('smart_')) {
      await this.switchToSmartAccount(accountId, apolloClient);
      return;
    }

    // Parse the account ID to extract type, businessId (if present), and index
    let accountContext: AccountContext;

    if (accountId === 'personal_0') {
      // Personal account
      accountContext = {
        type: 'personal',
        index: 0
      };
    } else if (accountId.startsWith('business_')) {
      // Business account format: business_{businessId}_0
      const parts = accountId.split('_');
      if (parts.length >= 3) {
        const businessId = parts[1];
        const index = parseInt(parts[2]) || 0;

        accountContext = {
          type: 'business',
          index: index,
          businessId: businessId // Required for salt generation
        };

        console.log('AuthService - Parsed business account with businessId:', {
          accountId,
          businessId,
          index,
          contextBusinessId: accountContext.businessId
        });
      } else {
        // Fallback for simple business_0 format
        accountContext = {
          type: 'business',
          index: 0
        };

        console.log('AuthService - Fallback business account (no businessId):', {
          accountId,
          type: 'business',
          index: 0
        });
      }
    } else {
      // Fallback - extract type and index
      const [accountType, indexStr] = accountId.split('_');
      const accountIndex = parseInt(indexStr) || 0;

      accountContext = {
        type: accountType as 'personal' | 'business',
        index: accountIndex
      };
    }

    console.log('AuthService - Parsed account context:', {
      accountId: accountId,
      accountType: accountContext.type,
      accountIndex: accountContext.index,
      note: accountContext.type === 'personal' ? 'Personal account (index 0)' : `Business account (index ${accountContext.index})`
    });

    // Set the new active account context
    await accountManager.setActiveAccountContext(accountContext);

    console.log('AuthService - Active account context set');

    // The token issued for the switched-to account, if the server gave one.
    let switchedToken: string | undefined;

    // If apolloClient is provided, get a new JWT token with the updated account context
    if (apolloClient) {
      try {
        const { SWITCH_ACCOUNT_TOKEN } = await import('../apollo/queries');

        const variables: any = {
          accountType: accountContext.type,
          accountIndex: accountContext.index
        };

        // Add businessId for employee accounts switching to business accounts
        if (accountContext.businessId) {
          variables.businessId = accountContext.businessId;
          console.log('AuthService - Added businessId to variables:', {
            businessId: accountContext.businessId,
            businessIdType: typeof accountContext.businessId
          });
        } else {
          console.log('AuthService - No businessId in accountContext:', {
            accountContextType: accountContext.type,
            accountContextIndex: accountContext.index,
            accountContextBusinessId: accountContext.businessId,
            hasBusinessId: !!accountContext.businessId
          });
        }

        console.log('AuthService - Calling SWITCH_ACCOUNT_TOKEN with variables:', variables);

        const { data } = await apolloClient.mutate({
          mutation: SWITCH_ACCOUNT_TOKEN,
          variables
        });

        if (data?.switchAccountToken?.token) {
          console.log('AuthService - Got new JWT token with account context');

          // Store opt-in info for later processing (owners only)
          if (data.switchAccountToken.optInRequired && data.switchAccountToken.optInTransactions) {
            console.log('AuthService - Business account needs opt-in to assets (will process when wallet connects)');

            // Check if this is an owner switching to their business
            const payload = data.switchAccountToken.payload;
            const isOwner = !payload.is_employee || payload.employee_role === 'owner';

            if (isOwner) {
              // Store opt-in transactions for processing when wallet connects
              // This will be handled by the business account first-use logic
              console.log('AuthService - Owner account detected, opt-in will be processed on first use');
            } else {
              console.log('AuthService - Employee account detected, skipping opt-in (no access to business private key)');
            }
          }

          // Get existing refresh token
          const credentials = await Keychain.getGenericPassword({
            service: AUTH_KEYCHAIN_SERVICE,
          });

          let refreshToken = '';
          if (credentials && credentials.password) {
            try {
              const tokens = JSON.parse(credentials.password);
              refreshToken = tokens.refreshToken || '';
            } catch (e) {
              console.error('Error parsing existing tokens:', e);
            }
          }

          // Store the new access token with the existing refresh token
          await Keychain.setGenericPassword(
            AUTH_KEYCHAIN_USERNAME,
            JSON.stringify({
              accessToken: data.switchAccountToken.token,
              refreshToken: refreshToken
            }),
            {
              service: AUTH_KEYCHAIN_SERVICE,
              accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
            }
          );

          console.log('AuthService - Updated JWT token stored');
          switchedToken = data.switchAccountToken.token;

          // The current Algorand address follows the switch now, not when the
          // Algorand step below ends (it may never end): the account's stored
          // address, or none. Otherwise the previous account's address stays
          // current, and P2P registers it under this account's token.
          try {
            const stored = await this.getStoredAlgorandAddress({ ...accountContext });
            await (await import('./algorandService')).default.setCurrentAddress(stored || '');
          } catch { }

          // Ensure businessId is present in context after switch (owner path may omit it in input)
          try {
            const payload = data.switchAccountToken.payload || {};
            const businessIdFromToken: any = (payload.business_id ?? payload.businessId);
            if (accountContext.type === 'business' && !accountContext.businessId && businessIdFromToken) {
              accountContext.businessId = String(businessIdFromToken);
              console.log('AuthService - Enriched account context with businessId from token payload:', {
                businessId: accountContext.businessId
              });
              // Persist updated active context for consistent cache keys and salt generation
              await accountManager.setActiveAccountContext(accountContext);
            }
          } catch (e) {
            console.warn('AuthService - Could not enrich account context with businessId from token payload:', e);
          }

          // Background-register the switched-to account's BSC (savings)
          // address under the fresh JWT. Employees can't derive the owner's
          // business key, so only owners attempt (mirrors the opt-in check).
          try {
            const payload = data.switchAccountToken.payload || {};
            const isOwner = !payload.is_employee || payload.employee_role === 'owner';
            if (isOwner) {
              void ensureBscAddressRegistered().catch(() => {});
            }
          } catch { }
        }
      } catch (error) {
        console.error('Error getting new JWT token for account switch:', error);
        // Continue anyway - the account context is set locally
      }
    }

    // Note: We do NOT clear wallet data because:
    // 1. Wallet authentication is user-level, not account-level
    // 2. The same user can have multiple accounts (personal + business)
    // 3. All accounts share the same wallet authentication

    // The Algorand step (stored-address sync, legacy restore) runs after the
    // switch instead of inside it. It asks Firebase for an ID token on
    // Firebase's own network stack, which our IPv4-first client does not
    // cover: on a Wi-Fi that hands out IPv6 but drops it, that ask never
    // ends, and the switch never finished (2026-12-19). Algorand is
    // deprecated; nothing after a switch needs this address first.
    // Its server calls carry the token issued for THIS account, so a later
    // switch cannot file this account's address under another one. Without
    // that token it waits for the next switch or sign-in.
    if (switchedToken) {
      const ctx: AccountContext = { ...accountContext };
      void this.syncAlgorandAfterSwitch(accountId, ctx, switchedToken).catch(() => { });
    }
  }

  /**
   * A pinned token that is still good: the one given, or, within 5 minutes of
   * its expiry, its refresh. A refresh keeps the token's own account (the
   * account is read from the token), so the pin stays on the same account.
   * Pinned requests are not refreshed by the client, and the Algorand step can
   * wait on Firebase for longer than a token lives. Undefined when it cannot
   * be had: the caller skips that call rather than send another account's.
   */
  private async freshPinnedToken(token: string): Promise<string | undefined> {
    try {
      const exp = jwtDecode<{ exp?: number }>(token)?.exp;
      if (typeof exp === 'number' && exp * 1000 - Date.now() > 5 * 60 * 1000) {
        return token;
      }
      const creds = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });
      const refreshToken = creds && creds.password ? JSON.parse(creds.password)?.refreshToken : undefined;
      if (!refreshToken) return undefined;
      const { refreshAccessToken } = await import('../apollo/client');
      return (await refreshAccessToken({ accessToken: token, refreshToken })) || undefined;
    } catch {
      return undefined;
    }
  }

  /** Whether `ctx` is still the active account context. */
  private async isActiveContext(ctx: AccountContext): Promise<boolean> {
    try {
      const now = await AccountManager.getInstance().getActiveAccountContext();
      return now.type === ctx.type
        && (now.index ?? 0) === (ctx.index ?? 0)
        && String(now.businessId ?? '') === String(ctx.businessId ?? '');
    } catch {
      return false;
    }
  }

  /** The Algorand half of a switch, after it: see switchAccount. */
  private async syncAlgorandAfterSwitch(
    accountId: string,
    accountContext: AccountContext,
    switchedToken: string,
  ): Promise<void> {
    let pinnedAuthToken = switchedToken;
    // Generate new Algorand address for the switched account context
    try {
      console.log('AuthService - Generating Algorand address for account:', {
        accountId: accountId,
        accountType: accountContext.type,
        accountIndex: accountContext.index,
        businessId: accountContext.businessId
      });

      // Generate address for the new account

      // First, try to retrieve stored address for this account
      const storedAddress = await this.getStoredAlgorandAddress(accountContext);

      if (storedAddress) {
        console.log('AuthService - Using stored Algorand address for account:', {
          accountId: accountId,
          address: storedAddress
        });

        // One-time migration: if no encrypted seed exists for this account scope,
        // derive pepper-based wallet and update stored address if needed.
        let finalAddress = storedAddress;
        try {
          // Build seed cache key consistent with SecureDeterministicWallet
          const accountIdForSeed = accountContext.businessId
            ? `${accountContext.type}_${accountContext.businessId}_${accountContext.index}`
            : `${accountContext.type}_${accountContext.index}`;
          const seedUsername = accountIdForSeed.replace(/[^a-zA-Z0-9_]/g, '_');
          const seedServer = 'wallet.confio.app';

          // Check if seed cache exists
          const seedCreds = await Keychain.getInternetCredentials(seedServer as any);
          const hasSeed = !!(seedCreds && (seedCreds as any).password && (seedCreds as any).username === seedUsername);
          if (!hasSeed) {
            console.log('AuthService - No seed cache found for scope, deriving pepper-based wallet to migrate address');

            // Gather OAuth inputs for derivation
            const { oauthStorage } = await import('./oauthStorageService');
            const oauthData = await oauthStorage.getOAuthSubject();
            if (oauthData && oauthData.subject) {
              const oauthSubject = oauthData.subject;
              const provider = oauthData.provider;
              const { GOOGLE_CLIENT_IDS } = await import('../config/env');
              const GOOGLE_WEB_CLIENT_ID = GOOGLE_CLIENT_IDS.production.web;
              const iss = provider === 'google' ? 'https://accounts.google.com' : 'https://appleid.apple.com';
              const aud = provider === 'google' ? GOOGLE_WEB_CLIENT_ID : 'com.confio.app';

              // This path can replace the stored address and register the
              // replacement, so give the check the registered address: a V1
              // that reproduces it must stay, even if it looks empty.
              const serverAccountForSeed = await this.getServerAccountForContext(accountContext);
              const seedMigrationInspection = await this.getLegacyAddressIfMigrationPending(
                iss,
                oauthSubject,
                aud,
                provider,
                accountContext,
                serverAccountForSeed === 'unknown' ? undefined : serverAccountForSeed.algorandAddress,
                pinnedAuthToken,
              );
              if (!seedMigrationInspection.inspectionSucceeded) {
                // Opportunistic seed migration only: never overwrite the
                // stored address with a fresh derivation while we can't
                // verify the legacy-migration state. Retried next switch.
                console.warn('AuthService - Legacy inspection failed; deferring seed migration for this switch');
                throw new Error('legacy-inspection-failed');
              }
              const legacyAddress = seedMigrationInspection.legacyAddress;

              const nextAddress = legacyAddress || (await (async () => {
                const { SecureDeterministicWalletService } = await import('./secureDeterministicWallet');
                const secureDeterministicWallet = SecureDeterministicWalletService.getInstance();
                const wallet = await secureDeterministicWallet.createOrRestoreWallet(
                  iss,
                  oauthSubject,
                  aud,
                  provider,
                  requireKeyedAccountType(accountContext.type),
                  accountContext.index,
                  accountContext.businessId,
                  undefined,
                  pinnedAuthToken,
                );
                return wallet?.address || '';
              })());

              if (nextAddress) {
                if (nextAddress !== storedAddress) {
                  console.log('AuthService - Migrated to pepper-based address (updating cache and backend):', {
                    previous: storedAddress,
                    next: nextAddress
                  });
                  finalAddress = nextAddress;
                  await this.storeAlgorandAddress(finalAddress, accountContext);
                } else {
                  console.log('AuthService - Pepper-based derivation matches stored address; seed cached.');
                  finalAddress = storedAddress;
                }
              }
            } else {
              console.warn('AuthService - Missing OAuth subject; skipping migration to pepper-based address');
            }
          }
        } catch (migrationError) {
          console.warn('AuthService - Seed migration check/derivation failed (non-fatal):', migrationError);
        }

        // Update the backend with the final address (stored or migrated)
        {
          try {
            const token = await this.freshPinnedToken(pinnedAuthToken);
            if (!token) throw new Error('no token for this account');
            pinnedAuthToken = token;
            const registration = await registerAlgorandAddressChecked(finalAddress, {
              context: 'stored_address_sync',
              pinnedAuthToken,
            });
            if (registration.success) {
              console.log('AuthService - Updated backend with stored/migrated Algorand address');
            }
          } catch (updateError) {
            console.error('AuthService - Error updating backend with Algorand address:', updateError);
          }
        }
        return; // Address already exists (possibly migrated), no need to generate further
      }

      // Algorand deprecation: only RESTORE wallets the server already knows
      // about. Accounts without a server-registered address (all newly created
      // ones) are BSC-only and must never mint a fresh Algorand address; when
      // the server can't be reached we also refuse for this switch.
      const serverAccountForSwitch = await this.getServerAccountForContext(accountContext);
      if (serverAccountForSwitch === 'unknown') {
        console.log('AuthService - Server wallet state unknown — skipping Algorand generation for this switch');
        return;
      }
      if (!serverAccountForSwitch.algorandAddress) {
        console.log('AuthService - No server Algorand address for switched account — skipping generation (deprecated, BSC-only)');
        return;
      }

      // Get OAuth subject from secure storage (only needed if no stored address)
      const { oauthStorage } = await import('./oauthStorageService');
      const oauthData = await oauthStorage.getOAuthSubject();

      if (!oauthData) {
        console.error('No OAuth subject found in secure storage - cannot generate address for new account');
        return; // Cannot generate without OAuth subject
      }

      const oauthSubject = oauthData.subject;
      const provider = oauthData.provider;

      // Use the secure deterministic wallet service to generate address for this account
      const { SecureDeterministicWalletService } = await import('./secureDeterministicWallet');
      const secureDeterministicWallet = SecureDeterministicWalletService.getInstance();

      // Get the actual Google web client ID from environment config
      const { GOOGLE_CLIENT_IDS } = await import('../config/env');
      const GOOGLE_WEB_CLIENT_ID = GOOGLE_CLIENT_IDS.production.web;

      // Determine the OAuth issuer and audience based on provider
      const iss = provider === 'google' ? 'https://accounts.google.com' : 'https://appleid.apple.com';
      const aud = provider === 'google' ? GOOGLE_WEB_CLIENT_ID : 'com.confio.app';

      console.log('🔐 CALLING createOrRestoreWallet with OAuth claims:', {
        iss,
        sub: oauthSubject.substring(0, 20) + '...',
        aud: aud.substring(0, 20) + '...',
        accountType: accountContext.type,
        accountIndex: accountContext.index,
        businessId: accountContext.businessId,
        provider: provider
      });

      const switchInspection = await this.getLegacyAddressIfMigrationPending(
        iss,
        oauthSubject,
        aud,
        provider,
        accountContext,
        serverAccountForSwitch.algorandAddress,
        pinnedAuthToken,
      );
      if (!switchInspection.inspectionSucceeded && !serverAccountForSwitch.isKeylessMigrated) {
        // Same rule as the login flows: a V1-pending user must not get a V2
        // address derived while migration state can't be verified.
        console.warn('AuthService - Legacy inspection failed for unmigrated account — skipping address generation for this switch');
        return;
      }
      const legacyAddress = switchInspection.legacyAddress;

      const walletAddress = legacyAddress || (await (async () => {
        const wallet = await secureDeterministicWallet.createOrRestoreWallet(
          iss,                    // OAuth issuer
          oauthSubject,           // OAuth subject
          aud,                    // OAuth audience (Google web client ID or Apple bundle ID)
          provider,
          requireKeyedAccountType(accountContext.type),    // personal or business; a smart context returned above
          accountContext.index,   // Use the actual account index
          accountContext.businessId, // Pass the businessId for business accounts
          undefined,
          pinnedAuthToken,        // the pepper is this account's, whatever is active by now
        );
        return wallet.address;
      })());

      console.log('🎯 GENERATED NEW Algorand address for account:', {
        accountId: accountId,
        accountType: accountContext.type,
        accountIndex: accountContext.index,
        businessId: accountContext.businessId,
        algorandAddress: walletAddress,
        provider: provider,
        isUnique: walletAddress !== 'U3A3SWOU7NHMS6UWZ3KCE5DHNYIFYQ2F4GASYJXCTYUQZ7FLUFD2ICVXUU' ? '✅ UNIQUE' : '❌ DUPLICATE'
      });

      // Store the address in keychain for future use
      await this.storeAlgorandAddress(walletAddress, accountContext);
      // The current address follows the active account only.
      if (await this.isActiveContext(accountContext)) {
        await (await import('./algorandService')).default.setCurrentAddress(walletAddress);
      }

      // Update this account's Algorand address in the backend if needed
      {
        try {
          const token = await this.freshPinnedToken(pinnedAuthToken);
          if (!token) throw new Error('no token for this account');
          pinnedAuthToken = token;
          const registration = await registerAlgorandAddressChecked(walletAddress, {
            context: 'account_switch',
            pinnedAuthToken,
          });
          if (registration.success) {
            console.log('AuthService - Updated backend with new Algorand address');
          }
        } catch (updateError) {
          console.error('AuthService - Error updating backend with Algorand address:', updateError);
          // Non-fatal error - continue
        }
      }
    } catch (error) {
      console.error('AuthService - Error generating Algorand address for account switch:', error);
      // Non-fatal error - continue with the switch
    }

  }

  /**
   * Switch the JWT context to a Cuenta inteligente. Unlike the keyed
   * accounts this FAILS CLOSED: a smart context with a personal or business
   * token would show one account's screens over another account's data, so
   * without a server token that names the smart account the previous context
   * is restored and the switch throws. No key or address is derived: the
   * address is the contract's, served by the server, and every signature
   * comes from personal_0.
   */
  private async switchToSmartAccount(accountId: string, apolloClient?: any): Promise<void> {
    const accountManager = AccountManager.getInstance();
    const target = accountManager.parseAccountId(accountId);
    if (target.type !== 'smart') {
      throw new Error(`Not a smart account id: "${accountId}"`);
    }
    const previous = await accountManager.getActiveAccountContext();
    const previousIsTarget = previous.type === 'smart' && previous.index === target.index;
    try {
      if (!apolloClient) {
        throw new Error('smart_switch_requires_server');
      }
      await accountManager.setActiveAccountContext(target);
      const { SWITCH_ACCOUNT_TOKEN } = await import('../apollo/queries');
      const { data } = await apolloClient.mutate({
        mutation: SWITCH_ACCOUNT_TOKEN,
        variables: { accountType: 'smart', accountIndex: target.index },
      });
      const token: string | undefined = data?.switchAccountToken?.token;
      if (!token) {
        throw new Error('smart_switch_refused');
      }
      // The token itself must name the smart account: an older server that
      // ignores the unknown type could answer with a personal token.
      const claims = jwtDecode<CustomJwtPayload>(token);
      if (String(claims?.account_type ?? '') !== 'smart'
          || Number(claims?.account_index ?? -1) !== target.index) {
        throw new Error('smart_switch_wrong_context');
      }

      const credentials = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });
      let refreshToken = '';
      if (credentials && credentials.password) {
        try {
          refreshToken = JSON.parse(credentials.password).refreshToken || '';
        } catch (e) {
          console.error('Error parsing existing tokens:', e);
        }
      }
      await Keychain.setGenericPassword(
        AUTH_KEYCHAIN_USERNAME,
        JSON.stringify({ accessToken: token, refreshToken }),
        {
          service: AUTH_KEYCHAIN_SERVICE,
          accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK,
        },
      );
    } catch (error) {
      // The caller that persisted the target before calling us (the atomic
      // switch) restores its own previous context; restoring "target" here
      // would be a no-op at best.
      if (!previousIsTarget) {
        await accountManager.setActiveAccountContext(previous).catch(() => {});
      }
      throw error;
    }
  }

  /**
   * App start with a stored smart context: make sure the token really names
   * that Cuenta inteligente, or fall back to the personal wallet. The keyed
   * accounts tolerate a token that lags the stored context; a smart context
   * cannot (the screens and the money would belong to different accounts).
   * Returns 'reset' when it had to fall back.
   */
  public async ensureSmartContextToken(apolloClient?: any): Promise<'ok' | 'reset'> {
    const accountManager = AccountManager.getInstance();
    const ctx = await accountManager.getActiveAccountContext();
    if (ctx.type !== 'smart') {
      return 'ok';
    }
    try {
      const creds = await Keychain.getGenericPassword({
        service: AUTH_KEYCHAIN_SERVICE,
      });
      const accessToken = creds && creds.password ? JSON.parse(creds.password)?.accessToken : null;
      if (accessToken) {
        const claims = jwtDecode<CustomJwtPayload>(accessToken);
        if (String(claims?.account_type ?? '') === 'smart'
            && Number(claims?.account_index ?? -1) === ctx.index) {
          return 'ok';
        }
      }
      await this.switchToSmartAccount(accountManager.contextToAccountId(ctx), apolloClient);
      return 'ok';
    } catch (error) {
      console.warn('AuthService - Smart context could not be confirmed; returning to the personal wallet');
      try {
        // The ordinary personal switch also realigns the token.
        await this.switchAccount('personal_0', apolloClient);
      } catch {
        await accountManager.setActiveAccountContext(accountManager.getDefaultAccountContext()).catch(() => {});
      }
      return 'reset';
    }
  }

  /**
   * Initialize default account if no accounts exist
   */
  public async initializeDefaultAccount(): Promise<any> {
    const accountManager = AccountManager.getInstance();
    return await accountManager.initializeDefaultAccount();
  }

  /**
   * Check if we need to initialize a default account and create one if needed
   * This should only be called after proper authentication
   */
  private async initializeDefaultAccountIfNeeded(): Promise<void> {
    try {
      const accountManager = AccountManager.getInstance();
      const storedAccounts = await accountManager.getStoredAccounts();

      console.log('AuthService - Checking if default account initialization is needed:', {
        storedAccountsCount: storedAccounts.length,
        storedAccounts: storedAccounts.map(acc => ({ id: acc.id, type: acc.type, index: acc.index }))
      });

      // Also check if there's an active account context that might indicate an account exists
      try {
        const activeContext = await accountManager.getActiveAccountContext();
        console.log('AuthService - Current active account context:', {
          activeContextType: activeContext.type,
          activeContextIndex: activeContext.index,
          activeAccountId: accountManager.generateAccountId(activeContext.type, activeContext.index)
        });
      } catch (error) {
        console.log('AuthService - No active account context found');
      }

      if (storedAccounts.length === 0) {
        console.log('AuthService - No accounts found, but not creating default account');
        console.log('AuthService - Note: Accounts should only be created after proper authentication');
        return;
      } else {
        console.log('AuthService - Accounts already exist, no default initialization needed');
      }
    } catch (error) {
      console.error('AuthService - Error checking default account initialization:', error);
      // Don't throw error, just log it
    }
  }

  public async signIn(email: string, password: string): Promise<void> {
    try {
      // TODO: Replace with actual API call
      const response = await fetch('YOUR_API_ENDPOINT/login', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ email, password }),
      });

      if (!response.ok) {
        throw new Error('Login failed');
      }

      const data = await response.json();
      await this.storeTokens({
        accessToken: data.token,
        refreshToken: data.refreshToken
      });
    } catch (error) {
      console.error('Sign in error:', error);
      throw error;
    }
  }
}

// Export a singleton instance
const authService = AuthService.getInstance();
export default authService; 
