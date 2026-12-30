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
    deleteSecret: async (key: string) => { mockStore.delete(key); },
  },
}));

import { deriveEvmKeyFromMasterSecret } from '../evmWallet';
import { deriveWalletV2, getOrCreateMasterSecret, getSignInWalletCandidate, recoverMasterSecretFromBlockStore } from '../secureDeterministicWallet';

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

describe('the second copy, kept under the address', () => {
  const BOUND = `confio_master_secret_v2_address_${address}`;
  const other = new Uint8Array(32).fill(9);

  it.each([
    ['is missing', {}],
    ['is another wallet\'s', { [ALIAS]: bytesToBase64(other) }],
    ['is damaged', { [ALIAS]: 'BlockstoreData{x}' }],
  ])('brings the wallet back when the copy kept for the person %s', async (_name, first) => {
    old({ ...(first as Record<string, string>), [BOUND]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
    expect(await recover()).toEqual(secret);
    expect(mockStore.get(ALIAS)).toEqual(secret);
    // The id may name the other wallet's file in Drive.
    expect(mockStore.has(ID_KEY)).toBe(false);
  });

  it.each([
    ['holds another wallet', { [BOUND]: bytesToBase64(other) }, { algorandAddress: address }],
    ['has another BSC address', { [BOUND]: bytesToBase64(secret) }, { algorandAddress: address, bscAddress: `0x${'1'.repeat(40)}` }],
  ])('is left alone when it %s', async (_name, values, registered) => {
    old(values as Record<string, string>);
    expect(await recoverMasterSecretFromBlockStore(SUB, async () => registered)).toBeNull();
    expect(mockSave).not.toHaveBeenCalled();
  });

  it('that cannot be read is not "none"', async () => {
    retrieve.mockImplementation(async (key: string) => {
      if (key === BOUND) throw new Error('BLOCK_STORE_UNREADABLE');
      return null;
    });
    await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  });

  it.each([[bytesToBase64(secret), true], [bytesToBase64(other), false], [null, false]])(
    'answers for a first copy that cannot be read, only when it is the wallet (%#)', async (second, recovered) => {
      retrieve.mockImplementation(async (key: string) => {
        if (key === ALIAS) throw new Error('BLOCK_STORE_UNREADABLE');
        return key === BOUND ? second : null;
      });
      if (recovered) {
        expect(await recover()).toEqual(secret);
        expect(mockStore.get(ALIAS)).toEqual(secret);
      } else {
        await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
        expect(mockSave).not.toHaveBeenCalled();
      }
    });

  it('is not written when another wallet was registered meanwhile', async () => {
    old({ [BOUND]: bytesToBase64(secret) });
    const answers = [{ algorandAddress: address }, { algorandAddress: 'NEWER' }];
    await expect(recoverMasterSecretFromBlockStore(SUB, async () => answers.shift())).rejects.toMatchObject({ code: 'unreadable' });
    expect(mockStore.size).toBe(0);
  });
});

it('signs in with the registered key on this phone though its second copy cannot be written', async () => {
  mockStore.set(ALIAS, secret);
  mockSave.mockRejectedValue(new Error('keystore'));
  expect(await getOrCreateMasterSecret(SUB, undefined, { provider: 'google', expectedAddress: address })).toEqual(secret);
});

it('reports the wallet another recovery saved first, never "none"', async () => {
  mockStore.set(ALIAS, secret);
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toEqual(secret);
  expect(mockSave).not.toHaveBeenCalled();
});

it.each([null, undefined])('does not take an unrecognised request (%s) for "another wallet"', async registered => {
  old({ [ALIAS]: bytesToBase64(secret) });
  await expect(recoverMasterSecretFromBlockStore(SUB, async () => registered)).rejects.toMatchObject({ code: 'unreadable' });
  expect(mockSave).not.toHaveBeenCalled();
});

it('keeps nothing when another phone registers another wallet while this one is saved', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  const answers = [{ algorandAddress: address }, { algorandAddress: 'NEWER' }];
  await expect(recoverMasterSecretFromBlockStore(SUB, async () => answers.shift()))
    .rejects.toMatchObject({ code: 'unreadable' }); // never "none"
  expect(answers).toHaveLength(0);
  expect(mockStore.size).toBe(0);
});

it.each([
  ['the server does not answer again', async () => { throw new Error('offline'); }],
  ['the Keystore refuses the secret', async () => ({ algorandAddress: address })],
])('leaves no wallet id behind when %s', async (_name, second) => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  const noted: string[] = [];
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    if (key === ALIAS) throw new Error('full');
    noted.push(key);
    mockStore.set(key, value);
  });
  const answers = [async () => ({ algorandAddress: address }), second];
  await expect(recoverMasterSecretFromBlockStore(SUB, () => answers.shift()!() as any)).rejects.toMatchObject({ code: 'unreadable' });
  expect(noted).toEqual([ID_KEY]);
  expect(mockStore.size).toBe(0);
});

