/**
 * Regression tests for the Drive backup sync contract of getOrCreateMasterSecret.
 *
 * Incident (user 10090, 2026-07-02): enableDriveBackup() called
 * getOrCreateMasterSecret with requireCloudSync: true, but the verified-local
 * fast path returned before Section 4 (CLOUD SYNC), so no file was ever
 * uploaded to Drive while the server was told "backup verified". When the
 * device Keystore was wiped (first-time screen-lock enrollment on MIUI), the
 * user was permanently locked out: existing account + no local secret + empty
 * Drive.
 */
import { sha256 } from '@noble/hashes/sha256';
import { Buffer } from 'buffer';
import { utf8ToBytes, bytesToHex } from '@noble/hashes/utils';
import { bytesToBase64 } from '../../utils/encoding';

const mockMemoryStore = new Map<string, Uint8Array>();

jest.mock('react-native-keychain', () => ({
  setGenericPassword: jest.fn(),
  getGenericPassword: jest.fn().mockResolvedValue(false),
  resetGenericPassword: jest.fn(),
  getInternetCredentials: jest.fn().mockResolvedValue(false),
  setInternetCredentials: jest.fn(),
  ACCESSIBLE: { AFTER_FIRST_UNLOCK: 'AfterFirstUnlock' },
}));

jest.mock('react-native-device-info', () => ({
  getDeviceName: jest.fn().mockResolvedValue('Test Device'),
}));

jest.mock('../../apollo/client', () => ({
  apolloClient: {
    mutate: jest.fn().mockResolvedValue({ data: {} }),
    query: jest.fn().mockResolvedValue({ data: {} }),
  },
  AUTH_KEYCHAIN_SERVICE: 'test_auth_service',
  AUTH_KEYCHAIN_USERNAME: 'test_auth_user',
}));

jest.mock('../../apollo/queries', () => ({
  REPORT_BACKUP_STATUS: {},
}));

jest.mock('../analyticsService', () => ({
  AnalyticsService: {
    logBackupAttempt: jest.fn(),
    logBackupFailed: jest.fn(),
    logBackupSuccess: jest.fn(),
  },
}));

jest.mock('../../utils/keychainInternetCredentials', () => ({
  softClearInternetCredentials: jest.fn(),
}));

jest.mock('../credentialStorage', () => ({
  credentialStorage: {
    storeSecret: jest.fn(async (key: string, secret: Uint8Array) => {
      mockMemoryStore.set(key, secret);
    }),
    retrieveSecret: jest.fn(async (key: string) => mockMemoryStore.get(key) ?? null),
    // Mirrors the real contract: absent -> null, present -> bytes. The strict
    // variant differs only in how it reports read failure and malformed
    // encoding, neither of which this byte-level mock can produce.
    retrieveSecretStrict: jest.fn(async (key: string) => mockMemoryStore.get(key) ?? null),
    deleteSecret: jest.fn(async (key: string) => {
      mockMemoryStore.delete(key);
    }),
  },
}));

jest.mock('../googleDriveStorage', () => ({
  GoogleDriveStorageError: jest.requireActual('../googleDriveStorage').GoogleDriveStorageError,
  googleDriveStorage: {
    generateRecoveryFileIds: jest.fn().mockResolvedValue(['reserved-payload-0001', 'reserved-manifest-0001']),
    listFiles: jest.fn().mockResolvedValue([]),
    listRevisions: jest.fn().mockResolvedValue([]),
    downloadFile: jest.fn().mockRejectedValue(new Error('no files in test Drive')),
    createFile: jest.fn().mockResolvedValue({ id: 'new-file-id' }),
    updateFile: jest.fn().mockResolvedValue({ id: 'updated-file-id' }),
  },
}));

import {
  createWalletReenrollmentDriveAttestation,
  createMissingSignInWalletCandidate as provisionMissingWallet,
  getExistingLocalV2MasterSecret,
  getSignInWalletCandidate,
  getEvmAddressForDisplay,
  getDerivedEvmWallet,
  clearReconciledLegacyWallets,
  getOrCreateMasterSecret,
  reportTerminalRecoveryFailure,
} from '../secureDeterministicWallet';
import type { RecoveryEvidenceSink } from '../walletRecoveryErrors';
import {
  deriveV2AddressPure,
  deriveWalletV2,
  reportBackupStatus,
  SecureDeterministicWalletService,
} from '../secureDeterministicWallet';
import { deriveEvmKeyFromMasterSecret } from '../evmWallet';
import { googleDriveStorage, GoogleDriveStorageError } from '../googleDriveStorage';
import { apolloClient } from '../../apollo/client';

const USER_SUB = '111222333444555666777';
const MASTER_SECRET = new Uint8Array(32).fill(7);
const mockReserveIds = jest.fn(async (_proposed: string[]) => ['reserved-payload-0001', 'reserved-manifest-0001']);
const createMissingSignInWalletCandidate = (subject: string, token: string, registrations: Parameters<typeof provisionMissingWallet>[2]) =>
  provisionMissingWallet(subject, token, registrations, mockReserveIds);

const subjectAlias = () =>
  `confio_master_secret_v2_${bytesToHex(sha256(utf8ToBytes(USER_SUB)))}`;
const walletIdAlias = () =>
  `confio_wallet_id_v2_${bytesToHex(sha256(utf8ToBytes(USER_SUB)))}`;

const expectedAddress = deriveV2AddressPure(MASTER_SECRET, {
  accountType: 'personal',
  accountIndex: 0,
});

