const mockRestore = jest.fn();
const mockMutate = jest.fn();
const mockSign = jest.fn();
const mockSigner = jest.fn();
const mockSender = jest.fn();
jest.mock('algosdk', () => ({
  __esModule: true,
  default: {
    decodeObj: (bytes: Uint8Array) => (bytes.length > 1 ? jest.requireActual('algosdk').decodeObj(bytes) : { snd: 'raw' }),
    encodeAddress: (raw: any) => (raw === 'raw' ? mockSender() : jest.requireActual('algosdk').encodeAddress(raw)),
  },
}));
jest.mock('../secureDeterministicWallet', () => ({
  secureDeterministicWallet: {
    createOrRestoreWallet: (...args: any[]) => mockRestore(...args),
    signTransaction: (...args: any[]) => mockSign(...args),
    getActiveSigningAddress: () => mockSigner(),
  },
}));
jest.mock('../oauthStorageService', () => ({
  oauthStorage: { getOAuthSubject: async () => ({ subject: 'sub', provider: 'google' }) },
}));
jest.mock('../../config/env', () => ({ GOOGLE_CLIENT_IDS: { production: { web: 'web' } } }));
jest.mock('../../apollo/client', () => ({ apolloClient: { mutate: (...args: any[]) => mockMutate(...args) } }));
jest.mock('../../apollo/mutations/cusdAppOptIn', () => ({ GENERATE_APP_OPT_IN: 'generate', SUBMIT_SPONSORED_GROUP: 'submit' }));

import { Buffer } from 'buffer';
import { cusdAppOptInService } from '../cusdAppOptInService';

beforeEach(() => {
  mockSigner.mockReset().mockReturnValue('REGISTERED');
  mockSender.mockReset().mockReturnValue('REGISTERED');
});

const account = { id: 'personal_0', type: 'personal', index: 0, algorandAddress: 'REGISTERED' };

it('tells a phone without the registered wallet from any other refusal', async () => {
  mockRestore.mockResolvedValue({ address: 'ANOTHER' });
  mockSigner.mockReturnValue('ANOTHER');
  mockMutate.mockResolvedValue({ data: { generateAppOptInTransaction: { success: true, userTransaction: 'AA==', sponsorTransaction: 'AA==' } } });
  expect(await cusdAppOptInService.handleAppOptIn(account)).toMatchObject({ success: false, walletMismatch: true });
  expect(mockSign).not.toHaveBeenCalled();

  jest.spyOn(console, 'error').mockImplementation(() => {});
  mockRestore.mockResolvedValue({ address: 'REGISTERED' });
  mockMutate.mockResolvedValue({ data: { generateAppOptInTransaction: { success: false, error: 'busy' } } });
  const refused = await cusdAppOptInService.handleAppOptIn(account);
  expect(refused).toEqual({ success: false, error: 'busy' });
});

it.each(['the wallet check', 'the request', 'the signature'])('stops where it is when given up during %s', async stage => {
  let wanted = true;
  const during = (name: string, answer: any) => async () => { if (stage === name) wanted = false; return answer; };
  mockRestore.mockReset().mockImplementation(during('the wallet check', { address: 'REGISTERED' }));
  mockSign.mockReset().mockImplementation(during('the signature', new Uint8Array([1])));
  mockMutate.mockReset().mockImplementation(during('the request',
    { data: { generateAppOptInTransaction: { success: true, userTransaction: 'AA==', sponsorTransaction: 'AA==' } } }));
  expect(await cusdAppOptInService.handleAppOptIn(account, undefined, () => wanted)).toMatchObject({ success: false });
  expect(mockMutate).toHaveBeenCalledTimes(stage === 'the wallet check' ? 0 : 1);
  expect(mockSign).toHaveBeenCalledTimes(stage === 'the signature' ? 1 : 0);
  // Each restore makes its wallet the one that signs.
  expect(mockRestore).toHaveBeenCalledTimes(stage === 'the signature' ? 2 : 1);
  expect(mockRestore.mock.calls.every(call => call[9]() === false)).toBe(true);
  expect(mockMutate).not.toHaveBeenCalledWith(expect.objectContaining({ mutation: 'submit' }));
});

it.each(['', 'BEFORE THE RECOVERY'])('goes by the transaction, not by the address the app remembers (%s)', async algorandAddress => {
  mockRestore.mockReset().mockResolvedValue({ address: 'REGISTERED' });
  mockSign.mockReset().mockResolvedValue(new Uint8Array([1]));
  mockMutate.mockReset()
    .mockResolvedValueOnce({ data: { generateAppOptInTransaction: { success: true, userTransaction: 'AA==', sponsorTransaction: 'AA==' } } })
    .mockResolvedValue({ data: { submitSponsoredGroup: { success: true } } });
  expect(await cusdAppOptInService.handleAppOptIn({ ...account, algorandAddress })).toEqual({ success: true });
  expect(mockSign).toHaveBeenCalledTimes(1);
});

it.each([true, false])('reads the sender of a real transaction (this wallet: %s)', async ours => {
  const algosdk = jest.requireActual('algosdk');
  const mine = algosdk.generateAccount().addr.toString();
  const txn = algosdk.makeApplicationOptInTxnFromObject({
    sender: ours ? mine : algosdk.generateAccount().addr.toString(), appIndex: 7,
    suggestedParams: { fee: 0, flatFee: true, minFee: 1000, firstValid: 1, lastValid: 1000, genesisID: 'test', genesisHash: new Uint8Array(32).fill(1) },
  });
  const userTransaction = Buffer.from(algosdk.encodeUnsignedTransaction(txn)).toString('base64');
  mockRestore.mockReset().mockResolvedValue({ address: mine });
  mockMutate.mockReset()
    .mockResolvedValueOnce({ data: { generateAppOptInTransaction: { success: true, userTransaction, sponsorTransaction: 'AA==' } } })
    .mockResolvedValue({ data: { submitSponsoredGroup: { success: true } } });
  mockSign.mockReset().mockResolvedValue(new Uint8Array([1]));
  mockSigner.mockReturnValue(mine);
  const answer = await cusdAppOptInService.handleAppOptIn({ ...account, algorandAddress: mine });
  expect(answer).toMatchObject(ours ? { success: true } : { success: false, walletMismatch: true });
  expect(mockSign).toHaveBeenCalledTimes(ours ? 1 : 0);
  expect(mockMutate).toHaveBeenCalledTimes(ours ? 2 : 1);
});
