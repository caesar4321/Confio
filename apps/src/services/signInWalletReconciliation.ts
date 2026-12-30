import { gql } from '@apollo/client';
import { RecoveryEvidenceSink, RecoveredKeyNotSavedError, WalletRecoveryError } from './walletRecoveryErrors';
import { runWithDriveAuthorizationRetry } from './googleDriveAuthPolicy';

const PREPARE = gql`
  mutation PrepareWalletReconciliation($firebaseIdToken: String!, $bscAddress: String) {
    prepareWalletReconciliation(firebaseIdToken: $firebaseIdToken, bscAddress: $bscAddress) {
      success error grant challenge
      accounts { accountId accountType accountIndex businessId algorandAddress bscAddress isKeylessMigrated }
    }
  }
`;
const COMPLETE = gql`
  mutation CompleteWalletReconciliation($grant: String!, $signature: String!, $wallets: [WalletReconciliationProofInput!]!) {
    completeWalletReconciliation(grant: $grant, signature: $signature, wallets: $wallets) {
      success error bscAddress
      accounts { accountId accountType accountIndex businessId algorandAddress bscAddress isKeylessMigrated }
    }
  }
`;
const RESERVE_RECOVERY = gql`
  mutation ReserveWalletRecovery($firebaseIdToken: String!, $recoveryFileIds: [String!]!) {
    prepareWalletReconciliation(firebaseIdToken: $firebaseIdToken, recoveryFileIds: $recoveryFileIds) {
      success error recoveryFileIds
    }
  }
`;

type Registration = {
  accountId: string; accountType: 'personal' | 'business'; accountIndex: number;
  businessId?: string | null; algorandAddress?: string | null; bscAddress?: string | null;
  isKeylessMigrated?: boolean;
};

const KEYED_ACCOUNT_TYPES = ['personal', 'business'];

/**
 * The owned wallets the server reports, checked row by row.
 *
 * A row of a type this build does not know is left out, not refused: it is
 * an account kind added after this build shipped (the Cuenta inteligente was
 * the first), and refusing the whole inventory locked its owner out of
 * sign-in. Such a row has no key this build could derive, so there is nothing
 * to match or publish for it. `unknownTypes` tells the caller it happened,
 * because a build that cannot see every account must not REPLACE wallets.
 * Everything else about a row still fails closed.
 */
function registrations(value: unknown): { accounts: Registration[]; unknownTypes: boolean } {
  if (!Array.isArray(value) || !value.length) throw new Error('RECONCILE-ACCOUNTS');
  const known = value.filter(row => !row || typeof row.accountType !== 'string'
    || !row.accountType || KEYED_ACCOUNT_TYPES.includes(row.accountType));
  const ids = new Set<string>();
  const contexts = new Set<string>();
  for (const row of known) {
    if (!row || typeof row.accountId !== 'string' || !/^\d+$/.test(row.accountId)
        || !KEYED_ACCOUNT_TYPES.includes(row.accountType)
        || !Number.isSafeInteger(row.accountIndex) || row.accountIndex < 0
        || (row.accountType === 'business' && (typeof row.businessId !== 'string' || !/^\d+$/.test(row.businessId)))
        || (row.accountType === 'personal' && row.businessId != null)
        || (row.algorandAddress != null && typeof row.algorandAddress !== 'string')
        || (row.bscAddress != null && typeof row.bscAddress !== 'string')
        || ids.has(row.accountId)) throw new Error('RECONCILE-ACCOUNTS');
    const key = `${row.accountType}:${row.accountIndex}:${row.businessId || ''}`;
    if (contexts.has(key)) throw new Error('RECONCILE-ACCOUNTS');
    contexts.add(key);
    ids.add(row.accountId);
  }
  if (!known.some(row => row.accountType === 'personal' && row.accountIndex === 0)) {
    throw new Error('RECONCILE-ACCOUNTS');
  }
  return { accounts: known, unknownTypes: known.length !== value.length };
}

export function walletAccountChallenge(challenge: string, accountId: string, address: string) {
  return `${challenge}\nAccount: ${accountId}\nAddress: ${address.toLowerCase()}`;
}