it('keeps the wallet id beside a secret that was stored although its save failed', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    mockStore.set(key, value);
    if (key === ALIAS) throw new Error('busy');
  });
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  expect([...mockStore.keys()].sort()).toEqual([ALIAS, ID_KEY].sort());
});

it('keeps a wallet id that only could not be read just now', async () => {
  const mine = utf8ToBytes('123e4567-e89b-42d3-a456-426614174999');
  mockStore.set(ID_KEY, mine);
  mockStrict.mockImplementation(async (key: string) => {
    if (key === ID_KEY) throw new Error('locked');
    return mockStore.get(key) ?? null;
  });
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  expect(await recover()).toEqual(secret);
  expect(mockStore.get(ID_KEY)).toEqual(mine);
});

it('writes no key when the last answer says the session ended', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  expect(await candidate.persist({ onlyIfAbsent: true, confirmRegistered: async () => false })).toBe(false);
  expect(mockStore.size).toBe(0);
});

it('never overwrites a secret the Keystore already holds', async () => {
  const other = new Uint8Array(32).fill(9);
  mockStore.set(ALIAS, other);
  old({ [ALIAS]: bytesToBase64(secret) });
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  expect(mockStore.get(ALIAS)).toEqual(other);
  expect(mockSave).not.toHaveBeenCalled();
});

it('writes nothing when the Keystore cannot be read, and says it could not tell', async () => {
  mockStrict.mockRejectedValue(new Error('locked'));
  old({ [ALIAS]: bytesToBase64(secret) });
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  expect(mockSave).not.toHaveBeenCalled();
});

it('does not claim a recovery the Keystore did not keep', async () => {
  mockSave.mockRejectedValue(new Error('full'));
  old({ [ALIAS]: bytesToBase64(secret) });
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
});

it('does not take a save that kept nothing for a recovery', async () => {
  mockSave.mockResolvedValue(undefined); // says nothing, stores nothing
  old({ [ALIAS]: bytesToBase64(secret) });
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  expect(mockSave.mock.calls.map(([key]: any) => key).filter((key: string) => key !== ALIAS && key !== ID_KEY)).toEqual([]);
});

it('still recovers the secret when the wallet id cannot be read', async () => {
  retrieve.mockImplementation(async (key: string) => {
    if (key === ID_KEY) throw new Error('BLOCK_STORE_UNREADABLE');
    return key === ALIAS ? bytesToBase64(secret) : null;
  });
  expect(await recover()).toEqual(secret);
  expect(mockStore.has(ID_KEY)).toBe(false);
});

it('still recovers the secret when the wallet id cannot be saved', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes(WALLET_ID)) });
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    if (key === ID_KEY) throw new Error('keystore');
    mockStore.set(key, value);
  });
  expect(await recover()).toEqual(secret);
  expect(mockStore.get(ALIAS)).toEqual(secret);
  expect(mockStore.has(ID_KEY)).toBe(false);
});

it('still recovers the secret when the wallet id is damaged', async () => {
  old({ [ALIAS]: bytesToBase64(secret), [ID_KEY]: bytesToBase64(utf8ToBytes('not an id')) });
  expect(await recover()).toEqual(secret);
  expect(mockStore.has(ID_KEY)).toBe(false);
});

