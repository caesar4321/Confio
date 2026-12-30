/**
 * Regression tests for the stranded-legacy-wallet migration loop.
 *
 * Incident (user 1120, 2026-09-10): the account self-healed to V2 in Dec 2025,
 * but its V1 wallet kept zero-balance opt-ins. checkNeedsMigration counted
 * those as "must migrate", PrepareAtomicMigration refused (it only sweeps the
 * registered, unmigrated V1), and a full-screen modal showed "Actualización
 * Fallida" forever. On a cold start it failed even earlier: no in-memory Drive
 * token.
 */
const mockAccountInformation = jest.fn();
const mockQuery = jest.fn();
// The personal anchors, unless a test answers that query itself.
const mockAnchors = jest.fn();
const mockAddressKept = jest.fn();

jest.mock('algosdk', () => ({
  __esModule: true,
  default: {
    Algodv2: jest.fn().mockImplementation(() => ({
      accountInformation: (address: string) => ({ do: () => mockAccountInformation(address) }),
    })),
  },
}));

jest.mock('../../apollo/client', () => ({
  apolloClient: {
    query: async (options: any) => {
      const answer = await mockQuery(options);
      return options.query.q === 'anchors' && !answer?.data?.myWalletAnchors
        ? { data: { myWalletAnchors: mockAnchors(answer) } } : answer;
    },
    mutate: jest.fn().mockResolvedValue({ data: { markWalletMigrated: { success: true } } }),
  },
}));

jest.mock('../../apollo/mutations', () => ({ SUBMIT_SPONSORED_GROUP: {} }));
jest.mock('../../apollo/queries', () => ({ GET_MY_MIGRATION_STATUS: { q: 'status' }, GET_MY_WALLET_ANCHORS: { q: 'anchors' } }));

jest.mock('../oauthStorageService', () => ({
  oauthStorage: { getOAuthSubject: jest.fn() },
}));

jest.mock('../secureDeterministicWallet', () => ({
  secureDeterministicWallet: {
    restoreLegacyV1Wallet: jest.fn().mockResolvedValue({ address: 'V1ADDR', privSeedHex: '00'.repeat(32) }),
  },
  getOrCreateMasterSecret: jest.fn().mockResolvedValue(new Uint8Array(32)),
  recoverMasterSecretFromBlockStore: jest.fn().mockResolvedValue(null),
  deriveWalletV2: jest.fn().mockReturnValue({ address: 'V2ADDR', privSeedHex: '11'.repeat(32) }),
  deriveV2AddressPure: jest.fn().mockReturnValue('V2ADDR'),
  deriveV2KeyMaterial: jest.fn(() => ({ address: 'V2ADDR', seed32: new Uint8Array(32) })),
  retrieveClientSecret: jest.fn(),
  storeClientSecret: jest.fn(),
}));

jest.mock('../authService', () => ({
  __esModule: true,
  default: {
    getCachedDriveAccessToken: jest.fn().mockReturnValue(null),
    // As the real one: asked right before the address is kept.
    forceUpdateLocalAlgorandAddress: jest.fn(async (address: string, _account: any, stillWanted?: () => Promise<boolean>) => {
      if (stillWanted && !await stillWanted()) return false;
      mockAddressKept(address);
      return true;
    }),
    sessionTokenFor: jest.fn().mockResolvedValue('token-of-sub'),
  },
  registerAlgorandAddressChecked: jest.fn().mockResolvedValue({ success: true }),
  redactAddress: (address: string) => address,
}));

jest.mock('../../config/env', () => ({
  API_URL: 'https://confio.lat/graphql',
  CONFIO_ASSET_ID: '3351104258',
  CUSD_ASSET_ID: '3198259450',
  USDC_ASSET_ID: '31566704',
  GOOGLE_CLIENT_IDS: { production: { web: 'web' }, development: { web: 'web-dev' } },
}));

const mockNoteRestored = jest.fn();
jest.mock('../../setup/modalTurns', () => ({ noteWalletRestored: () => mockNoteRestored() }));

import { migrationService, DriveAuthorizationRequiredError } from '../migrationService';

const ISS = 'https://accounts.google.com';
const check = () => migrationService.checkNeedsMigration(ISS, 'sub', 'web', 'google', 0);

// The shape of user 1120's V1 on mainnet: sponsor MBR only, empty opt-ins.
const strandedV1 = {
  amount: BigInt(300000),
  minBalance: BigInt(300000),
  assets: [
    { assetId: BigInt(3198259450), amount: BigInt(0) },
    { assetId: BigInt(3198568509), amount: BigInt(0) },
  ],
};

// The shape of user 2501's V1: real USDC left behind.
const fundedV1 = {
  ...strandedV1,
  assets: [{ assetId: BigInt(31566704), amount: BigInt(12218160) }],
};