describe('sign-in canonical wallet recovery', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockMemoryStore.clear();
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
  });

  describe('duplicate backups', () => {
    // Drive does not keep file names unique, and the backup writer used to
    // create by name, so an account can hold twins of its manifest or its
    // payload. User 2785 is locked out on every device by exactly this
    // shape: sign-in used to refuse any second file outright.
    const OTHER_SECRET = new Uint8Array(32).fill(19);
    const personal = { accountType: 'personal' as const, accountIndex: 0 };
    const otherAddress = deriveV2AddressPure(OTHER_SECRET, personal);
    const AES = require('crypto-js/aes');
    const encrypt = (secret: Uint8Array) =>
      AES.encrypt(bytesToBase64(secret), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const anchoredTo = (algorandAddress: string) => [{ ...personal, algorandAddress }];

    // Each manifest names a wallet id; each id has the payload bodies given.
    const drive = (layout: Array<{ manifestId: string; walletId: string; modifiedTime: string }>,
                   payloads: Record<string, string[]>) => {
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) => {
        if (name === 'confio_wallet_manifest_v2.json') {
          return layout.map(entry => ({ id: entry.manifestId, name, modifiedTime: entry.modifiedTime }));
        }
        const match = /^confio_wallet_v2_(.+)\.enc$/.exec(name || '');
        if (match) return (payloads[match[1]] || []).map((_body, index) => ({ id: `${match[1]}#${index}`, name }));
        return [];
      });
      (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) => {
        const manifest = layout.find(entry => entry.manifestId === id);
        if (manifest) return JSON.stringify({ wallets: [{ id: manifest.walletId }] });
        const [walletId, index] = id.split('#');
        return payloads[walletId][Number(index)];
      });
    };

    it('recovers twin manifests of the registered wallet, which used to lock the user out on every device', async () => {
      // Sign-in always has the registered addresses by this point.
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-13T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w1', modifiedTime: '2026-10-14T01:45:00Z' },
      ], { w1: [encrypt(MASTER_SECRET)] });

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      });

      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('recovers twin payloads only when they are the registered wallet', async () => {
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }],
        { w1: [encrypt(MASTER_SECRET), encrypt(MASTER_SECRET)] });

      // With nothing to check them against, twins prove nothing: refuse.
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'unreadable' });
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      });
      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('never lets agreeing twins replace a different registered wallet', async () => {
      // Every twin reads cleanly and they agree - but on a wallet the account
      // does not have. Adopting would make reconciliation replace the
      // registration. A single clean backup may do that; duplicates may not.
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w1', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: [encrypt(OTHER_SECRET)] });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      })).rejects.toMatchObject({ code: 'unreadable' });
    });

    it('does not adopt a readable twin when the registered wallet\'s payload is missing', async () => {
      // Manifest m-registered names the real wallet, whose payload is gone.
      // The readable twin is a different wallet. Counting a missing payload
      // as "read cleanly" adopted it - and reconciliation would then have
      // replaced the registration and stranded the funds.
      drive([
        { manifestId: 'm-registered', walletId: 'w-registered', modifiedTime: '2026-10-13T00:00:00Z' },
        { manifestId: 'm-stranger', walletId: 'w-stranger', modifiedTime: '2026-10-14T00:00:00Z' },
      ], { 'w-stranger': [encrypt(OTHER_SECRET)] });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      })).rejects.toMatchObject({ code: 'unreadable' });
    });

    it('reads each file once when twin manifests name the same wallet', async () => {
      // Three manifests, one wallet id, three identical payloads: six files.
      // Counting visits (3 x 3) tripped the bound and described each
      // payload three times.
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-12T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w1', modifiedTime: '2026-10-13T00:00:00Z' },
        { manifestId: 'm3', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
      ], { w1: [encrypt(MASTER_SECRET), encrypt(MASTER_SECRET), encrypt(MASTER_SECRET)] });
      const evidenceSink: RecoveryEvidenceSink = {};

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress), evidenceSink,
      });

      expect(wallet?.algorandAddress).toBe(expectedAddress);
      expect(evidenceSink.current!.inventory).toHaveLength(6);
      const payloadReads = (googleDriveStorage.downloadFile as jest.Mock).mock.calls
        .filter(([, id]: [string, string]) => id.startsWith('w1#'));
      expect(payloadReads).toHaveLength(3);
    });

    it('still shows the file that tripped the bound when it refuses', async () => {
      // Seven distinct payloads: one more than the bound. Recording files
      // only as they were read hid exactly the one that caused the refusal.
      const seven = Array.from({ length: 7 }, (_unused, n) => encrypt(new Uint8Array(32).fill(40 + n)));
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }], { w1: seven });
      const evidenceSink: RecoveryEvidenceSink = {};

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress), evidenceSink,
      })).rejects.toMatchObject({ code: 'unreadable' });

      const payloads = (evidenceSink.current!.inventory as any[]).filter(entry => entry.shape === 'payload');
      expect(payloads).toHaveLength(7);
    });

    it('refuses an oversized Drive before downloading any payload, across manifests', async () => {
      // Three payloads under one wallet, four under another: seven files.
      // Checking the bound per manifest downloaded the first three before
      // the second listing tripped it.
      const many = (seed: number, count: number) =>
        Array.from({ length: count }, (_unused, n) => encrypt(new Uint8Array(32).fill(seed + n)));
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: many(50, 3), w2: many(60, 4) });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      })).rejects.toMatchObject({ code: 'unreadable' });

      const payloadReads = (googleDriveStorage.downloadFile as jest.Mock).mock.calls
        .filter(([, id]: [string, string]) => id.includes('#'));
      expect(payloadReads).toHaveLength(0);
    });

    it('still shows the files it never reached when a download fails', async () => {
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }],
        { w1: [encrypt(MASTER_SECRET), encrypt(MASTER_SECRET), encrypt(MASTER_SECRET)] });
      const failure = Object.assign(new Error('drive down'), { name: 'GoogleDriveStorageError' });
      const download = googleDriveStorage.downloadFile as jest.Mock;
      const original = download.getMockImplementation()!;
      download.mockImplementation(async (token: string, id: string) => {
        if (id === 'w1#1') throw failure;
        return original(token, id);
      });
      const evidenceSink: RecoveryEvidenceSink = {};

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress), evidenceSink,
      })).rejects.toBe(failure);

      const outcomes = (evidenceSink.current!.inventory as any[])
        .filter(entry => entry.shape === 'payload')
        .map(entry => entry.outcome);
      expect(outcomes).toEqual(['decrypted', 'download_failed', 'unknown']);
    });

    it('adopts the newest manifest\'s wallet id, so every device converges on one file', async () => {
      drive([
        { manifestId: 'm-old', walletId: 'w-old', modifiedTime: '2026-10-01T00:00:00Z' },
        { manifestId: 'm-new', walletId: 'w-new', modifiedTime: '2026-10-14T00:00:00Z' },
      ], { 'w-old': [encrypt(MASTER_SECRET)], 'w-new': [encrypt(MASTER_SECRET)] });

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      });
      await wallet!.persist();

      const { credentialStorage } = require('../credentialStorage');
      const storedIds = (credentialStorage.storeSecret as jest.Mock).mock.calls
        .filter(([key]: [string]) => key.startsWith('confio_wallet_id_v2_'))
        .map(([, value]: [string, Uint8Array]) => new TextDecoder().decode(value));
      expect(storedIds).toEqual(['w-new']);
    });

    it('chooses the registered wallet when twins hold different secrets', async () => {
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: [encrypt(OTHER_SECRET)], w2: [encrypt(MASTER_SECRET)] });

      // The newest manifest holds the OTHER wallet. Adopting it would make
      // reconciliation replace the registration and strand the funds.
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      });

      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('refuses different secrets when none is the registered wallet', async () => {
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: [encrypt(OTHER_SECRET)], w2: [encrypt(new Uint8Array(32).fill(23))] });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      })).rejects.toMatchObject({ code: 'unreadable' });
    });

    it('refuses different secrets when there is no registered wallet to choose by', async () => {
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: [encrypt(OTHER_SECRET)], w2: [encrypt(MASTER_SECRET)] });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'unreadable' });
    });

    it('does not trust a readable twin beside an unreadable one unless it is the registered wallet', async () => {
      // The unreadable twin could hold anything, including the real wallet.
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }],
        { w1: [encrypt(OTHER_SECRET), 'corrupt payload'] });

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'unreadable' });
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      })).rejects.toMatchObject({ code: 'unreadable' });

      // ...but the registered wallet beside a corrupt twin is recoverable.
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }],
        { w1: ['corrupt payload', encrypt(MASTER_SECRET)] });
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
        anchors: anchoredTo(expectedAddress),
      });
      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('never turns unreadable twins into a missing backup, which would let provisioning run', async () => {
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], {});

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'unreadable' });
    });

    it('still reports one clean manifest that points at nothing as missing', async () => {
      drive([{ manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' }], {});

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'missing' });
    });

    it('requires the primary account to be anchored before choosing', async () => {
      // Mirrors reconciliation: a sibling match must not stand in for the
      // primary account.
      drive([
        { manifestId: 'm1', walletId: 'w1', modifiedTime: '2026-10-14T00:00:00Z' },
        { manifestId: 'm2', walletId: 'w2', modifiedTime: '2026-10-13T00:00:00Z' },
      ], { w1: [encrypt(OTHER_SECRET)], w2: [encrypt(MASTER_SECRET)] });
      const siblingOnly = [{
        accountType: 'personal' as const, accountIndex: 1,
        algorandAddress: deriveV2AddressPure(MASTER_SECRET, { accountType: 'personal', accountIndex: 1 }),
      }];

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: siblingOnly }))
        .rejects.toMatchObject({ code: 'unreadable' });
      expect(otherAddress).not.toBe(expectedAddress);
    });
  });

  describe('registered wallet recovered from Drive history', () => {
    // User 2785's shape: four twin manifests and payloads that all decrypt,
    // none to the registered wallet - whose key was in Drive (migration
    // confirmed it before sweeping) and was overwritten in place by a later
    // write. Drive keeps earlier revisions; the current-files reader does not
    // look at them.
    const OTHER_SECRET = new Uint8Array(32).fill(19);
    const personal = { accountType: 'personal' as const, accountIndex: 0 };
    const AES = require('crypto-js/aes');
    const encrypt = (secret: Uint8Array) =>
      AES.encrypt(bytesToBase64(secret), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const registered = [{ ...personal, algorandAddress: expectedAddress }];
    type Rev = { id: string; content: string; modifiedTime: string };
    type File = { id: string; name: string; content: string; modifiedTime: string; trashed?: boolean; revisions?: Rev[] };
    let files: File[];

    const install = () => {
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(
        async (_t: string, name?: string, trashed = false) =>
          files.filter(f => !!f.trashed === trashed && (!name || f.name === name))
            .map(f => ({ id: f.id, name: f.name, modifiedTime: f.modifiedTime })));
      (googleDriveStorage.listRevisions as jest.Mock).mockImplementation(async (_t: string, fileId: string) =>
        (files.find(f => f.id === fileId)?.revisions || []).map(r => ({ id: r.id, modifiedTime: r.modifiedTime })));
      (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(
        async (_t: string, fileId: string, revisionId?: string) => {
          const file = files.find(f => f.id === fileId)!;
          return revisionId ? file.revisions!.find(r => r.id === revisionId)!.content : file.content;
        });
      (googleDriveStorage.createFile as jest.Mock).mockImplementation(async (_t: string, name: string, content: string) => {
        const id = `created-${files.length}`;
        files.push({ id, name, content, modifiedTime: '2026-10-14T09:00:00Z' });
        return id;
      });
    };
    const overwritten = (): File[] => [
      manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
      manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
      {
        id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
        revisions: [{ id: 'r1', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }],
      },
    ];
    const manifest = (id: string, walletId: string, modifiedTime: string): File =>
      ({ id, name: 'confio_wallet_manifest_v2.json', content: JSON.stringify({ wallets: [{ id: walletId }] }), modifiedTime });

    it('recovers the registered wallet from an earlier revision of an overwritten payload', async () => {
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
        {
          id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
          // The registered key, as written at migration and later overwritten.
          revisions: [{ id: 'r1', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }],
        },
      ];
      install();

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });

      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it.each([
      ['it was never listed', () => []],
      ['the list names another file', () => [manifest('m1', 'gone', '2026-10-14T02:00:00Z')]],
    ])('finds the registered wallet in Drive although %s, only when asked to', async (_name, manifests) => {
      files = [...manifests(), {
        id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
      }];
      install();
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toMatchObject({ code: 'missing' });
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered, searchUnlisted: true });
      expect(wallet?.algorandAddress).toBe(expectedAddress);
      // Someone else's file is still nobody's answer.
      // And neither it nor a damaged one is "no backup".
      for (const [content, code] of [[encrypt(OTHER_SECRET), 'mismatch'], ['damaged', 'unreadable']]) {
        files[files.length - 1].content = content;
        await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered, searchUnlisted: true }))
          .rejects.toMatchObject({ code });
      }
      files.pop();
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered, searchUnlisted: true }))
        .rejects.toMatchObject({ code: 'missing' });
    });

    it('calls an older backup of another wallet a mismatch, so that a reconnect looks further', async () => {
      files = [{ id: 'l1', name: `confio_master_secret_v2_${bytesToHex(sha256(utf8ToBytes(USER_SUB)))}.json`, content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z' }, {
        id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
      }];
      install();
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { legacyRegistrations: registered }))
        .rejects.toMatchObject({ code: 'mismatch' });
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered, searchUnlisted: true });
      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('gives a recovered key a fresh wallet id, so the next backup cannot overwrite the other secret', async () => {
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
        {
          id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
          revisions: [{ id: 'r1', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }],
        },
      ];
      install();

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      await wallet!.persist();

      const { credentialStorage } = require('../credentialStorage');
      const storedIds = (credentialStorage.storeSecret as jest.Mock).mock.calls
        .filter(([key]: [string]) => key.startsWith('confio_wallet_id_v2_'))
        .map(([, value]: [string, Uint8Array]) => new TextDecoder().decode(value));
      expect(storedIds).toHaveLength(1);
      expect(storedIds[0]).not.toBe('w1');
    });

    it('recovers from a single corrupt current payload when a revision holds the registered wallet', async () => {
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        {
          id: 'p1', name: 'confio_wallet_v2_w1.enc', content: 'corrupt payload', modifiedTime: '2026-10-14T02:00:00Z',
          revisions: [{ id: 'r1', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-13T00:00:00Z' }],
        },
      ];
      install();

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });

      expect(wallet?.algorandAddress).toBe(expectedAddress);
    });

    it('still refuses when no revision holds the registered wallet, and reports what history held', async () => {
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
        {
          id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
          revisions: [{ id: 'r1', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }],
        },
      ];
      install();
      const evidenceSink: RecoveryEvidenceSink = {};

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered, evidenceSink }))
        .rejects.toMatchObject({ code: 'unreadable' });

      const shapes = (evidenceSink.current!.inventory as any[]).map(entry => entry.shape);
      expect(shapes).toContain('revision');
    });

    it('never searches history without a registered address to match', async () => {
      // Unanchored, the history search adopts the oldest backup, whoever's.
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
        {
          id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z',
          revisions: [{ id: 'r1', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }],
        },
      ];
      install();

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token'))
        .rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.listRevisions).not.toHaveBeenCalled();
    });

    it('writes nothing, in Drive or here, for a session that ended before or during the save', async () => {
      files = overwritten();
      install();
      const { credentialStorage } = require('../credentialStorage');
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      (credentialStorage.storeSecret as jest.Mock).mockClear();
      expect(await wallet!.persist({ onlyIfAbsent: true, stillWanted: async () => false })).toBe(false);
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();

      // Signed out while the backup was being uploaded.
      expect(await wallet!.persist({
        onlyIfAbsent: true,
        stillWanted: async () => !(googleDriveStorage.createFile as jest.Mock).mock.calls.length,
      })).toBe(false);
      expect(googleDriveStorage.createFile).toHaveBeenCalledTimes(1); // no manifest after it
      expect(credentialStorage.storeSecret).not.toHaveBeenCalled();
    });

    it.each([
      ['another wallet was registered', async () => { throw new Error('changed'); }, false],
      ['the person stopped', async () => false, false],
      ['another wallet was registered', async () => { throw new Error('changed'); }, true],
      ['the person stopped', async () => false, true],
    ])('does not list the backup in Drive when %s before or during its upload', async (_name, refuse, during) => {
      let asked = 0;
      const confirmRegistered = async () => { asked += 1; return during && asked === 1 ? true : refuse(); };
      files = overwritten();
      install();
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      const { credentialStorage } = require('../credentialStorage');
      (credentialStorage.storeSecret as jest.Mock).mockClear();
      expect(await wallet!.persist({ onlyIfAbsent: true, confirmRegistered }).catch((e: Error) => e.message)).not.toBe(true);
      expect((googleDriveStorage.createFile as jest.Mock).mock.calls.map(([, name]) => name))
        .toEqual(during ? [expect.stringMatching(/^confio_wallet_v2_.*\.enc$/)] : []);
      expect(credentialStorage.storeSecret).not.toHaveBeenCalled();
    });

    it.each([true, false])('looks on past a file Google refuses, and names the refusal only when nothing is found (%s)', async found => {
      files = overwritten();
      install();
      const refused = Object.assign(new Error('403'), { name: 'GoogleDriveStorageError', status: 403, reason: 'authError' });
      const list = (googleDriveStorage.listFiles as jest.Mock).getMockImplementation()!;
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (...args: any[]) => {
        if (args[2]) throw refused; // the bin
        return list(...args);
      });
      if (!found) (googleDriveStorage.listRevisions as jest.Mock).mockResolvedValue([]);
      const search = getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      if (found) expect((await search)?.algorandAddress).toBe(expectedAddress);
      else await expect(search).rejects.toBe(refused); // the caller renews the access on it
    });

    it.each([
      ['a quota', [[403, 'userRateLimitExceeded']], 0],
      ['a policy', [[403, 'domainPolicy']], 0],
      ['too many requests', [[429, 'rateLimitExceeded']], 0],
      ['a permission rather than the quota met before it', [[403, 'userRateLimitExceeded'], [403, 'authError']], 1],
      ['a permission rather than the quota met after it', [[403, 'authError'], [403, 'userRateLimitExceeded']], 0],
    ])('names %s when that is why nothing was found', async (_name, answers, expected) => {
      files = overwritten();
      install();
      const refusals = (answers as [number, string][]).map(([status, reason]) =>
        Object.assign(new Error(reason), { name: 'GoogleDriveStorageError', status, reason }));
      const list = (googleDriveStorage.listFiles as jest.Mock).getMockImplementation()!;
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (...args: any[]) => {
        if (args[2]) throw refusals[0]; // the bin, read before the revisions
        return list(...args);
      });
      if (refusals[1]) (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(refusals[1]);
      else (googleDriveStorage.listRevisions as jest.Mock).mockResolvedValue([]);
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toBe(refusals[expected as number]);
    });

    it('makes the recovered key a current backup before recording it as backed up', async () => {
      // Revisions expire. Acknowledging a key whose only copy is a revision
      // would lock this user out again the day that revision is purged.
      files = overwritten();
      install();

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      await wallet!.persist();

      // Created, never updated: every existing file may hold another wallet.
      expect(googleDriveStorage.updateFile).not.toHaveBeenCalled();
      const created = (googleDriveStorage.createFile as jest.Mock).mock.calls.map(([, name]) => name);
      expect(created).toHaveLength(2);
      expect(created[1]).toBe('confio_wallet_manifest_v2.json');
      const { credentialStorage } = require('../credentialStorage');
      const receiptOrder = (credentialStorage.storeSecret as jest.Mock).mock.invocationCallOrder[0];
      const createOrder = (googleDriveStorage.createFile as jest.Mock).mock.invocationCallOrder;
      expect(Math.max(...createOrder)).toBeLessThan(receiptOrder);

      // The next sign-in finds it among the CURRENT files, with no history.
      (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(new Error('history not needed'));
      const again = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      expect(again?.algorandAddress).toBe(expectedAddress);
      // Under the id the device now stores, so later backups go to that file.
      const storedId = (credentialStorage.storeSecret as jest.Mock).mock.calls
        .filter(([key]: [string]) => key.startsWith('confio_wallet_id_v2_'))
        .map(([, value]: [string, Uint8Array]) => new TextDecoder().decode(value))[0];
      expect(created[0]).toBe(`confio_wallet_v2_${storedId}.enc`);
    });

    it('records nothing when the restored backup does not read back as the recovered key', async () => {
      files = overwritten();
      install();
      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      (googleDriveStorage.createFile as jest.Mock).mockImplementation(async (_t: string, name: string) => {
        files.push({ id: 'garbled', name, content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T09:00:00Z' });
        return 'garbled';
      });

      await expect(wallet!.persist()).rejects.toMatchObject({ code: 'unexpected' });

      const { credentialStorage } = require('../credentialStorage');
      expect(credentialStorage.storeSecret).not.toHaveBeenCalled();
      // No manifest names a payload that failed verification.
      expect((googleDriveStorage.createFile as jest.Mock).mock.calls).toHaveLength(1);
    });

    it('recovers user 2785\'s shape: four manifests, four other wallets, the key in a revision', async () => {
      files = [
        ...[1, 2, 3, 4].map(n => manifest(`m${n}`, `w${n}`, `2026-10-14T0${n}:00:00Z`)),
        ...[1, 2, 3, 4].map(n => ({
          id: `p${n}`, name: `confio_wallet_v2_w${n}.enc`,
          content: encrypt(new Uint8Array(32).fill(20 + n)), modifiedTime: `2026-10-14T0${n}:00:00Z`,
          revisions: n === 3 ? [{ id: 'r3', content: encrypt(MASTER_SECRET), modifiedTime: '2026-10-14T01:45:00Z' }] : [],
        })),
      ];
      install();

      const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      await wallet!.persist();

      expect(wallet?.algorandAddress).toBe(expectedAddress);
      // A second device restoring at the same moment still leaves the next
      // sign-in within the bound.
      const restored = files.filter(f => f.id.startsWith('created-'));
      files.push(...restored.map(f => ({ ...f, id: `${f.id}-twin` })));
      (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(new Error('history not needed'));
      const again = await getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered });
      expect(again?.algorandAddress).toBe(expectedAddress);
    });

    it('does not search history when there is no room to restore a current backup', async () => {
      // Restoring adds a manifest, and so may a second device at the same
      // moment. Past the bound, the next sign-in would refuse as over-bound
      // and never reach history again.
      files = [
        ...Array.from({ length: 5 }, (_, index) => manifest(`m${index}`, 'w1', `2026-10-14T0${index}:00:00Z`)),
        ...overwritten().slice(2),
      ];
      install();

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.listRevisions).not.toHaveBeenCalled();
    });

    it('stops a history search that outgrows its budget and reports it unfinished', async () => {
      files = overwritten();
      files[2].revisions = Array.from({ length: 400 }, (_, index) => ({
        id: `r${index}`, content: encrypt(OTHER_SECRET), modifiedTime: new Date(Date.UTC(2026, 9, 1, 0, index)).toISOString(),
      }));
      install();

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toMatchObject({ code: 'drive_access' });
      const downloads = (googleDriveStorage.downloadFile as jest.Mock).mock.calls.length;
      expect(downloads).toBeLessThan(320);
    });

    it('charges every listing page to the budget, so a slow paginated history still stops', async () => {
      files = overwritten();
      install();
      let now = Date.parse('2026-10-14T10:00:00Z');
      const clock = jest.spyOn(Date, 'now').mockImplementation(() => now);
      let pages = 0;
      (googleDriveStorage.listRevisions as jest.Mock).mockImplementation(
        async (_t: string, _id: string, beforePage?: () => boolean) => {
          // A thousand-page revision listing, ten seconds a page.
          for (let page = 0; page < 1000; page += 1) {
            if (beforePage && !beforePage()) throw new GoogleDriveStorageError('revisions', 0, 'search_budget');
            pages += 1;
            now += 10_000;
          }
          return [];
        });
      try {
        await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
          .rejects.toMatchObject({ code: 'drive_access' });
      } finally {
        clock.mockRestore();
      }
      expect(pages).toBeLessThanOrEqual(12);
    });

    it('charges the manifest listing to the budget too', async () => {
      files = overwritten();
      install();
      let now = Date.parse('2026-10-14T10:00:00Z');
      const clock = jest.spyOn(Date, 'now').mockImplementation(() => now);
      const listFiles = (googleDriveStorage.listFiles as jest.Mock).getMockImplementation()!;
      let manifestPages = 0;
      let searching = false;
      (googleDriveStorage.listRevisions as jest.Mock).mockImplementation(async () => {
        searching = true;
        throw new Error('the search must stop before revisions');
      });
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(
        async (t: string, name?: string, trashed?: boolean, beforePage?: () => boolean) => {
          if (beforePage && name === 'confio_wallet_manifest_v2.json') {
            // The history search's own manifest read: a thousand slow pages.
            for (let page = 0; page < 1000; page += 1) {
              if (!beforePage()) throw new GoogleDriveStorageError('list', 0, 'search_budget');
              manifestPages += 1;
              now += 10_000;
            }
          }
          return listFiles(t, name, trashed);
        });
      try {
        await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
          .rejects.toMatchObject({ code: 'drive_access' });
      } finally {
        clock.mockRestore();
      }
      expect(manifestPages).toBeLessThanOrEqual(12);
      expect(searching).toBe(false);
    });

    it('does not call Drive down when its own limit ends the listing of backups', async () => {
      files = overwritten();
      install();
      const listFiles = (googleDriveStorage.listFiles as jest.Mock).getMockImplementation()!;
      let refused = false;
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(
        async (t: string, name?: string, trashed?: boolean, beforePage?: () => boolean) => {
          if (beforePage && !name && !trashed) {
            refused = true;
            throw new GoogleDriveStorageError('list', 0, 'search_budget');
          }
          return listFiles(t, name, trashed);
        });
      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toMatchObject({ name: 'WalletRecoveryError', code: 'drive_access' });
      expect(refused).toBe(true);
    });

    it('reports a history search that could not finish as a Drive failure', async () => {
      files = [
        manifest('m1', 'w1', '2026-10-14T02:00:00Z'),
        manifest('m2', 'w1', '2026-10-14T03:00:00Z'),
        { id: 'p1', name: 'confio_wallet_v2_w1.enc', content: encrypt(OTHER_SECRET), modifiedTime: '2026-10-14T03:00:00Z' },
      ];
      install();
      (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(new Error('revisions unavailable'));

      await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { anchors: registered }))
        .rejects.toMatchObject({ code: 'drive_access' });
    });
  });

  describe('confirmed missing backup replacement', () => {
    const files = new Map<string, string>();
    const ids = new Map<string, string>();
    const registrations = [{ accountType: 'personal' as const, accountIndex: 0, bscAddress: '0xold' }];
    beforeEach(() => {
      files.clear();
      ids.clear();
      mockReserveIds.mockReset().mockResolvedValue(['reserved-payload-0001', 'reserved-manifest-0001']);
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name) =>
        files.has(name) ? [{ id: [...ids].find(([, value]) => value === name)?.[0] || name }] : []);
      (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_token, id) => {
        const body = files.get(ids.get(id) || id);
        if (body === undefined) throw new GoogleDriveStorageError('download', 404);
        return body;
      });
      (googleDriveStorage.createFile as jest.Mock).mockImplementation(async (_token, name, body, reservedId) => {
        if (reservedId && ids.has(reservedId)) throw new GoogleDriveStorageError('upload', 409);
        files.set(name, body);
        if (reservedId) ids.set(reservedId, name);
        return reservedId || name;
      });
      (googleDriveStorage.updateFile as jest.Mock).mockImplementation(async (_token, id, body) => {
        files.set(ids.get(id) || id, body); return { id };
      });
    });
    afterEach(() => {
      (googleDriveStorage.listFiles as jest.Mock).mockReset().mockResolvedValue([]);
      (googleDriveStorage.downloadFile as jest.Mock).mockReset().mockRejectedValue(new Error('no files in test Drive'));
      (googleDriveStorage.createFile as jest.Mock).mockReset().mockResolvedValue({ id: 'new-file-id' });
      (googleDriveStorage.updateFile as jest.Mock).mockReset().mockResolvedValue({ id: 'updated-file-id' });
    });
    it.each([false, true])('backs up and verifies a replacement, existing local secret: %s', async local => {
      if (local) mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
      const wallet = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(wallet).not.toBeNull();
      // Provisioning never changes active Keychain or publishes receiving addresses.
      expect(mockMemoryStore.get(subjectAlias())).toEqual(local ? MASTER_SECRET : undefined);
      if (local) expect(wallet!.algorandAddress).toBe(expectedAddress);
      const retry = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(retry!.bscAddress).toBe(wallet!.bscAddress);
      expect(googleDriveStorage.createFile).toHaveBeenCalledTimes(2);
      await wallet!.persist();
      expect((await getSignInWalletCandidate(USER_SUB))!.bscAddress).toBe(wallet!.bscAddress);
    });
    it('reuses the staged secret after an interrupted upload', async () => {
      (googleDriveStorage.createFile as jest.Mock).mockRejectedValueOnce(new Error('offline'));
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('offline');
      const staged = [...mockMemoryStore.entries()].find(([name]) => name.startsWith('confio_missing_backup_v1_'))![1];
      const wallet = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(wallet!.bscAddress).toBe(deriveEvmKeyFromMasterSecret(staged, { accountType: 'personal', accountIndex: 0 }).address);
    });
    it('reuses an uploaded payload after manifest creation fails', async () => {
      const create = (googleDriveStorage.createFile as jest.Mock).getMockImplementation()!;
      let failManifest = true;
      (googleDriveStorage.createFile as jest.Mock).mockImplementation(async (token, name, body, reservedId) => {
        if (name === 'confio_wallet_manifest_v2.json' && failManifest) {
          failManifest = false;
          throw new Error('manifest offline');
        }
        return create(token, name, body, reservedId);
      });
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('manifest offline');
      await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect([...files.keys()].filter(name => name.endsWith('.enc'))).toHaveLength(1);
    });
    it('recovers an uploaded wallet even when the staged local copy becomes corrupt', async () => {
      const create = (googleDriveStorage.createFile as jest.Mock).getMockImplementation()!;
      let interrupt = true;
      (googleDriveStorage.createFile as jest.Mock).mockImplementation(async (token, name, body, reservedId) => {
        if (name === 'confio_wallet_manifest_v2.json' && interrupt) {
          interrupt = false;
          throw new Error('interrupted');
        }
        return create(token, name, body, reservedId);
      });
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('interrupted');
      const staging = [...mockMemoryStore.keys()].find(name => name.startsWith('confio_missing_backup_v1_'))!;
      const original = mockMemoryStore.get(staging)!;
      mockMemoryStore.set(staging, new Uint8Array([1]));
      (googleDriveStorage.createFile as jest.Mock).mockClear();
      const wallet = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(wallet!.bscAddress).toBe(deriveEvmKeyFromMasterSecret(original, { accountType: 'personal', accountIndex: 0 }).address);
      expect(googleDriveStorage.createFile).toHaveBeenCalledTimes(1); // Only finish the manifest.
    });
    it('serializes simultaneous provisioning on the same device', async () => {
      const wallets = await Promise.all([
        createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations),
        createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations),
      ]);
      expect(wallets[0]!.bscAddress).toBe(wallets[1]!.bscAddress);
      expect(googleDriveStorage.createFile).toHaveBeenCalledTimes(2);
    });
    it('two isolated device key stores adopt the same create-only Drive winner', async () => {
      // Different aliases simulate separate device-local Keychains and bypass
      // the in-process queue. Both use the same server-elected reservation.
      const wallets = await Promise.all([
        provisionMissingWallet('device-a', 'drive', registrations, mockReserveIds),
        provisionMissingWallet('device-b', 'drive', registrations, mockReserveIds),
      ]);
      expect(wallets[0]!.bscAddress).toBe(wallets[1]!.bscAddress);
      expect(files.size).toBe(2);
      expect(ids.size).toBe(2);
      expect(googleDriveStorage.updateFile).not.toHaveBeenCalled();
    });
    it('does not generate or upload when reservation fails', async () => {
      mockReserveIds.mockRejectedValueOnce(new Error('reservation unavailable'));
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('reservation unavailable');
      expect(mockMemoryStore.size).toBe(0);
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
    it.each([401, 403, 429, 500])('does not generate when the reserved-file read fails with %s', async status => {
      (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValueOnce(new GoogleDriveStorageError('download', status));
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toMatchObject({ status });
      expect(mockMemoryStore.size).toBe(0);
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
    it('does not replace a corrupt reserved payload even without a manifest', async () => {
      files.set('reserved-backup', 'broken');
      ids.set('reserved-payload-0001', 'reserved-backup');
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
      expect(mockMemoryStore.size).toBe(0);
    });
    it('uses the server winner instead of its proposed IDs', async () => {
      mockReserveIds.mockResolvedValueOnce([]).mockResolvedValueOnce(['winning-payload-id', 'winning-manifest-id']);
      await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(googleDriveStorage.generateRecoveryFileIds).toHaveBeenCalledWith('drive');
      expect(ids.has('winning-payload-id')).toBe(true);
      expect(ids.has('reserved-payload-0001')).toBe(false);
    });
    it('does not overwrite a wallet published by another device immediately before manifest save', async () => {
      const incumbent = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      const otherDeviceFiles = new Map(files);
      files.clear();
      ids.clear();
      mockMemoryStore.clear();
      const list = (googleDriveStorage.listFiles as jest.Mock).getMockImplementation()!;
      let manifestReads = 0;
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (token, name) => {
        if (name === 'confio_wallet_manifest_v2.json' && ++manifestReads === 5) {
          for (const [key, value] of otherDeviceFiles) files.set(key, value);
        }
        return list(token, name);
      });
      const recovered = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(recovered!.bscAddress).toBe(incumbent!.bscAddress);
    });
    it('does not generate on Drive access failure', async () => {
      (googleDriveStorage.listFiles as jest.Mock).mockRejectedValueOnce(new Error('unauthorized'));
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('unauthorized');
      expect(mockMemoryStore.size).toBe(0);
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
    it('does not replace an unreadable canonical backup', async () => {
      files.set('confio_wallet_manifest_v2.json', '{broken');
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
    it('does not publish a manifest for an unreadable upload', async () => {
      (googleDriveStorage.downloadFile as jest.Mock)
        .mockRejectedValueOnce(new GoogleDriveStorageError('download', 404)).mockResolvedValue('broken');
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.createFile).toHaveBeenCalledTimes(1);
      expect(mockMemoryStore.get(subjectAlias())).toBeUndefined();
    });
    it('repairs a canonical manifest whose payload is absent', async () => {
      files.set('confio_wallet_manifest_v2.json', JSON.stringify({ wallets: [{ id: 'lost' }] }));
      const wallet = await createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations);
      expect(wallet).not.toBeNull();
      expect(googleDriveStorage.updateFile).toHaveBeenCalledTimes(1);
      expect((await getSignInWalletCandidate(USER_SUB, 'drive'))!.bscAddress).toBe(wallet!.bscAddress);
    });
    it('preserves unreadable legacy material instead of generating', async () => {
      files.set(`${subjectAlias()}.json`, 'broken');
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toMatchObject({ code: 'unreadable' });
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
    it('does not create a wallet when Keychain is inaccessible', async () => {
      const { credentialStorage } = require('../credentialStorage');
      credentialStorage.retrieveSecretStrict.mockRejectedValueOnce(new Error('locked'));
      await expect(createMissingSignInWalletCandidate(USER_SUB, 'drive', registrations)).rejects.toThrow('locked');
      expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    });
  });

  it('Keychain absence does not generate a secret', async () => {
    expect(await getSignInWalletCandidate(USER_SUB)).toBeNull();
    expect(mockMemoryStore.size).toBe(0);
  });

  it('Keychain recovery proves ownership and verifies persistence', async () => {
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const candidate = await getSignInWalletCandidate(USER_SUB);
    expect(candidate?.algorandAddress).toBe(expectedAddress);
    const { secp256k1 } = require('@noble/curves/secp256k1.js');
    const { keccak_256 } = require('@noble/hashes/sha3');
    const signature = Buffer.from(candidate!.sign('challenge').slice(2), 'hex');
    const digest = keccak_256(utf8ToBytes('\x19Ethereum Signed Message:\n9challenge'));
    const publicKey = secp256k1.recoverPublicKey(
      Uint8Array.from([signature[64] - 27, ...signature.subarray(0, 64)]), digest, { prehash: false });
    const uncompressed = secp256k1.Point.fromBytes(publicKey).toBytes(false);
    expect('0x' + bytesToHex(keccak_256(uncompressed.slice(1)).slice(12))).toBe(candidate!.bscAddress.toLowerCase());
    await candidate!.persist();
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
  });

  it('missing canonical backup never falls back to local or generates', async () => {
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token')).rejects.toMatchObject({ code: 'missing' });
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
  });

  it('publishes the recovered receiving address only after durable cache storage', async () => {
    const Keychain = require('react-native-keychain');
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const previous = await getSignInWalletCandidate(USER_SUB);
    await previous!.publish();
    mockMemoryStore.set(subjectAlias(), new Uint8Array(32).fill(29));
    const replacement = await getSignInWalletCandidate(USER_SUB);
    let finishWrite!: (value: boolean) => void;
    Keychain.setGenericPassword.mockImplementationOnce(() => new Promise(resolve => { finishWrite = resolve; }));
    const publishing = replacement!.publish();
    expect(await getEvmAddressForDisplay('personal_0')).toBe(previous!.bscAddress);
    finishWrite(true);
    await publishing;
    expect(Keychain.setGenericPassword).toHaveBeenLastCalledWith('evm_address', replacement!.bscAddress, {
      service: 'confio_evm_address_v1_personal_0',
    });
    expect(await getEvmAddressForDisplay('personal_0')).toBe(replacement!.bscAddress);
  });

  it('shows no address whose session ended while it was being stored', async () => {
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const shown = await getSignInWalletCandidate(USER_SUB);
    await shown!.publish();
    mockMemoryStore.set(subjectAlias(), new Uint8Array(32).fill(29));
    const late = await getSignInWalletCandidate(USER_SUB);
    await late!.publish(() => false);
    expect(await getEvmAddressForDisplay('personal_0')).toBe(shown!.bscAddress);
  });

  it('does not publish a replacement when Keychain rejects the display write', async () => {
    const Keychain = require('react-native-keychain');
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const wallet = await getSignInWalletCandidate(USER_SUB);
    Keychain.setGenericPassword.mockResolvedValueOnce(false);
    await expect(wallet!.publish()).rejects.toThrow('Could not store the active wallet address');
  });

  it('derives and proves each owned account without exposing keys or publishing candidates', async () => {
    const Keychain = require('react-native-keychain');
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const candidate = (await getSignInWalletCandidate(USER_SUB))!;
    const context = { accountType: 'business' as const, accountIndex: 2, businessId: '42' };
    const business = candidate.forAccount(context);
    const nextIndex = candidate.forAccount({ ...context, accountIndex: 3 });
    const otherBusiness = candidate.forAccount({ ...context, businessId: '43' });
    const otherPersonal = candidate.forAccount({ accountType: 'personal', accountIndex: 1 });
    expect(new Set([candidate.bscAddress, business.bscAddress, nextIndex.bscAddress, otherBusiness.bscAddress, otherPersonal.bscAddress]).size).toBe(5);
    expect(business.bscAddress).toBe(deriveEvmKeyFromMasterSecret(MASTER_SECRET, context).address);
    expect(business.algorandAddress).toBe(deriveV2AddressPure(MASTER_SECRET, context));
    expect(Object.keys(business).sort()).toEqual(['algorandAddress', 'bscAddress', 'publish', 'sign']);
    expect(Keychain.setGenericPassword).not.toHaveBeenCalled();
    const { secp256k1 } = require('@noble/curves/secp256k1.js');
    const { keccak_256 } = require('@noble/hashes/sha3');
    const signature = Buffer.from(business.sign('challenge').slice(2), 'hex');
    const digest = keccak_256(utf8ToBytes('\x19Ethereum Signed Message:\n9challenge'));
    const publicKey = secp256k1.recoverPublicKey(
      Uint8Array.from([signature[64] - 27, ...signature.subarray(0, 64)]), digest, { prehash: false });
    const uncompressed = secp256k1.Point.fromBytes(publicKey).toBytes(false);
    expect('0x' + bytesToHex(keccak_256(uncompressed.slice(1)).slice(12))).toBe(business.bscAddress.toLowerCase());
  });

  it('publishes business slots durably without changing the active personal wallet', async () => {
    const Keychain = require('react-native-keychain');
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const candidate = (await getSignInWalletCandidate(USER_SUB))!;
    await candidate.publish();
    const business = candidate.forAccount({ accountType: 'business', accountIndex: 4, businessId: '98' });
    let finishWrite!: (value: boolean) => void;
    Keychain.setGenericPassword.mockImplementationOnce(() => new Promise(resolve => { finishWrite = resolve; }));
    let finished = false;
    const publishing = business.publish().then(() => { finished = true; });
    await Promise.resolve();
    expect(finished).toBe(false);
    finishWrite(true);
    await publishing;
    expect(Keychain.setGenericPassword).toHaveBeenLastCalledWith('evm_address', business.bscAddress, {
      service: 'confio_evm_address_v1_business_98_4',
    });
    expect(await getEvmAddressForDisplay('business_98_4')).toBe(business.bscAddress);
    expect(await getEvmAddressForDisplay('personal_0')).toBe(candidate.bscAddress);
    expect(getDerivedEvmWallet()?.address).toBe(candidate.bscAddress);
  });

  it.each([
    { accountType: 'business', accountIndex: 0 },
    { accountType: 'personal', accountIndex: -1 },
    { accountType: 'personal', accountIndex: 1.5 },
    { accountType: 'personal', accountIndex: 0, businessId: '1' },
  ])('rejects invalid reconciliation context %j', async context => {
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    const candidate = (await getSignInWalletCandidate(USER_SUB))!;
    expect(() => candidate.forAccount(context as any)).toThrow('Invalid wallet account context');
  });

  it('clears retired Algo signing/display caches without deleting master secrets', async () => {
    const Keychain = require('react-native-keychain');
    const { credentialStorage } = require('../credentialStorage');
    const { default: algo } = await import('../algorandService');
    const service = SecureDeterministicWalletService.getInstance() as any;
    service.inMemSeeds.set('legacy-scope', 'old-seed');
    service.currentScope.set('current', 'legacy-scope');
    await algo.setCurrentAddress('old-algo');
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
    mockMemoryStore.set('confio_master_secret_by_address_old', MASTER_SECRET);
    await clearReconciledLegacyWallets([
      { accountType: 'personal', accountIndex: 0 },
      { accountType: 'business', accountIndex: 2, businessId: '44' },
    ]);
    expect(algo.getCurrentAccount()).toBeNull();
    expect(service.inMemSeeds.size).toBe(0);
    expect(service.currentScope.size).toBe(0);
    expect(Keychain.resetGenericPassword.mock.calls).toEqual([
      [{ service: 'com.confio.algorand.addresses.algo_address_personal_0' }],
      [{ service: 'com.confio.algorand.addresses.algo_address_business_44_2' }],
    ]);
    expect(credentialStorage.deleteSecret).not.toHaveBeenCalled();
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
    expect(mockMemoryStore.get('confio_master_secret_by_address_old')).toEqual(MASTER_SECRET);
  });

  it('rejects incomplete retirement cleanup when a cached address survives deletion', async () => {
    const Keychain = require('react-native-keychain');
    Keychain.getGenericPassword.mockResolvedValueOnce({ password: 'retired-algo' });
    await expect(clearReconciledLegacyWallets([{ accountType: 'personal', accountIndex: 0 }]))
      .rejects.toThrow('Could not clear the retired wallet address');
  });

  it('does not widen empty or invalid cleanup scope', async () => {
    const Keychain = require('react-native-keychain');
    await clearReconciledLegacyWallets([]);
    await expect(clearReconciledLegacyWallets([{ accountType: 'business', accountIndex: 0 }]))
      .rejects.toThrow('Invalid wallet account context');
    expect(Keychain.resetGenericPassword).not.toHaveBeenCalled();
  });

  it('recovers the exact old subject-named file only when every registered wallet matches', async () => {
    const opts = { accountType: 'business' as const, accountIndex: 2, businessId: '42' };
    const registrations: NonNullable<Parameters<typeof getSignInWalletCandidate>[2]>['legacyRegistrations'] = [
      { accountType: 'personal' as const, accountIndex: 0, algorandAddress: expectedAddress },
      { ...opts, bscAddress: deriveEvmKeyFromMasterSecret(MASTER_SECRET, opts).address },
    ];
    const backup = require('crypto-js/aes').encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name) => {
      if (name === 'confio_wallet_manifest_v2.json') return [];
      if (name === `${subjectAlias()}.json`) return [{ id: 'legacy' }];
      throw new Error('Unexpected history scan');
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockResolvedValue(backup);
    const recovered = await getSignInWalletCandidate(USER_SUB, 'drive-token', { legacyRegistrations: registrations });
    expect(recovered?.algorandAddress).toBe(expectedAddress);
    expect(mockMemoryStore.size).toBe(0);
    await recovered!.persist();
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    expect(googleDriveStorage.updateFile).not.toHaveBeenCalled();
    expect(googleDriveStorage.listRevisions).not.toHaveBeenCalled();
    registrations[1].bscAddress = '0x' + '12'.repeat(20);
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { legacyRegistrations: registrations }))
      .rejects.toMatchObject({ code: 'mismatch' });
  });

  it('does not recover a legacy file over an existing canonical manifest or without anchors', async () => {
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([{ id: 'manifest' }]);
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
      legacyRegistrations: [{ accountType: 'personal', accountIndex: 0, algorandAddress: expectedAddress }],
    })).rejects.toMatchObject({ code: 'missing' });
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { legacyRegistrations: [] }))
      .rejects.toMatchObject({ code: 'missing' });
    expect(googleDriveStorage.downloadFile).not.toHaveBeenCalled();
  });

  it('ambiguous manifests are refused without uploading', async () => {
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([{ id: 'one' }, { id: 'two' }]);
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token')).rejects.toMatchObject({ code: 'unreadable' });
    expect(mockMemoryStore.size).toBe(0);
  });

  it('reads the canonical file rather than searching history or uploading the local key', async () => {
    const alternate = new Uint8Array(32).fill(19);
    mockMemoryStore.set(subjectAlias(), alternate);
    const AES = require('crypto-js/aes');
    const backup = AES.encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest' }];
      if (name === 'confio_wallet_v2_canonical.enc') return [{ id: 'canonical' }];
      throw new Error('Unexpected Drive scan');
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_token, id) =>
      id === 'manifest' ? JSON.stringify({ wallets: [{ id: 'canonical' }] }) : backup);
    const wallet = await getSignInWalletCandidate(USER_SUB, 'drive-token');
    expect(wallet?.algorandAddress).toBe(expectedAddress);
    // Reading does not overwrite the device. Persistence is explicit and tested.
    expect(mockMemoryStore.get(subjectAlias())).toEqual(alternate);
    await wallet!.persist();
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
    expect([...mockMemoryStore.values()]).toContainEqual(alternate);
    expect(googleDriveStorage.updateFile).not.toHaveBeenCalled();
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    expect(googleDriveStorage.listRevisions).not.toHaveBeenCalled();
    expect(await wallet!.hasPendingBackupReport()).toBe(true);
    // Receipt is public, scoped to the subject and exact replacement address.
    const localAgain = await getSignInWalletCandidate(USER_SUB);
    expect(await localAgain!.hasPendingBackupReport()).toBe(true);
    mockMemoryStore.set(subjectAlias(), alternate);
    const otherWallet = await getSignInWalletCandidate(USER_SUB);
    expect(await otherWallet!.hasPendingBackupReport()).toBe(false);
    await otherWallet!.clearPendingBackupReport();
    expect(await wallet!.hasPendingBackupReport()).toBe(true);
    await wallet!.clearPendingBackupReport();
    expect(await wallet!.hasPendingBackupReport()).toBe(false);
  });
});