it('tells a Block Store that fails or never answers from an empty one', async () => {
  retrieve.mockRejectedValue(new Error('BLOCK_STORE_UNREADABLE'));
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  delete NativeModules.ConfioBlockStore;
  await expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  jest.useFakeTimers();
  NativeModules.ConfioBlockStore = { retrieve: () => new Promise(() => {}) };
  const pending = expect(recover()).rejects.toMatchObject({ code: 'unreadable' });
  await jest.advanceTimersByTimeAsync(20_000); // each copy gets its own
  jest.useRealTimers();
  await pending;
  expect(mockSave).not.toHaveBeenCalled();
});

it('does nothing on iOS', async () => {
  (Platform as any).OS = 'ios';
  old({ [ALIAS]: bytesToBase64(secret) });
  expect(await recover()).toBeNull();
  expect(retrieve).not.toHaveBeenCalled();
});

it('a restore for a phone without a key never replaces one that appeared meanwhile', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  const newer = new Uint8Array(32).fill(9);
  mockStore.set(ALIAS, newer);
  await expect(candidate.persist({ onlyIfAbsent: true })).rejects.toMatchObject({ code: 'mismatch' });
  expect(mockStore.get(ALIAS)).toEqual(newer);
  mockStore.delete(ALIAS);
  await candidate.persist({ onlyIfAbsent: true });
  expect(mockStore.get(ALIAS)).toEqual(secret);
  // A sign-in, which checked the registration, may still replace it.
  mockStore.set(ALIAS, newer);
  await candidate.persist();
  expect(mockStore.get(ALIAS)).toEqual(secret);
});

it('a restore for a missing key never writes over an entry that turned up corrupt', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  const corrupt = new Uint8Array(4).fill(1);
  mockStore.set(ALIAS, corrupt);
  await expect(candidate.persist({ onlyIfAbsent: true })).rejects.toThrow();
  expect(mockStore.get(ALIAS)).toEqual(corrupt);
  await candidate.persist(); // a sign-in still repairs it
  expect(mockStore.get(ALIAS)).toEqual(secret);
});

it('writes nothing for a session that ended before the save', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  mockSave.mockClear();
  expect(await candidate.persist({ onlyIfAbsent: true, stillWanted: async () => false })).toBe(false);
  expect(mockSave).not.toHaveBeenCalled();
});

it('makes no further copy of a key already there once the person stopped while it was read', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockSave.mockClear();
  // Yes before and after taking the lock; the third answer follows the read.
  const stillWanted = jest.fn().mockResolvedValue(false).mockResolvedValueOnce(true).mockResolvedValueOnce(true);
  expect(await candidate.persist({ onlyIfAbsent: true, stillWanted })).toBe(false);
  expect(stillWanted).toHaveBeenCalledTimes(3);
  expect(mockSave).not.toHaveBeenCalled();
});

it('writes nothing for a session that ended while the save waited for another one', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  const save = mockSave.getMockImplementation()!;
  let reached!: () => void;
  let resume!: () => void;
  const holding = new Promise<void>(resolve => { reached = resolve; });
  const held = new Promise<void>(resolve => { resume = resolve; });
  const written: string[] = [];
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    written.push(key);
    if (key === ID_KEY) { reached(); await held; }
    return save(key, value);
  });
  const first = candidate.persist(); // holds the lock
  await holding;
  let signedIn = true;
  let asked!: () => void;
  const started = new Promise<void>(resolve => { asked = resolve; });
  const second = candidate.persist({ onlyIfAbsent: true, stillWanted: async () => { asked(); return signedIn; } });
  await started;
  signedIn = false;
  resume();
  expect(await first).toBe(true);
  const byFirst = written.length;
  expect(await second).toBe(false);
  expect(written).toHaveLength(byFirst);
  expect(written.filter(key => key === ID_KEY)).toHaveLength(1);
});

it('does not write the key when it is no longer the registered one after the other writes', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const confirmRegistered = jest.fn(async () => {
    expect(mockStore.has(ID_KEY)).toBe(true); // asked last
    throw new Error('changed');
  });
  await expect(candidate.persist({ onlyIfAbsent: true, confirmRegistered })).rejects.toThrow('changed');
  expect(mockStore.size).toBe(0); // no copy of the key, nor a note about it
});