// What algod answers for an address it has never seen.
const neverFunded = { amount: BigInt(0), minBalance: BigInt(100000), assets: [] };
const registered = (algorandAddress: string | null, isKeylessMigrated: boolean) => ({
  data: { userAccounts: [{ accountType: 'PERSONAL', accountIndex: 0, algorandAddress, isKeylessMigrated }] },
});

// An identical request still on its way would answer with what was registered
// when it was sent, not now.
afterEach(() => {
  const statusReads = mockQuery.mock.calls.map(([options]) => options).filter(options => options?.query?.q === 'status');
  statusReads.forEach(options => expect(options.context).toEqual({ queryDeduplication: false }));
});

beforeEach(() => {
  mockAccountInformation.mockReset();
  mockQuery.mockReset();
  mockAnchors.mockReset().mockImplementation((status: any) => ({
    // The server's answer follows what it was told.
    algorandAddress: require('../authService').registerAlgorandAddressChecked.mock.calls.length ? 'V2ADDR'
      : status?.data?.userAccounts?.find((row: any) => row.accountType === 'PERSONAL')?.algorandAddress ?? null,
    bscAddress: null,
  }));
  require('../authService').registerAlgorandAddressChecked.mockClear();
});

describe('a BSC-only account is never enrolled onto Algorand', () => {
  // 2026-10-29: a signup minutes old, registered on BSC with no Algorand
  // address, reached the self-heal branch. Its empty legacy V1 derivation
  // looked like a "zombie" to repair, so the app registered a V2 ALGORAND
  // address for it and marked it migrated. Algorand is deprecated: with no
  // legacy registration there is nothing to heal and nobody to enrol.
  const { registerAlgorandAddressChecked } = require('../authService');
  // No opt-ins and nothing to sweep: the only shape that reaches self-heal.
  const emptyV1 = { amount: BigInt(0), minBalance: BigInt(0), assets: [] };

  it('registers nothing when the server has no Algorand address for the account', async () => {
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue(registered(null, true));

    const state = await check();

    expect(state.needsMigration).toBe(false);
    expect(state.v2Address).toBeUndefined();
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
  });

  it.each([
    ['another key\'s', () => '0x' + 'cd'.repeat(20), { needsMigration: false, statusUnknown: true, walletMismatch: true }],
    ['this key\'s own', (own: string) => own.toLowerCase(), { needsMigration: false }],
  ])('tells a BSC-only registration that is %s', async (_name, bsc, expected) => {
    const { deriveEvmKeyFromMasterSecret } = require('../evmWallet');
    const own = deriveEvmKeyFromMasterSecret(new Uint8Array(32), { accountType: 'personal', accountIndex: 0 }).address;
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue(registered(null, true));
    mockAnchors.mockReturnValue({ algorandAddress: null, bscAddress: bsc(own) });
    expect(await check()).toEqual(expected);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
  });

  it('does not guess when the account row cannot be read', async () => {
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue({ data: { userAccounts: [] } });

    const state = await check();

    expect(state.statusUnknown).toBe(true);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
  });

  it('still heals a real legacy account whose V1 is empty', async () => {
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', true));

    const state = await check();

    expect(state.needsMigration).toBe(false);
    expect(registerAlgorandAddressChecked).toHaveBeenCalledWith('V2ADDR', expect.objectContaining({ pinnedAuthToken: 'token-of-sub' }));
    const { apolloClient } = require('../../apollo/client');
    expect(apolloClient.mutate).toHaveBeenLastCalledWith(expect.objectContaining({
      context: { pinnedAuthToken: 'token-of-sub', skipProactiveRefresh: true },
    }));
    // The server just changed: the balances are loaded again whatever is stored.
    expect(require('../authService').default.forceUpdateLocalAlgorandAddress)
      .toHaveBeenLastCalledWith('V2ADDR', { type: 'personal', index: 0 }, expect.any(Function), false);
  });

  it('writes nothing when someone else signed in during the chain check', async () => {
    const { default: auth } = require('../authService');
    const { apolloClient } = require('../../apollo/client');
    apolloClient.mutate.mockClear();
    auth.forceUpdateLocalAlgorandAddress.mockClear();
    mockAddressKept.mockClear();
    mockAccountInformation.mockResolvedValue(emptyV1);
    // Addresses that would be healed: only the session stops it.
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    auth.sessionTokenFor.mockResolvedValueOnce(null);

    expect((await check()).statusUnknown).toBe(true);
    expect(auth.sessionTokenFor).toHaveBeenCalledWith('sub');
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).not.toHaveBeenCalled();
    expect(mockAddressKept).not.toHaveBeenCalled();
  });

  it.each([
    ['another phone replaced it', () => mockAnchors.mockReturnValueOnce({ algorandAddress: 'V2ADDR', bscAddress: null })
      .mockReturnValue({ algorandAddress: 'NEWER', bscAddress: null })],
    ['the session changed', () => {
      const { default: auth } = require('../authService');
      auth.sessionMark = 1;
      mockAnchors.mockReturnValueOnce({ algorandAddress: 'V2ADDR', bscAddress: null })
        .mockImplementation(() => { auth.sessionMark = 2; return { algorandAddress: 'V2ADDR', bscAddress: null }; });
    }],
  ])('does not show an address the server already had once %s', async (_name, arrange) => {
    const { default: auth } = require('../authService');
    auth.forceUpdateLocalAlgorandAddress.mockClear();
    mockAddressKept.mockClear();
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    arrange();
    expect((await check()).statusUnknown).toBe(true);
    expect(mockAddressKept).not.toHaveBeenCalled();
  });

  it('does not keep the address on the phone for a person who signed in during the writes', async () => {
    const { default: auth } = require('../authService');
    auth.forceUpdateLocalAlgorandAddress.mockClear();
    mockAddressKept.mockClear();
    mockAccountInformation.mockResolvedValue(emptyV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', true));
    auth.sessionTokenFor.mockResolvedValueOnce('token-of-sub').mockResolvedValueOnce(null);
    await check();
    expect(registerAlgorandAddressChecked).toHaveBeenCalled();
    expect(mockAddressKept).not.toHaveBeenCalled();
  });
});

