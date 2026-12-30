jest.mock('../secureDeterministicWallet', () => ({
  getSignInWalletCandidate: jest.fn(),
  createMissingSignInWalletCandidate: jest.fn(),
  recoverMasterSecretFromBlockStore: jest.fn(),
  clearReconciledLegacyWallets: jest.fn(),
  // Mirrors the real report-once rule, which is what keeps an inner
  // boundary and the outer one from filing the same lockout twice.
  reportTerminalRecoveryFailure: jest.fn(async (_e: any, _t: any, sink: any) => {
    if (sink?.reported) return;
    if (sink) sink.reported = true;
  }),
  reportBackupStatus: jest.fn(),
}));
import { recoverMasterSecretFromBlockStore, createMissingSignInWalletCandidate, getSignInWalletCandidate, clearReconciledLegacyWallets, reportBackupStatus } from '../secureDeterministicWallet';
import { reconcileSignInWallet, walletAccountChallenge } from '../signInWalletReconciliation';
import { WalletRecoveryError } from '../walletRecoveryErrors';

const key = (row: any) => `${row.accountType}:${row.accountIndex}:${row.businessId || ''}`;
function candidate() {
  const wallets = new Map([
    ['personal:0:', { algorandAddress: 'algo-primary', bscAddress: '0xprimary' }],
    ['personal:1:', { algorandAddress: 'algo-secondary', bscAddress: '0xsecondary' }],
    ['business:2:42', { algorandAddress: 'algo-business', bscAddress: '0xbusiness' }],
  ].map(([context, addresses]) => [context, {
    ...(addresses as object),
    sign: jest.fn((message: string) => `signature:${context}:${message}`),
    publish: jest.fn().mockResolvedValue(undefined),
  }])) as Map<string, any>;
  let pending = false;
  return {
    ...wallets.get('personal:0:'), wallets,
    forAccount: jest.fn((row: any) => wallets.get(key(row))),
    persist: jest.fn(async () => { pending = true; }),
    hasPendingBackupReport: jest.fn(async () => pending),
    clearPendingBackupReport: jest.fn(async () => { pending = false; }),
  };
}
type TestRegistration = {
  accountId: string; accountType: string; accountIndex: number; businessId: string | null;
  algorandAddress: string | null; bscAddress: string | null; isKeylessMigrated: boolean;
};
const inventory = (): TestRegistration[] => [
  { accountId: '1', accountType: 'personal', accountIndex: 0, businessId: null,
    algorandAddress: null, bscAddress: '0xprimary', isKeylessMigrated: true },
  { accountId: '2', accountType: 'personal', accountIndex: 1, businessId: null,
    algorandAddress: null, bscAddress: '0xsecondary', isKeylessMigrated: true },
  { accountId: '3', accountType: 'business', accountIndex: 2, businessId: '42',
    algorandAddress: 'old-business-algo', bscAddress: '0xoldbusiness', isKeylessMigrated: false },
];
function fixture(provider: 'google' | 'apple' = 'google') {
  const wallet = candidate();
  const state = { accounts: inventory(), loseCommitResponse: false,
    transformCompletion: (rows: any[]) => rows };
  const args = {
    provider, subject: 'subject', firebaseToken: 'identity',
    authData: { user: { algorandAddress: null, bscAddress: '0xprimary' },
      accessToken: 'session', isNewUser: false, isKeylessMigrated: true, requiresBackupCompletion: false },
    client: { mutate: jest.fn(), query: jest.fn() },
    beforeWalletChange: jest.fn().mockResolvedValue(undefined),
    getGoogleDriveToken: jest.fn().mockResolvedValue('drive'),
  };
  args.client.mutate.mockImplementation(async ({ variables }) => {
    if ('firebaseIdToken' in variables) {
      return { data: { prepareWalletReconciliation: { success: true, grant: 'grant', challenge: 'challenge',
        accounts: state.accounts.map(row => ({ ...row })) } } };
    }
    state.accounts = state.accounts.map(row => ({ ...row, algorandAddress: null,
      bscAddress: wallet.forAccount(row).bscAddress, isKeylessMigrated: true }));
    if (state.loseCommitResponse) throw new Error('Lost completion response');
    return { data: { completeWalletReconciliation: { success: true, bscAddress: wallet.bscAddress,
      accounts: state.transformCompletion(state.accounts.map(row => ({ ...row }))) } } };
  });
  (getSignInWalletCandidate as jest.Mock).mockResolvedValue(wallet);
  return { args, wallet, state };
}
beforeEach(() => {
  jest.resetAllMocks();
  (reportBackupStatus as jest.Mock).mockResolvedValue(true);
  (clearReconciledLegacyWallets as jest.Mock).mockResolvedValue(undefined);
});

