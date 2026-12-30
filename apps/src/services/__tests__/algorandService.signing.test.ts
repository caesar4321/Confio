const mockRestore = jest.fn();
const mockSign = jest.fn();
const mockActive = jest.fn();
const mockContext = jest.fn();
jest.mock('react-native-keychain', () => ({}));
jest.mock('../secureDeterministicWallet', () => ({
  secureDeterministicWallet: {
    createOrRestoreWallet: (...args: any[]) => mockRestore(...args),
    signTransaction: (...args: any[]) => mockSign(...args),
    getActiveSigningAddress: () => mockActive(),
  },
}));
jest.mock('../oauthStorageService', () => ({
  oauthStorage: { getOAuthSubject: async () => ({ subject: 'sub', provider: 'google' }) },
}));
jest.mock('../authService', () => ({
  AuthService: { getInstance: () => ({ getActiveAccountContext: () => mockContext() }) },
}));
jest.mock('../../config/env', () => ({ GOOGLE_CLIENT_IDS: { production: { web: 'web' } } }));
jest.mock('../../apollo/client', () => ({ apolloClient: {} }));

import algosdk from 'algosdk';
import algorandService from '../algorandService';

const mine = algosdk.generateAccount().addr.toString();
const old = algosdk.generateAccount().addr.toString();
const bytes = algosdk.encodeUnsignedTransaction(algosdk.makePaymentTxnWithSuggestedParamsFromObject({
  sender: mine, receiver: mine, amount: 0,
  suggestedParams: { fee: 0, flatFee: true, minFee: 1000, firstValid: 1, lastValid: 1000, genesisID: 'test', genesisHash: new Uint8Array(32).fill(1) },
}));

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  mockRestore.mockReset().mockResolvedValue({ address: mine });
  mockSign.mockReset().mockResolvedValue(new Uint8Array([1]));
  mockActive.mockReset().mockReturnValue(mine);
  mockContext.mockReset().mockResolvedValue({ type: 'personal', index: 0 });
});

it('signs with the wallet in memory when it is the sender', async () => {
  await algorandService.signTransactionBytes(bytes);
  expect(mockRestore).not.toHaveBeenCalled();
  expect(mockSign).toHaveBeenCalledTimes(1);
});

it('loads the recovered wallet instead of signing with the old one still in memory', async () => {
  mockActive.mockReturnValue(old);
  mockRestore.mockImplementation(async () => { mockActive.mockReturnValue(mine); return { address: mine }; });
  await algorandService.signTransactionBytes(bytes);
  expect(mockRestore).toHaveBeenCalledTimes(1);
  expect(mockRestore.mock.invocationCallOrder[0]).toBeLessThan(mockSign.mock.invocationCallOrder[0]);
});

it('signs nothing when this phone has another wallet', async () => {
  mockActive.mockReturnValue(old);
  mockRestore.mockResolvedValue({ address: old });
  await expect(algorandService.signTransactionBytes(bytes)).rejects.toThrow('wallet_sender_mismatch');
  expect(mockSign).not.toHaveBeenCalled();
  expect(algorandService.getCurrentAddress()).not.toBe(old); // legacy screens would register it
});

it('signs nothing once given up, with its wallet in memory too', async () => {
  let wanted = true;
  mockContext.mockImplementation(async () => { wanted = false; return { type: 'personal', index: 0 }; });
  await expect(algorandService.signTransactionBytes(bytes, undefined, () => wanted)).rejects.toThrow('No longer wanted');
  expect(mockSign).not.toHaveBeenCalled();
});

it('does not sign with the key of an account opened during the restore', async () => {
  mockActive.mockReturnValue(old);
  // The other account's wallet takes the place right after ours came back.
  mockRestore.mockResolvedValueOnce({ address: mine })
    .mockImplementationOnce(async () => { mockActive.mockReturnValue(mine); return { address: mine }; });
  mockSign.mockImplementation(async () => { expect(mockActive()).toBe(mine); return new Uint8Array([1]); });
  await algorandService.signTransactionBytes(bytes);
  expect(mockRestore).toHaveBeenCalledTimes(2);

  mockActive.mockReturnValue(old);
  mockRestore.mockReset().mockResolvedValue({ address: mine });
  mockSign.mockClear();
  await expect(algorandService.signTransactionBytes(bytes)).rejects.toThrow('wallet_signer_busy');
  expect(mockSign).not.toHaveBeenCalled();
});