describe('checkNeedsMigration only asks for sweeps the server will sponsor', () => {
  it('does not ask to migrate an empty V1 once the account is registered elsewhere', async () => {
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));

    const state = await check();

    expect(state.needsMigration).toBe(false);
    expect(state.statusUnknown).toBeUndefined();
  });

  it('does not trap a migrated account whose old V1 still holds funds', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));

    const state = await check();

    expect(state.needsMigration).toBe(false);
    expect(state.statusUnknown).toBeUndefined();
  });

  it.each([
    ['is another key\'s', () => '0x' + 'cd'.repeat(20), { needsMigration: false, statusUnknown: true, walletMismatch: true }],
    ['is this key\'s own', (own: string) => own.toLowerCase(), { needsMigration: false, v1Address: 'V1ADDR', v1Balance: 300000 }],
  ])('compares the BSC address also with leftovers the server will not sweep: it %s', async (_name, bsc, expected) => {
    const { deriveEvmKeyFromMasterSecret } = require('../evmWallet');
    const own = deriveEvmKeyFromMasterSecret(new Uint8Array(32), { accountType: 'personal', accountIndex: 0 }).address;
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    mockAnchors.mockReturnValue({ algorandAddress: 'V2ADDR', bscAddress: bsc(own) });
    expect(await check()).toEqual(expected);
  });

  it('does not ask to sweep a registered V1 the server already marked migrated', async () => {
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', true));

    const state = await check();

    expect(state.needsMigration).toBe(false);
  });

  it('still migrates the registered, unmigrated V1 even when its opt-ins are empty', async () => {
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', false));

    const state = await check();

    expect(state.needsMigration).toBe(true);
  });

  it('still migrates a registered, unmigrated V1 that holds funds', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', false));

    const state = await check();

    expect(state.needsMigration).toBe(true);
  });

  it('reports unknown when another row, possibly one the user only works for, registers this V1', async () => {
    // userAccounts carries no ownership and includes employee views of other
    // owners' businesses, while the server sweeps only rows the caller owns.
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockResolvedValue({ data: { userAccounts: [
      { accountType: 'PERSONAL', accountIndex: 0, algorandAddress: 'V2ADDR', isKeylessMigrated: true },
      { accountType: 'BUSINESS', accountIndex: 0, algorandAddress: 'V1ADDR', isKeylessMigrated: false, business: { id: 'other' } },
    ] } });

    const state = await check();

    expect(state).toEqual({ needsMigration: false, statusUnknown: true });
  });

  it('applies the same rule to a business context', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    const rows = (algorandAddress: string, isKeylessMigrated: boolean) => ({ data: { userAccounts: [
      { accountType: 'PERSONAL', accountIndex: 0, algorandAddress: 'P2ADDR', isKeylessMigrated: true },
      { accountType: 'BUSINESS', accountIndex: 0, algorandAddress, isKeylessMigrated, business: { id: 'biz1' } },
    ] } });
    const checkBusiness = () => migrationService.checkNeedsMigration(ISS, 'sub', 'web', 'google', 0, 'biz1');

    mockQuery.mockResolvedValue(rows('V1ADDR', false));
    expect((await checkBusiness()).needsMigration).toBe(true);

    mockQuery.mockResolvedValue(rows('B2ADDR', true));
    const cleared = await checkBusiness();
    expect(cleared.needsMigration).toBe(false);
    expect(cleared.statusUnknown).toBeUndefined();
  });

  it('reports unknown, not "nothing to migrate", when the registration lookup fails', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockRejectedValue(new Error('network down'));

    const state = await check();

    expect(state).toEqual({ needsMigration: false, statusUnknown: true });
  });
});

describe('checkNeedsMigration with an unusable account list', () => {
  it('reports unknown when the server returns no matching account (e.g. an anonymous request)', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockResolvedValue({ data: { userAccounts: [] } });

    const state = await check();

    expect(state).toEqual({ needsMigration: false, statusUnknown: true });
  });
});