it('detects a business-only mismatch even when primary and secondary personal already match', async () => {
  const { args, wallet } = fixture();
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.client.mutate).toHaveBeenCalledTimes(3);
  expect(args.getGoogleDriveToken).toHaveBeenCalledTimes(1);
  const proof = args.client.mutate.mock.calls[2][0].variables;
  expect(proof.wallets.map((row: any) => row.bscAddress)).toEqual(['0xprimary', '0xsecondary', '0xbusiness']);
  expect(proof.wallets[2].signature).toBe(`signature:business:2:42:${walletAccountChallenge('challenge', '3', '0xbusiness')}`);
  expect(wallet.wallets.get('business:2:42').publish).toHaveBeenCalledTimes(1);
  expect(wallet.wallets.get('personal:1:').publish).toHaveBeenCalledTimes(1);
  expect(wallet.publish.mock.invocationCallOrder[0]).toBeGreaterThan(wallet.wallets.get('business:2:42').publish.mock.invocationCallOrder[0]);
  expect(clearReconciledLegacyWallets).toHaveBeenCalledTimes(1);
});

it('keeps Apple sibling reconciliation inside Keychain with no Drive authorization', async () => {
  const { args } = fixture('apple');
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
});

it('does not treat a blank primary as a new user when a sibling has a conflicting wallet', async () => {
  const { args, state } = fixture();
  state.accounts[0].bscAddress = null as any;
  args.authData.user.bscAddress = null as any;
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.authData.user.bscAddress).toBe('0xprimary');
  expect(args.client.mutate.mock.calls[2][0].variables.wallets).toHaveLength(3);
});

it('registers a blank primary atomically even when every known sibling already matches', async () => {
  const { args, state } = fixture();
  state.accounts[0].bscAddress = null as any;
  args.authData.user.bscAddress = null as any;
  state.accounts[2].algorandAddress = null as any;
  state.accounts[2].bscAddress = '0xbusiness';
  state.accounts[2].isKeylessMigrated = true;
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(args.authData.user.bscAddress).toBe('0xprimary');
  expect(args.client.mutate.mock.calls[2][0].variables.wallets).toHaveLength(3);
});

it.each(['missing', 'wrong-address', 'wrong-context', 'still-algorand'])('rejects an incomplete commit response (%s) before publishing any account', async failure => {
  const { args, wallet, state } = fixture();
  state.transformCompletion = rows => {
    if (failure === 'missing') return rows.slice(0, 2);
    if (failure === 'wrong-address') rows[2].bscAddress = '0xother';
    if (failure === 'wrong-context') rows[2].accountIndex = 1;
    if (failure === 'still-algorand') rows[2].algorandAddress = 'old-business-algo';
    return rows;
  };
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-COMMIT');
  for (const context of wallet.wallets.values()) expect(context.publish).not.toHaveBeenCalled();
  expect(clearReconciledLegacyWallets).not.toHaveBeenCalled();
});

it('retries a lost commit response using current inventory and a matching backup receipt', async () => {
  const { args, wallet, state } = fixture();
  args.authData.requiresBackupCompletion = true;
  state.loseCommitResponse = true;
  await expect(reconcileSignInWallet(args)).rejects.toThrow('Lost completion response');
  expect(wallet.publish).not.toHaveBeenCalled();
  args.getGoogleDriveToken.mockClear();
  state.loseCommitResponse = false;
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(4);
  expect(args.authData.requiresBackupCompletion).toBe(false);
  expect(clearReconciledLegacyWallets).toHaveBeenCalledTimes(1);
  expect(wallet.persist).toHaveBeenCalledTimes(1);
});