describe('local V2 collision probe', () => {
  beforeEach(() => {
    mockMemoryStore.clear();
  });

  it('returns null on confirmed absence without generating or writing a secret', async () => {
    await expect(getExistingLocalV2MasterSecret(USER_SUB)).resolves.toBeNull();
    expect(mockMemoryStore.size).toBe(0);
  });

  it('returns the existing subject-bound secret without mutating storage', async () => {
    mockMemoryStore.set(subjectAlias(), MASTER_SECRET);

    const restored = await getExistingLocalV2MasterSecret(USER_SUB);

    expect(restored).toEqual(MASTER_SECRET);
    expect(mockMemoryStore.size).toBe(1);
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
  });
});

describe('reportBackupStatus server acknowledgement', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('returns false when GraphQL completes but the server rejects the report', async () => {
    (apolloClient.mutate as jest.Mock).mockResolvedValueOnce({
      data: { reportBackupStatus: { success: false, error: 'rejected' } },
    });

    await expect(reportBackupStatus('google_drive')).resolves.toBe(false);
  });

  it('returns true only when the server acknowledges the report', async () => {
    (apolloClient.mutate as jest.Mock).mockResolvedValueOnce({
      data: { reportBackupStatus: { success: true, error: null } },
    });

    await expect(reportBackupStatus('google_drive', 'fresh-login-jwt')).resolves.toBe(true);
    expect(apolloClient.mutate).toHaveBeenCalledWith(expect.objectContaining({
      context: expect.objectContaining({
        pinnedAuthToken: 'fresh-login-jwt',
        skipProactiveRefresh: true,
      }),
    }));
  });
});

