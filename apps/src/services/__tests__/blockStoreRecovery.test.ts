/**
 * f38e5c795 (May 2026) moved the Android master secret from Google Block Store
 * to the Keystore and copied nothing: phones that only updated lost their key.
 * These pin that the old copy comes back only as the registered wallet, and
 * never over anything the Keystore already holds or cannot read.
 */
import { NativeModules, Platform } from 'react-native';
import { sha256 } from '@noble/hashes/sha256';
import { utf8ToBytes, bytesToHex } from '@noble/hashes/utils';
import { bytesToBase64 } from '../../utils/encoding';

const mockStore = new Map<string, Uint8Array>();
const mockStrict = jest.fn();
const mockSave = jest.fn();

jest.mock('react-native-keychain', () => ({
  getGenericPassword: jest.fn().mockResolvedValue(false),
  getInternetCredentials: jest.fn().mockResolvedValue(false),
  ACCESSIBLE: { AFTER_FIRST_UNLOCK: 'AfterFirstUnlock' },
}));
jest.mock('react-native-device-info', () => ({
  getDeviceName: jest.fn().mockResolvedValue('Test Device'),
  getVersion: jest.fn().mockReturnValue('5.5.0'),
}));
jest.mock('../../apollo/client', () => ({
  apolloClient: { mutate: jest.fn(), query: jest.fn() },
  AUTH_KEYCHAIN_SERVICE: 's',
  AUTH_KEYCHAIN_USERNAME: 'u',
}));
jest.mock('../../apollo/queries', () => ({ REPORT_BACKUP_STATUS: {}, REPORT_WALLET_RECOVERY_DIAGNOSTIC: {} }));
jest.mock('../analyticsService', () => ({ AnalyticsService: {} }));
jest.mock('../../utils/keychainInternetCredentials', () => ({ softClearInternetCredentials: jest.fn() }));
jest.mock('../credentialStorage', () => ({
  credentialStorage: {
    storeSecret: (...a: any[]) => mockSave(...a),
    retrieveSecret: async (key: string) => mockStore.get(key) ?? null,
    retrieveSecretStrict: (...a: any[]) => mockStrict(...a),
  },
}));

import { deriveEvmKeyFromMasterSecret } from '../evmWallet';
import { deriveWalletV2, getSignInWalletCandidate, recoverMasterSecretFromBlockStore } from '../secureDeterministicWallet';

const SUB = 'google-subject';
const HASH = bytesToHex(sha256(utf8ToBytes(SUB)));
const ALIAS = `confio_master_secret_v2_${HASH}`;
const ID_KEY = `confio_wallet_id_v2_${HASH}`;
const WALLET_ID = '123e4567-e89b-42d3-a456-426614174000';
const secret = new Uint8Array(32).map((_, i) => i + 1);
const address = deriveWalletV2(secret, {
  iss: 'https://accounts.google.com', sub: SUB, aud: 'web', accountType: 'personal', accountIndex: 0,
}).address;
const bscAddress = deriveEvmKeyFromMasterSecret(secret, { accountType: 'personal', accountIndex: 0 }).address;

const retrieve = jest.fn();
const old = (values: Record<string, string>) => retrieve.mockImplementation(async (key: string) => values[key] ?? null);
const recover = (registered: any = { algorandAddress: address, bscAddress: null }) =>
  recoverMasterSecretFromBlockStore(SUB, async () => registered);

const realOS = Platform.OS;
beforeEach(() => {
  mockStore.clear();
  mockStrict.mockReset().mockImplementation(async (key: string) => mockStore.get(key) ?? null);
  mockSave.mockReset().mockImplementation(async (key: string, value: Uint8Array) => { mockStore.set(key, value); });
  retrieve.mockReset();
  (Platform as any).OS = 'android';
  NativeModules.ConfioBlockStore = { retrieve };
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  (Platform as any).OS = realOS;
  delete NativeModules.ConfioBlockStore;
  jest.restoreAllMocks();
});