it('does not write the key when the session ends during the writes before it', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const save = mockSave.getMockImplementation()!;
  let resume!: () => void;
  let reached!: () => void;
  const writing = new Promise<void>(resolve => { reached = resolve; });
  const held = new Promise<void>(resolve => { resume = resolve; });
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    if (key === ID_KEY) { reached(); await held; }
    return save(key, value);
  });
  let signedIn = true;
  const saving = candidate.persist({ onlyIfAbsent: true, stillWanted: async () => signedIn });
  await writing;
  signedIn = false;
  resume();
  expect(await saving).toBe(false);
  expect(mockStore.size).toBe(0); // no copy of the key, nor a note about it
});

it('puts back what was noted about the wallet before a refused restore', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const before = utf8ToBytes(WALLET_ID);
  mockStore.set(ID_KEY, before);
  let during: Uint8Array | undefined;
  expect(await candidate.persist({ onlyIfAbsent: true, confirmRegistered: async () => {
    during = mockStore.get(ID_KEY);
    return false;
  } })).toBe(false);
  expect(during).not.toEqual(before);
  expect([...mockStore.entries()]).toEqual([[ID_KEY, before]]);
});

it('a save that fails before the key leaves the phone without one, to be tried again', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const save = mockSave.getMockImplementation()!;
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    if (key === ID_KEY) throw new Error('keystore busy');
    return save(key, value);
  });
  await expect(candidate.persist({ onlyIfAbsent: true })).rejects.toThrow('keystore busy');
  expect(mockStore.size).toBe(0);
  mockSave.mockImplementation(save);
  expect(await candidate.persist({ onlyIfAbsent: true })).toBe(true);
  expect(mockStore.get(ALIAS)).toEqual(secret);
});

it.each([
  ['is refused', async () => { throw new Error('full'); }, false],
  ['stores nothing', async () => {}, false],
  ['fails after storing it', async () => { mockStore.set(ALIAS, secret); throw new Error('busy'); }, true],
])('notes about the wallet follow what became of a key whose save %s', async (_name, saveKey, kept) => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const before = utf8ToBytes(WALLET_ID);
  mockStore.set(ID_KEY, before);
  const save = mockSave.getMockImplementation()!;
  mockSave.mockImplementation((key: string, value: Uint8Array) => (key === ALIAS ? saveKey() : save(key, value)));
  await expect(candidate.persist({ onlyIfAbsent: true })).rejects.toThrow();
  expect(mockStore.has(ALIAS)).toBe(kept);
  if (kept) expect(mockStore.get(ID_KEY)).not.toEqual(before);
  else expect(mockStore.get(ID_KEY)).toEqual(before);
});

it.each([
  ['a restore stops at', { onlyIfAbsent: true }, false],
  ['a sign-in that may be refused stops at', { confirmRegistered: async () => true }, false],
  ['an ordinary sign-in goes on past', undefined, true],
])('%s a wallet id that cannot be read, and so not put back', async (_name, options, goesOn) => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const before = utf8ToBytes(WALLET_ID);
  mockStore.set(ID_KEY, before);
  mockStrict.mockImplementation(async (key: string) => {
    if (key === ID_KEY) throw new Error('locked');
    return mockStore.get(key) ?? null;
  });
  expect(await candidate.persist(options).catch(() => false)).toBe(goesOn);
  expect(mockStore.has(ALIAS)).toBe(goesOn);
  if (!goesOn) expect(mockStore.get(ID_KEY)).toEqual(before);
});

it('writes no note once the person stopped while the old one was read', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  mockSave.mockClear();
  let open = true;
  mockStrict.mockImplementation(async (key: string) => {
    if (key === ID_KEY) open = false;
    return mockStore.get(key) ?? null;
  });
  expect(await candidate.persist({ onlyIfAbsent: true, stillWanted: async () => open })).toBe(false);
  expect(open).toBe(false);
  expect(mockSave).not.toHaveBeenCalled();
});

it('a restore is not reported as failed for want of the second copy', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const save = mockSave.getMockImplementation()!;
  let refused = 0;
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => {
    if (key !== ALIAS && key !== ID_KEY) { refused += 1; throw new Error('keystore busy'); }
    return save(key, value);
  });
  expect(await candidate.persist({ onlyIfAbsent: true })).toBe(true);
  expect(refused).toBe(1);
  expect(mockStore.get(ALIAS)).toEqual(secret);
});