describe('request-scoped pepper reads', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('reads the derivation pepper with the fresh login JWT before session persistence', async () => {
    (apolloClient.mutate as jest.Mock)
      .mockResolvedValueOnce({
        data: { getDerivationPepper: { success: true, pepper: 'first-user-pepper' } },
      })
      .mockResolvedValueOnce({
        data: { getDerivationPepper: { success: true, pepper: 'second-user-pepper' } },
      });

    const service = SecureDeterministicWalletService.getInstance();
    await service.getDerivationPepper(
      { accountType: 'personal', accountIndex: 0, businessId: 'pinned-derivation-test' },
      'first-user-jwt',
    );
    const second = await service.getDerivationPepper(
      { accountType: 'personal', accountIndex: 0, businessId: 'pinned-derivation-test' },
      'second-user-jwt',
    );

    expect(second.pepper).toBe('second-user-pepper');
    expect(apolloClient.mutate).toHaveBeenCalledTimes(2);
    expect(apolloClient.mutate).toHaveBeenLastCalledWith(expect.objectContaining({
      context: {
        pinnedAuthToken: 'second-user-jwt',
        skipProactiveRefresh: true,
      },
    }));
  });

  it('reads the KEK pepper with the fresh login JWT before session persistence', async () => {
    (apolloClient.mutate as jest.Mock).mockResolvedValueOnce({
      data: { getKekPepper: { success: true, pepper: 'kek-pepper', version: 1 } },
    });

    await SecureDeterministicWalletService.getInstance().getKekPepper(
      1,
      { accountType: 'personal', accountIndex: 0, businessId: 'pinned-kek-test' },
      'fresh-login-jwt',
    );

    expect(apolloClient.mutate).toHaveBeenCalledWith(expect.objectContaining({
      context: {
        pinnedAuthToken: 'fresh-login-jwt',
        skipProactiveRefresh: true,
      },
    }));
  });

  it('restores the legacy V1 comparison wallet with the fresh login JWT', async () => {
    (apolloClient.mutate as jest.Mock).mockResolvedValueOnce({
      data: { getDerivationPepper: { success: true, pepper: 'legacy-derivation-pepper' } },
    });

    await SecureDeterministicWalletService.getInstance().restoreLegacyV1Wallet(
      'https://accounts.google.com',
      'legacy-subject',
      'legacy-audience',
      'google',
      'personal',
      0,
      undefined,
      'fresh-login-jwt',
    );

    expect(apolloClient.mutate).toHaveBeenCalledWith(expect.objectContaining({
      context: {
        pinnedAuthToken: 'fresh-login-jwt',
        skipProactiveRefresh: true,
      },
    }));
  });
});

