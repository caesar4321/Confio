import React from 'react';
import { AppState } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockResume = jest.fn();
let mockSummary: any;
let mockMinting: (minting: boolean, since: number) => void;
jest.mock('@apollo/client', () => ({
  gql: (text: TemplateStringsArray) => text.join(''),
  useQuery: () => ({ data: { cusdPlusConvertParams: { vaultAddress: '0xvault' }, cusdPlusSummary: mockSummary } }),
}));
jest.mock('../../services/savingsLegC', () => ({
  resumeSavingsMints: (...args: any[]) => mockResume(...args), subscribeSavingsMinting: (tell: any) => { mockMinting = tell; return () => {}; },
}));
jest.mock('../../services/cusdPlusVault', () => ({ INTERNAL_CUSD_MIN_WRAP_WEI: 10n }));

import { noteWalletRestored, setDriveRecoveryOpen } from '../../setup/modalTurns';
import { useSavingsResume } from '../useSavingsResume';

let usdt = 0;
let listener!: (state: any) => void;
let minting: ReturnType<typeof useSavingsResume>;
const Screen = () => { minting = useSavingsResume(true, usdt); return null; };
const recovery = (open: boolean) => act(async () => { setDriveRecoveryOpen(open); });
const render = async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<Screen />); });
  expect(mockResume).toHaveBeenCalledTimes(1); // on arriving at the screen
  mockResume.mockClear();
  return tree;
};

beforeEach(() => {
  usdt = 0;
  mockSummary = { savingsEnabled: true, balanceUsd: '0', cusdBalanceWei: '0' };
  mockResume.mockReset();
  (AppState as any).currentState = 'active';
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_event, next) => {
    listener = next as any;
    return { remove: () => { listener = () => {}; } } as any;
  });
});

describe.each([
  ['the return from Google', () => { listener('background'); listener('active'); }],
  ['an arrival', () => { usdt = 5; }],
  ['a rail change', () => { mockSummary = { ...mockSummary, cusdBalanceWei: '20' }; }],
])('%s', (name, happens) => {
  const trigger = (tree: renderer.ReactTestRenderer) =>
    act(async () => { happens(); tree.update(<Screen />); });

  it('converts at once', async () => {
    const tree = await render();
    await trigger(tree);
    expect(mockResume).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('waits for the wallet recovery', async () => {
    const tree = await render();
    await recovery(true);
    await trigger(tree);
    expect(mockResume).not.toHaveBeenCalled();
    await recovery(false);
    // Its own trigger, besides the one every closing brings.
    expect(mockResume).toHaveBeenCalledTimes(name === 'the return from Google' ? 1 : 2);
    await act(async () => { tree.unmount(); });
  });
});

it('converts again once the key is back without asking for Google', async () => {
  const tree = await render();
  await act(async () => { noteWalletRestored(); });
  expect(mockResume).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it('takes the spinner of a mint that never answers off the screen, without starting another', async () => {
  const tree = await render();
  jest.useFakeTimers();
  try {
    await act(async () => { mockMinting(true, Date.now()); });
    await act(async () => { jest.advanceTimersByTime(89_000); });
    expect(minting.mintSpinner).toBe(true);
    await act(async () => { jest.advanceTimersByTime(1_000); });
    expect(minting).toEqual({ mintingSavings: true, mintSpinner: false }); // still running: nothing to retry
    expect(mockResume).not.toHaveBeenCalled();
    await act(async () => { mockMinting(false, 0); });
    await act(async () => { mockMinting(true, Date.now()); }); // the next one shows
    expect(minting.mintSpinner).toBe(true);
    await act(async () => { tree.unmount(); });
  } finally { jest.useRealTimers(); }
});