it('publishes no stale legacy cleanup until every returned account is migrated', async () => {
  const { args, state } = fixture();
  state.accounts[2].algorandAddress = 'algo-business';
  state.accounts[2].bscAddress = '0xbusiness';
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(clearReconciledLegacyWallets).not.toHaveBeenCalled();
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
});

it('refreshes a stale login primary from the newer verified inventory on a lost-response retry', async () => {
  const { args, state } = fixture();
  state.accounts[0].bscAddress = '0xoldprimary';
  args.authData.user.bscAddress = '0xoldprimary';
  state.loseCommitResponse = true;
  await expect(reconcileSignInWallet(args)).rejects.toThrow('Lost completion response');
  state.loseCommitResponse = false;
  await reconcileSignInWallet(args);
  expect(args.authData.user.bscAddress).toBe('0xprimary');
});

it('checks every owned V1 anchor before Drive authorization and preserves matching legacy login', async () => {
  const { args, state } = fixture();
  (args.authData as any).walletReenrollmentAllowed = true;
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: `legacy-${row.accountId}`, isKeylessMigrated: false }));
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null);
  const getLegacyV1Address = jest.fn(async (row: any) => `legacy-${row.accountId}`);
  expect(await reconcileSignInWallet({ ...args, getLegacyV1Address })).toBe(false);
  expect(getLegacyV1Address).toHaveBeenCalledTimes(3);
  expect(getLegacyV1Address.mock.calls.map(([row]) => row.accountId)).toEqual(['1', '2', '3']);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(args.authData.user.algorandAddress).toBe('legacy-1');
  expect((args.authData as any).walletReenrollmentAllowed).toBe(false);
});

it('revokes primary-only reenrollment even when every owned wallet is empty', async () => {
  const { args, state } = fixture();
  (args.authData as any).walletReenrollmentAllowed = true;
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any, algorandAddress: null }));
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect((args.authData as any).walletReenrollmentAllowed).toBe(false);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
});

it('continues to canonical Drive recovery when one owned V1 account fails the anchor probe', async () => {
  const { args, state } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: `legacy-${row.accountId}`, isKeylessMigrated: false }));
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null);
  const getLegacyV1Address = jest.fn(async (row: any) => row.accountId === '3' ? 'wrong' : `legacy-${row.accountId}`);
  expect(await reconcileSignInWallet({ ...args, getLegacyV1Address })).toBe(true);
  expect(args.getGoogleDriveToken).toHaveBeenCalledTimes(1);
});

it('allows matching V1 login with an unregistered unmigrated sibling without Drive', async () => {
  const { args, state } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: row.accountId === '1' ? 'legacy-primary' : null, isKeylessMigrated: false }));
  (args.authData as any).walletReenrollmentAllowed = true;
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null);
  const getLegacyV1Address = jest.fn(async () => 'legacy-primary');
  expect(await reconcileSignInWallet({ ...args, getLegacyV1Address })).toBe(false);
  expect(getLegacyV1Address).toHaveBeenCalledTimes(1);
  expect(getLegacyV1Address).toHaveBeenCalledWith(expect.objectContaining({ accountId: '1' }));
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  expect((args.authData as any).walletReenrollmentAllowed).toBe(false);
});

it('does not treat an empty migrated sibling as an unregistered V1 context', async () => {
  const { args, state } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: row.accountId === '1' ? 'legacy-primary' : null,
    isKeylessMigrated: row.accountId === '3' }));
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null);
  const getLegacyV1Address = jest.fn(async () => 'legacy-primary');
  expect(await reconcileSignInWallet({ ...args, getLegacyV1Address })).toBe(true);
  expect(getLegacyV1Address).not.toHaveBeenCalled();
  expect(args.getGoogleDriveToken).toHaveBeenCalledTimes(1);
});