describe('wallet reenrollment Drive attestation', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('writes a purpose-specific checkpoint bound to the challenge and BSC proof', async () => {
    const walletId = '11111111-2222-4333-8444-555555555555';
    const evmWallet = deriveEvmKeyFromMasterSecret(MASTER_SECRET, {
      accountType: 'personal',
      accountIndex: 0,
    });
    const nonce = new Uint8Array(24).fill(9);
    const inner = JSON.stringify({
      v: 2,
      secret: bytesToBase64(MASTER_SECRET),
      algo: expectedAddress,
      evm: evmWallet.address.toLowerCase(),
    });
    const nacl = require('tweetnacl');
    const ct = nacl.secretbox(
      utf8ToBytes(inner),
      nonce,
      sha256(utf8ToBytes('ConfioWallet_Backup_Key_v1_DoNotShare')),
    );
    const backup = 'ADVERTENCIA DE SEGURIDAD: NUNCA COMPARTAS ESTA CLAVE CON NADIE.\n' +
      JSON.stringify({
        v: 2,
        alg: 'xsalsa20poly1305',
        nonce: bytesToHex(nonce),
        ct: bytesToHex(ct),
      });
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest', name }];
      if (name === `confio_wallet_v2_${walletId}.enc`) return [{ id: 'backup', name }];
      return [];
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_token, id) => {
      if (id === 'manifest') return JSON.stringify({ wallets: [{ id: walletId }] });
      if (id === 'backup') return backup;
      throw new Error('unexpected file');
    });

    const proof = await createWalletReenrollmentDriveAttestation(
      'drive-token',
      'reenrollment-challenge',
      evmWallet.address,
      evmWallet.privKeyHex,
    );

    expect(googleDriveStorage.createFile).toHaveBeenCalledWith(
      'drive-token',
      'confio_wallet_reenrollment_attestation_v1.json',
      expect.any(String),
    );
    const content = JSON.parse((googleDriveStorage.createFile as jest.Mock).mock.calls[0][2]);
    expect(content).toEqual(expect.objectContaining({
      version: 1,
      challenge: 'reenrollment-challenge',
      bscAddress: evmWallet.address.toLowerCase(),
      ownershipSignature: proof.ownershipSignature,
      walletId,
      backupSha256: bytesToHex(sha256(utf8ToBytes(backup))),
      backupSignature: proof.backupSignature,
    }));
  });
});

const seedLocalVerifiedSecret = () => {
  mockMemoryStore.set(subjectAlias(), MASTER_SECRET);
  mockMemoryStore.set(
    walletIdAlias(),
    new TextEncoder().encode('11111111-2222-4333-8444-555555555555')
  );
};

const encBackupUploads = () =>
  (googleDriveStorage.createFile as jest.Mock).mock.calls.filter(([, name]) =>
    /^confio_wallet_v2_.+\.enc$/.test(name)
  );