it('copies the old secret and its wallet id into the Keystore when it is the registered wallet', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  expect(await recover()).toEqual(secret);
  expect(mockStore.get(ALIAS)).toEqual(secret);
  expect(mockStore.get(`confio_master_secret_v2_address_${address}`)).toEqual(secret);
  expect(bytesToHex(mockStore.get(ID_KEY)!)).toBe(bytesToHex(utf8ToBytes(WALLET_ID)));
});

it('accepts the registered BSC address in any letter case', async () => {
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover({ algorandAddress: address, bscAddress: bscAddress.toUpperCase().replace('0X', '0x') })).toEqual(secret);
});

it.each([
  ['another Algorand address', { algorandAddress: 'SOMEONEELSE' }],
  ['another BSC address', { algorandAddress: address, bscAddress: `0x${'1'.repeat(40)}` }],
  ['only a BSC address', { algorandAddress: null, bscAddress }],
  ['no address', { algorandAddress: null, bscAddress: null }],
  ['no answer', null],
  ['no account', undefined],
])(
  'writes nothing when the server has %s', async (_name, registered) => {
    old({ [ALIAS]: bytesToBase64(secret) });
    expect(await recoverMasterSecretFromBlockStore(SUB, async () => registered)).toBeNull();
    expect(mockSave).not.toHaveBeenCalled();
  });

it.each([
  ['nothing', {}],
  ['a truncated secret', { [ALIAS]: bytesToBase64(secret.slice(0, 16)) }],
  ['text that is not base64', { [ALIAS]: 'BlockstoreData{x}' }],
])('writes nothing when Block Store holds %s', async (_name, values) => {
  old(values as Record<string, string>);
  expect(await recover()).toBeNull();
  expect(mockSave).not.toHaveBeenCalled();
});

it('never overwrites a secret the Keystore already holds', async () => {
  const other = new Uint8Array(32).fill(9);
  mockStore.set(ALIAS, other);
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toBeNull();
  expect(mockStore.get(ALIAS)).toEqual(other);
  expect(mockSave).not.toHaveBeenCalled();
});

it('writes nothing when the Keystore cannot be read', async () => {
  mockStrict.mockRejectedValue(new Error('locked'));
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toBeNull();
  expect(mockSave).not.toHaveBeenCalled();
});

it('does not claim a recovery the Keystore did not keep', async () => {
  mockSave.mockRejectedValue(new Error('full'));
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toBeNull();
});

it('still recovers the secret when the wallet id is damaged or unreadable', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes('not an id')) });
  expect(await recover()).toEqual(secret);
  expect(mockStore.has(ID_KEY)).toBe(false);
});

it('gives up on a Block Store that fails, never answers or is not in this build', async () => {
  retrieve.mockRejectedValue(new Error('BLOCK_STORE_UNREADABLE'));
  expect(await recover()).toBeNull();
  delete NativeModules.ConfioBlockStore;
  expect(await recover()).toBeNull();
  jest.useFakeTimers();
  NativeModules.ConfioBlockStore = { retrieve: () => new Promise(() => {}) };
  const pending = recover();
  await jest.advanceTimersByTimeAsync(10_000);
  jest.useRealTimers();
  expect(await pending).toBeNull();
  expect(mockSave).not.toHaveBeenCalled();
});

it('does nothing on iOS', async () => {
  (Platform as any).OS = 'ios';
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toBeNull();
  expect(retrieve).not.toHaveBeenCalled();
});

it('never writes over a wallet a sign-in saved while it was looking', async () => {
  const signedIn = new Uint8Array(32).fill(9);
  mockStore.set(ALIAS, signedIn);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  old({ [ALIAS]: bytesToBase64(secret) });
  // The recovery finds the alias empty, and its answer is held back while the
  // sign-in saves: unlocked, the sign-in finishes first and is overwritten.
  let seenEmpty!: () => void;
  let answer!: () => void;
  const looked = new Promise<void>(resolve => { seenEmpty = resolve; });
  const held = new Promise<void>(resolve => { answer = resolve; });
  mockStrict.mockImplementationOnce(async () => { seenEmpty(); await held; return null; });
  const recovery = recover();
  await looked;
  const saving = candidate.persist();
  await new Promise(resolve => setTimeout(resolve, 50));
  answer();
  await Promise.all([recovery, saving]);
  expect(mockStore.get(ALIAS)).toEqual(signedIn);
});
