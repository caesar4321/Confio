/**
 * Drive is the durable copy of a Google user's wallet and the phone's is a
 * cache, but the app read Drive at sign-in only: a phone that lost its copy
 * stayed without a wallet. These pin who is asked to reconnect, and that only
 * the registered wallet of the person still signed in is ever kept.
 */
const mockQuery = jest.fn();
const mockKeychainGet = jest.fn();
const mockIdentity = jest.fn();
const mockLocal = jest.fn();
const mockCandidate = jest.fn();
const mockReportBackup = jest.fn();
const mockGoogleUser = jest.fn();
const mockGoogleSignOut = jest.fn();
const mockGoogleSignIn = jest.fn();
const mockClearToken = jest.fn();

jest.mock('@react-native-google-signin/google-signin', () => ({
  GoogleSignin: { getCurrentUser: () => mockGoogleUser(), signOut: () => mockGoogleSignOut(), signIn: () => mockGoogleSignIn(),
    hasPlayServices: jest.fn(), getTokens: async () => ({ accessToken: 'drive' }), clearCachedAccessToken: async (t: string) => mockClearToken(t) }, isSuccessResponse: (r: any) => r?.type === 'success', isCancelledResponse: () => false,
  isErrorWithCode: () => false, statusCodes: { PLAY_SERVICES_NOT_AVAILABLE: 'PLAY_SERVICES_NOT_AVAILABLE' },
}));
jest.mock('@react-native-firebase/auth', () => ({ getAuth: () => ({}) }));
jest.mock('../../utils/accountManager', () => ({ AccountManager: {} }));
jest.mock('../../utils/deviceFingerprint', () => ({ DeviceFingerprint: {} }));
jest.mock('../algorandService', () => ({}));
jest.mock('../oauthStorageService', () => ({ oauthStorage: { getOAuthSubject: () => mockIdentity() } }));
jest.mock('../../config/env', () => ({
  GOOGLE_CLIENT_IDS: { production: { web: 'web', ios: 'ios' }, development: { web: 'dev', ios: 'ios-dev' } },
  API_URL: 'https://confio.lat/graphql',
}));
jest.mock('react-native-keychain', () => ({
  getGenericPassword: (...args: any[]) => mockKeychainGet(...args),
  setGenericPassword: jest.fn(), resetGenericPassword: jest.fn(),
  ACCESSIBLE: { AFTER_FIRST_UNLOCK: 'AfterFirstUnlock' },
}));
jest.mock('../../apollo/client', () => ({
  apolloClient: { query: (...args: any[]) => mockQuery(...args), mutate: jest.fn() },
  AUTH_KEYCHAIN_SERVICE: 'auth',
  AUTH_KEYCHAIN_USERNAME: 'user',
}));
jest.mock('../../apollo/queries', () => ({ GET_ME: 'me', GET_MY_MIGRATION_STATUS: 'status', GET_MY_WALLET_ANCHORS: 'anchors',
  UPDATE_ACCOUNT_ALGORAND_ADDRESS: 'update', REPLACE_ACCOUNT_ALGORAND_ADDRESS: 'replace' }));
jest.mock('../secureDeterministicWallet', () => ({
  getExistingLocalV2MasterSecret: (...args: any[]) => mockLocal(...args),
  getSignInWalletCandidate: (...args: any[]) => mockCandidate(...args),
  reportBackupStatus: (...args: any[]) => mockReportBackup(...args),
}));

import { Buffer } from 'buffer';
import { Platform } from 'react-native';
import { AuthService } from '../authService';
import { WalletRecoveryError } from '../walletRecoveryErrors';

const tokenFor = (userId: number, n = 0) =>
  `h.${Buffer.from(JSON.stringify({ user_id: userId, n })).toString('base64').replace(/=+$/, '')}.s`;
const service = AuthService.getInstance() as any;
let token: string;
let me: any;
let accounts: any[];
let anchors: any;
const wallet = (algorandAddress = 'ALGO', bscAddress = '0xabc') => ({
  forAccount: () => ({ algorandAddress, bscAddress }),
  // Asks as the real one does, right before the key.
  persist: jest.fn(async (options?: any) => !options?.confirmRegistered || options.confirmRegistered()),
  publish: jest.fn().mockResolvedValue(undefined),
  clearPendingBackupReport: jest.fn().mockResolvedValue(undefined),
});