describe('getOrCreateMasterSecret Drive backup sync contract', () => {
  // What sign-in does around this call: recovery records what it saw, and
  // the caller - the only one holding a session token that is certainly
  // this operation's - reports whatever ended it.
  const recoverAndReport = async (sub: string, token: string, options: any) => {
    const { sessionToken, ...rest } = options;
    const evidenceSink: RecoveryEvidenceSink = {};
    try {
      return await getOrCreateMasterSecret(sub, token, { ...rest, evidenceSink });
    } catch (error) {
      await reportTerminalRecoveryFailure(error, sessionToken, evidenceSink);
      throw error;
    }
  };

  beforeEach(() => {
    mockMemoryStore.clear();
    jest.clearAllMocks();
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );
    (googleDriveStorage.createFile as jest.Mock).mockResolvedValue({ id: 'new-file-id' });
    (googleDriveStorage.updateFile as jest.Mock).mockResolvedValue({ id: 'updated-file-id' });
  });

  it('uploads the backup when requireCloudSync is set, even if the local secret already matches the server address', async () => {
    seedLocalVerifiedSecret();
    const onCloudSyncResult = jest.fn();

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      requireCloudSync: true,
      expectedAddress,
      onCloudSyncResult,
    });

    expect(secret).toEqual(MASTER_SECRET);
    // The whole incident: this upload never happened while the server was
    // told the backup was verified.
    expect(encBackupUploads()).toHaveLength(1);
    expect(onCloudSyncResult).toHaveBeenCalledWith(true);
  });

  it('reports a Drive outage instead of failing recovery in silence', async () => {
    // The search itself fails, so it never returns an inventory to report.
    // That used to mean a user locked out by a Drive outage produced the
    // same server-side silence this diagnostic exists to end.
    const outage = Object.assign(new Error('listing failed'), { name: 'GoogleDriveStorageError' });
    (googleDriveStorage.listFiles as jest.Mock).mockRejectedValue(outage);

    await expect(recoverAndReport(USER_SUB, 'drive-token', {
      provider: 'google',
      expectedAddress,
      sessionToken: 'session-jwt',
    })).rejects.toBe(outage);

    const diagnostics = (apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code);
    expect(diagnostics).toHaveLength(1);
    expect(diagnostics[0][0].variables.code).toBe('drive_access');
    expect(diagnostics[0][0].context.pinnedAuthToken).toBe('session-jwt');
  });

  it('reports a persistence failure, which blocks sign-in just as hard', async () => {
    // Recovery found the secret; writing it to this device failed its
    // read-back. The user is still locked out, and this used to be silent
    // because the reporting wrapper ended when discovery returned.
    const backup = require('crypto-js/aes')
      .encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest' }];
      if (name === 'confio_wallet_v2_canonical.enc') return [{ id: 'canonical' }];
      throw new Error('Unexpected Drive scan');
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) =>
      id === 'manifest' ? JSON.stringify({ wallets: [{ id: 'canonical' }] }) : backup);

    const candidate = await getSignInWalletCandidate(USER_SUB, 'drive-token', {
      reportAuthToken: 'persist-session-jwt',
    });
    expect(candidate?.algorandAddress).toBe(expectedAddress);

    // A native Keychain rejection, NOT a WalletRecoveryError: the
    // classifier cannot name this one, so without the fallback it reports
    // nothing at all. Rethrown by identity, because callers tell these apart.
    const { credentialStorage } = require('../credentialStorage');
    const nativeFailure = new Error('User interaction is not allowed.');
    credentialStorage.storeSecret.mockRejectedValueOnce(nativeFailure);
    await expect(candidate!.persist()).rejects.toBe(nativeFailure);

    const diagnostics = (apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code);
    expect(diagnostics).toHaveLength(1);
    expect(diagnostics[0][0].variables.code).toBe('local_corrupt');
    expect(diagnostics[0][0].context.pinnedAuthToken).toBe('persist-session-jwt');

    // The server's own failure is not this device's storage.
    (apolloClient.mutate as jest.Mock).mockClear();
    const again = await getSignInWalletCandidate(USER_SUB, 'drive-token', { reportAuthToken: 'persist-session-jwt' });
    const offline = new Error('Network request failed');
    await expect(again!.persist({ confirmRegistered: async () => { throw offline; } })).rejects.toBe(offline);
    expect((apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code).map(([options]) => options.variables.code)).toEqual(['unexpected']);

    // Nor does a session that ended while it waited for its turn leave anything.
    credentialStorage.storeSecret.mockClear();
    const answers = [true, false];
    expect(await again!.persist({ stillWanted: async () => answers.shift() ?? false })).toBe(false);
    expect(credentialStorage.storeSecret).not.toHaveBeenCalled();

    // Ended while the backup receipt was written: no wallet id follows it.
    let open = true;
    const stored: string[] = [];
    const store = credentialStorage.storeSecret.getMockImplementation();
    credentialStorage.storeSecret.mockImplementation(async (key: string, value: Uint8Array) => {
      stored.push(key);
      if (/pending/.test(key)) open = false;
      return store?.(key, value);
    });
    credentialStorage.deleteSecret.mockClear();
    expect(await again!.persist({ stillWanted: async () => open })).toBe(false);
    expect(stored).toEqual([expect.stringMatching(/pending/)]); // neither the id nor the key
    expect(credentialStorage.deleteSecret).toHaveBeenCalledWith(stored[0]); // and it is taken back
    credentialStorage.storeSecret.mockImplementation(store);

    // And a search given up on its first answer asks Drive for nothing more.
    (googleDriveStorage.listFiles as jest.Mock).mockClear();
    (googleDriveStorage.downloadFile as jest.Mock).mockClear();
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
      stopped: () => (googleDriveStorage.listFiles as jest.Mock).mock.calls.length > 0,
    })).rejects.toThrow('stopped');
    expect(googleDriveStorage.listFiles).toHaveBeenCalledTimes(1);
    expect(googleDriveStorage.downloadFile).not.toHaveBeenCalled();

    // Not even for the next page of the same listing.
    let pages = 0;
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t, _n, _trashed, beforePage) => {
      for (let page = 0; page < 3; page += 1) { beforePage(); pages += 1; }
      return [];
    });
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', { stopped: () => pages > 0 })).rejects.toThrow('stopped');
    expect(pages).toBe(1);
  });

  it.each(['the manifest again', 'the current file again', 'the bin', 'the revisions', 'an older copy'])('hands on Google\'s own refusal when it comes while reading %s', async where => {
    const refused = Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 });
    const drive = googleDriveStorage as jest.Mocked<typeof googleDriveStorage>;
    const asked: Record<string, number> = {};
    (drive.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string, trashed?: boolean) => {
      // Sign-in reads both once; the search through history starts over.
      if (name) asked[name] = (asked[name] || 0) + 1;
      const again = !!name && asked[name] > 1;
      if (again && where === (name === 'confio_wallet_manifest_v2.json' ? 'the manifest again' : 'the current file again')) throw refused;
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest' }];
      if (name) return [{ id: 'current' }];
      if (trashed && where === 'the bin') throw refused;
      return trashed ? [] : [{ id: 'current', name: 'confio_wallet_v2_current.enc', modifiedTime: '2026-01-02T00:00:00Z' }];
    });
    (drive.listRevisions as jest.Mock).mockImplementation(async () => {
      if (where === 'the revisions') throw refused;
      return [{ id: 'older', modifiedTime: '2026-01-01T00:00:00Z' }];
    });
    (drive.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string, revision?: string) => {
      if (revision) throw refused;
      return id === 'manifest' ? JSON.stringify({ wallets: [{ id: 'current' }] }) : 'not an encrypted backup';
    });
    // The same object: the caller renews the token on its name and status.
    // At once, too: one more request may find the restore given up.
    let refusals = 0;
    const counted = (mock: jest.Mock) => {
      const answer = mock.getMockImplementation()!;
      mock.mockImplementation(async (...args: any[]) => {
        expect(refusals).toBe(0);
        try { return await answer(...args); } catch (error) { if (error === refused) refusals += 1; throw error; }
      });
    };
    [drive.listFiles, drive.listRevisions, drive.downloadFile].forEach(mock => counted(mock as jest.Mock));
    await expect(getSignInWalletCandidate(USER_SUB, 'drive-token', {
      anchors: [{ accountType: 'personal', accountIndex: 0, algorandAddress: expectedAddress }] as any,
    })).rejects.toBe(refused);
    expect(refusals).toBe(1);
    // As the suite declares them: the next test sets only what it uses.
    drive.listRevisions.mockReset().mockResolvedValue([]);
    drive.listFiles.mockReset();
    drive.downloadFile.mockReset();
  });

  it('describes a reserved payload it could not read, not an empty Drive', async () => {
    // An interrupted provisioning leaves the payload uploaded with no
    // manifest, so discovery finds nothing. The reserved read is the only
    // thing that sees the file; without recording it the report said
    // 'unreadable' over an empty Drive, which reads as a contradiction.
    const { createMissingSignInWalletCandidate } = require('../secureDeterministicWallet');
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockResolvedValue('not an encrypted backup');
    (googleDriveStorage.generateRecoveryFileIds as jest.Mock).mockResolvedValue(['payload1234', 'manifest1234']);

    const evidenceSink: RecoveryEvidenceSink = {};
    await expect(createMissingSignInWalletCandidate(
      USER_SUB, 'drive-token',
      [{ accountType: 'personal', accountIndex: 0, algorandAddress: expectedAddress }],
      async () => ['payload1234', 'manifest1234'],
      undefined,
      evidenceSink,
    )).rejects.toMatchObject({ code: 'unreadable' });

    expect(evidenceSink.current).toMatchObject({ foundAny: true, foundDecryptable: false });
    expect(evidenceSink.current!.inventory).toHaveLength(1);
  });

  it('keeps what the manifest fast path read when the full listing then fails', async () => {
    // The gap the fast path used to fall into: it downloads and classifies
    // a real file BEFORE the scan's inventory existed, so a failure of the
    // unfiltered listing reported an empty Drive.
    const backup = require('crypto-js/aes')
      .encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest-1', name }];
      if (name === 'confio_wallet_v2_w1.enc') return [{ id: 'enc-1', name }];
      if (!name) throw new Error('drive listing unavailable');
      return [];
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) =>
      id === 'manifest-1' ? JSON.stringify({ wallets: [{ id: 'w1' }] }) : backup);

    await expect(recoverAndReport(USER_SUB, 'drive-token', {
      provider: 'google',
      expectedAddress: 'SOMEONE-ELSES-ADDRESS',
      sessionToken: 'fastpath-session-jwt',
    })).rejects.toBeDefined();

    const diagnostics = (apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code);
    expect(diagnostics).toHaveLength(1);
    const { variables } = diagnostics[0][0];
    expect(variables.foundAny).toBe(true);
    const inventory = JSON.parse(variables.inventory);
    // Exactly one: the fast path read one file, and nothing double-counted it.
    expect(inventory).toHaveLength(1);
    expect(inventory[0]).toMatchObject({ shape: 'payload', outcome: 'anchor_mismatch' });
  });

  it('does not hold the master-secret queue open on a stalled backup report', async () => {
    // These reports are awaited while the queue reservation is held, and
    // the mutation has no deadline of its own. A report that never settles
    // used to block every later master-secret call, for every identity.
    seedLocalVerifiedSecret();
    (apolloClient.mutate as jest.Mock).mockImplementation(() => new Promise(() => {}));
    jest.useFakeTimers();
    try {
      const first = getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        requireCloudSync: true,
        expectedAddress,
        backupReportAuthToken: 'stalled-jwt',
      });
      // Nothing else resolves these; only the deadline can.
      await Promise.resolve();
      await jest.advanceTimersByTimeAsync(60_000);
      await expect(first).resolves.toEqual(MASTER_SECRET);

      // And the queue is free for the next caller.
      const second = getOrCreateMasterSecret(USER_SUB, undefined, {
        provider: 'google', expectedAddress,
      });
      await jest.advanceTimersByTimeAsync(60_000);
      await expect(second).resolves.toEqual(MASTER_SECRET);
    } finally {
      jest.useRealTimers();
    }
  });

  it('describes a file once, with the best look anyone got at it', async () => {
    // The fast path and the full scan walk the same Drive. Listing one
    // file twice spends two of the 25 slots a multi-backup Drive needs,
    // and the scan's successful read must not be shadowed by the fast
    // path's failed download of the same bytes.
    const backup = require('crypto-js/aes')
      .encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest-1', name }];
      if (name === 'confio_wallet_v2_w1.enc') return [{ id: 'enc-1', name }];
      if (!name) return [{ id: 'enc-1', name: 'confio_wallet_v2_w1.enc' }];
      return [];
    });
    let downloads = 0;
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) => {
      if (id === 'manifest-1') return JSON.stringify({ wallets: [{ id: 'w1' }] });
      downloads += 1;
      if (downloads === 1) throw new Error('transient download failure');
      return backup;
    });

    await expect(recoverAndReport(USER_SUB, 'drive-token', {
      provider: 'google',
      expectedAddress: 'SOMEONE-ELSES-ADDRESS',
      sessionToken: 'dedup-session-jwt',
    })).rejects.toBeDefined();

    const diagnostics = (apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code);
    expect(diagnostics).toHaveLength(1);
    const inventory = JSON.parse(diagnostics[0][0].variables.inventory);
    expect(inventory).toHaveLength(1);
    // The scan read it; that is what the entry says, not download_failed.
    expect(inventory[0]).toMatchObject({ shape: 'payload', outcome: 'anchor_mismatch' });
  });

  it('reports what a partly failed search did see, not an empty Drive', async () => {
    // Files were listed and one was downloaded before the scan broke. The
    // old catch reported foundAny:false, telling support the opposite.
    const backup = require('crypto-js/aes')
      .encrypt(bytesToBase64(MASTER_SECRET), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) =>
      name === 'confio_wallet_manifest_v2.json'
        ? [{ id: 'manifest-1', name }]
        : [{ id: 'enc-1', name: 'confio_wallet_v2_w1.enc' },
           { id: 'enc-2', name: 'confio_wallet_v2_w2.enc' }]);
    (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(new Error('revisions unavailable'));
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t, id: string) =>
      id === 'manifest-1' ? JSON.stringify({ wallets: [] }) : backup);

    await expect(recoverAndReport(USER_SUB, 'drive-token', {
      provider: 'google',
      expectedAddress: 'SOMEONE-ELSES-ADDRESS',
      // A different session than the outage test above: reporting is
      // throttled per failure per identity, and these run in one tick.
      sessionToken: 'other-session-jwt',
    })).rejects.toMatchObject({ code: 'drive_access' });

    const diagnostics = (apolloClient.mutate as jest.Mock).mock.calls
      .filter(([options]) => options?.variables?.code);
    expect(diagnostics).toHaveLength(1);
    const { variables } = diagnostics[0][0];
    expect(variables.code).toBe('drive_access');
    expect(variables.foundAny).toBe(true);
    expect(JSON.parse(variables.inventory).length).toBeGreaterThan(0);
  });

  it('pins every reenrollment backup report to the request-scoped login JWT', async () => {
    seedLocalVerifiedSecret();
    (apolloClient.mutate as jest.Mock).mockResolvedValue({
      data: { reportBackupStatus: { success: true, error: null } },
    });

    await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      requireCloudSync: true,
      expectedAddress,
      backupReportAuthToken: 'reenrollment-login-jwt',
    });

    // The RN Jest preset runs as iOS, so this call emits both the implicit
    // iCloud ACL report and the explicit Drive upload report. Neither may fall
    // back to the intentionally invalidated Keychain session.
    expect(apolloClient.mutate).toHaveBeenCalledTimes(2);
    for (const [mutationOptions] of (apolloClient.mutate as jest.Mock).mock.calls) {
      expect(mutationOptions).toEqual(expect.objectContaining({
        context: expect.objectContaining({
          pinnedAuthToken: 'reenrollment-login-jwt',
          skipProactiveRefresh: true,
        }),
      }));
    }
  });

  it('keeps the login fast path (no Drive calls) when cloud sync is not required', async () => {
    seedLocalVerifiedSecret();
    const onCloudSyncResult = jest.fn();

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      expectedAddress,
      onCloudSyncResult,
    });

    expect(secret).toEqual(MASTER_SECRET);
    expect(googleDriveStorage.listFiles).not.toHaveBeenCalled();
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
    // No sync happened, so no sync result may be reported.
    expect(onCloudSyncResult).not.toHaveBeenCalled();
  });

  it('canonicalizes the local wallet when required sync finds a different unanchored Drive secret', async () => {
    seedLocalVerifiedSecret();
    const driveSecret = new Uint8Array(32).fill(9);
    const driveWalletId = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
    const nonce = new Uint8Array(24).fill(4);
    const driveEvm = deriveEvmKeyFromMasterSecret(driveSecret, {
      accountType: 'personal',
      accountIndex: 0,
    });
    const inner = JSON.stringify({
      v: 2,
      secret: bytesToBase64(driveSecret),
      algo: deriveV2AddressPure(driveSecret, { accountType: 'personal', accountIndex: 0 }),
      evm: driveEvm.address.toLowerCase(),
    });
    const nacl = require('tweetnacl');
    const ciphertext = nacl.secretbox(
      utf8ToBytes(inner),
      nonce,
      sha256(utf8ToBytes('ConfioWallet_Backup_Key_v1_DoNotShare')),
    );
    const driveBackup = 'ADVERTENCIA DE SEGURIDAD: NUNCA COMPARTAS ESTA CLAVE CON NADIE.\n' +
      JSON.stringify({
        v: 2,
        alg: 'xsalsa20poly1305',
        nonce: bytesToHex(nonce),
        ct: bytesToHex(ciphertext),
      });
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name) => {
      if (name === 'confio_wallet_manifest_v2.json') return [{ id: 'manifest', name }];
      if (name === `confio_wallet_v2_${driveWalletId}.enc`) return [{ id: 'drive-backup', name }];
      return [];
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_token, id) => {
      if (id === 'manifest') {
        return JSON.stringify({ wallets: [{ id: driveWalletId, createdAt: '2026-01-01T00:00:00Z' }] });
      }
      if (id === 'drive-backup') return driveBackup;
      throw new Error('unexpected Drive file');
    });
    const onCloudSyncResult = jest.fn();

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      allowGenerate: true,
      requireCloudSync: true,
      onCloudSyncResult,
    });

    expect(secret).toEqual(MASTER_SECRET);
    expect(encBackupUploads()).toHaveLength(1);
    expect(encBackupUploads()[0][1]).toBe(
      'confio_wallet_v2_11111111-2222-4333-8444-555555555555.enc'
    );
    expect(onCloudSyncResult).toHaveBeenCalledWith(true);
  });

  it('reports onCloudSyncResult(false) when the sign-up backup upload fails silently', async () => {
    (googleDriveStorage.createFile as jest.Mock).mockRejectedValue(
      new Error('Drive write failed')
    );
    const onCloudSyncResult = jest.fn();

    // New-user sign-up shape: nothing stored locally, generation allowed,
    // sync failures tolerated (requireCloudSync unset).
    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      allowGenerate: true,
      onCloudSyncResult,
    });

    expect(secret).toBeInstanceOf(Uint8Array);
    expect(onCloudSyncResult).toHaveBeenCalledWith(false);
    expect(onCloudSyncResult).not.toHaveBeenCalledWith(true);
  });

  // A corrupted local secret is NOT an absent one. If it were treated as
  // absent, generation would mint a replacement and overwrite the alias —
  // trading a weak-key bug for permanent loss of a funded wallet. Corruption
  // still lets the Drive scan run (that is the only thing that can repair the
  // alias); it is generation that must be refused when the scan finds nothing.
  it('refuses to generate a replacement when the stored secret is corrupted', async () => {
    mockMemoryStore.set(subjectAlias(), new Uint8Array([1, 2, 3, 4]));

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
      })
    ).rejects.toThrow(/dañados/i);

    // The damaged value must still be there: no silent overwrite.
    expect(mockMemoryStore.get(subjectAlias())).toEqual(new Uint8Array([1, 2, 3, 4]));
    expect(encBackupUploads()).toHaveLength(0);
  });

  // The repair path: same corrupt local alias, but Drive holds a valid backup
  // that derives to the server's address. Corruption must not block this.
  it('repairs a corrupted local secret from an address-anchored Drive backup', async () => {
    mockMemoryStore.set(subjectAlias(), new Uint8Array([1, 2, 3, 4]));

    const AES = require('crypto-js/aes');
    const Utf8 = require('crypto-js/enc-utf8');
    const payload = AES.encrypt(
      Buffer.from(MASTER_SECRET).toString('base64'),
      'ConfioWallet_Backup_Key_v1_DoNotShare'
    ).toString();

    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([
      { id: 'backup-1', name: `confio_wallet_v2_${'a'.repeat(8)}.enc`, createdTime: '2026-01-01T00:00:00Z' },
    ]);
    (googleDriveStorage.downloadFile as jest.Mock).mockResolvedValue(payload);

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      allowGenerate: true,
      expectedAddress,
    });

    expect(secret).toEqual(MASTER_SECRET);
    // The corrupt alias was rewritten with the recovered secret.
    expect(mockMemoryStore.get(subjectAlias())).toEqual(MASTER_SECRET);
  });

  // The mismatch branch warns, tries the address-bound alias, then falls
  // through to Drive. When that alias is absent AND Drive is empty, the
  // mismatching secret used to survive to the end and be synced back as the
  // user's wallet — there was an EVM-anchor final guard but no Algorand one.
  it('refuses a local secret that does not derive to the expected address when Drive is empty', async () => {
    const wrongSecret = new Uint8Array(32).fill(3);
    mockMemoryStore.set(subjectAlias(), wrongSecret);
    // clearAllMocks resets calls but NOT implementations, so an earlier test's
    // Drive contents would otherwise leak in and satisfy the anchor.
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
        expectedAddress,
      })
    ).rejects.toMatchObject({ code: 'mismatch' });

    // It must not have been uploaded as if it were the real wallet.
    expect(encBackupUploads()).toHaveLength(0);
  });

  // Both addresses derive from the SAME master secret, so matching the Algorand
  // anchor already proves the secret. A disagreeing BSC anchor therefore means
  // the server row is stale, not that the wallet is wrong — and rejecting it
  // would lock the user out of the wallet their authoritative anchor points to.
  // Accept, and log the inconsistency for reconciliation.
  it('accepts a secret matching one anchor when the other anchor is stale', async () => {
    seedLocalVerifiedSecret();
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      allowGenerate: true,
      expectedAddress,
      expectedEvmAddress: '0x000000000000000000000000000000000000dead',
    });

    expect(secret).toEqual(MASTER_SECRET);
    expect(consoleError).toHaveBeenCalledWith(
      expect.stringContaining('STALE SERVER RECORD')
    );
    consoleError.mockRestore();
  });

  // But a secret contradicting EVERY supplied anchor is simply the wrong
  // wallet, and must never be adopted or uploaded.
  it('rejects a secret that contradicts every supplied anchor', async () => {
    mockMemoryStore.set(subjectAlias(), new Uint8Array(32).fill(9));
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
        expectedAddress,
        expectedEvmAddress: '0x000000000000000000000000000000000000dead',
      })
    ).rejects.toMatchObject({ code: 'mismatch' });

    expect(encBackupUploads()).toHaveLength(0);
  });

  // An anchor means the server already knows this account's wallet, so a fresh
  // random secret can never be right. enableDriveBackup passes an anchor
  // WITHOUT allowGenerate:false, so this path used to mint a replacement,
  // persist it and upload it as the user's backup.
  it('refuses to generate when an anchor is set and nothing can be recovered', async () => {
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
        requireCloudSync: true,
        expectedAddress,
      })
    ).rejects.toThrow(/respaldo/i);

    expect(mockMemoryStore.get(subjectAlias())).toBeUndefined();
    expect(encBackupUploads()).toHaveLength(0);
  });

  // A legacy-global secret is adopted by tombstoning and deleting the original,
  // which is irreversible — so it must clear the anchor BEFORE that happens.
  it('refuses a legacy global secret that does not derive to the expected address', async () => {
    const legacyAlias = 'confio_master_secret';
    const wrongLegacy = new Uint8Array(32).fill(5);
    mockMemoryStore.set(legacyAlias, wrongLegacy);
    (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(
      new Error('no files in test Drive')
    );

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
        expectedAddress,
      })
    ).rejects.toMatchObject({ code: 'mismatch' });

    // The legacy secret must survive intact: not tombstoned, not deleted.
    expect(mockMemoryStore.get(legacyAlias)).toEqual(wrongLegacy);
    expect(mockMemoryStore.get(subjectAlias())).toBeUndefined();
    expect(encBackupUploads()).toHaveLength(0);
  });

  // Without an anchor the Drive scan accepts the oldest decryptable backup, so
  // repairing corruption unanchored could adopt somebody else's wallet.
  it('refuses to repair a corrupt secret when no identity anchor is available', async () => {
    mockMemoryStore.set(subjectAlias(), new Uint8Array([1, 2, 3, 4]));

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: true,
        // no expectedAddress, no expectedEvmAddress
      })
    ).rejects.toThrow(/dañados/i);

    expect(googleDriveStorage.listFiles).not.toHaveBeenCalled();
  });
});