export function candidateMatchesRegistration(
  candidate: { algorandAddress: string; bscAddress: string },
  registration: { algorandAddress?: string | null; bscAddress?: string | null },
) {
  return (!registration.algorandAddress || candidate.algorandAddress === registration.algorandAddress)
    && (!registration.bscAddress || candidate.bscAddress.toLowerCase() === registration.bscAddress.toLowerCase());
}

/** Runs inside social sign-in, with its request-scoped JWT. No setup UI and no
 * balance inspection. Confirmed missing Google backups are provisioned and
 * read back before using the same signed registration replacement flow.
 */
type ReconcileOptions = {
  provider: 'google' | 'apple'; subject: string; firebaseToken: string;
  authData: any; client: any; getGoogleDriveToken: () => Promise<string | null>;
  beforeWalletChange: () => Promise<void>;
  /** Read-only anchored V1 probe supplied by Google sign-in; never writes keys. */
  getLegacyV1Address?: (account: Registration) => Promise<string | null>;
  /** Clear the rejected token and authorize the SAME Google subject. */
  reauthorizeGoogleDrive?: (rejectedToken: string) => Promise<string | null>;
  /**
   * The caller's sink, when the caller has its own boundary further out.
   * Sign-in does: sharing one sink is what stops reconciliation and the
   * sign-in catch from filing the same lockout twice, once precisely and
   * once as 'unexpected'.
   */
  evidenceSink?: RecoveryEvidenceSink;
};

/**
 * Sign-in wallet reconciliation, with ONE diagnostic per lockout.
 *
 * Everything from here to the end of sign-in gates the user: a failed
 * backup acknowledgement, a rejected commit or an address that cannot be
 * published leaves them exactly as locked out as an unreadable backup, and
 * those paths used to report nothing because they are nowhere near the
 * recovery code. So the boundary is the whole operation. Inner boundaries
 * remain only where they can name the failure more precisely than
 * 'unexpected', and the sink's reported flag keeps the pair from filing it
 * twice.
 */
export async function reconcileSignInWallet(options: ReconcileOptions): Promise<boolean> {
  // The caller's sink when it has one, so a single lockout is reported
  // once; otherwise our own. Per call either way, never module scope: two
  // sign-ins in one process must not read each other's findings.
  const sink: RecoveryEvidenceSink = options.evidenceSink ?? {};
  try {
    return await reconcileSignInWalletInner(options, sink);
  } catch (error) {
    // An inner boundary that already named this failure precisely has
    // filed it; calling again would only add 'unexpected' beside it.
    if (!sink.reported) {
      const { reportTerminalRecoveryFailure } = await import('./secureDeterministicWallet');
      await reportTerminalRecoveryFailure(error, options.authData?.accessToken, sink);
    }
    throw error;
  }
}

const LAST_CHECK_DEADLINE_MS = 20_000;