describe('performMigration without a Drive token', () => {
  it('raises a typed error the modal can turn into a reconnect prompt', async () => {
    await expect(
      migrationService.performMigration(ISS, 'sub', 'web', 'google', 0),
    ).rejects.toBeInstanceOf(DriveAuthorizationRequiredError);
  });

  it('touches neither a key nor Drive for someone who signed out during the check before', async () => {
    const auth = require('../authService').default;
    const { getOrCreateMasterSecret } = require('../secureDeterministicWallet');
    getOrCreateMasterSecret.mockClear();
    auth.sessionTokenFor.mockResolvedValueOnce(null);
    auth.getCachedDriveAccessToken.mockReturnValueOnce("the next person's");
    expect(await migrationService.performMigration(ISS, 'sub', 'web', 'google', 0)).toBe(false);
    expect(getOrCreateMasterSecret).not.toHaveBeenCalled();
  });

  it('reports the backup as its owner, or not at all', async () => {
    const auth = require('../authService').default;
    const { getOrCreateMasterSecret } = require('../secureDeterministicWallet');
    getOrCreateMasterSecret.mockClear();
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    auth.getCachedDriveAccessToken.mockReturnValueOnce('drive');
    await migrationService.performMigration(ISS, 'sub', 'web', 'google', 0).catch(() => {});
    const { backupReportSession } = getOrCreateMasterSecret.mock.calls[0][2];
    expect(await backupReportSession()).toBe('token-of-sub');
    auth.sessionTokenFor.mockResolvedValueOnce(null);
    expect(await backupReportSession()).toBeNull();
  });

  it('asks for the Drive access of the person it migrates', async () => {
    const auth = require('../authService').default;
    auth.getCachedDriveAccessToken.mockClear();
    await migrationService.performMigration(ISS, 'sub', 'web', 'google', 0).catch(() => {});
    expect(auth.getCachedDriveAccessToken).toHaveBeenCalledWith('sub');
  });

  it('says to restart, not to sign in again, when Google never answered the sign-in', async () => {
    const auth = require('../authService').default;
    auth.driveUnanswered = true;
    try {
      await expect(migrationService.performMigration(ISS, 'sub', 'web', 'google', 0))
        .rejects.toMatchObject({ name: 'GoogleDriveUnansweredError' });
    } finally {
      delete auth.driveUnanswered;
    }
  });

  it('never asks an Apple user for Drive: their secret lives in the iCloud Keychain', async () => {
    // App Review 2026-10-19: an Apple reviewer was told to "accept Google
    // Drive", which no Apple sign-in can do. The run may still fail later
    // (this mock has no chain), but never for want of Drive.
    const { getOrCreateMasterSecret } = jest.requireMock('../secureDeterministicWallet');
    getOrCreateMasterSecret.mockClear();

    const result = migrationService
      .performMigration('https://appleid.apple.com', 'sub', 'com.confio.app', 'apple', 0)
      .catch((e: unknown) => e);

    expect(await result).not.toBeInstanceOf(DriveAuthorizationRequiredError);
    expect(getOrCreateMasterSecret).toHaveBeenCalledWith('sub', undefined, { provider: 'apple', backupReportSession: expect.any(Function) });
  });
});