it('does not use the V1 shortcut for corrupt local V2 storage', async () => {
  const { args, state } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: `legacy-${row.accountId}`, isKeylessMigrated: false }));
  (getSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(Object.assign(new Error('corrupt'), { name: 'CorruptMasterSecretError' }));
  const getLegacyV1Address = jest.fn();
  expect(await reconcileSignInWallet({ ...args, getLegacyV1Address })).toBe(true);
  expect(getLegacyV1Address).not.toHaveBeenCalled();
  expect(args.getGoogleDriveToken).toHaveBeenCalledTimes(1);
});

it('does not fall back to V1 or commit when missing-backup provisioning fails', async () => {
  const { args, state, wallet } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, bscAddress: null as any,
    algorandAddress: `legacy-${row.accountId}`, isKeylessMigrated: false }));
  (getSignInWalletCandidate as jest.Mock)
    .mockRejectedValueOnce(Object.assign(new Error('corrupt'), { name: 'CorruptMasterSecretError' }))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  const getLegacyV1Address = jest.fn();
  (createMissingSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(new Error('upload failed'));
  await expect(reconcileSignInWallet({ ...args, getLegacyV1Address })).rejects.toThrow('upload failed');
  expect(createMissingSignInWalletCandidate).toHaveBeenCalled();
  expect(getLegacyV1Address).not.toHaveBeenCalled();
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('replaces all owned registrations after provisioning a missing Google backup', async () => {
  const { args, wallet, state } = fixture();
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  (createMissingSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(wallet);
  expect(await reconcileSignInWallet(args)).toBe(true);
  expect(state.accounts.every(row => row.bscAddress === wallet.forAccount(row).bscAddress && !row.algorandAddress)).toBe(true);
  expect(args.client.mutate.mock.calls[2][0].variables.wallets).toHaveLength(3);
  expect(wallet.persist).toHaveBeenCalledTimes(1);
});

it('restores matching legacy-format backup only after canonical absence without reconciling', async () => {
  const { args, state, wallet } = fixture();
  state.accounts = state.accounts.map(row => ({ ...row, algorandAddress: null,
    bscAddress: wallet.forAccount(row).bscAddress, isKeylessMigrated: true }));
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing')).mockResolvedValueOnce(wallet);
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(getSignInWalletCandidate).toHaveBeenLastCalledWith('subject', 'drive', {
    legacyRegistrations: state.accounts, reportAuthToken: 'session',
    evidenceSink: expect.any(Object),
  });
  expect(wallet.persist).toHaveBeenCalledTimes(1);
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('never reconciles a mismatching legacy-format backup', async () => {
  const { args, wallet } = fixture();
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing')).mockRejectedValueOnce(new WalletRecoveryError('mismatch'));
  await expect(reconcileSignInWallet(args)).rejects.toMatchObject({ code: 'mismatch' });
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

const smartAccount = (): TestRegistration => ({
  accountId: '9', accountType: 'smart', accountIndex: 0, businessId: null,
  algorandAddress: null, bscAddress: '0xcontract', isKeylessMigrated: false });

it('signs in past an account type this build does not know', async () => {
  const { args, wallet, state } = fixture();
  Object.assign(state.accounts[2], { algorandAddress: null, bscAddress: '0xbusiness', isKeylessMigrated: true });
  state.accounts.push(smartAccount());
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
  expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
  // Nothing is derived, matched or published for the unknown row.
  expect(wallet.forAccount.mock.calls.every(([row]: any[]) => row.accountType !== 'smart')).toBe(true);
  expect(wallet.publish).toHaveBeenCalledTimes(1);
  expect(args.authData.user.bscAddress).toBe('0xprimary');
});

it('revokes primary-only reenrollment when the only sibling is of an unknown type', async () => {
  const { args, state } = fixture();
  state.accounts = [state.accounts[0], smartAccount()];
  (args.authData as any).walletReenrollmentAllowed = true;
  expect(await reconcileSignInWallet(args)).toBe(false);
  expect((args.authData as any).walletReenrollmentAllowed).toBe(false);
});

it('never replaces wallets while an account type is unknown to this build', async () => {
  const { args, wallet, state } = fixture();
  state.accounts.push(smartAccount());
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-UPDATE');
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(args.client.mutate.mock.calls.every(
    ([call]: any[]) => 'firebaseIdToken' in call.variables)).toBe(true);
});

it.each([
  ['a missing type', { accountType: undefined }],
  ['an empty type', { accountType: '' }],
  ['a non-text type', { accountType: 7 }],
  ['a null row', null],
])('still refuses an inventory with %s', async (_name, patch) => {
  const { args, state } = fixture();
  state.accounts.push(patch === null ? null as any : { ...smartAccount(), ...patch } as any);
  args.client.mutate.mockImplementation(async () => ({ data: { prepareWalletReconciliation: {
    success: true, grant: 'grant', challenge: 'challenge', accounts: state.accounts } } }));
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-ACCOUNTS');
});

it('still requires personal/0 among the accounts this build knows', async () => {
  const { args, state } = fixture();
  state.accounts = [smartAccount()];
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-ACCOUNTS');
});

it('provisions no new Google backup while an account type is unknown to this build', async () => {
  const { args, wallet, state } = fixture();
  state.accounts.push(smartAccount());
  (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new WalletRecoveryError('missing'))
    .mockRejectedValueOnce(new WalletRecoveryError('missing'));
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-UPDATE');
  expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
  expect(wallet.persist).not.toHaveBeenCalled();
  expect(args.beforeWalletChange).not.toHaveBeenCalled();
  expect(args.client.mutate).toHaveBeenCalledTimes(1);
});

it('does not hand a blank inventory to wallet generation while a type is unknown', async () => {
  const { args, state } = fixture();
  state.accounts = [{ ...state.accounts[0], bscAddress: null }, smartAccount()];
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-UPDATE');
});

it('names the update, not a retry, when the grant is also withheld', async () => {
  const { args, state } = fixture();
  state.accounts.push(smartAccount());
  args.client.mutate.mockImplementation(async () => ({ data: { prepareWalletReconciliation: {
    success: true, accounts: state.accounts.map(row => ({ ...row })) } } }));
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-UPDATE');
});

it('does not let a blank primary generate a wallet beside a V1 sibling while a type is unknown', async () => {
  const { args, state } = fixture('apple');
  state.accounts = [
    { ...state.accounts[0], bscAddress: null, isKeylessMigrated: false },
    { ...state.accounts[1], bscAddress: null, algorandAddress: 'legacy-sibling', isKeylessMigrated: false },
    smartAccount(),
  ];
  (getSignInWalletCandidate as jest.Mock).mockResolvedValue(null);
  await expect(reconcileSignInWallet(args)).rejects.toThrow('RECONCILE-UPDATE');
  // The same inventory without the unknown row still signs in as before.
  state.accounts.pop();
  expect(await reconcileSignInWallet(args)).toBe(false);
});

describe('a secret an older Android version left in Block Store', () => {
  // f38e5c795 moved the secret to the Keystore and copied nothing. Without
  // this lookup a person with no Drive backup was given a NEW wallet.
  const setup = () => {
    const f = fixture();
    f.state.accounts = [{ ...f.state.accounts[0], algorandAddress: 'algo-primary', bscAddress: null }];
    (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(null);
    f.args.client.query.mockImplementation(async () => ({ data: { myWalletAnchors: {
      algorandAddress: f.state.accounts[0].algorandAddress, bscAddress: f.state.accounts[0].bscAddress } } }));
    return f;
  };

  it('signs in with it before Drive is asked, checked against the server\'s personal account', async () => {
    const { args } = setup();
    args.client.query.mockResolvedValue({ data: { myWalletAnchors: { algorandAddress: 'algo-primary', bscAddress: null } } });
    (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) =>
      ((await anchors()).algorandAddress === 'algo-primary' && (await anchors()) ? new Uint8Array(32) : null));
    expect(await reconcileSignInWallet(args)).toBe(false);
    // From the server each time, as the person signing in.
    expect(args.client.query).toHaveBeenCalledTimes(2);
    expect(args.client.query).toHaveBeenLastCalledWith(expect.objectContaining({
      fetchPolicy: 'network-only',
      context: expect.objectContaining({ pinnedAuthToken: args.authData.accessToken, queryDeduplication: false }),
    }));
    expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
    expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
    expect(args.beforeWalletChange).not.toHaveBeenCalled();
    expect(args.authData.user.algorandAddress).toBe('algo-primary');
  });

  it('keeps it when it is the wallet another phone registered during the sign-in', async () => {
    const { args, wallet, state } = setup();
    state.accounts[0].algorandAddress = 'algo-older';
    (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
      // After the list was read, before the phone was.
      state.accounts = [{ ...state.accounts[0], algorandAddress: 'algo-primary' }];
      return (await anchors()).algorandAddress === 'algo-primary' ? new Uint8Array(32) : null;
    });
    expect(await reconcileSignInWallet(args)).toBe(false);
    expect(args.getGoogleDriveToken).not.toHaveBeenCalled();
    expect(wallet.persist).not.toHaveBeenCalled();
    expect(args.authData.user.algorandAddress).toBe('algo-primary');
  });

  it.each(['missing', 'another wallet'])(
    'replaces nothing when the phone\'s was refused by a registration that has changed since (Drive: %s)', async drive => {
      const { args, wallet, state } = setup();
      (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
        const refusedBy = (await anchors()).algorandAddress;
        state.accounts = [{ ...state.accounts[0], isKeylessMigrated: true, algorandAddress: 'algo-on-phone' }];
        return refusedBy === 'algo-on-phone' ? new Uint8Array(32) : null;
      });
      if (drive === 'missing') (getSignInWalletCandidate as jest.Mock).mockRejectedValue(new WalletRecoveryError('missing'));
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
      expect(args.beforeWalletChange).not.toHaveBeenCalled();
      expect(wallet.persist).not.toHaveBeenCalled();
    });

  it('does not let the phone\'s wallet replace the one registered right after it was recovered', async () => {
    const { args, wallet, state } = setup();
    (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
      await anchors();
      state.accounts = [{ ...state.accounts[0], algorandAddress: 'algo-newer' }];
      return new Uint8Array(32);
    });
    (getSignInWalletCandidate as jest.Mock).mockResolvedValueOnce(wallet) // now on the phone
      .mockRejectedValue(new WalletRecoveryError('missing')); // and Drive is empty
    await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
    expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
    expect(args.beforeWalletChange).not.toHaveBeenCalled();
  });

  it('says the registration changed when that is why the phone\'s wallet was not kept', async () => {
    const { args, state } = setup();
    (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
      await anchors();
      state.accounts = [{ ...state.accounts[0], algorandAddress: 'algo-newer', isKeylessMigrated: true }];
      await anchors(); // right before the key
      throw new WalletRecoveryError('unreadable');
    });
    (getSignInWalletCandidate as jest.Mock).mockRejectedValue(new WalletRecoveryError('missing'));
    await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
    expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
    expect(args.beforeWalletChange).not.toHaveBeenCalled();
  });

  it('still signs in beside an account type this build does not know', async () => {
    const { args, state } = setup();
    (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
      await anchors();
      return new Uint8Array(32);
    });
    state.accounts.push({ ...state.accounts[0], accountId: 'later', accountType: 'later' as any });
    expect(await reconcileSignInWallet(args)).toBe(false);
    expect(args.authData.user.algorandAddress).toBe('algo-primary');
  });

  it('goes on to Drive when there is none', async () => {
    const { args } = setup();
    (recoverMasterSecretFromBlockStore as jest.Mock).mockResolvedValue(null);
    await reconcileSignInWallet(args);
    expect(args.getGoogleDriveToken).toHaveBeenCalledTimes(1);
  });

  describe('when Block Store could not be read', () => {
    const unknown = (migrated = true) => {
      const f = setup();
      f.state.accounts[0].isKeylessMigrated = migrated;
      (recoverMasterSecretFromBlockStore as jest.Mock).mockRejectedValue(new WalletRecoveryError('unreadable'));
      return f;
    };

    it('still signs in with the registered wallet from Drive', async () => {
      const { args, wallet } = unknown();
      expect(await reconcileSignInWallet(args)).toBe(false);
      expect(wallet.persist).toHaveBeenCalledTimes(1);
    });

    it('says the phone could not keep the wallet when that is what failed', async () => {
      const { args } = unknown();
      const { RecoveredKeyNotSavedError } = require('../walletRecoveryErrors');
      (recoverMasterSecretFromBlockStore as jest.Mock).mockRejectedValue(new RecoveredKeyNotSavedError());
      (getSignInWalletCandidate as jest.Mock).mockRejectedValue(new WalletRecoveryError('missing'));
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-KEYSTORE-SAVE/);
      expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
    });

    it.each(['fails', 'finds none'])('blames the phone when reading the wallet just saved %s', async how => {
      const { args } = unknown();
      (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
        await anchors();
        return new Uint8Array(32);
      });
      const read = (getSignInWalletCandidate as jest.Mock).mockReset().mockResolvedValueOnce(null);
      if (how === 'fails') read.mockRejectedValueOnce(new Error('keystore')); else read.mockResolvedValueOnce(null);
      read.mockRejectedValue(new WalletRecoveryError('missing'));
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-KEYSTORE-SAVE/);
      expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
      expect(args.beforeWalletChange).not.toHaveBeenCalled();
    });

    it.each(['first', 'last'])('blames the connection when it is the %s question about the registration that failed', async which => {
      const { args } = unknown();
      (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
        if (which === 'last') await anchors();
        (args.client.query as jest.Mock).mockRejectedValueOnce(new Error('Network request failed'));
        await anchors().catch(() => { throw new WalletRecoveryError('unreadable'); });
      });
      (getSignInWalletCandidate as jest.Mock).mockRejectedValue(new WalletRecoveryError('missing'));
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/conexión.*RECOVERY-REGISTRATION-READ/);
      expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
      expect(args.beforeWalletChange).not.toHaveBeenCalled();
    });

    it.each([true, false])('gives no new wallet when Drive has none (migrated: %s)', async migrated => {
      const { args } = unknown(migrated);
      (getSignInWalletCandidate as jest.Mock).mockRejectedValue(new WalletRecoveryError('missing'));
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-BLOCKSTORE-READ/);
      expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
      expect(args.beforeWalletChange).not.toHaveBeenCalled();
    });

    it.each(['missing', 'unreadable', 'mismatch'] as const)(
      'takes the registered wallet from a backup Drive never listed (older one: %s)', async older => {
        const { args, wallet } = unknown();
        (getSignInWalletCandidate as jest.Mock).mockReset().mockResolvedValueOnce(null)
          .mockRejectedValueOnce(new WalletRecoveryError('missing'))
          .mockRejectedValueOnce(new WalletRecoveryError(older))
          .mockResolvedValueOnce(wallet);
        expect(await reconcileSignInWallet(args)).toBe(false);
        expect(getSignInWalletCandidate).toHaveBeenLastCalledWith(expect.anything(), 'drive',
          expect.objectContaining({ searchUnlisted: true, anchors: expect.any(Array) }));
        // Asked once more before the key, as for any copy taken here.
        expect(wallet.persist).toHaveBeenCalledWith({ confirmRegistered: expect.any(Function) });
        expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
      });

    it.each([
      ['missing', { message: expect.stringMatching(/RECOVERY-BLOCKSTORE-READ/) }], ['drive_access', { code: 'drive_access' }],
      ['mismatch', { code: 'mismatch' }], ['unreadable', { code: 'unreadable' }],
    ] as const)(
      'gives no new wallet when that search ends in %s', async (code, said) => {
        const { args } = unknown();
        (getSignInWalletCandidate as jest.Mock).mockReset().mockResolvedValueOnce(null)
          .mockRejectedValueOnce(new WalletRecoveryError('missing')).mockRejectedValueOnce(new WalletRecoveryError('missing'))
          .mockRejectedValueOnce(new WalletRecoveryError(code));
        await expect(reconcileSignInWallet(args)).rejects.toMatchObject(said);
        expect(createMissingSignInWalletCandidate).not.toHaveBeenCalled();
        expect(args.beforeWalletChange).not.toHaveBeenCalled();
      });

    it('refuses the Drive copy of a wallet another phone replaced meanwhile', async () => {
      const { args, wallet, state } = unknown();
      (recoverMasterSecretFromBlockStore as jest.Mock).mockImplementation(async (_sub, anchors) => {
        await anchors();
        state.accounts = [{ ...state.accounts[0], algorandAddress: 'algo-newer' }];
        throw new WalletRecoveryError('unreadable');
      });
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(wallet.persist).not.toHaveBeenCalled();
    });

    it('refuses a Drive copy replaced while Drive was being read', async () => {
      const { args, wallet, state } = unknown(); // the phone never got to ask
      (getSignInWalletCandidate as jest.Mock).mockReset().mockResolvedValueOnce(null)
        .mockImplementationOnce(async () => {
          await new Promise<void>(resolve => setImmediate(() => resolve())); // reading
          state.accounts = [{ ...state.accounts[0], algorandAddress: 'algo-newer' }];
          return wallet;
        });
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(wallet.persist).not.toHaveBeenCalled();
    });

    it.each(['personal', 'business'])('refuses a Drive copy replaced while it was being saved (%s)', async which => {
      const { args, wallet, state } = unknown();
      state.accounts.push({ ...inventory()[2], algorandAddress: null, bscAddress: '0xbusiness', isKeylessMigrated: true });
      (wallet.persist as jest.Mock).mockImplementation(async (options: any) => {
        expect(await options.confirmRegistered()).toBe(true);
        state.accounts = state.accounts.map(row => (row.accountType !== which ? row
          : which === 'personal' ? { ...row, algorandAddress: 'algo-newer' } : { ...row, bscAddress: '0xnewer' }));
        return options.confirmRegistered();
      });
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(reportBackupStatus).not.toHaveBeenCalled();
      expect(wallet.publish).not.toHaveBeenCalled();
    });

    it('does not register another wallet found in Drive', async () => {
      const { args, wallet, state } = unknown();
      state.accounts[0].algorandAddress = 'algo-registered';
      await expect(reconcileSignInWallet(args)).rejects.toThrow(/RECOVERY-BLOCKSTORE-READ/);
      expect(wallet.persist).not.toHaveBeenCalled();
      expect(args.beforeWalletChange).not.toHaveBeenCalled();
    });

    it('is never the reason an Apple sign-in gives, where there is none', async () => {
      const f = fixture('apple');
      f.state.accounts = [{ ...f.state.accounts[0], algorandAddress: 'algo-primary', bscAddress: null }];
      (getSignInWalletCandidate as jest.Mock).mockResolvedValue(null);
      (recoverMasterSecretFromBlockStore as jest.Mock).mockResolvedValue(null); // all it answers on iOS
      await expect(reconcileSignInWallet(f.args)).rejects.toThrow(/RECOVERY-APPLE-KEYCHAIN/);
    });
  });

  it('is not looked for when the Keystore has a wallet or a corrupt one', async () => {
    await reconcileSignInWallet(fixture().args);
    const { args } = fixture();
    (getSignInWalletCandidate as jest.Mock).mockRejectedValueOnce(
      Object.assign(new Error('corrupt'), { name: 'CorruptMasterSecretError' }));
    await reconcileSignInWallet(args);
    expect(recoverMasterSecretFromBlockStore).not.toHaveBeenCalled();
  });
});