it.each(['ends', 'cannot be read'])('a saved key counts as saved, with no second copy, when the session %s meanwhile', async how => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const read = mockStrict.getMockImplementation()!;
  let over = false;
  mockStrict.mockImplementation(async (key: string) => {
    const value = await read(key);
    if (key === ALIAS && value) over = true; // while the key is read back
    return value;
  });
  expect(await candidate.persist({ onlyIfAbsent: true, stillWanted: async () => {
    if (over && how !== 'ends') throw new Error('keystore busy');
    return !over;
  } })).toBe(true);
  expect(over).toBe(true);
  expect([...mockStore.keys()].sort()).toEqual([ALIAS, ID_KEY].sort());
});

it('writes the key right after the last question, with nothing in between', async () => {
  mockStore.set(ALIAS, secret);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  const order: string[] = [];
  const [save, read] = [mockSave.getMockImplementation()!, mockStrict.getMockImplementation()!];
  mockSave.mockImplementation(async (key: string, value: Uint8Array) => { order.push(`save ${key}`); return save(key, value); });
  mockStrict.mockImplementation(async (key: string) => { order.push(`read ${key}`); return read(key); });
  const { apolloClient } = require('../../apollo/client');
  for (const ask of ['query', 'mutate']) apolloClient[ask].mockImplementation(async () => { order.push(ask); return {}; });
  await candidate.persist({ onlyIfAbsent: true, stillWanted: async () => { order.push('wanted'); return true; },
    confirmRegistered: async () => {
      order.push('asked');
      setImmediate(() => order.push('waited')); // before anything native could answer
      return true;
    } });
  await new Promise<void>(resolve => setImmediate(() => resolve()));
  // Every storage read and write, question and request there is.
  expect(order.slice(order.indexOf('asked'), order.indexOf('asked') + 2)).toEqual(['asked', `save ${ALIAS}`]);
  expect(order.indexOf('waited')).toBeGreaterThan(order.indexOf(`save ${ALIAS}`));
});

it('never writes over a wallet a sign-in saved while it was looking', async () => {
  const signedIn = new Uint8Array(32).fill(9);
  mockStore.set(ALIAS, signedIn);
  const candidate = (await getSignInWalletCandidate(SUB))!;
  mockStore.delete(ALIAS);
  old({ [ALIAS]: bytesToBase64(secret) });
  // The recovery finds the alias empty, and its answer is held back while the
  // sign-in tries to save: it must not even look before the recovery is done.
  let seenEmpty!: () => void;
  let answer!: () => void;
  const looked = new Promise<void>(resolve => { seenEmpty = resolve; });
  const held = new Promise<void>(resolve => { answer = resolve; });
  mockStrict.mockImplementationOnce(async () => { seenEmpty(); await held; return null; });
  const recovery = recover();
  await looked;
  mockStrict.mockClear();
  const saving = candidate.persist();
  // Nothing here takes longer than a turn: unlocked, it would be done by now.
  for (let turn = 0; turn < 50; turn += 1) await new Promise<void>(resolve => setImmediate(() => resolve()));
  expect(mockStrict).not.toHaveBeenCalled();
  expect(mockSave).not.toHaveBeenCalled();
  answer();
  expect(await recovery).toEqual(secret);
  await saving;
  expect(mockSave.mock.calls.filter(([key]: any) => key === ALIAS).map(([, value]: any) => value)).toEqual([secret, signedIn]);
  expect(mockStore.get(ALIAS)).toEqual(signedIn);
});

it('tells a Keystore that did not take the key from a Block Store that could not be read', async () => {
  const { RecoveredKeyNotSavedError } = require('../walletRecoveryErrors');
  old({ [ALIAS]: bytesToBase64(secret) });
  mockSave.mockRejectedValue(new Error('keystore'));
  await expect(recover()).rejects.toBeInstanceOf(RecoveredKeyNotSavedError);
  retrieve.mockRejectedValue(new Error('unreadable'));
  const unread = await recover().catch(error => error);
  expect(unread).toMatchObject({ code: 'unreadable' });
  expect(unread).not.toBeInstanceOf(RecoveredKeyNotSavedError);
});
