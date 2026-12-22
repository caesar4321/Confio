jest.mock('../secureDeterministicWallet', () => ({ createMissingSignInWalletCandidate: jest.fn(), recoverMasterSecretFromBlockStore: jest.fn(), getSignInWalletCandidate: jest.fn(), clearReconciledLegacyWallets: jest.fn().mockResolvedValue(undefined), reportBackupStatus: jest.fn().mockResolvedValue(true), reportTerminalRecoveryFailure: jest.fn(async (_e: any, _t: any, sink: any) => { if (sink?.reported) return; if (sink) sink.reported = true; }) }));
import { createMissingSignInWalletCandidate, getSignInWalletCandidate, reportBackupStatus, reportTerminalRecoveryFailure } from '../secureDeterministicWallet';
import { reconcileSignInWallet } from '../signInWalletReconciliation';
import { WalletRecoveryError } from '../walletRecoveryErrors';
import { GoogleDriveStorageError } from '../googleDriveStorage';
import { GoogleDriveAccountMismatchError } from '../googleDriveAuthPolicy';

const recover = getSignInWalletCandidate as jest.Mock;
const candidate = () => ({ algorandAddress: 'new-algo', bscAddress: '0xnew',
  persist: jest.fn().mockResolvedValue(undefined), publish: jest.fn().mockResolvedValue(undefined),
  hasPendingBackupReport: jest.fn().mockResolvedValue(false), clearPendingBackupReport: jest.fn().mockResolvedValue(undefined),
  sign: jest.fn().mockReturnValue('signature'), forAccount: jest.fn().mockImplementation(function(this: any) { return this; }) });
function fixture(provider: 'google' | 'apple' = 'google') {
  const args = { provider, subject: 'subject', firebaseToken: 'fresh-identity',
    authData: { user: { algorandAddress: 'old-algo', bscAddress: '0xold' },
      accessToken: 'session', isKeylessMigrated: true, isNewUser: false },
    getGoogleDriveToken: jest.fn().mockResolvedValue('drive-token'),
    beforeWalletChange: jest.fn().mockResolvedValue(undefined),
    client: { mutate: jest.fn() },
  };
  args.client.mutate.mockImplementation(async ({ variables }) => {
    const accounts = [{ accountId: '1', accountType: 'personal', accountIndex: 0, businessId: null,
      isKeylessMigrated: args.authData.isKeylessMigrated, ...args.authData.user }];
    if ('firebaseIdToken' in variables) return { data: { prepareWalletReconciliation: {
      success: true, grant: 'grant', challenge: 'challenge', accounts,
    } } };
    return { data: { completeWalletReconciliation: {
      success: true, bscAddress: '0xnew', accounts: accounts.map(row => ({
        ...row, algorandAddress: null, bscAddress: '0xnew', isKeylessMigrated: true,
      })),
    } } };
  });
  return args;
}
beforeEach(() => { jest.clearAllMocks(); recover.mockReset(); });

it('retries Drive recovery with fresh authorization before committing once', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new GoogleDriveStorageError('list', 401))
    .mockResolvedValueOnce(wallet);
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn().mockResolvedValue('fresh-drive-token') };
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.reauthorizeGoogleDrive).toHaveBeenCalledWith('drive-token');
  expect(recover).toHaveBeenLastCalledWith('subject', 'fresh-drive-token', {
    reportAuthToken: 'session', evidenceSink: expect.any(Object), anchors: expect.any(Array),
  });
  expect(wallet.persist).toHaveBeenCalledTimes(1);
  expect(args.client.mutate.mock.calls.filter(([call]) => 'wallets' in call.variables)).toHaveLength(1);
  expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
});

it('reports a cancelled initial Drive authorization, not only a cancelled retry', async () => {
  // The user never gets past the consent sheet. No cloud phase runs, so
  // the boundary around it never sees anything - but the user is locked
  // out all the same.
  recover.mockResolvedValueOnce(null);
  const args = { ...fixture(), getGoogleDriveToken: jest.fn().mockResolvedValue(null) };

  await expect(reconcileSignInWallet(args)).rejects.toBeDefined();

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(
    expect.objectContaining({ code: 'drive_access' }), 'session', expect.any(Object),
  );
});

