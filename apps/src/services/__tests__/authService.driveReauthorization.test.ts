jest.mock('@react-native-google-signin/google-signin', () => ({
  GoogleSignin: { clearCachedAccessToken: jest.fn(), signOut: jest.fn(), configure: jest.fn(),
    hasPlayServices: jest.fn(), getCurrentUser: jest.fn(), signIn: jest.fn(), getTokens: jest.fn(), addScopes: jest.fn() },
  isSuccessResponse: (r: any) => r?.type === 'success',
  isCancelledResponse: (r: any) => r?.type === 'cancelled',
  isErrorWithCode: () => false, statusCodes: {},
}));
jest.mock('@react-native-firebase/auth', () => ({ getAuth: () => ({}) }));
jest.mock('react-native-keychain', () => ({}));
jest.mock('../../apollo/client', () => ({ apolloClient: {} }));
jest.mock('../../utils/accountManager', () => ({ AccountManager: {} }));
jest.mock('../../utils/deviceFingerprint', () => ({ DeviceFingerprint: {} }));
jest.mock('../algorandService', () => ({}));
jest.mock('../secureDeterministicWallet', () => ({ getOrCreateMasterSecret: jest.fn(), reportBackupStatus: jest.fn() }));
jest.mock('../oauthStorageService', () => ({ oauthStorage: {} }));
jest.mock('../../config/env', () => ({
  GOOGLE_CLIENT_IDS: { production: { web: 'web', ios: 'ios' }, development: { web: 'dev', ios: 'ios-dev' } },
  API_URL: 'https://confio.lat/graphql',
}));

import { GoogleSignin } from '@react-native-google-signin/google-signin';
import { AuthService } from '../authService';

const google = GoogleSignin as jest.Mocked<typeof GoogleSignin>;
const service = AuthService.getInstance() as any;
const scopedUser = (id: string) => ({ user: { id }, scopes: ['https://www.googleapis.com/auth/drive.appdata'] });

beforeEach(() => {
  jest.resetAllMocks();
  service.driveAccessToken = 'rejected';
  google.clearCachedAccessToken.mockResolvedValue(null);
  google.signOut.mockResolvedValue(null);
  google.getCurrentUser.mockReturnValue(scopedUser('subject') as any);
  google.getTokens.mockResolvedValue({ accessToken: 'fresh', idToken: 'id' });
});

it('clears the exact rejected token before fresh same-account authorization', async () => {
  google.getCurrentUser.mockReturnValueOnce(null);
  google.signIn.mockResolvedValue({ type: 'success', data: scopedUser('subject') } as any);
  expect(await service.renewSignInDriveAccess('rejected', 'subject')).toBe('fresh');
  expect(google.clearCachedAccessToken).toHaveBeenCalledWith('rejected');
  expect(google.clearCachedAccessToken.mock.invocationCallOrder[0]).toBeLessThan(google.signOut.mock.invocationCallOrder[0]);
  expect(google.signOut.mock.invocationCallOrder[0]).toBeLessThan(google.getTokens.mock.invocationCallOrder[0]);
  expect(google.signIn).toHaveBeenCalledTimes(1);
  expect(service.driveAccessToken).toBe('fresh');
});

it('rejects a different account before obtaining its Drive token', async () => {
  google.getCurrentUser.mockReturnValue(scopedUser('other-subject') as any);
  google.signIn.mockResolvedValue({ type: 'success', data: scopedUser('other-subject') } as any); // chosen again
  await expect(service.renewSignInDriveAccess('rejected', 'subject')).rejects.toMatchObject({ name: 'GoogleDriveAccountMismatchError' });
  expect(google.signIn).toHaveBeenCalledTimes(1);
  expect(google.getTokens).not.toHaveBeenCalled();
  expect(service.driveAccessToken).toBeNull();
});

it('returns cancellation without fetching a token or retaining the rejected token', async () => {
  google.getCurrentUser.mockReturnValue(null);
  google.signIn.mockResolvedValue({ type: 'cancelled', data: null } as any);
  expect(await service.renewSignInDriveAccess('rejected', 'subject')).toBeNull();
  expect(google.getTokens).not.toHaveBeenCalled();
  expect(service.driveAccessToken).toBeNull();
});

it('clears the supplied rejected token even if memory currently holds another token', async () => {
  service.driveAccessToken = 'other';
  await service.clearRejectedDriveToken('rejected');
  expect(google.clearCachedAccessToken).toHaveBeenCalledWith('rejected');
  expect(service.driveAccessToken).toBe('other');
});

it('keeps a Drive failure\'s support code in the sign-in error the user sees', () => {
  // AuthScreen shows only the message, and signInWithGoogle re-wraps the
  // error as new Error(message), so the code has to survive this step.
  const { GoogleDriveStorageError } = require('../googleDriveStorage');
  const timeout = new GoogleDriveStorageError('list', 0, 'request_timeout');

  expect(service.getGoogleSignInErrorMessage(timeout)).toBe(
    'No pudimos completar la operación de Google Drive (list). Intenta nuevamente.'
    + '\n\nCódigo de soporte: DRIVE-0-REQUEST_TIMEOUT',
  );
});

it('leaves ordinary sign-in errors as they were', () => {
  expect(service.getGoogleSignInErrorMessage(new Error('Cancelaste el inicio de sesión con Google.')))
    .toBe('Cancelaste el inicio de sesión con Google.');
});

it('gives the kept Drive access only to the Google account it opens', async () => {
  google.getCurrentUser.mockReturnValue(scopedUser('subject') as any);
  await service.getDriveAccessTokenOnly();
  expect(service.getCachedDriveAccessToken('subject')).toBe('fresh');
  expect(service.getCachedDriveAccessToken('someone-else')).toBeNull();
  await service.clearRejectedDriveToken('fresh');
  expect(service.getCachedDriveAccessToken('subject')).toBeNull();
});

it('does not call a backup done that the server never confirmed', async () => {
  const wallet = require('../secureDeterministicWallet');
  jest.spyOn(service, 'registeredPersonalWallet').mockResolvedValue({});
  jest.spyOn(service, 'sessionTokenFor').mockResolvedValue('theirs');
  wallet.reportBackupStatus.mockResolvedValueOnce(false);
  try {
    await expect(service.syncCurrentWalletToDrive({ subject: 'subject', provider: 'google' }, 'drive'))
      .rejects.toThrow('no pudimos confirmarlo');
  } finally { jest.restoreAllMocks(); }
});

it.each(['theirs', null])('reports a backup set up in Profile only as its owner (%s)', async token => {
  const wallet = require('../secureDeterministicWallet');
  wallet.reportBackupStatus.mockReset().mockResolvedValue(true);
  jest.spyOn(service, 'registeredPersonalWallet').mockResolvedValue({});
  jest.spyOn(service, 'sessionTokenFor').mockResolvedValue(token);
  try {
    const done = service.syncCurrentWalletToDrive({ subject: 'subject', provider: 'google' }, 'drive');
    if (token) await done; else await expect(done).rejects.toThrow('Tu sesión expiró');
    expect(wallet.reportBackupStatus.mock.calls).toEqual(token ? [['google_drive', 'theirs']] : []);
  } finally { jest.restoreAllMocks(); }
});