describe('performMigration when the server will not mark the wallet', () => {
  type Stage = 'backup' | 'preparation' | 'sweep' | 'nothing to move' | 'registration' | 'marks' | null;
  const run = async (registeredNow: string | null, endsDuring: Stage = null, afterMark?: () => void) => {
    const { apolloClient } = require('../../apollo/client');
    const { default: auth, registerAlgorandAddressChecked } = require('../authService');
    const { getOrCreateMasterSecret, deriveWalletV2 } = require('../secureDeterministicWallet');
    // Someone else's session is the open one from then on.
    let ended = false;
    const after = (stage: Stage) => { if (stage === endsDuring) ended = true; };
    auth.sessionTokenFor.mockImplementation(async () => (ended ? null : 'token-of-sub'));
    const secret = getOrCreateMasterSecret.getMockImplementation();
    getOrCreateMasterSecret.mockImplementation(async (...args: any[]) => { const got = await secret(...args); after('backup'); return got; });
    registerAlgorandAddressChecked.mockClear().mockImplementation(async (_address: string, options: any) => {
      expect(options.pinnedAuthToken).toBe('token-of-sub');
      after('registration');
      return { success: true };
    });
    deriveWalletV2.mockClear();
    mockAccountInformation.mockResolvedValue(neverFunded); // swept
    if (registeredNow) mockQuery.mockResolvedValue(registered(registeredNow, false));
    else mockQuery.mockRejectedValue(new Error('offline'));
    mockAddressKept.mockClear();
    mockAnchors.mockImplementation((status: any) => ({ algorandAddress: status?.data?.userAccounts?.[0]?.algorandAddress ?? null, bscAddress: null }));
    let marks = 0;
    let prepared = 0;
    let submitted = 0;
    const usual = apolloClient.mutate.getMockImplementation();
    apolloClient.mutate.mockImplementation(async ({ variables, context }: any) => {
      if (variables.v1Address) {
        prepared += 1;
        expect(context.pinnedAuthToken).toBe('token-of-sub');
        after('nothing to move');
        after('preparation');
        return { data: { prepareAtomicMigration: { success: true, transactions: JSON.stringify(
          endsDuring === 'nothing to move' ? [] : [{ transaction: 'eA==', signer: 'sponsor', signed: true }]) } } };
      }
      if (variables.signedTransactions) {
        submitted += 1;
        expect(context.pinnedAuthToken).toBe('token-of-sub');
        after('sweep');
        return { data: { submitBusinessOptInGroup: { success: true, transactionId: 'TX' } } };
      }
      expect(context.pinnedAuthToken).toBe('token-of-sub');
      marks += 1;
      if (marks === 3) after('marks');
      if (afterMark) {
        afterMark();
        return { data: { markWalletMigrated: { success: true } } };
      }
      return { data: { markWalletMigrated: { success: false, error: 'La direccion cambio.' } } };
    });
    jest.useFakeTimers();
    try {
      const pending = migrationService.performMigration('https://appleid.apple.com', 'sub', 'com.confio.app', 'apple', 0);
      await jest.advanceTimersByTimeAsync(5_000);
      return {
        // The BSC address is shown by deriving the full wallet.
        result: await pending, prepared, submitted, bsc: deriveWalletV2.mock.calls.length,
        registrations: registerAlgorandAddressChecked.mock.calls.length, marks, local: mockAddressKept.mock.calls.length,
      };
    } finally {
      jest.useRealTimers();
      auth.sessionTokenFor.mockReset().mockResolvedValue('token-of-sub');
      getOrCreateMasterSecret.mockImplementation(secret);
      registerAlgorandAddressChecked.mockReset().mockResolvedValue({ success: true });
      apolloClient.mutate.mockImplementation(usual);
    }
  };
  const all = { prepared: 1, submitted: 1, bsc: 0, registrations: 1, marks: 3 };

  it('fails, and shows nothing, when another wallet is registered now', async () => {
    expect(await run('NEWER')).toEqual({ ...all, result: false, local: 0 });
  });

  it('fails, and shows nothing, when the server cannot be asked', async () => {
    expect(await run(null)).toEqual({ ...all, result: false, local: 0 });
  });

  it('shows nothing when another phone registers a wallet right after the mark', async () => {
    expect(await run('V2ADDR', null, () => mockQuery.mockResolvedValue(registered('NEWER', true))))
      .toEqual({ ...all, marks: 1, result: false, local: 0 });
  });

  it('is not finished, and shows nothing, when the server goes silent right after the mark', async () => {
    expect(await run('V2ADDR', null, () => mockQuery.mockRejectedValue(new Error('offline'))))
      .toEqual({ ...all, marks: 1, result: false, local: 0 });
  });

  it.each([
    ['backup', { prepared: 0, submitted: 0, bsc: 0, registrations: 0, marks: 0 }],
    ['preparation', { prepared: 1, submitted: 0, bsc: 0, registrations: 0, marks: 0 }],
    ['sweep', { prepared: 1, submitted: 1, bsc: 0, registrations: 0, marks: 0 }],
    ['nothing to move', { prepared: 1, submitted: 0, bsc: 0, registrations: 0, marks: 0 }],
    ['registration', { prepared: 1, submitted: 1, bsc: 0, registrations: 1, marks: 0 }],
    ['marks', all],
  ] as const)('does nothing more to someone else who signed in during the %s', async (stage, done) => {
    expect(await run('V2ADDR', stage)).toEqual({ ...done, result: false, local: 0 });
  });

  it('succeeds when its own wallet is still the registered one', async () => {
    expect(await run('V2ADDR')).toEqual({ ...all, bsc: 1, result: true, local: 1 });
  });
});

describe('post-migration balance inspection', () => {
  const atRisk = () => (migrationService as any).hasMaterialBalanceAtRisk('V1ADDR');

  it('does not count locked minimum or sub-threshold dust as funds remaining', async () => {
    mockAccountInformation.mockResolvedValue({ ...strandedV1, amount: BigInt(568000), minBalance: BigInt(557000) });
    expect(await atRisk()).toBe(false);
  });

  it('detects real token value returned by the SDK', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    expect(await atRisk()).toBe(true);
  });

  it('refuses to declare success when account data is incomplete', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), assets: [] });
    expect(await atRisk()).toBe(true);
    expect(await check()).toEqual({ needsMigration: false, statusUnknown: true });
  });

  it('preserves unknown state on network failures', async () => {
    mockAccountInformation.mockRejectedValue(new Error('offline'));
    expect(await atRisk()).toBe(true);
  });

  it('allows an absent account to be finalized', async () => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    expect(await atRisk()).toBe(false);
    mockAccountInformation.mockRejectedValue(new Error('no accounts found for address: V1ADDR'));
    expect(await atRisk()).toBe(false);
  });

  it('takes a 404 that says nothing about the account for no answer', async () => {
    const { registerAlgorandAddressChecked } = require('../authService');
    mockAccountInformation.mockRejectedValue(Object.assign(new Error('Not Found'), { status: 404 }));
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    expect(await atRisk()).toBe(true);
    expect(await check()).toEqual({ needsMigration: false, statusUnknown: true });
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
  });

  it('publishes numeric balance and asset IDs for migration UI', async () => {
    mockAccountInformation.mockResolvedValue(fundedV1);
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    expect(await check()).toMatchObject({ needsMigration: true, v1Balance: 300000, v1Assets: [31566704] });
  });
});