it('reports a failure after recovery succeeded, which still blocks sign-in', async () => {
  // Drive recovery and persistence both worked; the backup acknowledgement
  // did not, so sign-in stops. Nowhere near the recovery code, and for the
  // user it is the same locked door.
  const wallet = candidate();
  recover.mockResolvedValue(wallet);
  (reportBackupStatus as jest.Mock).mockResolvedValueOnce(false);
  const args = fixture();
  (args.authData as any).requiresBackupCompletion = true;
  wallet.hasPendingBackupReport.mockResolvedValue(true);

  await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECONCILE-BACKUP-REPORT/);

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledTimes(1);
  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(
    expect.any(Error), 'session', expect.any(Object),
  );
});

it('files one report per lockout when the caller has its own boundary too', async () => {
  // Sign-in wraps reconciliation in a catch of its own. With separate
  // sinks, a cancelled Drive authorization was filed twice: 'drive_access'
  // here and 'unexpected' out there, spending two of the twelve hourly
  // slots on one lockout and adding an empty inventory beside the real one.
  const sharedSink: any = {};
  recover.mockResolvedValueOnce(null);
  const args = { ...fixture(), evidenceSink: sharedSink, getGoogleDriveToken: jest.fn().mockResolvedValue(null) };

  await expect(reconcileSignInWallet(args)).rejects.toBeDefined();

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledTimes(1);
  // And the caller can see it is already filed.
  expect(sharedSink.reported).toBe(true);
});

it('reports an Apple account whose local key is simply gone', async () => {
  // Discovery RETURNS null here, it does not throw, so no boundary above
  // sees it - but a registered wallet with no local key is a lockout.
  // fixture('apple'), not authData.provider: reconciliation reads
  // options.provider, so setting the other one runs the Google branch and
  // reaches the Apple-labelled error by accident.
  const args = fixture('apple');
  recover.mockResolvedValue(null);

  await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-APPLE-KEYCHAIN/);

  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(reportTerminalRecoveryFailure).toHaveBeenCalledTimes(1);
  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(
    expect.objectContaining({ code: 'missing' }), 'session', expect.any(Object),
  );
});

it('reports a local discovery failure that nothing downstream can repair', async () => {
  // Not a CorruptMasterSecretError, so there is no Drive repair path: this
  // is where sign-in stops.
  const locked = new Error('Keychain is locked');
  recover.mockRejectedValueOnce(locked);

  await expect(reconcileSignInWallet(fixture())).rejects.toBe(locked);

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(locked, 'session', expect.any(Object));
});

it('reports the failure that actually ends the cloud phase, not the ones answered on the way', async () => {
  // A Drive error the authorization retry cannot fix. The probes inside
  // suppress what they are about to answer, so without a boundary here the
  // lockout that really happened would reach the user and nobody else.
  const terminal = new GoogleDriveStorageError('list', 500);
  recover.mockResolvedValueOnce(null).mockRejectedValue(terminal);
  const args = fixture();

  await expect(reconcileSignInWallet(args)).rejects.toBe(terminal);

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(terminal, 'session', expect.any(Object));
});

it('reports a cancelled reauthorization, which leaves the user just as locked out', async () => {
  const rejected = new GoogleDriveStorageError('list', 401);
  recover.mockResolvedValueOnce(null).mockRejectedValue(rejected);
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn().mockResolvedValue(null) };

  await expect(reconcileSignInWallet(args)).rejects.toBeDefined();

  expect(reportTerminalRecoveryFailure).toHaveBeenCalled();
});

it('reports a provisioning failure, which the suppressed missing probes no longer cover', async () => {
  recover.mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  const uploadFailed = new GoogleDriveStorageError('upload', 500);
  (createMissingSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(uploadFailed);
  const args = fixture();

  await expect(reconcileSignInWallet(args)).rejects.toBe(uploadFailed);

  expect(reportTerminalRecoveryFailure).toHaveBeenCalledWith(uploadFailed, 'session', expect.any(Object));
});

it.each([401, 403])('stops after one refresh if Drive still rejects authorization (%i)', async status => {
  const rejected = new GoogleDriveStorageError('download', status);
  recover.mockResolvedValueOnce(null).mockRejectedValue(rejected);
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn().mockResolvedValue('fresh-token') };
  await expect(reconcileSignInWallet(args)).rejects.toBe(rejected);
  expect(args.reauthorizeGoogleDrive).toHaveBeenCalledTimes(1);
  expect(recover).toHaveBeenCalledTimes(3); // Local, original Drive, refreshed Drive.
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
});