async function reconcileSignInWalletInner(
  options: ReconcileOptions,
  evidenceSink: RecoveryEvidenceSink,
): Promise<boolean> {

  const { authData, provider, subject, client } = options;
  if (authData.isNewUser) return false;
  const {
    getSignInWalletCandidate, createMissingSignInWalletCandidate, reportBackupStatus,
    clearReconciledLegacyWallets, reportTerminalRecoveryFailure, recoverMasterSecretFromBlockStore,
  } = await import('./secureDeterministicWallet');
  let candidate: Awaited<ReturnType<typeof getSignInWalletCandidate>> | undefined;
  let restoredLegacyBackup = false;
  let restoredFromCloudKit = false;
  // CloudKit could not answer. Not "no backup": until something validates
  // against the anchors, nothing may generate or replace a wallet.
  let cloudKitUnknown = false;
  const refuseUnknownCloudKit = async () => {
    await reportTerminalRecoveryFailure(new WalletRecoveryError('unreadable'), authData.accessToken, evidenceSink);
    throw new Error('No pudimos revisar tu respaldo de iCloud. Revisa tu conexión y vuelve a intentarlo. Código: RECOVERY-ICLOUD-READ.');
  };
  const acknowledgeBackup = async () => {
    const acknowledged = await reportBackupStatus(
      provider === 'google' && !restoredFromCloudKit ? 'google_drive' : 'icloud', authData.accessToken,
    );
    if (!acknowledged) throw new Error('No pudimos confirmar el respaldo. Vuelve a iniciar sesión. Código: RECONCILE-BACKUP-REPORT.');
    await candidate?.clearPendingBackupReport();
    authData.requiresBackupCompletion = false;
  };
  try {
    candidate = await getSignInWalletCandidate(subject, undefined, {
      reportAuthToken: authData.accessToken, evidenceSink,
    });
  } catch (error: any) {
    // A corrupt Keychain copy may be repaired by the canonical Google backup.
    // Permission/locked-storage errors must not be treated as missing keys.
    if (provider !== 'google' || error?.name !== 'CorruptMasterSecretError') {
      // Nothing answers this one: local discovery is where sign-in stops.
      await reportTerminalRecoveryFailure(error, authData.accessToken, evidenceSink);
      throw error;
    }
  }
  const context = { pinnedAuthToken: authData.accessToken, skipProactiveRefresh: true };
  const prepare = async (bscAddress?: string) => {
    const response = await client.mutate({
      mutation: PREPARE, context,
      variables: { firebaseIdToken: options.firebaseToken, bscAddress },
    });
    const proof = response.data?.prepareWalletReconciliation;
    if (!proof?.success) {
      throw new Error('No pudimos autorizar tu billetera. Vuelve a iniciar sesión. Código: RECONCILE-AUTH.');
    }
    return { ...proof, ...registrations(proof.accounts) };
  };
  // Server-owned inventory includes sibling-only mismatches and excludes
  // employee access. Never infer ownership from the active UI context.
  let proof = await prepare(candidate?.bscAddress);
  let accounts: Registration[] = proof.accounts;
  // Legacy primary-only reenrollment cannot replace a user-wide master when
  // siblings exist. Revoke even on empty/V1 early-return paths below.
  if (accounts.length > 1 || proof.unknownTypes) authData.walletReenrollmentAllowed = false;
  const applyPrimaryRegistration = () => {
    const primary = accounts.find(row => row.accountType === 'personal' && row.accountIndex === 0)!;
    authData.user.algorandAddress = primary.algorandAddress || null;
    authData.user.bscAddress = primary.bscAddress || null;
    authData.isKeylessMigrated = !!primary.isKeylessMigrated;
  };
  // This build cannot see every account the person owns. It may sign in a
  // wallet that matches, but must never create or replace one: an account it
  // cannot see may hold the wallet's only registered address.
  const refuseWithUnknownTypes = () => {
    if (proof.unknownTypes) {
      throw new Error('Actualiza Confío e inicia sesión de nuevo para recuperar tu billetera. Código: RECONCILE-UPDATE.');
    }
  };
  // A personal/0 with no address is what sign-in reads as "no wallet yet" and
  // answers by generating one, whatever its siblings hold. matchesAll() never
  // accepts it either; only the V1 shortcut below would have let it through.
  const refuseBlankPrimary = () => {
    if (!accounts.some(row => row.accountType === 'personal' && row.accountIndex === 0
      && (row.algorandAddress || row.bscAddress))) refuseWithUnknownTypes();
  };
  refuseBlankPrimary();
  if (!accounts.some(row => row.algorandAddress || row.bscAddress)) return false;
  // Before any cloud lookup, and before a missing backup can be answered with
  // a NEW wallet: the registered one may still be where Android versions
  // before May 2026 kept it. Only a confirmed absence, never a corrupt key.
  // Unknown there still allows the cloud copy, but never a replacement.
  let blockStoreUnknown = false;
  // Why it is unknown: the phone was read, but the registration changed under it.
  let registrationChanged = false;
  let keyNotSaved = false;
  // The phone was read, but the server did not say which wallet to look for.
  let registrationUnread = false;
  const refreshAccounts = async () => {
    proof = await prepare(candidate?.bscAddress);
    accounts = proof.accounts;
    if (accounts.length > 1 || proof.unknownTypes) authData.walletReenrollmentAllowed = false;
    refuseBlankPrimary();
  };
  type Anchors = { algorandAddress?: string | null; bscAddress?: string | null } | null | undefined;
  // Asked anew each time: the list above ages while phone and cloud are read.
  const askAnchors = async (): Promise<Anchors> => {
    const { GET_MY_WALLET_ANCHORS } = await import('../apollo/queries');
    return (await client.query({
      // Never another session's answer to the same question.
      query: GET_MY_WALLET_ANCHORS, fetchPolicy: 'network-only', context: { ...context, queryDeduplication: false },
    })).data?.myWalletAnchors;
  };
  const isSameRegistration = (one: Anchors, other: Anchors) => !!one && !!other
    && (one.algorandAddress || null) === (other.algorandAddress || null)
    && (one.bscAddress || '').toLowerCase() === (other.bscAddress || '').toLowerCase();
  const isListed = (anchors: Anchors) => isSameRegistration(anchors,
    accounts.find(row => row.accountType === 'personal' && row.accountIndex === 0) || {});
  if (candidate === null) {
    let consulted = false;
    let judgedBy: Anchors;
    let recovered = false;
    try {
      if (await recoverMasterSecretFromBlockStore(subject, async () => {
        consulted = true;
        const before = judgedBy;
        registrationUnread = true;
        judgedBy = await askAnchors();
        registrationUnread = !judgedBy;
        if (before && judgedBy && !isSameRegistration(before, judgedBy)) registrationChanged = true;
        return judgedBy;
      })) {
        recovered = true;
        candidate = await getSignInWalletCandidate(subject, undefined, {
          reportAuthToken: authData.accessToken, evidenceSink,
        });
      }
    } catch (error) {
      blockStoreUnknown = true;
      keyNotSaved = recovered || error instanceof RecoveredKeyNotSavedError;
    }
    // Saved, and gone when read back: no reason to give another one.
    if (recovered && !candidate) blockStoreUnknown = keyNotSaved = true;
    // What the phone held, if anything, was taken or refused by the
    // registration of that moment, which may be newer than the list above:
    // everything below goes by what the server has now.
    if (consulted) {
      await refreshAccounts();
      // Judged by a registration that is gone. One refused may be the one there
      // now, and one taken may not be: it must not replace what replaced it.
      if (!isListed(judgedBy)) {
        blockStoreUnknown = true;
        if (judgedBy) registrationChanged = true;
      }
    }
  }
  const refuseUnknownBlockStore = async () => {
    if (registrationChanged) {
      await reportTerminalRecoveryFailure(new WalletRecoveryError('mismatch'), authData.accessToken, evidenceSink);
      throw new Error('Tu billetera registrada cambió mientras iniciabas sesión. Vuelve a iniciar sesión. Código: RECOVERY-REGISTRATION-CHANGED.');
    }
    if (registrationUnread) {
      await reportTerminalRecoveryFailure(new WalletRecoveryError('unexpected'), authData.accessToken, evidenceSink);
      throw new Error('No pudimos confirmar tu billetera registrada. Revisa tu conexión y vuelve a iniciar sesión. Código: RECOVERY-REGISTRATION-READ.');
    }
    await reportTerminalRecoveryFailure(new WalletRecoveryError('unreadable'), authData.accessToken, evidenceSink);
    if (keyNotSaved) {
      throw new Error('Encontramos tu billetera en este teléfono, pero no pudimos guardarla o leerla. Reinicia el teléfono y vuelve a iniciar sesión. Código: RECOVERY-KEYSTORE-SAVE.');
    }
    throw new Error('No pudimos revisar la billetera guardada en este teléfono. Actualiza Google Play Services si hay una versión nueva y vuelve a intentarlo. Código: RECOVERY-BLOCKSTORE-READ.');
  };
  if (provider === 'google' && candidate === null && options.getLegacyV1Address
      && accounts.every(row => !row.isKeylessMigrated && !row.bscAddress)) {
    // A genuine deterministic V1 account needs no Drive authorization to
    // reproduce its keys. Check every owned anchor, not just personal/0.
    // Corrupt/known V2 material never reaches this absence-only shortcut.
    const legacyMatches = await Promise.all(accounts.filter(row => !!row.algorandAddress).map(async row => {
      try {
        return await options.getLegacyV1Address!(row) === row.algorandAddress;
      } catch {
        return false; // Canonical Drive recovery can still succeed.
      }
    }));
    if (legacyMatches.every(Boolean)) {
      applyPrimaryRegistration();
      return false;
    }
  }
  const matchesAll = () => !!candidate && accounts.every(row =>
    // A missing primary anchor must not bypass registration just because a
    // sibling happens to match the candidate.
    (!(row.accountType === 'personal' && row.accountIndex === 0) || !!(row.algorandAddress || row.bscAddress))
      && candidateMatchesRegistration(candidate!.forAccount(row), row));
  const publishAll = async () => {
    if (accounts.every(row => !row.algorandAddress && row.isKeylessMigrated)) {
      await clearReconciledLegacyWallets(accounts);
    }
    for (const row of accounts) {
      if (row.accountType !== 'personal' || row.accountIndex !== 0) await candidate!.forAccount(row).publish();
    }
    // The sign-in session is personal/0, not whichever sibling was last.
    await candidate!.publish();
  };
  // A matching Google key may never have finished its first cloud upload.
  // Keep the server's backup requirement so ordinary login can reach setup;
  // requiring a pre-existing Drive file here would lock that user out.
  if (candidate && matchesAll()
      && (provider === 'google' || !authData.requiresBackupCompletion)) {
    if (provider === 'google' && await candidate.hasPendingBackupReport()) {
      await acknowledgeBackup();
    }
    await publishAll();
    applyPrimaryRegistration();
    return false;
  }
  if (!matchesAll()) {
    const { findCloudKitBackups } = await import('./cloudKitBackup');
    const primary = accounts.find(row => row.accountType === 'personal' && row.accountIndex === 0)!;
    const lookup = await findCloudKitBackups([primary.bscAddress, primary.algorandAddress]);
    cloudKitUnknown = lookup.unknown;
    const localCandidate = candidate;
    for (const cloudKitPayload of lookup.payloads) {
      try {
        candidate = await getSignInWalletCandidate(subject, undefined, {
          reportAuthToken: authData.accessToken, cloudKitPayload,
        });
      } catch {
        // A record we cannot read may still be this person's wallet.
        cloudKitUnknown = true;
        continue;
      }
      if (matchesAll()) {
        restoredFromCloudKit = true;
        break;
      }
      candidate = localCandidate;
    }
  }
  if (provider === 'google' && !restoredFromCloudKit) {
    // Initial authorization is part of the lockout too: a user who cancels
    // it, or whose token request fails, cannot sign in and leaves exactly
    // the silence this diagnostic exists to end.
    let token: string | null;
    try {
      token = await options.getGoogleDriveToken();
    } catch (error) {
      await reportTerminalRecoveryFailure(error, authData.accessToken, evidenceSink);
      throw error;
    }
    if (!token) {
      const denied = new WalletRecoveryError('drive_access');
      await reportTerminalRecoveryFailure(denied, authData.accessToken, evidenceSink);
      throw new Error('Autoriza Google Drive con la misma cuenta para recuperar tu billetera.');
    }
    const localCandidate = candidate;
    const recoverFromDrive = async (token: string): Promise<boolean> => {
      // A retry starts cloud discovery from scratch, not from a partially read
      // candidate. Durable missing-backup reservations remain reusable.
      candidate = localCandidate;
      restoredLegacyBackup = false;
      try {
        candidate = await getSignInWalletCandidate(subject, token, {
          // The registered wallet, so duplicate backups can be resolved to
          // the one this account already has instead of refused outright.
          reportAuthToken: authData.accessToken, evidenceSink, anchors: accounts,
        });
      } catch (error) {
        if (error instanceof WalletRecoveryError && error.code === 'missing') {
          try {
            // Old subject-named backup formats can restore only an already
            // registered wallet. The candidate reader validates every anchor;
            // this is never permission to choose a replacement from history.
            candidate = await getSignInWalletCandidate(subject, token, {
              legacyRegistrations: accounts, reportAuthToken: authData.accessToken, evidenceSink,
            });
            restoredLegacyBackup = true;
          } catch (legacyError) {
            // Drive has nothing, and the wallet may be on this phone still:
            // neither a new one nor the V1 path may answer for it.
            // An upload that ended early can have left it in Drive unlisted,
            // though; like any copy here, only the registered one is taken.
            if (blockStoreUnknown && legacyError instanceof WalletRecoveryError
                && ['missing', 'unreadable', 'mismatch'].includes(legacyError.code)) {
              candidate = await getSignInWalletCandidate(subject, token, {
                reportAuthToken: authData.accessToken, evidenceSink, anchors: accounts, searchUnlisted: true,
              }).catch(async unlistedError => {
                if (!(unlistedError instanceof WalletRecoveryError)
                    || !['missing', 'unreadable', 'mismatch'].includes(unlistedError.code)) throw unlistedError;
                if (legacyError.code !== 'missing') throw legacyError;
                // A damaged or foreign copy is what trying again would find.
                if (unlistedError.code !== 'missing' && !registrationChanged) throw unlistedError;
                return null;
              });
              if (!candidate) await refuseUnknownBlockStore();
              return true;
            }
            if (candidate === null && accounts.every(row => !row.isKeylessMigrated && !row.bscAddress)
                && legacyError instanceof WalletRecoveryError && legacyError.code === 'missing') return false;
            if (!(legacyError instanceof WalletRecoveryError) || legacyError.code !== 'missing') throw legacyError;
            if (cloudKitUnknown) throw new WalletRecoveryError('unreadable');
            // Before the reservation, the new secret and the Drive upload.
            refuseWithUnknownTypes();
            candidate = await createMissingSignInWalletCandidate(subject, token, accounts, async proposed => {
              const response = await client.mutate({ mutation: RESERVE_RECOVERY, context,
                variables: { firebaseIdToken: options.firebaseToken, recoveryFileIds: proposed } });
              const result = response.data?.prepareWalletReconciliation;
              if (!result?.success || !Array.isArray(result.recoveryFileIds)) {
                throw new Error('No pudimos coordinar la recuperación. Intenta nuevamente. Código: RECOVERY-RESERVATION.');
              }
              return result.recoveryFileIds;
            }, authData.accessToken, evidenceSink);
          }
        } else {
          // Never fall back from an unreadable or unreachable canonical backup.
          throw error;
        }
      }
      return true;
    };
    // Retry only the cloud phase. Keychain persistence and the signed server
    // commit below must never be replayed by a Drive authorization retry.
    // The terminal boundary for the whole cloud phase. Everything inside
    // may suppress a failure it is about to answer; what comes out of here
    // has answered nothing. Provisioning failures, a Drive error the retry
    // cannot fix, and a cancelled reauthorization all surface here.
    let recovered: boolean;
    try {
      recovered = options.reauthorizeGoogleDrive
        ? await runWithDriveAuthorizationRetry(token, recoverFromDrive,
            () => options.reauthorizeGoogleDrive!(token))
        : await recoverFromDrive(token);
    } catch (error) {
      await reportTerminalRecoveryFailure(error, authData.accessToken, evidenceSink);
      throw error;
    }
    if (!recovered) return false;
  }
  // An unmigrated Apple account may still use the reproducible V1 path.
  // No automatic Google authorization and no random replacement on missing keys.
  if (!candidate) {
    if (blockStoreUnknown && accounts.some(row => row.isKeylessMigrated || row.bscAddress)) await refuseUnknownBlockStore();
    if (cloudKitUnknown && (authData.walletReenrollmentAllowed
        || accounts.some(row => row.isKeylessMigrated || row.bscAddress))) {
      await refuseUnknownCloudKit();
    }
    // A proven-unused wallet stays for the sign-in path to replace.
    if (authData.walletReenrollmentAllowed && !accounts.some(row => row.bscAddress)) return false;
    if (accounts.some(row => row.isKeylessMigrated || row.bscAddress)) {
      // An Apple account with a registered wallet and no local key is a
      // lockout like any other: discovery RETURNED here, it did not throw,
      // so no boundary above has seen it.
      await reportTerminalRecoveryFailure(
        new WalletRecoveryError('missing'), authData.accessToken, evidenceSink);
      throw new Error('No pudimos recuperar tu billetera desde el llavero de Apple. Verifica iCloud y vuelve a intentarlo. Código: RECOVERY-APPLE-KEYCHAIN.');
    }
    return false;
  }
  // The phone may hold the registered wallet, unread. Finding this copy took a
  // while: it is only taken for what the server has now.
  if (blockStoreUnknown) {
    const before = accounts.find(row => row.accountType === 'personal' && row.accountIndex === 0);
    await refreshAccounts();
    if (before && !isListed(before)) registrationChanged = true;
  }
  if (matchesAll()) {
    // Saving can take a while too (a backup from Drive's history is uploaded
    // again first), so there the server is asked once more before the key: for
    // every account, since all their addresses are published below.
    const everyAccountStillMatches = async () => {
      let late: ReturnType<typeof setTimeout>;
      try {
        // The key's lock is held meanwhile, and a mutation has no deadline.
        await Promise.race([refreshAccounts(), new Promise<never>((_resolve, reject) => {
          late = setTimeout(() => reject(new Error(
            'No pudimos autorizar tu billetera. Vuelve a iniciar sesión. Código: RECONCILE-AUTH.')), LAST_CHECK_DEADLINE_MS);
        })]);
      } finally {
        clearTimeout(late!);
      }
      return matchesAll();
    };
    if (await candidate.persist(blockStoreUnknown
      ? { confirmRegistered: everyAccountStillMatches } : undefined) === false) {
      await reportTerminalRecoveryFailure(new WalletRecoveryError('mismatch'), authData.accessToken, evidenceSink);
      throw new Error('Tu billetera registrada cambió mientras iniciabas sesión. Vuelve a iniciar sesión. Código: RECOVERY-REGISTRATION-CHANGED.');
    }
    await acknowledgeBackup();
    await publishAll();
    applyPrimaryRegistration();
    return false;
  }
  if (blockStoreUnknown) await refuseUnknownBlockStore();
  if (cloudKitUnknown) await refuseUnknownCloudKit();
  if (restoredLegacyBackup) throw new WalletRecoveryError('mismatch');
  // A Drive restore can change the primary candidate after inventory discovery.
  // Refresh the bound inventory and grant before signing any replacement.
  proof = await prepare(candidate.bscAddress);
  accounts = proof.accounts;
  if (accounts.length > 1 || proof.unknownTypes) authData.walletReenrollmentAllowed = false;
  // Before the Keychain or the registration changes, and before the grant
  // check so the person is told what actually helps.
  refuseWithUnknownTypes();
  if (!proof?.success || !proof.grant || !proof.challenge) {
    throw new Error('No pudimos autorizar tu billetera. Vuelve a iniciar sesión. Código: RECONCILE-AUTH.');
  }
  // Read back Keychain BEFORE changing the registration. A failed server call
  // can be retried with the same canonical secret; no new secret is generated.
  // Remove any older session too: a hard kill must not pair its JWT with the
  // newly persisted secret before server registration has committed.
  await options.beforeWalletChange();
  await candidate.persist();
  const wallets = accounts.map(row => {
    const wallet = candidate!.forAccount(row);
    return { accountId: row.accountId, bscAddress: wallet.bscAddress,
      signature: wallet.sign(walletAccountChallenge(proof.challenge, row.accountId, wallet.bscAddress)) };
  });
  const completed = await client.mutate({
    mutation: COMPLETE, context,
    variables: { grant: proof.grant, signature: candidate.sign(proof.challenge), wallets },
  });
  const result = completed.data?.completeWalletReconciliation;
  if (!result?.success || result.bscAddress?.toLowerCase() !== candidate.bscAddress.toLowerCase()) {
    throw new Error('No pudimos registrar tu billetera recuperada. Vuelve a iniciar sesión. Código: RECONCILE-COMMIT.');
  }
  const { accounts: committed } = registrations(result.accounts);
  if (committed.length !== accounts.length || accounts.some(row => {
    const active = committed.find(item => item.accountId === row.accountId);
    return !active || active.accountType !== row.accountType || active.accountIndex !== row.accountIndex
      || active.businessId !== row.businessId || active.algorandAddress || !active.isKeylessMigrated
      || active.bscAddress?.toLowerCase() !== candidate!.forAccount(row).bscAddress.toLowerCase();
  })) throw new Error('No pudimos verificar todas tus billeteras. Vuelve a iniciar sesión. Código: RECONCILE-COMMIT.');
  accounts = committed;
  authData.user.algorandAddress = null;
  authData.user.bscAddress = candidate.bscAddress;
  authData.isKeylessMigrated = true;
  authData.walletReenrollmentAllowed = false;
  await acknowledgeBackup();
  await publishAll();
  return true;
}
