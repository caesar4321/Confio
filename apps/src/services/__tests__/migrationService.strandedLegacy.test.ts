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
    query: (...args: any[]) => mockQuery(...args),
    mutate: jest.fn().mockResolvedValue({ data: {} }),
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
  retrieveClientSecret: jest.fn(),
  storeClientSecret: jest.fn(),
}));

jest.mock('../authService', () => ({
  __esModule: true,
  default: {
    getCachedDriveAccessToken: jest.fn().mockReturnValue(null),
    forceUpdateLocalAlgorandAddress: jest.fn(),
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

const registered = (algorandAddress: string | null, isKeylessMigrated: boolean) => ({
  data: { userAccounts: [{ accountType: 'PERSONAL', accountIndex: 0, algorandAddress, isKeylessMigrated }] },
});

beforeEach(() => {
  mockAccountInformation.mockReset();
  mockQuery.mockReset();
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
    expect(registerAlgorandAddressChecked).toHaveBeenCalled();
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
    expect(getOrCreateMasterSecret).toHaveBeenCalledWith('sub', undefined, { provider: 'apple' });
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
    mockAccountInformation.mockRejectedValue({ status: 404 });
    expect(await atRisk()).toBe(false);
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

    const state = await check();

    expect(state).toMatchObject({ needsMigration: false, v2Address: 'V2ADDR' });
    // Already registered: sending it again would file it under the active
    // account, which may be a business. It is only marked migrated.
    expect(registerAlgorandAddressChecked).not.toHaveBeenCalled();
    expect(apolloClient.mutate).toHaveBeenCalledTimes(1);
  });

  it('is not looked for when the Keystore already has the wallet', async () => {
    wallet.recoverMasterSecretFromBlockStore.mockClear();
    mockAccountInformation.mockResolvedValue(strandedV1);
    mockQuery.mockResolvedValue(registered('V2ADDR', true));
    await check();
    expect(wallet.recoverMasterSecretFromBlockStore).not.toHaveBeenCalled();
  });
});