it.each(['cancel', 'different-account'])('does not change wallets when reauthorization ends with %s', async outcome => {
  recover.mockResolvedValueOnce(null).mockRejectedValueOnce(new GoogleDriveStorageError('list', 401));
  const refresh = jest.fn();
  if (outcome === 'cancel') refresh.mockResolvedValue(null);
  else refresh.mockRejectedValue(new GoogleDriveAccountMismatchError());
  const args = { ...fixture(), reauthorizeGoogleDrive: refresh };
  await expect(reconcileSignInWallet(args)).rejects.toMatchObject({
    name: outcome === 'cancel' ? 'GoogleDriveReauthorizationCancelledError' : 'GoogleDriveAccountMismatchError',
  });
  expect(recover).toHaveBeenCalledTimes(2);
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
});

it.each([[0, 'network_error'], [403, 'storageQuotaExceeded'], [403, 'domainPolicy'],
  [403, 'userRateLimitExceeded'], [429, null], [500, null]] as const)(
  'does not open reauthorization for Drive %s/%s', async (status, reason) => {
    const rejected = new GoogleDriveStorageError('list', status, reason);
    recover.mockResolvedValueOnce(null).mockRejectedValueOnce(rejected);
    const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn() };
    await expect(reconcileSignInWallet(args)).rejects.toBe(rejected);
    expect(args.reauthorizeGoogleDrive).not.toHaveBeenCalled();
    expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
  });

it('restarts canonical discovery if legacy backup lookup rejects the token', async () => {
  recover.mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new GoogleDriveStorageError('download', 401))
    .mockResolvedValueOnce(candidate());
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn().mockResolvedValue('fresh-token') };
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(recover).toHaveBeenLastCalledWith('subject', 'fresh-token', {
    reportAuthToken: 'session', evidenceSink: expect.any(Object), anchors: expect.any(Array),
  });
  expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
});

it('resumes an interrupted missing-backup upload through canonical discovery', async () => {
  recover.mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockResolvedValueOnce(candidate());
  (createMissingSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(new GoogleDriveStorageError('upload', 401));
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn().mockResolvedValue('fresh-token') };
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(createMissingSignInWalletCandidate).toHaveBeenCalledTimes(1);
  expect(recover).toHaveBeenLastCalledWith('subject', 'fresh-token', {
    reportAuthToken: 'session', evidenceSink: expect.any(Object), anchors: expect.any(Array),
  });
});

it('does not retry the registration commit through the cloud recovery wrapper', async () => {
  recover.mockResolvedValueOnce(null).mockResolvedValueOnce(candidate());
  const args = { ...fixture(), reauthorizeGoogleDrive: jest.fn() };
  const original = args.client.mutate.getMockImplementation()!;
  args.client.mutate.mockImplementation(call => {
    if ('wallets' in call.variables) throw new GoogleDriveStorageError('synthetic', 401);
    return original(call);
  });
  await expect(reconcileSignInWallet(args)).rejects.toThrow();
  expect(args.reauthorizeGoogleDrive).not.toHaveBeenCalled();
  expect(args.client.mutate.mock.calls.filter(([call]) => 'wallets' in call.variables)).toHaveLength(1);
});

it('Google activates the canonical Drive wallet without checking old funds', async () => {
  const local = candidate();
  const canonical = candidate();
  recover.mockResolvedValueOnce(local).mockResolvedValueOnce(canonical);
  const args = fixture();
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(recover.mock.calls).toEqual([
    ['subject', undefined, { reportAuthToken: 'session', evidenceSink: expect.any(Object) }],
    ['subject', 'drive-token', { reportAuthToken: 'session', evidenceSink: expect.any(Object), anchors: expect.any(Array) }],
  ]);
  expect(local.persist).not.toHaveBeenCalled();
  expect(canonical.persist).toHaveBeenCalledTimes(1);
  expect(args.beforeWalletChange.mock.invocationCallOrder[0]).toBeLessThan(canonical.persist.mock.invocationCallOrder[0]);
  expect(canonical.publish).toHaveBeenCalledTimes(1);
  expect(canonical.publish.mock.invocationCallOrder[0]).toBeGreaterThan(args.client.mutate.mock.invocationCallOrder[1]);
  expect(args.authData.user).toEqual({ algorandAddress: null, bscAddress: '0xnew' });
  expect(args.client.mutate.mock.calls[2][0].variables).toEqual({ grant: 'grant', signature: 'signature',
    wallets: [{ accountId: '1', bscAddress: '0xnew', signature: 'signature' }] });
});
it('Apple reconciles from Keychain with no Google authorization', async () => {
  recover.mockResolvedValueOnce(candidate());
  const args = fixture('apple');
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
});
it('matching wallets do not upload backups or change registration', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(wallet);
  const args = fixture();
  args.authData.user = { algorandAddress: 'new-algo', bscAddress: '0xNEW' };
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(wallet.publish).toHaveBeenCalledTimes(1);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
});

