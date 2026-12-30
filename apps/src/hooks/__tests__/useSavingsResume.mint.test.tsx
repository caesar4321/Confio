import React from 'react';
import renderer, { act } from 'react-test-renderer';

// The real mint, up to the transaction itself.
const mockWrap = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: (text: TemplateStringsArray) => text.join(''),
  useQuery: () => ({ data: { cusdPlusConvertParams: { vaultAddress: '0xvault', cusdAddress: '0xcusd' } } }),
}));
jest.mock('../../apollo/client', () => ({ apolloClient: {
  query: jest.fn(async ({ query }: any) => ({
    data: query.includes('SavingsMintEligibility')
      ? { cusdPlusSummary: { savingsEnabled: true, sweepableUsdtWei: '0', balanceUsd: 0, cusdBalanceWei: '20' } } : {},
  })),
} }));
jest.mock('../../services/cusdPlusVault', () => ({
  INTERNAL_CUSD_MIN_WRAP_WEI: 10n, wrapAllCusdToSavings: () => mockWrap(),
}));

import { useSavingsResume } from '../useSavingsResume';

const open = async () => {
  const seen: ReturnType<typeof useSavingsResume>[] = [];
  const Screen = () => { seen.push(useSavingsResume(true, 0)); return null; };
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<Screen />); });
  await act(async () => { await jest.advanceTimersByTimeAsync(0); });
  return { seen, now: () => seen[seen.length - 1], close: () => act(async () => { tree.unmount(); }) };
};
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });

it('counts one mint from its start on every screen, whenever it was opened', async () => {
  jest.useFakeTimers();
  let done!: () => void;
  mockWrap.mockReturnValueOnce(new Promise<void>(resolve => { done = resolve; })).mockResolvedValue(undefined);
  try {
    const first = await open();
    expect(first.now()).toEqual({ mintingSavings: true, mintSpinner: true });
    await pass(30_000);
    const second = await open();
    expect(second.now().mintSpinner).toBe(true);
    await pass(60_000);
    expect([first.now().mintSpinner, second.now().mintSpinner]).toEqual([false, false]);
    const third = await open();
    expect(third.seen.some(state => state.mintSpinner)).toBe(false);
    expect(third.now().mintingSavings).toBe(true); // it still runs
    expect(mockWrap).toHaveBeenCalledTimes(1);
    await act(async () => { done(); });
    await pass(1_000);
    [first, second, third].forEach(screen => expect(screen.now()).toEqual({ mintingSavings: false, mintSpinner: false }));
    await first.close(); await second.close(); await third.close();
  } finally { jest.useRealTimers(); }
});
