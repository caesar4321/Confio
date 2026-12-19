// Home's total waits for the active account. On a Wi-Fi that hands out IPv6
// but drops it, the Algorand address (derived after a Firebase ID-token ask on
// Firebase's own network stack) never arrived, so there was no active account
// and the total stayed "—" (2026-12-19). The account is now set at once and
// its address follows when known.
import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';

const mockGetAddress = jest.fn();
const mockContext = { type: 'business', index: 0, businessId: '1' };

jest.mock('@apollo/client', () => {
  const client = {
    query: jest.fn(async () => ({
      data: {
        userAccounts: [
          { id: '4', accountType: 'PERSONAL', accountIndex: 0, displayName: 'Personal - Julian', avatarLetter: 'J', business: null },
          { id: '90', accountType: 'BUSINESS', accountIndex: 0, displayName: 'Negocio - Sabor de Chicha', avatarLetter: 'S',
            business: { id: '1', name: 'Sabor de Chicha', category: 'food' } },
        ],
      },
    })),
    clearStore: jest.fn(async () => undefined),
    reFetchObservableQueries: jest.fn(async () => undefined),
  };
  const result = { data: undefined, loading: false, error: undefined, refetch: jest.fn() };
  return { useApolloClient: () => client, useQuery: () => result };
});
jest.mock('../../apollo/queries', () => ({ GET_USER_ACCOUNTS: {} }));
jest.mock('../../services/authService', () => {
  const instance = {
    getActiveAccountContext: jest.fn(async () => mockContext),
    getAlgorandAddress: (...args: unknown[]) => mockGetAddress(...args),
    switchAccount: jest.fn(async () => undefined),
  };
  return { AuthService: { getInstance: () => instance } };
});
jest.mock('../../utils/accountManager', () => {
  const instance = {
    contextToAccountId: (c: { type: string; index: number; businessId?: string }) =>
      (c.type === 'business' ? `business_${c.businessId}_${c.index}` : `${c.type}_${c.index}`),
    generateAccountId: (t: string, i: number) => `${t}_${i}`,
  };
  return { AccountManager: { getInstance: () => instance } };
});
jest.mock('../../utils/smartAccounts', () => ({
  mergeSmartAccounts: (prev: unknown[]) => prev,
  rememberKnownSmartAccounts: jest.fn(),
  shouldReadSmartAccounts: () => false,
  smartPlaceholderAccount: jest.fn(),
}));
jest.mock('../../contexts/AuthContext', () => {
  const auth = { profileData: null, refreshProfile: jest.fn(), isAuthenticated: true, isLoading: false, accountContextTick: 0 };
  return { useAuth: () => auth, waitForAuthReady: async () => undefined };
});
jest.mock('../../services/emergencyExit/accountRoster', () => ({ saveAccountRoster: jest.fn(async () => undefined) }));
jest.mock('../../services/emergencyExit/store', () => ({ emergencyStore: {} }));

import { useAccountManager } from '../useAccountManager';

let latest: ReturnType<typeof useAccountManager> | null = null;
let renderer: TestRenderer.ReactTestRenderer | null = null;
afterEach(() => { act(() => { renderer?.unmount(); }); renderer = null; });
function Probe() {
  latest = useAccountManager();
  return null;
}

async function settle() {
  for (let i = 0; i < 10; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await act(async () => { await new Promise(r => setTimeout(r, 0)); });
  }
}

describe('the active account does not wait for its Algorand address', () => {
  beforeEach(() => {
    latest = null;
    mockGetAddress.mockReset();
  });

  it('is set even when the address never arrives', async () => {
    mockGetAddress.mockImplementation(() => new Promise(() => {}));  // the stalled Firebase ask
    await act(async () => { renderer = TestRenderer.create(<Probe />); });
    await settle();
    expect(latest?.activeAccount?.id).toBe('business_1_0');
    expect(latest?.activeAccount?.name).toBe('Sabor de Chicha');
    expect(latest?.activeAccount?.algorandAddress).toBe('');
  });

  it('gets its address once it is known', async () => {
    let resolve: (a: string) => void = () => {};
    mockGetAddress.mockImplementation(() => new Promise<string>(r => { resolve = r; }));
    await act(async () => { renderer = TestRenderer.create(<Probe />); });
    await settle();
    expect(latest?.activeAccount?.id).toBe('business_1_0');
    await act(async () => { resolve('ADDR'); });
    await settle();
    expect(latest?.activeAccount?.algorandAddress).toBe('ADDR');
  });

  it('a failed address read leaves the account as it was', async () => {
    mockGetAddress.mockImplementation(async () => { throw new Error('keystore'); });
    await act(async () => { renderer = TestRenderer.create(<Probe />); });
    await settle();
    expect(latest?.activeAccount?.id).toBe('business_1_0');
    expect(latest?.activeAccount?.algorandAddress).toBe('');
  });
});