it('does not finish sign-in until the active receiving cache is published', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(wallet);
  wallet.publish.mockRejectedValueOnce(new Error('Keychain unavailable'));
  const args = fixture('apple');
  await expect(reconcileSignInWallet(args)).rejects.toThrow('Keychain unavailable');
  // The committed wallet is recovered again on retry; cache failure is not
  // permission to enter the app with the retired receiving address.
  expect(args.authData.user.bscAddress).toBe(wallet.bscAddress);
  expect(args.client.mutate).toHaveBeenCalledTimes(3);
});
it('matching Google wallet with an unfinished backup can reach backup setup', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(wallet);
  const args = fixture();
  args.authData.user = { algorandAddress: 'new-algo', bscAddress: '0xNEW' };
  (args.authData as any).requiresBackupCompletion = true;
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect((args.authData as any).requiresBackupCompletion).toBe(true);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(reportBackupStatus).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(wallet.persist).not.toHaveBeenCalled();
});
it.each(['unreadable', 'drive_access'] as const)('does not replace on %s backup', async code => {
  recover.mockResolvedValueOnce(candidate()).mockRejectedValueOnce(new WalletRecoveryError(code));
  const args = fixture();
  await expect(reconcileSignInWallet(args)).rejects.toThrow();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(args.authData.user.bscAddress).toBe('0xold');
});
it.each([null, 'local'] as const)('replaces a confirmed missing Drive backup with %s local material', async local => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(local ? candidate() : null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  (createMissingSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(wallet);
  const args = fixture();
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(createMissingSignInWalletCandidate).toHaveBeenCalledWith('subject', 'drive-token', expect.any(Array), expect.any(Function), 'session', expect.any(Object));
  expect(wallet.persist).toHaveBeenCalledTimes(1);
  expect(args.authData.user.bscAddress).toBe('0xnew');
});
it('does not commit a replacement when the new backup cannot be verified', async () => {
  recover.mockResolvedValueOnce(null).mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  (createMissingSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(new Error('Drive upload failed'));
  const args = fixture();
  await expect(reconcileSignInWallet(args)).rejects.toThrow('Drive upload failed');
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(args.authData.user.bscAddress).toBe('0xold');
});
it('reserves recovery IDs with fresh identity and the sign-in request token', async () => {
  recover.mockResolvedValueOnce(null).mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  const args = fixture();
  const original = args.client.mutate.getMockImplementation()!;
  args.client.mutate.mockImplementation(call => 'recoveryFileIds' in call.variables
    ? Promise.resolve({ data: { prepareWalletReconciliation: { success: true, recoveryFileIds: ['payload-id', 'manifest-id'] } } })
    : original(call));
  (createMissingSignInWalletCandidate as jest.Mock).mockImplementationOnce(async (_sub, _token, _accounts, reserve) => {
    expect(await reserve([])).toEqual(['payload-id', 'manifest-id']);
    return candidate();
  });
  expect(await reconcileSignInWallet(args)).toBe(true);
  const reservation = args.client.mutate.mock.calls.find(([call]) => 'recoveryFileIds' in call.variables)![0];
  expect(reservation.context).toEqual({ pinnedAuthToken: 'session', skipProactiveRefresh: true });
  expect(reservation.variables).toEqual({ firebaseIdToken: 'fresh-identity', recoveryFileIds: [] });
});
it('Keychain write failure prevents server commit', async () => {
  const wallet = candidate();
  wallet.persist.mockRejectedValueOnce(new Error('locked'));
  recover.mockResolvedValueOnce(wallet);
  const args = fixture('apple');
  await expect(reconcileSignInWallet(args)).rejects.toThrow('locked');
  expect(args.client.mutate).toHaveBeenCalledTimes(2);
});

it('does not overwrite key material when the previous session cannot be suspended', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(wallet);
  const args = fixture('apple');
  args.beforeWalletChange.mockRejectedValueOnce(new Error('Keychain locked'));
  await expect(reconcileSignInWallet(args)).rejects.toThrow('Keychain locked');
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(wallet.publish).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(2);
});
it('commit failure does not pretend funds migrated', async () => {
  const wallet = candidate();
  recover.mockResolvedValueOnce(wallet);
  const args = fixture('apple');
  const implementation = args.client.mutate.getMockImplementation()!;
  args.client.mutate.mockImplementation(call => 'wallets' in call.variables
    ? Promise.reject(new Error('network')) : implementation(call));
  await expect(reconcileSignInWallet(args)).rejects.toThrow('network');
  expect(args.authData.user.algorandAddress).toBe('old-algo');
  expect(wallet.publish).not.toHaveBeenCalled();
});
it('new users retain the existing signup path', async () => {
  const args = fixture(); args.authData.isNewUser = true;
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(recover).not.toHaveBeenCalled();
});

it('Apple leaves a proven-unused wallet for the sign-in path to replace', async () => {
  // protects=a keyless-flagged Algorand-only Apple account reaches the shared replacement; fails_when=reconciliation locks it out first; no_claim=the replacement itself
  recover.mockResolvedValueOnce(null);
  const args = fixture('apple');
  (args.authData as any).walletReenrollmentAllowed = true;
  (args.authData.user as any).bscAddress = null;
  expect(await reconcileSignInWallet(args)).toBe(false);
});

it('Apple with a missing V2 Keychain fails without Google or generation', async () => {
  recover.mockResolvedValueOnce(null);
  const args = fixture('apple');
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECOVERY-APPLE-KEYCHAIN');
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('restores a Drive wallet matching the server without changing registration', async () => {
  const wallet = candidate();
  const args = fixture();
  args.authData.user = { algorandAddress: 'new-algo', bscAddress: '0xnew' };
  recover.mockResolvedValueOnce(null).mockResolvedValueOnce(wallet);
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(wallet.persist).toHaveBeenCalledTimes(1);
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('genuinely absent V1 backup preserves the existing legacy recovery path', async () => {
  recover.mockResolvedValueOnce(null).mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  const args = fixture();
  args.authData.isKeylessMigrated = false;
  args.authData.user.bscAddress = null as any;
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('authorization rejection never changes Keychain', async () => {
  const wallet = candidate(); recover.mockResolvedValueOnce(wallet);
  const args = fixture('apple');
  args.client.mutate.mockReset().mockResolvedValueOnce({ data: { prepareWalletReconciliation: { success: false } } });
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-AUTH');
  expect(wallet.persist).not.toHaveBeenCalled();
});

it('acknowledges the recovered backup inside sign-in without routing to setup', async () => {
  const args = fixture('apple');
  (args.authData as any).requiresBackupCompletion = true;
  recover.mockResolvedValueOnce(candidate());
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(reportBackupStatus).toHaveBeenCalledWith('icloud', 'session');
  expect((args.authData as any).requiresBackupCompletion).toBe(false);
});

it('failed backup acknowledgement is retried even after registration committed', async () => {
  const args = fixture('apple');
  (args.authData as any).requiresBackupCompletion = true;
  recover.mockResolvedValue(candidate());
  (reportBackupStatus as jest.Mock).mockResolvedValueOnce(false);
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-BACKUP-REPORT');
  // The server already committed; matching local key retries only the report.
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.client.mutate).toHaveBeenCalledTimes(4);
});

it('Google retries a durable verified-backup receipt after a committed replacement', async () => {
  const args = fixture();
  (args.authData as any).requiresBackupCompletion = true;
  const wallet = candidate();
  recover.mockResolvedValue(wallet);
  (reportBackupStatus as jest.Mock).mockResolvedValueOnce(false);
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-BACKUP-REPORT');
  expect(wallet.clearPendingBackupReport).not.toHaveBeenCalled();
  wallet.hasPendingBackupReport.mockResolvedValueOnce(true);
  args.getGoogleDriveToken.mockClear();
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(4);
  expect(wallet.clearPendingBackupReport).toHaveBeenCalledTimes(1);
  expect((args.authData as any).requiresBackupCompletion).toBe(false);
});