describe('Drive backup format v2', () => {
  const nacl = require('tweetnacl');
  const { sha256 } = require('@noble/hashes/sha256');
  const { utf8ToBytes, bytesToHex } = require('@noble/hashes/utils');
  const APP_BACKUP_KEY = 'ConfioWallet_Backup_Key_v1_DoNotShare';

  const sealV2 = (secret: Uint8Array, overrides: Record<string, unknown> = {}) => {
    const nonce = new Uint8Array(24).fill(9);
    const inner = JSON.stringify({
      v: 2,
      secret: Buffer.from(secret).toString('base64'),
      // BOTH commitments are required — the reader checks each against what the
      // secret actually derives to, so omitting one is itself a rejection case.
      algo: deriveV2AddressPure(secret, { accountType: 'personal', accountIndex: 0 }),
      evm: deriveEvmKeyFromMasterSecret(secret, { accountType: 'personal', accountIndex: 0 })
        .address.toLowerCase(),
      ...overrides,
    });
    const ct = nacl.secretbox(utf8ToBytes(inner), nonce, sha256(utf8ToBytes(APP_BACKUP_KEY)));
    return JSON.stringify({ v: 2, alg: 'xsalsa20poly1305', nonce: bytesToHex(nonce), ct: bytesToHex(ct) });
  };

  // The manifest and the backup are different files; return content per id so
  // the manifest parser is never handed a v2 envelope (which IS valid JSON).
  const putOnDrive = (content: string) => {
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name: string) =>
      name === 'confio_wallet_manifest_v2.json'
        ? []
        : [{ id: 'f1', name: `confio_wallet_v2_${'a'.repeat(8)}.enc`, createdTime: '2026-01-01T00:00:00Z' }]
    );
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) => {
      if (id === 'f1') return content;
      throw new Error('unexpected file');
    });
  };

  beforeEach(() => {
    mockMemoryStore.clear();
    jest.clearAllMocks();
  });

  it('restores from a v2 authenticated backup', async () => {
    putOnDrive(sealV2(MASTER_SECRET));

    const secret = await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google',
      allowGenerate: false,
      expectedAddress,
    });

    expect(secret).toEqual(MASTER_SECRET);
  });

  it.each([
    ['missing', 'empty'],
    ['unreadable', 'corrupt'],
    ['mismatch', 'other-wallet'],
    ['drive_access', 'download-failure'],
    ['drive_access', 'trash-failure'],
    ['drive_access', 'revision-failure'],
  ])('reports %s for %s without creating a replacement', async (code, scenario) => {
    (googleDriveStorage.listRevisions as jest.Mock).mockResolvedValue([]);
    putOnDrive(scenario === 'other-wallet'
      ? sealV2(new Uint8Array(32).fill(8))
      : 'invalid backup');
    if (scenario === 'empty') {
      (googleDriveStorage.listFiles as jest.Mock).mockResolvedValue([]);
    }
    if (scenario === 'download-failure') {
      (googleDriveStorage.downloadFile as jest.Mock).mockRejectedValue(new Error('download failed'));
    }
    if (scenario === 'revision-failure') {
      (googleDriveStorage.listRevisions as jest.Mock).mockRejectedValue(new Error('Drive unavailable'));
    }
    if (scenario === 'trash-failure') {
      (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t, _name, trash) => {
        if (trash) throw new Error('Drive unavailable');
        return [];
      });
    }
    await expect(getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', allowGenerate: false, expectedAddress,
    })).rejects.toMatchObject({ code });
    expect(mockMemoryStore.has(subjectAlias())).toBe(false);
    expect(googleDriveStorage.createFile).not.toHaveBeenCalled();
  });

  it('recovers a matching backup even when an earlier candidate cannot be downloaded', async () => {
    (googleDriveStorage.listRevisions as jest.Mock).mockResolvedValue([]);
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_token, name, trash) =>
      name || trash ? [] : [
        { id: 'failed', name: 'confio_wallet_v2_failed.enc', createdTime: '2025-01-01' },
        { id: 'good', name: 'confio_wallet_v2_good.enc', createdTime: '2026-01-01' },
      ]);
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_token, id) => {
      if (id === 'failed') throw new Error('offline');
      return sealV2(MASTER_SECRET);
    });
    await expect(getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', allowGenerate: false, expectedAddress,
    })).resolves.toEqual(MASTER_SECRET);
  });

  // The whole point of moving off unauthenticated CBC: a flipped byte must be
  // detected, not decrypted into garbage that then passes a length check.
  it('rejects a tampered v2 backup instead of decrypting it to garbage', async () => {
    const sealed = JSON.parse(sealV2(MASTER_SECRET));
    sealed.ct = sealed.ct.slice(0, -2) + (sealed.ct.endsWith('00') ? 'ff' : '00');
    putOnDrive(JSON.stringify(sealed));

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: false,
        expectedAddress,
      })
    ).rejects.toThrow();
  });

  // A blob whose committed identity disagrees with its own payload is not
  // usable, even though it authenticates correctly.
  it('rejects a v2 backup whose identity commitment does not match its secret', async () => {
    putOnDrive(sealV2(MASTER_SECRET, { algo: 'WRONGADDRESS' }));

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: false,
        expectedAddress,
      })
    ).rejects.toThrow();
  });

  // Validating a candidate must not persist anything derived from it.
  // deriveWalletV2 also caches the EVM sibling into the Keychain, so using it
  // to check a commitment wrote a REJECTED candidate's EVM address into the
  // cache that getEvmAddressForDisplay later trusts.
  it('does not cache an EVM address while validating a candidate it rejects', async () => {
    const Keychain = require('react-native-keychain');
    putOnDrive(sealV2(MASTER_SECRET, { algo: 'WRONGADDRESS' }));
    // Count only what the call under test writes, not what the helpers did.
    (Keychain.setGenericPassword as jest.Mock).mockClear();

    await expect(
      getOrCreateMasterSecret(USER_SUB, 'drive-token', {
        provider: 'google',
        allowGenerate: false,
        expectedAddress,
      })
    ).rejects.toThrow();

    const evmWrites = (Keychain.setGenericPassword as jest.Mock).mock.calls.filter(
      ([username]) => username === 'evm_address'
    );
    expect(evmWrites).toHaveLength(0);
  });
});