beforeEach(() => {
  jest.clearAllMocks();
  token = tokenFor(7);
  me = { backupProvider: 'google_drive' };
  accounts = [{ accountType: 'PERSONAL', accountIndex: 0, isKeylessMigrated: true }];
  anchors = { algorandAddress: 'ALGO', bscAddress: null };
  mockIdentity.mockReset().mockResolvedValue({ provider: 'google', subject: 'sub' });
  mockKeychainGet.mockReset().mockImplementation(async () => ({ password: JSON.stringify({ accessToken: token }) }));
  mockLocal.mockReset().mockResolvedValue(null);
  mockCandidate.mockReset();
  mockReportBackup.mockReset().mockResolvedValue(true);
  mockQuery.mockReset().mockImplementation(async ({ query }: any) => ({
    data: query === 'me' ? { me } : query === 'status' ? { userAccounts: accounts } : { myWalletAnchors: anchors },
  }));
  mockGoogleUser.mockReset().mockReturnValue({ user: { id: 'sub' } });
  mockGoogleSignOut.mockReset().mockResolvedValue(null);
  mockGoogleSignIn.mockReset();
  service.driveAccessToken = null;
  service.freshGoogleFor = null;
  service.getDriveAccessTokenOnly = jest.fn(async (options: any) => (options.forceFreshSignIn ? 'fresh' : 'drive'));
  jest.spyOn(console, 'log').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

describe('two Google sheets', () => {
  // As the Android library does: one pending answer for both.
  let answer: ((result: any) => void) | null;
  const realOS = Platform.OS;
  beforeEach(() => {
    answer = null;
    service.openGoogleSheet = null;
    service.configureGoogleSignIn = jest.fn();
    mockGoogleSignIn.mockImplementation(() => new Promise(resolve => { answer = resolve; }));
  });
  afterEach(() => { (Platform as any).OS = realOS; service.openGoogleSheet = null; });
  const sheet = () => service.googleSheet(() => mockGoogleSignIn());

  it('on Android, never lets the one left open answer for the next person', async () => {
    (Platform as any).OS = 'android';
    const first = sheet();
    await expect(service.signInWithGoogle()).rejects.toThrow('Google');
    expect(mockGoogleSignIn).toHaveBeenCalledTimes(1);
    answer!({ type: 'success', data: { user: { id: 'sub' } } });
    expect(await first).toMatchObject({ data: { user: { id: 'sub' } } });
    // Closed: the next one opens.
    const next = sheet();
    expect(mockGoogleSignIn).toHaveBeenCalledTimes(2);
    answer!({ type: 'cancelled' });
    await next;
  });

  it.each([['cancelled', async () => ({ type: 'cancelled' })], ['failed', async () => { throw new Error('network'); }]])(
    'on Android, opens again after one that %s', async (_name, end) => {
      (Platform as any).OS = 'android';
      mockGoogleSignIn.mockImplementation(end);
      await sheet().catch(() => {});
      await sheet().catch(() => {});
      expect(mockGoogleSignIn).toHaveBeenCalledTimes(2);
    });
});

describe('needsDriveReconnect', () => {
  it('asks a migrated Google user with a Drive backup and no key on this phone', async () => {
    expect(await service.needsDriveReconnect()).toBe(true);
  });

  it('goes by what the server says now, not by an answer kept from before', async () => {
    await service.needsDriveReconnect();
    expect(mockQuery).toHaveBeenCalledTimes(3);
    for (const [asked] of mockQuery.mock.calls) {
      expect(asked).toMatchObject({ fetchPolicy: 'network-only', context: { queryDeduplication: false } });
    }
  });

  it.each([
    ['the phone has the key', () => mockLocal.mockResolvedValue(new Uint8Array(32))],
    ['the user signs in with Apple', () => mockIdentity.mockResolvedValue({ provider: 'apple', subject: 'sub' })],
    ['there is no Drive backup', () => { me.backupProvider = null; }],
    ['the backup is in iCloud', () => { me.backupProvider = 'icloud'; }],
    ['the wallet was never upgraded', () => { accounts[0].isKeylessMigrated = false; }],
    ['no address is registered to check a backup against', () => { anchors = { algorandAddress: null, bscAddress: null }; }],
  ])('does not ask when %s', async (_name, arrange) => {
    arrange();
    expect(await service.needsDriveReconnect()).toBe(false);
  });

  it.each([
    ['the keystore cannot be read', () => mockLocal.mockRejectedValue(new Error('locked'))],
    ['the server does not answer', () => mockQuery.mockRejectedValue(new Error('offline'))],
    ['the session is not recognised', () => { accounts = []; }],
    ['the identity cannot be read', () => mockIdentity.mockResolvedValue(null)],
    ['the identity is another user\'s', () => mockIdentity.mockResolvedValue({ provider: 'google', subject: 'sub', userId: '8' })],
    ['the server names no wallet record at all', () => { anchors = null; }],
  ])('does not take it for a missing key when %s', async (_name, arrange) => {
    arrange();
    await expect(service.needsDriveReconnect()).rejects.toThrow();
  });
});

describe('reconnectDriveWallet', () => {
  it('keeps the registered wallet and confirms its backup', async () => {
    const found = wallet();
    mockCandidate.mockResolvedValue(found);
    const opened = jest.fn();
    expect(await service.reconnectDriveWallet(opened)).toBe(true);
    expect(service.getDriveAccessTokenOnly).toHaveBeenCalledWith(expect.objectContaining({ expectedGoogleSubject: 'sub' }));
    expect(opened.mock.calls).toEqual([[true]]);
    // The registered addresses choose among duplicate backups and unlock Drive history.
    expect(mockCandidate.mock.calls[0][2].anchors[0]).toMatchObject({ algorandAddress: 'ALGO', accountIndex: 0 });
    expect(found.persist).toHaveBeenCalledTimes(1);
    expect(found.persist).toHaveBeenCalledWith({
      onlyIfAbsent: true, stillWanted: expect.any(Function), confirmRegistered: expect.any(Function),
    });
    expect(mockReportBackup).toHaveBeenCalledWith('google_drive', token);
    expect(found.clearPendingBackupReport).toHaveBeenCalledTimes(1);
  });

  it('leaves an unconfirmed backup report for the next sign-in', async () => {
    const found = wallet();
    mockCandidate.mockResolvedValue(found);
    mockReportBackup.mockResolvedValue(false);
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(found.clearPendingBackupReport).not.toHaveBeenCalled();
  });

  it.each([
    ['Algorand', wallet('OTHER'), { algorandAddress: 'ALGO', bscAddress: null }],
    ['BSC', wallet('ALGO', '0xother'), { algorandAddress: 'ALGO', bscAddress: '0xabc' }],
  ])('refuses a backup with another %s address', async (_name, found, registered) => {
    anchors = registered;
    mockCandidate.mockResolvedValue(found);
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'mismatch' });
    expect(found.persist).not.toHaveBeenCalled();
  });

  it.each([[null], [{ algorandAddress: null, bscAddress: null }]])('takes no backup when the server names no registered wallet (%p)', async none => {
    anchors = none;
    await expect(service.reconnectDriveWallet()).rejects.toBeInstanceOf(WalletRecoveryError);
    expect(mockCandidate).not.toHaveBeenCalled();
  });

  it('does not make the person wait for the backup report', async () => {
    mockCandidate.mockResolvedValue(wallet());
    mockReportBackup.mockReturnValue(new Promise(() => {}));
    expect(await service.reconnectDriveWallet()).toBe(true);
  });

  it('reads the older backup format, against the same addresses', async () => {
    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing')).mockResolvedValueOnce(wallet());
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(mockCandidate.mock.calls[1][2].legacyRegistrations[0]).toMatchObject({ algorandAddress: 'ALGO', accountIndex: 0 });
  });

  it('last looks for a backup whose upload ended before it was listed', async () => {
    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing')).mockRejectedValueOnce(new WalletRecoveryError('missing'))
      .mockResolvedValueOnce(wallet());
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(mockCandidate.mock.calls.map(([, , options]) => !!options.searchUnlisted)).toEqual([false, false, true]);
    expect(mockCandidate.mock.calls[2][2].anchors[0]).toMatchObject({ algorandAddress: 'ALGO', accountIndex: 0 });
  });

  it.each([
    ['damaged', () => mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('unreadable')), 'unreadable'],
    ['another wallet\'s', () => mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('mismatch')), 'mismatch'],
  ])('looks past an older backup that is %s, and names it when nothing else is there', async (_name, older, code) => {
    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing'));
    older();
    mockCandidate.mockResolvedValueOnce(wallet());
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(mockCandidate).toHaveBeenCalledTimes(3);

    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing'));
    older();
    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing'));
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code });
  });

  it('does not search on when Drive itself failed on the older backup', async () => {
    mockCandidate.mockRejectedValueOnce(new WalletRecoveryError('missing')).mockRejectedValueOnce(new WalletRecoveryError('drive_access'));
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'drive_access' });
    expect(mockCandidate).toHaveBeenCalledTimes(2);
  });

  it('does not look for an older format behind an unreadable backup', async () => {
    mockCandidate.mockRejectedValue(new WalletRecoveryError('unreadable'));
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'unreadable' });
    expect(mockCandidate).toHaveBeenCalledTimes(1);
  });

  it('renews a Drive token Google rejects, once', async () => {
    mockCandidate.mockRejectedValueOnce(Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 }))
      .mockResolvedValueOnce(wallet());
    const reading = jest.fn();
    expect(await service.reconnectDriveWallet(reading)).toBe(true);
    expect(mockCandidate.mock.calls[1][1]).toBe('fresh');
    expect(reading.mock.calls).toEqual([[true], [false], [true]]);
  });

  it('keeps nothing when a BSC-only registration is gone by the time Drive was read', async () => {
    anchors = { algorandAddress: null, bscAddress: '0xabc' };
    const found = wallet();
    mockCandidate.mockImplementation(async () => { anchors = { algorandAddress: null, bscAddress: null }; return found; });
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'mismatch' });
    expect(found.persist).not.toHaveBeenCalled();
  });

  it('opens nothing for an identity a cut-short sign-in left beside another session', async () => {
    mockIdentity.mockResolvedValue({ provider: 'google', subject: 'sub', userId: '8' });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.getDriveAccessTokenOnly).not.toHaveBeenCalled();
  });

  it('stops, and closes Google, when such an identity appears while Drive is read', async () => {
    const found = wallet();
    mockCandidate.mockImplementation(async () => {
      mockIdentity.mockResolvedValue({ provider: 'google', subject: 'sub', userId: '8' });
      return found;
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(found.persist).not.toHaveBeenCalled();
    expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
  });

  it('accepts this wallet\'s own Algorand address, registered while Drive was read', async () => {
    anchors = { algorandAddress: null, bscAddress: '0xabc' };
    const found = wallet();
    mockCandidate.mockImplementation(async () => { anchors = { algorandAddress: 'ALGO', bscAddress: '0xabc' }; return found; });
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(found.persist).toHaveBeenCalledTimes(1);
  });

  it('keeps nothing when the registration changed while Drive was read', async () => {
    const found = wallet();
    mockCandidate.mockImplementation(async () => { anchors = { algorandAddress: 'NEWER', bscAddress: null }; return found; });
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'mismatch' });
    expect(found.persist).not.toHaveBeenCalled();
  });

  it('changes nothing when Drive access is not given', async () => {
    service.getDriveAccessTokenOnly = jest.fn().mockResolvedValue(null);
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(mockCandidate).not.toHaveBeenCalled();
  });

  it('drops the Drive access when someone else signed in behind the Google sheet', async () => {
    service.driveAccessToken = 'from their own sign-in';
    service.getDriveAccessTokenOnly = jest.fn(async () => { token = tokenFor(8); return 'drive'; });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(mockCandidate).not.toHaveBeenCalled();
    expect(service.driveAccessToken).toBeNull();
  });

  it('keeps nothing when the person signs out while Drive is read', async () => {
    const found = wallet();
    mockCandidate.mockImplementation(async () => { mockIdentity.mockResolvedValue(null); return found; });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(found.persist).not.toHaveBeenCalled();
    expect(service.driveAccessToken).toBeNull();
    expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
  });

  it('closes Google, and keeps nothing, when a sign-out is still clearing the session', async () => {
    // Google is closed first and the identity last; the sheet returns between.
    let finish!: () => void;
    service.clearSession = () => new Promise<void>(resolve => { finish = resolve; });
    let leaving!: Promise<void>;
    service.getDriveAccessTokenOnly = jest.fn(async () => { leaving = service.signOut(); return 'drive'; });
    try {
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockCandidate).not.toHaveBeenCalled();
      expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
      expect(await service.reconnectDriveWallet()).toBe(false); // nor starts one
      expect(await service.sessionTokenFor('sub')).toBeNull(); // nor writes for them
      expect(service.getDriveAccessTokenOnly).toHaveBeenCalledTimes(1);
      finish();
      await leaving;
      service.getDriveAccessTokenOnly = jest.fn(async () => 'drive');
      mockCandidate.mockResolvedValue(wallet());
      expect(await service.reconnectDriveWallet()).toBe(true); // a new session may
    } finally {
      delete service.clearSession;
    }
  });

  it('reports nothing kept when the session ends while the key waits to be saved', async () => {
    const found = wallet();
    found.persist.mockImplementation(async ({ stillWanted }: any) => { mockKeychainGet.mockResolvedValue(false); return stillWanted(); });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(mockReportBackup).not.toHaveBeenCalled();
  });

  it('counts a saved key as restored although the identity cannot be read right after', async () => {
    const found = wallet();
    found.persist.mockImplementation(async () => { mockIdentity.mockResolvedValue(null); return true; });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(mockReportBackup).toHaveBeenCalledTimes(1);
  });

  it('tells the next session nothing about a key saved as the last one ended', async () => {
    const found = wallet();
    found.persist.mockImplementation(async () => { service.sessionChanges += 1; return true; });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(mockReportBackup).not.toHaveBeenCalled();
  });

  it('closes Google when the server ended the session and only the identity is left', async () => {
    mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
    mockCandidate.mockImplementation(async () => { mockKeychainGet.mockResolvedValue(false); return wallet(); });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.driveAccessToken).toBeNull();
    expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
  });

  it('leaves Google open for the same person authorizing it again in a new sign-in', async () => {
    mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
    mockCandidate.mockImplementation(async () => {
      mockKeychainGet.mockResolvedValue(false);
      service.driveAccessToken = 'new sign-in';
      return wallet();
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.driveAccessToken).toBe('new sign-in');
    expect(mockGoogleSignOut).not.toHaveBeenCalled();
  });

  describe('when the server ends the session and someone signs in meanwhile', () => {
    // Checked after the restore, which swallows what fails inside it.
    let reached: boolean;
    const during = (signIn: () => Promise<any>, until: () => boolean) => {
      reached = false;
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
      mockGoogleSignOut.mockImplementation(async () => { mockGoogleUser.mockReturnValue(null); });
      mockCandidate.mockImplementation(async () => {
        mockKeychainGet.mockResolvedValue(false);
        void signIn().catch(() => {});
        for (let i = 0; i < 50 && !until(); i += 1) await Promise.resolve();
        reached = until();
        return wallet();
      });
    };
    let configure: any;
    beforeEach(() => { configure = service.configureGoogleSignIn; service.configureGoogleSignIn = jest.fn(async () => {}); });
    afterEach(() => { expect(reached).toBe(true); service.configureGoogleSignIn = configure; mockGoogleSignOut.mockReset(); mockGoogleSignIn.mockReset(); });

    it('leaves alone the Google account their sheet opened, before it has a session or a token', async () => {
      mockGoogleSignIn.mockImplementation(() => {
        mockGoogleUser.mockReturnValue({ user: { id: 'sub' } }); // the same person again
        return new Promise(() => {});
      });
      during(() => service.signInWithGoogle(), () => mockGoogleSignIn.mock.calls.length === 1);
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockGoogleSignOut).toHaveBeenCalledTimes(1); // their own, before the sheet
      expect(mockGoogleUser()).toEqual({ user: { id: 'sub' } });
    });

    it('still closes Google when their sign-in failed before its sheet', async () => {
      service.configureGoogleSignIn = jest.fn(async () => { throw new Error('no Play Services'); });
      during(() => service.signInWithGoogle(), () => service.configureGoogleSignIn.mock.calls.length === 1);
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockGoogleSignIn).not.toHaveBeenCalled();
      expect(mockGoogleUser()).toBeNull();
    });

    it.each([
      ['cancelled', async () => ({ type: 'cancelled' })], ['failed', async () => { throw new Error('network'); }],
    ])('closes the account chosen for the one before once their own sign-in was %s', async (_name, answer) => {
      let end!: () => void;
      const sheet = new Promise<void>(resolve => { end = resolve; });
      mockGoogleSignIn.mockImplementation(async () => { await sheet; return answer(); });
      let theirs!: Promise<any>;
      during(() => { theirs = service.signInWithGoogle(); return theirs; }, () => mockGoogleSignIn.mock.calls.length === 1);
      const candidate = mockCandidate.getMockImplementation()!;
      mockCandidate.mockImplementation(async (...args: any[]) => {
        const found = await candidate(...args);
        mockGoogleUser.mockReturnValue({ user: { id: 'sub' } }); // the old sheet's
        return found;
      });
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockGoogleUser()).toEqual({ user: { id: 'sub' } }); // may be theirs yet
      const opened = service.googleSignIns;
      end();
      await expect(theirs).rejects.toThrow();
      expect(mockGoogleUser()).toBeNull();
      expect(service.googleSignIns).toBe(opened - 1); // and one chosen later is closed too
    });

    it('closes Google before an Apple sign-in, whose Drive backup must ask for its own account', async () => {
      const os = Platform.OS;
      (Platform as any).OS = 'ios';
      service.driveAccessToken = 'from before';
      try {
        during(() => service.signInWithApple(), () => mockGoogleSignOut.mock.calls.length === 1);
        expect(await service.reconnectDriveWallet()).toBe(false);
        expect(mockGoogleUser()).toBeNull();
        expect(service.driveAccessToken).toBeNull();
      } finally {
        (Platform as any).OS = os;
      }
    });
  });

  it('starts an Apple sign-in without the Google account and Drive token from before', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'ios';
    service.driveAccessToken = 'from before';
    let atSignOut: unknown = 'not signed out';
    mockGoogleSignOut.mockImplementation(async () => { atSignOut = service.driveAccessToken; return null; });
    try {
      await service.signInWithApple().catch(() => {}); // no Apple here: it ends right after
      expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
      expect(atSignOut).toBeNull();
      expect(service.driveAccessToken).toBeNull();
    } finally {
      (Platform as any).OS = os;
      service.driveAccessToken = null;
    }
  });

  describe('Google tokens', () => {
    const { GoogleSignin } = require('@react-native-google-signin/google-signin');
    const original = GoogleSignin.getTokens;
    beforeEach(() => { service.googleTokensTurn = Promise.resolve(); });
    afterEach(() => { GoogleSignin.getTokens = original; service.googleTokensTurn = Promise.resolve(); jest.useRealTimers(); });

    it('are asked for one person at a time', async () => {
      const answers: Array<(value: any) => void> = [];
      GoogleSignin.getTokens = jest.fn(() => new Promise(resolve => answers.push(resolve)));
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
      const first = service.googleTokens('sub');
      const second = service.googleTokens('next');
      await new Promise<void>(resolve => setImmediate(() => resolve()));
      expect(GoogleSignin.getTokens).toHaveBeenCalledTimes(1);
      mockGoogleUser.mockReturnValue({ user: { id: 'next' } });
      answers[0]({ accessToken: 'first' });
      expect(await first).toEqual({ accessToken: 'first' });
      await new Promise<void>(resolve => setImmediate(() => resolve()));
      answers[1]({ accessToken: 'second' });
      expect(await second).toEqual({ accessToken: 'second' });
    });

    const driveUser = (id: string) => ({ user: { id }, scopes: ['https://www.googleapis.com/auth/drive.appdata'] });
    const authorize = () => {
      delete service.getDriveAccessTokenOnly; // the real one
      service.configureGoogleSignIn = async () => {};
      return service.getDriveAccessTokenOnly({ expectedGoogleSubject: 'sub' });
    };
    afterEach(() => { delete service.configureGoogleSignIn; });

    it('are not asked for once another account is open, which stays open', async () => {
      GoogleSignin.getTokens = jest.fn();
      let turn!: () => void;
      service.googleTokensTurn = new Promise<void>(resolve => { turn = resolve; });
      mockGoogleUser.mockReturnValue(driveUser('sub'));
      const waiting = authorize();
      await new Promise<void>(resolve => setImmediate(() => resolve()));
      mockGoogleUser.mockReturnValue(driveUser('next'));
      service.driveAccessToken = 'theirs';
      turn();
      expect(await waiting).toBeNull();
      expect(GoogleSignin.getTokens).not.toHaveBeenCalled();
      expect(mockGoogleSignOut).not.toHaveBeenCalled();
      expect(service.driveAccessToken).toBe('theirs');
    });

    it.each(['while the Google sheet was open', 'while waiting its turn'])('are not asked for once nobody wants them (%s)', async when => {
      GoogleSignin.getTokens = jest.fn();
      delete service.getDriveAccessTokenOnly;
      service.configureGoogleSignIn = async () => {};
      let wanted = true;
      let turn = () => {};
      if (when === 'while waiting its turn') {
        mockGoogleUser.mockReturnValue(driveUser('sub'));
        service.googleTokensTurn = new Promise<void>(resolve => { turn = resolve; });
      } else {
        mockGoogleUser.mockReturnValue(null);
        mockGoogleSignIn.mockImplementation(async () => {
          mockGoogleUser.mockReturnValue(driveUser('sub'));
          wanted = false;
          return { type: 'success', data: driveUser('sub') };
        });
      }
      const waiting = service.getDriveAccessTokenOnly({
        expectedGoogleSubject: 'sub', privateToken: true, stillWanted: async () => wanted,
      });
      await new Promise<void>(resolve => setImmediate(() => resolve()));
      wanted = false;
      turn();
      expect(await waiting).toBeNull();
      expect(GoogleSignin.getTokens).not.toHaveBeenCalled();
    });

    it('are not kept for whoever opened Google while they were answered', async () => {
      mockGoogleUser.mockReturnValue(driveUser('sub'));
      GoogleSignin.getTokens = jest.fn(async () => {
        mockGoogleUser.mockReturnValue(driveUser('next'));
        service.driveAccessToken = 'theirs';
        return { accessToken: 'late' };
      });
      expect(await authorize()).toBe('late');
      expect(service.driveAccessToken).toBe('theirs');
    });

    it('wait for the app to be in front before any screen of Google', async () => {
      await authorize().catch(() => {});
      service.configureGoogleSignIn = async () => {};
      mockGoogleUser.mockReturnValue(null);
      mockGoogleSignIn.mockReset().mockResolvedValue({ type: 'cancelled' });
      let unlock!: () => void;
      const unlocked = new Promise<void>(resolve => { unlock = resolve; });
      const restoring = service.reconnectDriveWallet(undefined, () => true, () => unlocked);
      for (let i = 0; i < 60; i += 1) await Promise.resolve();
      expect(mockGoogleSignIn).not.toHaveBeenCalled();
      unlock();
      expect(await restoring).toBe(false);
      expect(mockGoogleSignIn).toHaveBeenCalledTimes(1);
    });

    it('read the session before they wait for the app to be in front, not after', async () => {
      await authorize().catch(() => {});
      service.configureGoogleSignIn = async () => {};
      mockGoogleUser.mockReturnValue(null);
      mockGoogleSignIn.mockReset().mockResolvedValue({ type: 'cancelled' });
      const order: string[] = [];
      const read = mockKeychainGet.getMockImplementation();
      const value = await mockKeychainGet();
      mockKeychainGet.mockImplementation(async (...args: any[]) => { order.push('session'); return read ? read(...args) : value; });
      mockGoogleSignIn.mockImplementation(async () => { order.push('google'); return { type: 'cancelled' }; });
      await service.reconnectDriveWallet(undefined, () => true, async () => { order.push('front'); });
      const google = order.indexOf('google');
      expect(google).toBeGreaterThan(0);
      expect(order[google - 1]).toBe('front');
    });

    it('offer the choice when another account was left open with Drive access', async () => {
      await authorize().catch(() => {});
      service.configureGoogleSignIn = async () => {};
      mockGoogleUser.mockReturnValue(driveUser('other'));
      mockGoogleSignOut.mockReset().mockImplementation(async () => { mockGoogleUser.mockReturnValue(null); });
      mockGoogleSignIn.mockReset().mockImplementation(async () => {
        mockGoogleUser.mockReturnValue(driveUser('sub'));
        return { type: 'success', data: driveUser('sub') };
      });
      await service.getDriveAccessTokenOnly({ expectedGoogleSubject: 'sub' });
      expect(mockGoogleSignIn).toHaveBeenCalledTimes(1);
      expect(mockGoogleUser()).toEqual(driveUser('sub'));
    });

    it('leave a missing Play Services to the caller, without a dialog of Google', async () => {
      await authorize().catch(() => {});
      GoogleSignin.hasPlayServices.mockClear()
        .mockRejectedValueOnce(Object.assign(new Error('outdated'), { code: 'PLAY_SERVICES_NOT_AVAILABLE' }));
      await expect(service.getDriveAccessTokenOnly({ explainsPlayServices: true }))
        .rejects.toMatchObject({ supportCode: 'DRIVE-PLAY-SERVICES' });
      expect(GoogleSignin.hasPlayServices).toHaveBeenCalledWith({ showPlayServicesUpdateDialog: false });
      // Android had no screen to ask from: nothing to update.
      GoogleSignin.hasPlayServices.mockRejectedValueOnce(new Error('activity is null'));
      expect(await service.getDriveAccessTokenOnly({ explainsPlayServices: true })).toBeNull();
    });

    it('tell the person to restart when Google never answers', async () => {
      jest.useFakeTimers();
      mockGoogleUser.mockReturnValue(driveUser('sub'));
      GoogleSignin.getTokens = jest.fn(() => new Promise(() => {}));
      const waiting = expect(authorize()).rejects.toMatchObject({ supportCode: 'DRIVE-NO-ANSWER' });
      await jest.advanceTimersByTimeAsync(61000);
      await waiting;
      expect(mockGoogleSignOut).not.toHaveBeenCalled();
    });

    it.each(['identity', 'session'])('are not held up by a phone that never reads the %s', async what => {
      jest.useFakeTimers();
      GoogleSignin.getTokens = jest.fn().mockResolvedValue({ accessToken: 'drive' });
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
      service.getDriveAccessTokenOnly = jest.fn(async (options: any) => {
        (what === 'identity' ? mockIdentity : mockKeychainGet).mockImplementation(() => new Promise(() => {}));
        return (await service.googleTokens('sub', options.stillWanted)).accessToken;
      });
      const ended = expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'unexpected' });
      await jest.advanceTimersByTimeAsync(60000);
      await ended;
      expect(GoogleSignin.getTokens).not.toHaveBeenCalled();
      const next = service.googleTokens('sub');
      await jest.advanceTimersByTimeAsync(16000);
      expect(await next).toEqual({ accessToken: 'drive' });
    });

    it.each(['identity', 'session'])('are not even asked for when the %s cannot be read first', async what => {
      jest.useFakeTimers();
      (what === 'identity' ? mockIdentity : mockKeychainGet).mockImplementation(() => new Promise(() => {}));
      const ended = expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'unexpected' });
      await jest.advanceTimersByTimeAsync(16000);
      await ended;
      expect(service.getDriveAccessTokenOnly).not.toHaveBeenCalled();
    });

    it('are given up on, never mixed, when an earlier request does not end', async () => {
      jest.useFakeTimers();
      GoogleSignin.getTokens = jest.fn(() => new Promise(() => {}));
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' } });
      const first = expect(service.googleTokens('sub')).rejects.toMatchObject({ supportCode: 'DRIVE-NO-ANSWER' });
      for (let i = 0; i < 2; i += 1) {
        const waiting = expect(service.googleTokens('sub')).rejects.toMatchObject({ supportCode: 'DRIVE-NO-ANSWER' });
        await jest.advanceTimersByTimeAsync(20000);
        await waiting;
      }
      await jest.advanceTimersByTimeAsync(60000);
      await first; // the first caller is not left waiting either
      const late = expect(service.googleTokens('sub')).rejects.toMatchObject({ supportCode: 'DRIVE-NO-ANSWER' });
      await jest.advanceTimersByTimeAsync(20000);
      await late;
      expect(GoogleSignin.getTokens).toHaveBeenCalledTimes(1);
    });
  });

  it.each([true, false])('remembers whether Google left a sign-in without an answer (%s)', async unanswered => {
    const { GoogleDriveUnansweredError } = require('../googleDriveAuthPolicy');
    const configure = service.configureGoogleSignIn;
    service.configureGoogleSignIn = jest.fn(async () => {});
    mockGoogleUser.mockReturnValue(null);
    mockGoogleSignIn.mockReset().mockResolvedValue({ type: 'success', data: { user: { id: 'sub' }, idToken: null } });
    service.googleTokens = jest.fn().mockRejectedValue(unanswered ? new GoogleDriveUnansweredError() : new Error('no'));
    service.driveUnanswered = !unanswered;
    try {
      await service.signInWithGoogle().catch(() => {}); // ends for want of an id token
      expect(service.googleTokens).toHaveBeenCalledTimes(1);
      expect(service.driveUnanswered).toBe(unanswered);
    } finally {
      delete service.googleTokens;
      service.driveUnanswered = false;
      service.configureGoogleSignIn = configure;
      mockGoogleSignIn.mockReset();
    }
  });

  it('marks a session the server ended, which no sign-out announces', async () => {
    const run: Promise<void>[] = [];
    let Keychain: any;
    let unobserved: any;
    jest.isolateModules(() => {
      const { installSessionObserver, AUTH_KEYCHAIN_SERVICE } = require('../sessionStore');
      Keychain = require('react-native-keychain');
      unobserved = { ...Keychain };
      installSessionObserver();
      const isolated = require('../authService').AuthService.getInstance();
      run.push((async () => {
        const before = isolated.sessionMark;
        await Keychain.resetGenericPassword({ service: 'another' });
        expect(isolated.sessionMark).toBe(before);
        await Keychain.resetGenericPassword({ service: AUTH_KEYCHAIN_SERVICE });
        expect(isolated.sessionMark).not.toBe(before);
      })());
    });
    try { await run[0]; } finally { Object.assign(Keychain, unobserved); }
  });

  it('gives a session token only to the identity it belongs to', async () => {
    expect(await service.sessionTokenFor('sub')).toBe(token);
    expect(await service.sessionTokenFor('someone else')).toBeNull();
    mockKeychainGet.mockResolvedValue(false);
    expect(await service.sessionTokenFor('sub')).toBeNull();
  });

  it.each([
    ['keeps', '0xabc', false], ['waits for the registration of', null, false], ['drops with its session', '0xabc', true],
  ])('%s the receiving address of a wallet that is back', async (_name, bscAddress, ended) => {
    anchors = { algorandAddress: 'ALGO', bscAddress };
    const restored = wallet();
    const persist = restored.persist.getMockImplementation()!;
    restored.persist.mockImplementation(async (options: any) => {
      const saved = await persist(options);
      if (ended) service.sessionChanges += 1;
      return saved;
    });
    mockCandidate.mockResolvedValue(restored);
    expect(await service.reconnectDriveWallet()).toBe(!ended);
    expect(restored.publish).toHaveBeenCalledTimes(bscAddress && !ended ? 1 : 0);
  });

  it.each([
    ['another phone replaced the wallet', () => { anchors = { algorandAddress: 'ALGO', bscAddress: '0xnew' }; }],
    ['the server stops answering', () => mockQuery.mockRejectedValue(new Error('offline'))],
  ])('shows no receiving address and claims no backup when, while saving, %s', async (_name, meanwhile) => {
    anchors = { algorandAddress: 'ALGO', bscAddress: '0xabc' };
    jest.spyOn(console, 'warn').mockImplementation(() => {});
    const restored = wallet();
    const persist = restored.persist.getMockImplementation()!;
    restored.persist.mockImplementation(async (options: any) => {
      const saved = await persist(options);
      meanwhile();
      return saved;
    });
    mockCandidate.mockResolvedValue(restored);
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(restored.publish).not.toHaveBeenCalled();
    expect(mockReportBackup).not.toHaveBeenCalled();
  });

  it('does not call one failed look at who is signed in a wrong backup', async () => {
    mockCandidate.mockImplementation(async () => { throw new Error('not reached'); });
    service.getDriveAccessTokenOnly = jest.fn(async () => {
      // The next look is the one before Drive's token is used, then the one inside.
      const look = mockIdentity.getMockImplementation()!;
      mockQuery.mockImplementationOnce(async () => {
        mockIdentity.mockImplementationOnce(look as any).mockResolvedValueOnce(null);
        return { data: { myWalletAnchors: anchors } };
      });
      return 'drive';
    });
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'unexpected' });
    expect(mockCandidate).not.toHaveBeenCalled();
  });

  it('counts the wallet as back even when its receiving address could not be kept', async () => {
    anchors = { algorandAddress: 'ALGO', bscAddress: '0xabc' };
    const restored = wallet();
    restored.publish.mockRejectedValue(new Error('keystore'));
    mockCandidate.mockResolvedValue(restored);
    expect(await service.reconnectDriveWallet()).toBe(true);
  });

  it('gives no token whose session ended while the identity was being read', async () => {
    mockIdentity.mockImplementationOnce(async () => {
      service.sessionResets += 1; // as onSessionReset does
      return { provider: 'google', subject: 'sub' };
    });
    expect(await service.sessionTokenFor('sub')).toBeNull();
    expect(await service.sessionTokenFor('sub')).toBe(token);
  });

  it('never pairs the next person with a token left from the session before', async () => {
    mockIdentity.mockResolvedValue({ provider: 'google', subject: 'next', userId: '8' });
    expect(await service.sessionTokenFor('next')).toBeNull();
    token = tokenFor(7, 1); // refreshed meanwhile: still not theirs
    expect(await service.sessionTokenFor('next')).toBeNull();
    token = tokenFor(8); // their own session is stored
    expect(await service.sessionTokenFor('next')).toBe(token);
  });

  it('leaves alone the Google access the next person already has', async () => {
    mockCandidate.mockImplementation(async () => {
      mockIdentity.mockResolvedValue({ provider: 'google', subject: 'next' });
      mockGoogleUser.mockReturnValue({ user: { id: 'next' } });
      token = tokenFor(8);
      service.driveAccessToken = 'theirs';
      return wallet();
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.driveAccessToken).toBe('theirs');
    expect(mockGoogleSignOut).not.toHaveBeenCalled();
  });

  it('cleans up after a Google account chosen for a session that is gone', async () => {
    service.getDriveAccessTokenOnly = jest.fn(async (options: any) => {
      options.onGoogleUser('wrong');
      mockIdentity.mockResolvedValue({ provider: 'apple', subject: 'next' });
      mockGoogleUser.mockReturnValue({ user: { id: 'wrong' } });
      throw Object.assign(new Error('mismatch'), { name: 'GoogleDriveAccountMismatchError' });
    });
    await expect(service.reconnectDriveWallet()).rejects.toThrow('mismatch');
    expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
  });

  describe('with the real Google authorization', () => {
    const DRIVE = ['https://www.googleapis.com/auth/drive.appdata'];
    beforeEach(() => {
      delete service.getDriveAccessTokenOnly;
      service.configureGoogleSignIn = jest.fn();
    });

    it('keeps its token out of the shared cache, where the next person\'s may be', async () => {
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' }, scopes: DRIVE });
      service.driveAccessToken = 'cached';
      mockCandidate.mockResolvedValue(wallet());
      expect(await service.reconnectDriveWallet()).toBe(true);
      expect(mockCandidate.mock.calls[0][1]).toBe('drive');
      expect(service.driveAccessToken).toBe('cached');
    });

    it('does not take the next person\'s account for one it opened', async () => {
      // Their sheet closed; neither their identity nor their token is stored yet.
      let reads = 0;
      mockGoogleUser.mockImplementation(() => {
        reads += 1;
        if (reads === 1) return { user: { id: 'sub' }, scopes: DRIVE };
        mockIdentity.mockResolvedValue(null);
        return { user: { id: 'next' }, scopes: DRIVE };
      });
      await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ name: 'GoogleDriveAccountMismatchError' });
      expect(mockGoogleSignOut).not.toHaveBeenCalled();
    });

    it('opens account selection instead of asking a wrong account for permission', async () => {
      mockGoogleUser.mockReturnValue({ user: { id: 'wrong' }, scopes: [] });
      mockGoogleSignOut.mockImplementation(async () => { mockGoogleUser.mockReturnValue(null); });
      mockGoogleSignIn.mockImplementation(async () => {
        const data = { user: { id: 'sub' }, scopes: DRIVE };
        mockGoogleUser.mockReturnValue(data);
        return { type: 'success', data };
      });
      mockCandidate.mockResolvedValue(wallet());
      expect(await service.reconnectDriveWallet()).toBe(true); // addScopes is not even mocked
    });

    it('opens no Google sheet when the session ends while Google is being closed', async () => {
      mockGoogleUser.mockReturnValue({ user: { id: 'sub' }, scopes: DRIVE });
      mockGoogleSignOut.mockImplementation(async () => {
        mockGoogleUser.mockReturnValue(null);
        mockKeychainGet.mockResolvedValue(false);
      });
      mockCandidate.mockRejectedValue(Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 }));
      await expect(service.reconnectDriveWallet()).rejects.toThrow();
      expect(mockGoogleSignOut).toHaveBeenCalled();
      expect(mockGoogleSignIn).not.toHaveBeenCalled();
    });

    it('leaves the access the next person got while a wrong account was being closed', async () => {
      mockGoogleUser.mockReturnValue({ user: { id: 'wrong' }, scopes: DRIVE });
      mockGoogleSignOut.mockImplementation(async () => {
        mockIdentity.mockResolvedValue({ provider: 'google', subject: 'next' });
        mockGoogleUser.mockReturnValue({ user: { id: 'next' }, scopes: DRIVE });
        service.driveAccessToken = 'theirs';
      });
      mockGoogleSignIn.mockClear();
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockGoogleSignIn).not.toHaveBeenCalled(); // no sheet over the next person
      expect(service.driveAccessToken).toBe('theirs');
    });

    it('opens nothing of Google when the session ends while the app is locked', async () => {
      const listeners = new Set<() => void>();
      const watch = jest.spyOn(require('../sessionStore'), 'onSessionReset').mockImplementation((listener: any) => {
        listeners.add(listener);
        return () => { listeners.delete(listener); };
      });
      try {
        mockGoogleUser.mockReturnValue(null);
        mockGoogleSignIn.mockReset().mockResolvedValue({ type: 'cancelled' });
        // The last wait before the sheet: nothing after it would notice.
        let last = 0;
        await service.reconnectDriveWallet(undefined, () => true, async () => { last += 1; }).catch(() => {});
        expect(mockGoogleSignIn).toHaveBeenCalledTimes(1);
        mockGoogleSignIn.mockClear();
        let waits = 0;
        // The app hears of the sign-out only a second later.
        await service.reconnectDriveWallet(undefined, () => true, async () => {
          waits += 1;
          if (waits === last) listeners.forEach(listener => listener());
        }).catch(() => {});
        expect(waits).toBe(last);
        expect(mockGoogleSignIn).not.toHaveBeenCalled();
        expect(listeners.size).toBe(0);
      } finally {
        watch.mockRestore();
      }
    });

    it('closes a wrong account its own sheet returned after the person stopped waiting', async () => {
      let asked = true;
      mockGoogleUser.mockReturnValue(null);
      mockGoogleSignIn.mockImplementation(async () => {
        const data = { user: { id: 'wrong' }, scopes: DRIVE };
        mockGoogleUser.mockReturnValue(data);
        asked = false;
        return { type: 'success', data };
      });
      mockGoogleSignOut.mockReset().mockImplementation(async () => { mockGoogleUser.mockReturnValue(null); });
      await service.reconnectDriveWallet(undefined, () => asked).catch(() => {});
      expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
      expect(mockGoogleUser()).toBeNull();
    });

    it('closes a wrong account its own sheet returned after the session ended', async () => {
      mockGoogleUser.mockReturnValue(null);
      mockGoogleSignIn.mockImplementation(async () => {
        const data = { user: { id: 'wrong' }, scopes: DRIVE };
        mockGoogleUser.mockReturnValue(data);
        mockKeychainGet.mockResolvedValue(false);
        return { type: 'success', data };
      });
      await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ name: 'GoogleDriveAccountMismatchError' });
      expect(mockGoogleSignOut).toHaveBeenCalledTimes(1);
    });
  });

  it('leaves the next person\'s Google account alone before their identity is stored', async () => {
    mockCandidate.mockImplementation(async () => {
      mockIdentity.mockResolvedValue(null);
      mockGoogleUser.mockReturnValue({ user: { id: 'next' } });
      return wallet();
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(mockCandidate).toHaveBeenCalled();
    expect(mockGoogleSignOut).not.toHaveBeenCalled();
  });

  it('does not touch the next person\'s Google session to renew a rejected token', async () => {
    // The real methods: Google rejects the token just as someone else signs in.
    delete service.getDriveAccessTokenOnly;
    service.configureGoogleSignIn = jest.fn();
    mockGoogleUser.mockReturnValue({ user: { id: 'sub' }, scopes: ['https://www.googleapis.com/auth/drive.appdata'] });
    mockCandidate.mockImplementation(async () => {
      mockIdentity.mockResolvedValue({ provider: 'google', subject: 'next' });
      mockGoogleUser.mockReturnValue({ user: { id: 'next' }, scopes: [] });
      token = tokenFor(8);
      service.driveAccessToken = 'theirs';
      throw Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 });
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.configureGoogleSignIn).toHaveBeenCalledTimes(1); // for the first token only
    expect(mockGoogleSignOut).not.toHaveBeenCalled();
    expect(mockGoogleSignIn).not.toHaveBeenCalled();
    expect(service.driveAccessToken).toBe('theirs');
  });

  it('has the save refused when another phone registers a wallet meanwhile', async () => {
    const found = wallet();
    found.persist.mockImplementation(async ({ confirmRegistered }: any) => {
      await confirmRegistered();
      anchors = { algorandAddress: 'NEWER', bscAddress: null };
      await confirmRegistered();
      return true;
    });
    mockCandidate.mockResolvedValue(found);
    await expect(service.reconnectDriveWallet()).rejects.toMatchObject({ code: 'mismatch' });
    expect(mockReportBackup).not.toHaveBeenCalled();
  });

  it('has the save refused, without waiting, once a sign-out starts', async () => {
    const found = wallet();
    const answers: boolean[] = [];
    let finish!: () => void;
    jest.spyOn(service as any, 'clearSession').mockReturnValue(new Promise<void>(resolve => { finish = resolve; }));
    let leaving!: Promise<void>;
    found.persist.mockImplementation(async ({ confirmRegistered }: any) => {
      answers.push(await confirmRegistered());
      leaving = service.signOut(); // still clearing when the save asks
      const wanted = await confirmRegistered();
      answers.push(wanted);
      return wanted;
    });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(answers).toEqual([true, false]);
    finish();
    await leaving;
  });

  it('leaves the next session its token even when Google handed out the same one', async () => {
    service.driveAccessToken = 'same';
    mockCandidate.mockImplementation(async () => {
      token = tokenFor(8);
      service.driveAccessToken = 'same'; // their own sign-in's
      return wallet();
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.driveAccessToken).toBe('same');
  });

  it('leaves the next session the same token when the old upload is rejected late', async () => {
    service.driveAccessToken = 'drive';
    const found = wallet();
    found.persist.mockImplementation(async () => {
      service.driveAccessToken = 'drive'; // their own sign-in's
      throw Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 });
    });
    mockCandidate.mockResolvedValue(found);
    await expect(service.reconnectDriveWallet()).rejects.toThrow('401');
    expect(service.driveAccessToken).toBe('drive');
  });

  it('does not open Drive for a person who stopped while the server was asked', async () => {
    let asked = true;
    const answer = mockQuery.getMockImplementation()!;
    mockQuery.mockImplementation((options: any) => { asked = false; return answer(options); });
    mockCandidate.mockResolvedValue(wallet());
    expect(await service.reconnectDriveWallet(undefined, () => asked)).toBe(false);
    expect(mockCandidate).not.toHaveBeenCalled();
  });

  it('stops reading Drive at once when the server ends the session, before the keystore answers', async () => {
    let announce!: () => void;
    const watch = jest.spyOn(require('../sessionStore'), 'onSessionReset').mockImplementation((listener: any) => {
      announce = listener;
      return () => {};
    });
    try {
      mockCandidate.mockImplementation(async (_subject: string, _token: string, options: any) => {
        expect(options.stopped()).toBe(false);
        announce();
        expect(options.stopped()).toBe(true);
        throw new Error('The wallet recovery was stopped');
      });
      expect(await service.reconnectDriveWallet()).toBe(false);
      expect(mockCandidate).toHaveBeenCalledTimes(1);
    } finally {
      watch.mockRestore();
    }
  });

  it('does not go on to older backups for a person who stopped', async () => {
    let asked = true;
    const { WalletRecoveryError } = require('../walletRecoveryErrors');
    mockCandidate.mockImplementation(async () => { asked = false; throw new WalletRecoveryError('missing'); });
    expect(await service.reconnectDriveWallet(undefined, () => asked)).toBe(false);
    expect(mockCandidate).toHaveBeenCalledTimes(1);
  });

  it('opens Google afresh after it rejected the renewed token too', async () => {
    service.getDriveAccessTokenOnly.mockResolvedValueOnce('A').mockResolvedValueOnce('B');
    mockCandidate.mockRejectedValue(Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 }));
    await expect(service.reconnectDriveWallet()).rejects.toThrow('401');
    expect(mockCandidate).toHaveBeenCalledTimes(2); // renewed once, never more
    expect(mockClearToken.mock.calls.map(([value]) => value)).toEqual(['A', 'B']);
    mockCandidate.mockReset().mockResolvedValue(wallet());
    service.getDriveAccessTokenOnly.mockClear();
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(service.getDriveAccessTokenOnly).toHaveBeenCalledWith(expect.objectContaining({ forceFreshSignIn: true }));
  });

  it('drops a token rejected after the person stopped waiting, without asking Google again', async () => {
    let asked = true;
    mockCandidate.mockImplementation(async () => {
      asked = false;
      throw Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 });
    });
    service.driveAccessToken = 'drive';
    service.getDriveAccessTokenOnly.mockResolvedValue('drive');
    expect(await service.reconnectDriveWallet(undefined, () => asked)).toBe(false);
    expect(mockClearToken).toHaveBeenCalledWith('drive');
    expect(service.driveAccessToken).toBeNull();
    expect(service.getDriveAccessTokenOnly).toHaveBeenCalledTimes(1);
  });

  describe('a sign-in confirming the address it verified', () => {
    const { apolloClient } = require('../../apollo/client');
    const { setGenericPassword, resetGenericPassword } = require('react-native-keychain');
    const { deriveEvmKeyFromMasterSecret } = require('../evmWallet');
    const secret = new Uint8Array(32).fill(7);
    const own = deriveEvmKeyFromMasterSecret(secret, { accountType: 'personal', accountIndex: 0 }).address;
    const CHANGED = { success: false, error: 'La billetera cambió. Inicia sesión de nuevo.' };
    const confirm = (bscAddress: string | null = null, attempt = service.sessionChanges) => service.registerSignInAddress(
      'ALGO', { algorandAddress: 'ALGO', bscAddress },
      { context: 'google_sign_in', subject: 'sub', session: 'mine', attempt, evidenceSink: {} });
    const answer = (payload: any) => apolloClient.mutate.mockResolvedValueOnce({ data: { updateAccountAlgorandAddress: payload } });
    beforeEach(() => { resetGenericPassword.mockReset().mockResolvedValue(false); });
    afterEach(() => { apolloClient.mutate.mockReset(); });

    it('asks for it only while it is still the registered one', async () => {
      answer({ success: true });
      expect((await confirm()).success).toBe(true);
      // The one that sends the comparison: the other would drop it unsaid.
      expect(apolloClient.mutate.mock.calls[0][0].mutation).toBe('replace');
      expect(apolloClient.mutate.mock.calls[0][0].variables)
        .toEqual({ algorandAddress: 'ALGO', expectedCurrentAddress: 'ALGO', expectedCurrentBscAddress: '' });
      expect(apolloClient.mutate.mock.calls[0][0].context).toMatchObject({ pinnedAuthToken: 'mine' });
      answer({ success: true });
      await confirm('0xabc');
      expect(apolloClient.mutate.mock.calls[1][0].variables.expectedCurrentBscAddress).toBe('0xabc');
      expect(setGenericPassword).not.toHaveBeenCalled();
    });

    it.each([
      ['another Algorand address', { algorandAddress: 'NEWER', bscAddress: null }],
      ['the BSC address of another key', { algorandAddress: 'ALGO', bscAddress: '0x' + 'cd'.repeat(20) }],
      ['something it cannot read', null],
    ])('ends when another phone registered %s meanwhile', async (_name, now) => {
      anchors = now;
      mockLocal.mockResolvedValue(secret);
      answer(CHANGED);
      await expect(confirm()).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      // No session is left for the next start, also when it cannot be deleted.
      expect(resetGenericPassword).toHaveBeenCalledTimes(1);
      expect(setGenericPassword.mock.calls.map(([, value]: any[]) => value))
        .toEqual([JSON.stringify({ accessToken: '', refreshToken: '' })]);
    });

    it('goes on when another phone only added this same wallet\'s BSC address', async () => {
      anchors = { algorandAddress: 'ALGO', bscAddress: own.toLowerCase() };
      mockLocal.mockResolvedValue(secret);
      answer(CHANGED);
      expect((await confirm()).success).toBe(true);
      expect(setGenericPassword).not.toHaveBeenCalled();
      expect(mockQuery.mock.calls.map(([options]) => options.context))
        .toEqual([expect.objectContaining({ pinnedAuthToken: 'mine', queryDeduplication: false })]);
    });

    it('leaves alone the session of a sign-in that started since', async () => {
      anchors = { algorandAddress: 'NEWER', bscAddress: null };
      answer(CHANGED);
      await expect(confirm(null, service.sessionChanges - 1)).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(resetGenericPassword).not.toHaveBeenCalled();
      expect(setGenericPassword).not.toHaveBeenCalled();
    });

    it('leaves alone a session stored while its own could not be deleted', async () => {
      anchors = { algorandAddress: 'NEWER', bscAddress: null };
      answer(CHANGED);
      resetGenericPassword.mockImplementationOnce(async () => {
        service.sessionChanges += 1; // the next person's sign-in
        throw new Error('keystore busy');
      });
      await expect(confirm()).rejects.toThrow(/RECOVERY-REGISTRATION-CHANGED/);
      expect(setGenericPassword).not.toHaveBeenCalled();
    });

    it.each([
      [{ expectedCurrentAddress: '' }, 'replace'],
      [{ expectedCurrentBscAddress: '' }, 'replace'],
      [{}, 'update'],
    ])('sends every expectation it is given, an empty one too (%j)', async (expected, mutation) => {
      answer({ success: true });
      await require('../authService').registerAlgorandAddressChecked('ALGO', expected);
      const sent = apolloClient.mutate.mock.calls[0][0];
      expect(sent.mutation).toBe(mutation);
      expect(sent.variables).toEqual({ algorandAddress: 'ALGO', ...expected });
    });

    it('goes on when the server failed for another reason', async () => {
      answer({ success: false, error: 'Error interno del servidor' });
      expect((await confirm()).success).toBe(false);
      apolloClient.mutate.mockRejectedValueOnce(new Error('offline'));
      expect((await confirm()).success).toBe(false);
      expect(setGenericPassword).not.toHaveBeenCalled();
    });
  });

  it('leaves alone a token the next person got while the session was first read', async () => {
    service.driveAccessToken = 'from before';
    mockIdentity.mockImplementationOnce(async () => {
      service.sessionChanges += 1; // their sign-in started
      service.driveAccessToken = 'theirs';
      return { provider: 'google', subject: 'sub' };
    });
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(service.driveAccessToken).toBe('theirs');
  });

  it.each([true, false])('shows a stored address only while its session is still there (%s)', async still => {
    const { DeviceEventEmitter } = require('react-native');
    const shown = jest.fn();
    const listening = DeviceEventEmitter.addListener('ALGORAND_ADDRESS_UPDATED', shown);
    let open = true;
    let stored!: () => void;
    const { setGenericPassword } = require('react-native-keychain');
    setGenericPassword.mockImplementationOnce(() => new Promise<void>(resolve => { stored = resolve; }));
    try {
      const updating = service.forceUpdateLocalAlgorandAddress('ADDR', { type: 'personal', index: 0 }, async () => open);
      await new Promise(resolve => setImmediate(() => resolve(undefined)));
      expect(shown).not.toHaveBeenCalled();
      open = still;
      stored();
      expect(await updating).toBe(still);
      expect(shown).toHaveBeenCalledTimes(still ? 1 : 0);
    } finally {
      listening.remove();
    }
  });

  it.each([['ADDR', 0], ['OLD', 1]])('tells of a checked address only when it was not here yet (stored: %s)', async (stored, times) => {
    const { DeviceEventEmitter } = require('react-native');
    const { setGenericPassword } = require('react-native-keychain');
    const reading = jest.spyOn(service, 'getStoredAlgorandAddress').mockResolvedValue(stored);
    const shown = jest.fn();
    const listening = DeviceEventEmitter.addListener('ALGORAND_ADDRESS_UPDATED', shown);
    setGenericPassword.mockClear();
    try {
      expect(await service.forceUpdateLocalAlgorandAddress('ADDR', { type: 'personal', index: 0 }, async () => true, true)).toBe(true);
      expect(shown).toHaveBeenCalledTimes(times);
      expect(setGenericPassword).toHaveBeenCalledTimes(times);
    } finally {
      reading.mockRestore();
      listening.remove();
    }
  });

  it('does not store the address again when the session ended while it was looked up', async () => {
    const { setGenericPassword } = require('react-native-keychain');
    setGenericPassword.mockClear();
    let open = true;
    const reading = jest.spyOn(service, 'getStoredAlgorandAddress').mockImplementation(async () => { open = false; return null; });
    try {
      expect(await service.forceUpdateLocalAlgorandAddress('ADDR', { type: 'personal', index: 0 }, async () => open, true)).toBe(false);
      expect(setGenericPassword).not.toHaveBeenCalled();
    } finally {
      reading.mockRestore();
    }
  });

  it('keeps no token in the queue once it was handed over', async () => {
    mockGoogleUser.mockReturnValue(null);
    expect(await service.googleTokens()).toMatchObject({ accessToken: expect.any(String) });
    expect(await service.googleTokensTurn).toBeUndefined();
  });

  it('asks the server nothing more once the person stopped waiting', async () => {
    const found = wallet();
    let asked = true;
    found.persist.mockImplementation(async ({ confirmRegistered }: any) => {
      asked = false;
      mockQuery.mockClear().mockImplementation(() => new Promise(() => {}));
      return confirmRegistered();
    });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet(undefined, () => asked)).toBe(false);
    expect(mockQuery).not.toHaveBeenCalled();
  });

  it('opens Google again after a token was rejected while saving, until a new one is given', async () => {
    const found = wallet();
    found.persist.mockRejectedValueOnce(Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 }));
    mockCandidate.mockResolvedValue(found);
    await expect(service.reconnectDriveWallet()).rejects.toThrow('401');
    const ask = service.getDriveAccessTokenOnly;
    ask.mockClear();
    ask.mockResolvedValueOnce(null); // the sheet was closed
    expect(await service.reconnectDriveWallet()).toBe(false);
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(ask.mock.calls.map(([options]: any) => !!options.forceFreshSignIn)).toEqual([true, true, false]);
  });

  it.each([['insufficientPermissions', true], ['storageQuotaExceeded', false]])(
    'after a 403 while saving (%s), asks Google again only when that can help', async (reason, fresh) => {
      const found = wallet();
      found.persist.mockRejectedValueOnce(Object.assign(new Error('403'), { name: 'GoogleDriveStorageError', status: 403, reason }));
      mockCandidate.mockResolvedValue(found);
      await expect(service.reconnectDriveWallet()).rejects.toThrow('403');
      const ask = service.getDriveAccessTokenOnly;
      ask.mockClear();
      expect(await service.reconnectDriveWallet()).toBe(true);
      expect(!!ask.mock.calls[0][0].forceFreshSignIn).toBe(fresh);
    });

  it('keeps nothing once the person stopped waiting', async () => {
    const found = wallet();
    let asked = true;
    found.persist.mockImplementation(async ({ stillWanted, confirmRegistered }: any) => {
      expect([await stillWanted(), await confirmRegistered()]).toEqual([true, true]);
      asked = false;
      expect([await stillWanted(), await confirmRegistered()]).toEqual([false, false]);
      return false;
    });
    mockCandidate.mockResolvedValue(found);
    expect(await service.reconnectDriveWallet(undefined, () => asked)).toBe(false);
    expect(found.persist).toHaveBeenCalledTimes(1);
    expect(mockReportBackup).not.toHaveBeenCalled();
  });

  it('drops a token Google rejected while saving, so that a retry gets a new one', async () => {
    const found = wallet();
    found.persist.mockRejectedValue(Object.assign(new Error('401'), { name: 'GoogleDriveStorageError', status: 401 }));
    mockCandidate.mockResolvedValue(found);
    await expect(service.reconnectDriveWallet()).rejects.toThrow('401');
    expect(mockClearToken).toHaveBeenCalledWith('drive');
  });

  it('goes on when only the session token was refreshed', async () => {
    mockCandidate.mockImplementation(async () => { token = tokenFor(7, 1); return wallet(); });
    expect(await service.reconnectDriveWallet()).toBe(true);
    expect(mockReportBackup).toHaveBeenCalledWith('google_drive', token);
  });
});