describe('a secret an older Android version kept in Block Store', () => {
  // f38e5c795 moved the secret to the Keystore and copied nothing.
  const wallet = require('../secureDeterministicWallet');
  const { registerAlgorandAddressChecked } = require('../authService');

  it('is looked for against the personal anchors, and then counts as this phone holding the wallet', async () => {
    wallet.getOrCreateMasterSecret.mockRejectedValueOnce(new Error('none'));
    wallet.recoverMasterSecretFromBlockStore.mockImplementationOnce(async (_sub: string, anchors: () => Promise<any>) =>
      ((await anchors())?.algorandAddress === 'V2ADDR' ? new Uint8Array(32) : null));
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockImplementation(async ({ query }: any) => (query.q === 'anchors'
      ? { data: { myWalletAnchors: { algorandAddress: 'V2ADDR', bscAddress: null } } }
      : registered('V2ADDR', true)));
    const { apolloClient } = require('../../apollo/client');
    apolloClient.mutate.mockClear();
    mockNoteRestored.mockClear();

    const state = await check();

    expect(state).toMatchObject({ needsMigration: false, v2Address: 'V2ADDR' });
    expect(mockNoteRestored).toHaveBeenCalledTimes(1); // for what could not be signed without it
    await check(); // here from now on
    expect(mockNoteRestored).toHaveBeenCalledTimes(1);
    // Already registered: sending it again would file it under the active
    // account, which may be a business. Marked too: nothing left to write.
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).not.toHaveBeenCalled();
    // An app killed before this on the day it was marked still shows the old one.
    expect(require('../authService').default.forceUpdateLocalAlgorandAddress)
      .toHaveBeenLastCalledWith('V2ADDR', { type: 'personal', index: 0 }, expect.any(Function), true);
  });

  it.each([
    ['someone else signed in', (auth: any) => { auth.sessionTokenFor.mockResolvedValue(null); }],
    ['the session changed and came back', (auth: any) => { auth.sessionMark = 2; }],
  ])('is never judged by an answer given after %s', async (_name, change) => {
    const auth = require('../authService').default;
    const before = auth.sessionMark;
    auth.sessionMark = 1;
    let judged: any = 'not asked';
    wallet.getOrCreateMasterSecret.mockRejectedValueOnce(new Error('none'));
    wallet.recoverMasterSecretFromBlockStore.mockImplementationOnce(async (_sub: string, anchors: () => Promise<any>) => {
      change(auth); // while Block Store answers
      judged = await anchors().catch(() => 'refused');
      return null;
    });
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    try {
      await check();
      expect(judged).toBe('refused');
    } finally {
      auth.sessionMark = before;
      auth.sessionTokenFor.mockResolvedValue('token-of-sub');
    }
  });

  it('is judged by the registration as last answered, with nothing read after it', async () => {
    const auth = require('../authService').default;
    const order: string[] = [];
    wallet.getOrCreateMasterSecret.mockRejectedValueOnce(new Error('none'));
    wallet.recoverMasterSecretFromBlockStore.mockImplementationOnce(async (_sub: string, anchors: () => Promise<any>) => {
      auth.sessionTokenFor.mockImplementationOnce(async () => { order.push('session'); return 'token-of-sub'; });
      mockAnchors.mockImplementationOnce(() => { order.push('registration'); return { algorandAddress: 'V2ADDR', bscAddress: null }; });
      await anchors();
      return null;
    });
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    await check();
    expect(order).toEqual(['session', 'registration']);
  });

  it('does not undo a registration another phone changed meanwhile', async () => {
    wallet.getOrCreateMasterSecret.mockRejectedValueOnce(new Error('none'));
    wallet.recoverMasterSecretFromBlockStore.mockResolvedValueOnce(new Uint8Array(32));
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockResolvedValue(registered('NEWER', true));
    const { apolloClient } = require('../../apollo/client');
    apolloClient.mutate.mockClear();
    wallet.deriveWalletV2.mockClear();
    expect(await check()).toMatchObject({ statusUnknown: true, walletMismatch: true });
    // Deriving the full wallet publishes the BSC address people copy.
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
    // The next check finds the same key in the Keystore: still not registered.
    expect((await check()).statusUnknown).toBe(true);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).not.toHaveBeenCalled();
  });

  it('compares the registration also when the node has never seen the old wallet', async () => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('NEWER', true));
    wallet.deriveWalletV2.mockClear();
    expect(await check()).toMatchObject({ statusUnknown: true, walletMismatch: true });
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
  });

  it.each([
    ['refuses', () => Promise.resolve({ data: { markWalletMigrated: { success: false, error: 'La direccion cambio.' } } })],
    ['cannot be reached', () => Promise.reject(new Error('offline'))],
  ])('publishes nothing when the server %s to mark the wallet', async (_name, answer) => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockResolvedValue(registered('V2ADDR', false));
    const { apolloClient } = require('../../apollo/client');
    const auth = require('../authService').default;
    apolloClient.mutate.mockImplementationOnce(answer);
    auth.forceUpdateLocalAlgorandAddress.mockClear();
    mockAddressKept.mockClear();
    wallet.deriveWalletV2.mockClear();
    expect((await check()).statusUnknown).toBe(true);
    expect(apolloClient.mutate).toHaveBeenLastCalledWith(expect.objectContaining({
      variables: { migratedFromAddress: 'V1ADDR', registeredAddress: 'V2ADDR' },
    }));
    expect(mockAddressKept).not.toHaveBeenCalled();
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
  });

  it('never marks the main wallet for a secondary personal account', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    const { apolloClient } = require('../../apollo/client');
    apolloClient.mutate.mockClear();
    registerAlgorandAddressChecked.mockClear();
    expect((await migrationService.checkNeedsMigration(ISS, 'sub', 'web', 'google', 1)).needsMigration).toBe(false);
    expect(await migrationService.performMigration(ISS, 'sub', 'web', 'google', 1)).toBe(false);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).not.toHaveBeenCalled();
  });

  it('publishes no receiving address when the session ended while the repair was saved', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    const auth = require('../authService').default;
    registerAlgorandAddressChecked.mockImplementationOnce(async () => {
      auth.sessionTokenFor.mockResolvedValue(null);
      return { success: true };
    });
    wallet.deriveWalletV2.mockClear();
    try {
      expect((await check()).statusUnknown).toBe(true);
      expect(registerAlgorandAddressChecked).toHaveBeenCalled();
      expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
    } finally {
      auth.sessionTokenFor.mockResolvedValue('token-of-sub');
    }
  });

  it.each([
    ['belongs to another key', { algorandAddress: 'V1ADDR', bscAddress: '0x' + 'cd'.repeat(20) }, true],
    ['cannot be read', null, undefined],
  ])('registers and publishes nothing when the BSC address %s', async (_name, anchors, mismatch) => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V1ADDR', true));
    mockAnchors.mockReturnValue(anchors);
    registerAlgorandAddressChecked.mockClear();
    wallet.deriveWalletV2.mockClear();
    const state = await check();
    expect(state.statusUnknown).toBe(true);
    expect(state.walletMismatch).toBe(mismatch);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
  });

  it('publishes nothing when another phone registers a wallet between the two answers', async () => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    mockAnchors.mockReturnValue({ algorandAddress: 'NEWER', bscAddress: null });
    const auth = require('../authService').default;
    auth.forceUpdateLocalAlgorandAddress.mockClear();
    mockAddressKept.mockClear();
    wallet.deriveWalletV2.mockClear();
    expect(await check()).toEqual({ needsMigration: false, statusUnknown: true });
    expect(mockAddressKept).not.toHaveBeenCalled();
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
  });

  it('keeps nothing another phone replaced while this one looked up its address', async () => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    const auth = require('../authService').default;
    wallet.deriveWalletV2.mockClear();
    auth.forceUpdateLocalAlgorandAddress.mockImplementationOnce(async (_a: string, _c: any, stillWanted: () => Promise<boolean>) => {
      mockAnchors.mockReturnValue({ algorandAddress: 'OTHERPHONE', bscAddress: null }); // during the lookup
      return stillWanted();
    });
    const before = mockAnchors.getMockImplementation();
    try {
      expect(await check()).toEqual({ needsMigration: false, statusUnknown: true });
      expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
    } finally {
      mockAnchors.mockReset().mockImplementation(before);
    }
  });

  it('publishes the BSC address with the answer that allows it, not after a slow save', async () => {
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    const auth = require('../authService').default;
    auth.forceUpdateLocalAlgorandAddress.mockImplementationOnce(async (_a: string, _c: any, stillWanted: () => Promise<boolean>) => {
      expect(wallet.deriveWalletV2).not.toHaveBeenCalled();
      expect(await stillWanted()).toBe(true);
      expect(wallet.deriveWalletV2).toHaveBeenCalledTimes(1);
      auth.sessionTokenFor.mockResolvedValue(null);
      return stillWanted(); // as the real one asks after storing
    });
    wallet.deriveWalletV2.mockClear();
    try {
      expect(await check()).toEqual({ needsMigration: false, statusUnknown: true });
      expect(wallet.deriveWalletV2).toHaveBeenCalledTimes(1);
    } finally {
      auth.sessionTokenFor.mockResolvedValue('token-of-sub');
    }
  });

  it('heals when the registered BSC address is this key\'s, whatever its letter case', async () => {
    const { deriveEvmKeyFromMasterSecret } = require('../evmWallet');
    const own = deriveEvmKeyFromMasterSecret(new Uint8Array(32), { accountType: 'personal', accountIndex: 0 }).address;
    mockAccountInformation.mockResolvedValue(neverFunded);
    mockQuery.mockResolvedValue(registered('V1ADDR', true));
    mockAnchors.mockReturnValueOnce({ algorandAddress: 'V1ADDR', bscAddress: own.toLowerCase() })
      .mockReturnValue({ algorandAddress: 'V2ADDR', bscAddress: own.toLowerCase() });
    expect(await check()).toMatchObject({ needsMigration: false, v2Address: 'V2ADDR' });
  });

  it('replaces only the old address it inspected, and claims nothing when refused', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockResolvedValue(registered('V1ADDR', false));
    registerAlgorandAddressChecked.mockClear();
    registerAlgorandAddressChecked.mockResolvedValueOnce({ success: false, error: 'La billetera cambió.' });
    wallet.deriveWalletV2.mockClear();
    expect((await check()).statusUnknown).toBe(true);
    expect(registerAlgorandAddressChecked).toHaveBeenCalledWith('V2ADDR',
      expect.objectContaining({ expectedCurrentAddress: 'V1ADDR', expectedCurrentBscAddress: '', pinnedAuthToken: 'token-of-sub' }));
    expect(wallet.deriveWalletV2).not.toHaveBeenCalled(); // no BSC address to copy
  });

  it('never advises a new sign-in while the registered wallet may be an unswept V1', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    mockQuery.mockResolvedValue(registered('NEITHER', false));
    registerAlgorandAddressChecked.mockClear();
    expect(await check()).toMatchObject({ statusUnknown: true, walletMismatch: false });
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
  });

  it('changes nothing for a business: its salt and its mark are not these', async () => {
    mockAccountInformation.mockResolvedValue({ amount: BigInt(0), minBalance: BigInt(0), assets: [] });
    const { apolloClient } = require('../../apollo/client');
    apolloClient.mutate.mockClear();
    registerAlgorandAddressChecked.mockClear();
    const state = await migrationService.checkNeedsMigration(ISS, 'sub', 'web', 'google', 0, '42');
    expect(state.needsMigration).toBe(false);
    expect(state.statusUnknown).toBeUndefined();
    expect(await migrationService.performMigration(ISS, 'sub', 'web', 'google', 0, '42')).toBe(false);
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).not.toHaveBeenCalled();
  });

  it('does not wait forever for the server secret of the old wallet', async () => {
    jest.useFakeTimers();
    try {
      wallet.secureDeterministicWallet.restoreLegacyV1Wallet.mockReturnValueOnce(new Promise(() => {}));
      const pending = check();
      await jest.advanceTimersByTimeAsync(15_000);
      expect((await pending).statusUnknown).toBe(true);
    } finally {
      jest.useRealTimers();
    }
  });

  it('does not wait forever for an Algorand node that never answers', async () => {
    jest.useFakeTimers();
    try {
      mockAccountInformation.mockReturnValue(new Promise(() => {}));
      const pending = check();
      await jest.advanceTimersByTimeAsync(15_000);
      expect((await pending).statusUnknown).toBe(true);
    } finally {
      jest.useRealTimers();
    }
  });

  it('is not looked for when the Keystore already has the wallet', async () => {
    wallet.recoverMasterSecretFromBlockStore.mockClear();
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    await check();
    expect(wallet.recoverMasterSecretFromBlockStore).not.toHaveBeenCalled();
  });
});

describe('a V1 nobody will sweep, beside a wallet another phone registered', () => {
  it.each([[true, true], [false, false]])('is not taken for a phone in order (migrated: %s)', async (migrated, mismatch) => {
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('NEWER', migrated));
    expect(await check()).toEqual({ needsMigration: false, statusUnknown: true, walletMismatch: mismatch });
  });
});

it('shows no address while a wallet with funds still waits to be moved to its key', async () => {
  const { deriveWalletV2, getOrCreateMasterSecret } = require('../secureDeterministicWallet');
  getOrCreateMasterSecret.mockResolvedValue(new Uint8Array(32));
  mockAccountInformation.mockResolvedValue(fundedV1);
  mockQuery.mockResolvedValue(registered('V1ADDR', false));
  deriveWalletV2.mockClear();
  expect(await check()).toMatchObject({ needsMigration: true, v2Address: 'V2ADDR' });
  expect(deriveWalletV2).not.toHaveBeenCalled();
});