describe('backup writer never adds a second manifest', () => {
  // Drive keeps ids unique and names not, so a create-by-name next to an
  // existing manifest leaves twins. The writer updates in place instead.
  const MANIFEST = 'confio_wallet_manifest_v2.json';
  let files: Map<string, { name: string; content: string; modifiedTime: string }>;
  let clock: number;
  const manifests = () => [...files.entries()].filter(([, file]) => file.name === MANIFEST);

  beforeEach(() => {
    mockMemoryStore.clear();
    jest.clearAllMocks();
    files = new Map();
    clock = Date.parse('2026-10-14T00:00:00Z');
    seedLocalVerifiedSecret();
    (googleDriveStorage.listFiles as jest.Mock).mockImplementation(async (_t: string, name?: string) =>
      [...files.entries()]
        .filter(([, file]) => !name || file.name === name)
        .map(([id, file]) => ({ id, name: file.name, modifiedTime: file.modifiedTime })));
    (googleDriveStorage.createFile as jest.Mock).mockImplementation(
      async (_t: string, name: string, content: string) => {
        const id = `file-${files.size}`;
        files.set(id, { name, content, modifiedTime: new Date(clock += 1000).toISOString() });
        return id;
      });
    (googleDriveStorage.updateFile as jest.Mock).mockImplementation(async (_t: string, id: string, content: string) => {
      const file = files.get(id)!;
      files.set(id, { ...file, content, modifiedTime: new Date(clock += 1000).toISOString() });
    });
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) =>
      files.get(id)!.content);
    (apolloClient.mutate as jest.Mock).mockResolvedValue({
      data: { reportBackupStatus: { success: true, error: null } },
    });
  });

  const backUp = () => getOrCreateMasterSecret(USER_SUB, 'drive-token', {
    provider: 'google', requireCloudSync: true, expectedAddress,
  });

  it.each(['theirs', null])('reports the finished backup only as its owner (%s)', async token => {
    const { apolloClient } = jest.requireMock('../../apollo/client');
    const REPORT = jest.requireMock('../../apollo/queries').REPORT_BACKUP_STATUS;
    apolloClient.mutate.mockClear();
    await getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', requireCloudSync: true, expectedAddress, backupReportSession: async () => token,
    });
    await new Promise(resolve => setImmediate(() => resolve(undefined)));
    const reports = apolloClient.mutate.mock.calls.filter(([call]: any) => call.mutation === REPORT);
    expect(reports.map(([call]: any) => `${call.variables.provider} as ${call.context.pinnedAuthToken}`))
      .toEqual(token ? ['icloud as theirs', 'google_drive as theirs'] : []);
  });

  it('creates a manifest only when the account has none', async () => {
    await backUp();
    await backUp();

    expect(manifests()).toHaveLength(1);
    // And one payload: re-backing up the SAME wallet updates its file in
    // place. A new file per backup would walk this Drive into the duplicate
    // bound and lock the user out of their own account.
    expect([...files.values()].filter(file => /^confio_wallet_v2_.+\.enc$/.test(file.name))).toHaveLength(1);
  });

  it('updates an existing manifest in place', async () => {
    files.set('existing-manifest', { name: MANIFEST, content: '{"wallets":[]}', modifiedTime: '2026-09-01T00:00:00Z' });

    await backUp();

    expect(manifests().map(([id]) => id)).toEqual(['existing-manifest']);
    expect(JSON.parse(files.get('existing-manifest')!.content).wallets).toHaveLength(1);
  });

  it('updates the newest of existing twins, the one sign-in adopts', async () => {
    // Older one listed first, so "the first in the listing" picks wrong.
    files.set('twin-old', { name: MANIFEST, content: '{"wallets":[]}', modifiedTime: '2026-09-01T00:00:00Z' });
    files.set('twin-new', { name: MANIFEST, content: '{"wallets":[]}', modifiedTime: '2026-10-01T00:00:00Z' });

    await backUp();

    expect(manifests()).toHaveLength(2);
    expect(JSON.parse(files.get('twin-new')!.content).wallets).toHaveLength(1);
    expect(JSON.parse(files.get('twin-old')!.content).wallets).toHaveLength(0);
  });

  it('never adopts the id of a file whose history, not its content, held the key', async () => {
    // The oldest anchored match is an old revision of a payload that now
    // holds another secret. Adopting that file's id would update it in
    // place and bury the other secret the way this key was once buried.
    const AES = require('crypto-js/aes');
    const encrypt = (secret: Uint8Array) =>
      AES.encrypt(bytesToBase64(secret), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const otherBody = encrypt(new Uint8Array(32).fill(19));
    files.set('manifest-w1', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: 'w1' }] }), modifiedTime: '2026-10-13T00:00:00Z' });
    files.set('payload-w1', { name: 'confio_wallet_v2_w1.enc', content: otherBody, modifiedTime: '2026-10-13T00:00:00Z' });
    (googleDriveStorage.listRevisions as jest.Mock).mockImplementation(async (_t: string, id: string) =>
      id === 'payload-w1' ? [{ id: 'r1', modifiedTime: '2026-10-01T00:00:00Z' }] : []);
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string, revisionId?: string) =>
      revisionId ? encrypt(MASTER_SECRET) : files.get(id)!.content);

    await backUp();

    expect(files.get('payload-w1')!.content).toBe(otherBody);
    expect([...files.values()].filter(file => /^confio_wallet_v2_.+\.enc$/.test(file.name))).toHaveLength(2);
  });

  // BSC-only is the shape every account created since the Algorand phase-out
  // has: no Algorand address at all, one BSC anchor. A rule that quietly
  // required an Algorand anchor would break exactly those users.
  it.each([
    ['an Algorand anchor', () => ({ expectedAddress })],
    ['a BSC-only anchor', () => ({
      expectedEvmAddress: deriveEvmKeyFromMasterSecret(MASTER_SECRET, { accountType: 'personal', accountIndex: 0 }).address,
    })],
  ])('backs up a verified wallet with %s even when the Drive holds other Confío wallets', async (_label, anchors) => {
    // Julian's test account, 2026-10-29: a fresh signup whose Google Drive
    // still held backups from earlier accounts. Every candidate failed the
    // anchor filter, the scan reported 'mismatch', and the user could not
    // back up a wallet the server had just verified.
    const AES = require('crypto-js/aes');
    const encrypt = (secret: Uint8Array) =>
      AES.encrypt(bytesToBase64(secret), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    // AES here is randomized, so keep the exact bytes to compare against.
    const strangerBody = encrypt(new Uint8Array(32).fill(19));
    files.set('manifest-other', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: 'other' }] }), modifiedTime: '2026-09-01T00:00:00Z' });
    files.set('payload-other', { name: 'confio_wallet_v2_other.enc', content: strangerBody, modifiedTime: '2026-09-01T00:00:00Z' });

    await expect(getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', requireCloudSync: true, ...anchors(),
    })).resolves.toEqual(MASTER_SECRET);

    // Our own wallet is now on the Drive, and the stranger's is untouched.
    expect(encBackupUploads()).toHaveLength(1);
    expect(files.get('payload-other')!.content).toBe(strangerBody);
  });

  it.each([['no primary pointer yet', false], ['an existing primary pointer', true]])(
    'refuses to overwrite a payload that holds a different secret, with %s', async (_label, seedPointer) => {
    // The overwrite that cost user 2785 their key: this device's wallet id
    // names a file another device has since rewritten. Updating it in place
    // destroys that wallet's only current copy.
    const AES = require('crypto-js/aes');
    const strangerBody = AES.encrypt(bytesToBase64(new Uint8Array(32).fill(19)), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const localId = '11111111-2222-4333-8444-555555555555';
    files.set('manifest', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: localId }] }), modifiedTime: '2026-10-13T00:00:00Z' });
    files.set('payload-local', { name: `confio_wallet_v2_${localId}.enc`, content: strangerBody, modifiedTime: '2026-10-13T00:00:00Z' });
    if (seedPointer) {
      files.set('pointer', {
        name: 'confio_wallet_primary.json',
        content: JSON.stringify({ primary_wallet_id: localId }),
        modifiedTime: '2026-10-13T00:00:00Z',
      });
    }

    await backUp();

    expect(files.get('payload-local')!.content).toBe(strangerBody);
    // Ours went to a new file, and every record names THAT id: the manifest,
    // the primary pointer and this device's own wallet-id slot. A fresh id
    // that only some of them know is a wallet the next sign-in cannot find.
    const uploads = encBackupUploads().map(([, name]) => name);
    expect(uploads).toHaveLength(1);
    const writtenId = /^confio_wallet_v2_(.+)\.enc$/.exec(uploads[0])![1];
    expect(writtenId).not.toBe(localId);
    expect(JSON.parse(files.get('manifest')!.content).wallets.map((w: any) => w.id)).toEqual([writtenId]);
    const pointer = [...files.values()].find(file => file.name === 'confio_wallet_primary.json');
    expect(pointer && JSON.parse(pointer.content).primary_wallet_id).toBe(writtenId);
    const { credentialStorage } = require('../credentialStorage');
    const storedIds = (credentialStorage.storeSecret as jest.Mock).mock.calls
      .filter(([key]: [string]) => key.startsWith('confio_wallet_id_v2_'))
      .map(([, value]: [string, Uint8Array]) => new TextDecoder().decode(value));
    expect(storedIds[storedIds.length - 1]).toBe(writtenId);
  });

  it('fails the backup rather than overwriting when the pre-overwrite read cannot be made', async () => {
    // The read that proves the file is ours must FAIL CLOSED. Treating a
    // network error as "unreadable, overwrite it" would destroy another
    // wallet's only copy on a flaky connection.
    const AES = require('crypto-js/aes');
    const strangerBody = AES.encrypt(bytesToBase64(new Uint8Array(32).fill(19)), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const localId = '11111111-2222-4333-8444-555555555555';
    files.set('manifest', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: localId }] }), modifiedTime: '2026-10-13T00:00:00Z' });
    files.set('payload-local', { name: `confio_wallet_v2_${localId}.enc`, content: strangerBody, modifiedTime: '2026-10-13T00:00:00Z' });
    // Let the whole restore scan succeed and fail only the writer's own
    // pre-overwrite read. Section 4 re-reads the manifest before it touches
    // the payload, so the second manifest read marks the writer's start.
    let manifestReads = 0;
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string) => {
      if (id === 'manifest') manifestReads += 1;
      if (id === 'payload-local' && manifestReads >= 2) throw new Error('Drive read failed');
      return files.get(id)!.content;
    });
    const onCloudSyncResult = jest.fn();

    await expect(getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', requireCloudSync: true, expectedAddress, onCloudSyncResult,
    })).rejects.toThrow();

    expect(files.get('payload-local')!.content).toBe(strangerBody);
    expect(encBackupUploads()).toHaveLength(0);
    expect(onCloudSyncResult).not.toHaveBeenCalledWith(true);
  });

  it('backs up a wallet recovered from the address-bound alias, not just the subject one', async () => {
    // The subject alias holds some other secret; the right one survives under
    // the address-bound alias. Deciding "do we already hold this wallet" in
    // the subject-alias branch alone made this case refuse on the first try.
    const AES = require('crypto-js/aes');
    const strangerBody = AES.encrypt(bytesToBase64(new Uint8Array(32).fill(19)), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    mockMemoryStore.set(subjectAlias(), new Uint8Array(32).fill(7));
    mockMemoryStore.set(`confio_master_secret_v2_address_${expectedAddress}`, MASTER_SECRET);
    files.set('manifest-other', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: 'other' }] }), modifiedTime: '2026-09-01T00:00:00Z' });
    files.set('payload-other', { name: 'confio_wallet_v2_other.enc', content: strangerBody, modifiedTime: '2026-09-01T00:00:00Z' });

    await expect(backUp()).resolves.toEqual(MASTER_SECRET);

    expect(encBackupUploads()).toHaveLength(1);
    expect(files.get('payload-other')!.content).toBe(strangerBody);
  });

  it('backs up a secret that matches only one anchor the old way, not through the new exception', async () => {
    // anchorVerdict tolerates a stale record on one chain, so the local
    // secret can satisfy the Algorand anchor while contradicting the BSC
    // one. That is not "we already hold the account's wallet", so an
    // unrelated Drive must still refuse rather than upload.
    const AES = require('crypto-js/aes');
    files.set('manifest-other', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: 'other' }] }), modifiedTime: '2026-09-01T00:00:00Z' });
    files.set('payload-other', {
      name: 'confio_wallet_v2_other.enc',
      content: AES.encrypt(bytesToBase64(new Uint8Array(32).fill(19)), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString(),
      modifiedTime: '2026-09-01T00:00:00Z',
    });

    await expect(getOrCreateMasterSecret(USER_SUB, 'drive-token', {
      provider: 'google', requireCloudSync: true, expectedAddress,
      expectedEvmAddress: '0x' + 'dd'.repeat(20),
    })).rejects.toMatchObject({ code: 'mismatch' });
  });

  it('never reuses this device\'s id for a history-found key when that id\'s file now holds another', async () => {
    // Local A under id w-local; another device since overwrote w-local's
    // payload with B; A survives in its history. Keeping w-local would
    // update that payload over B.
    const AES = require('crypto-js/aes');
    const encrypt = (secret: Uint8Array) =>
      AES.encrypt(bytesToBase64(secret), 'ConfioWallet_Backup_Key_v1_DoNotShare').toString();
    const otherBody = encrypt(new Uint8Array(32).fill(19));
    const localId = '11111111-2222-4333-8444-555555555555';
    files.set('manifest', { name: MANIFEST, content: JSON.stringify({ wallets: [{ id: localId }] }), modifiedTime: '2026-10-13T00:00:00Z' });
    files.set('payload-local', { name: `confio_wallet_v2_${localId}.enc`, content: otherBody, modifiedTime: '2026-10-13T00:00:00Z' });
    (googleDriveStorage.listRevisions as jest.Mock).mockImplementation(async (_t: string, id: string) =>
      id === 'payload-local' ? [{ id: 'r1', modifiedTime: '2026-10-01T00:00:00Z' }] : []);
    (googleDriveStorage.downloadFile as jest.Mock).mockImplementation(async (_t: string, id: string, revisionId?: string) =>
      revisionId ? encrypt(MASTER_SECRET) : files.get(id)!.content);

    await backUp();

    expect(files.get('payload-local')!.content).toBe(otherBody);
  });
});

it('does not make a restore given up meanwhile the wallet that signs', async () => {
  const { credentialStorage } = jest.requireMock('../credentialStorage');
  const Keychain = jest.requireMock('react-native-keychain');
  Keychain.setGenericPassword.mockReset().mockResolvedValue(true);
  const service = SecureDeterministicWalletService.getInstance();
  mockMemoryStore.set(`confio_master_secret_v2_${bytesToHex(sha256(utf8ToBytes(USER_SUB)))}`, MASTER_SECRET);
  const restore = (index: number, stillWanted?: () => boolean) => service.createOrRestoreWallet(
    'https://accounts.google.com', USER_SUB, 'web', 'google', 'personal', index, undefined, undefined, undefined, stillWanted);
  let answer!: () => void;
  credentialStorage.retrieveSecretStrict.mockImplementationOnce(
    () => new Promise(resolve => { answer = () => resolve(MASTER_SECRET); }));
  let wanted = true;
  const late = restore(0, () => wanted);
  await new Promise(resolve => setImmediate(() => resolve(undefined)));
  wanted = false;
  const current = await restore(1, () => true);
  // The next person's receiving address, under the name the late one also uses.
  deriveWalletV2(new Uint8Array(32).fill(9), { accountType: 'personal', accountIndex: 0 });
  const receiving = await getEvmAddressForDisplay('personal_0');
  const kept = Keychain.setGenericPassword.mock.calls.length;
  expect(service.getActiveSigningAddress()).toBe(current.address);
  answer();
  await expect(late).rejects.toThrow('No longer wanted');
  expect(await getEvmAddressForDisplay('personal_0')).toBe(receiving);
  expect(Keychain.setGenericPassword).toHaveBeenCalledTimes(kept);
  expect(service.getActiveSigningAddress()).toBe(current.address);
});

it.each([true, false])('keeps an old wallet for later only while it is wanted (%s)', async wanted => {
  const Keychain = jest.requireMock('react-native-keychain');
  Keychain.setInternetCredentials.mockReset().mockResolvedValue(true);
  Keychain.getInternetCredentials.mockReset().mockResolvedValue(false);
  mockMemoryStore.clear();
  const service = SecureDeterministicWalletService.getInstance();
  jest.spyOn(service as any, 'getDerivationPepper').mockResolvedValue({ pepper: 'pepper' });
  let still = true;
  // The answer that arrives after the sign-out.
  jest.spyOn(service as any, 'getKekPepper').mockImplementation(async () => { still = wanted; return { pepper: 'kek', version: 1 }; });
  try {
    const restored = service.createOrRestoreWallet('https://accounts.google.com', 'v1-sub', 'web', 'google',
      'personal', 0, undefined, undefined, undefined, () => still);
    if (wanted) await restored; else await expect(restored).rejects.toThrow('No longer wanted');
    expect(Keychain.setInternetCredentials).toHaveBeenCalledTimes(wanted ? 1 : 0);
  } finally { jest.restoreAllMocks(); }
});
