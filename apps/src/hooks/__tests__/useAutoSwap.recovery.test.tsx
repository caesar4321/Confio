import React from 'react';
import { Modal } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockBuild = jest.fn();
const mockSubmit = jest.fn();
const mockReady = jest.fn();
const mockSign = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: (text: TemplateStringsArray) => text.join(''),
  useMutation: (doc: string) => [doc.includes('mutation BuildAutoSwap') ? mockBuild : mockSubmit],
}));
jest.mock('@react-navigation/native', () => {
  const React = jest.requireActual('react');
  const Focus = React.createContext(true);
  return {
    Focus,
    useIsFocused: () => React.useContext(Focus),
    useFocusEffect: (effect: () => void) => {
      const focused = React.useContext(Focus);
      React.useEffect(() => (focused ? effect() : undefined), [effect, focused]);
    },
  };
});
jest.mock('../../services/algorandService', () => ({
  __esModule: true, default: { signTransactionBytes: (...args: any[]) => mockSign(...args) },
}));
const mockOptIn = jest.fn();
jest.mock('../../services/cusdAppOptInService', () => ({
  cusdAppOptInService: { handleAppOptIn: (...args: any[]) => mockOptIn(...args) },
}));
jest.mock('../../services/migrationService', () => ({
  migrationService: { ensureMigrationReady: (...args: any[]) => mockReady(...args) },
}));
const mockSession = { sessionMark: 1 };
jest.mock('../../services/authService', () => ({ __esModule: true, get default() { return mockSession; } }));
jest.mock('../../services/analyticsService', () => ({ AnalyticsService: { logEvent: jest.fn() } }));
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 0, bottom: 0 }) }));

import AutoSwapModal from '../../components/AutoSwapModal';
import { isAutomaticModalOpen, noteWalletRestored, setDriveRecoveryOpen } from '../../setup/modalTurns';
import { resetAutoSwapAttempts, useAutoSwap } from '../useAutoSwap';

let account = { id: 'personal_0', index: 0 };
let signedIn = true;
let usdc = '5';
let algo = '0';
const refresh = jest.fn();
let swap: ReturnType<typeof useAutoSwap>;
const Screen = () => {
  swap = useAutoSwap({
    isAuthenticated: signedIn, myBalancesLoading: false, usdcBalanceStr: usdc, algoBalanceStr: algo,
    refreshAccountBalance: refresh, activeAccount: account,
  });
  return (
    <AutoSwapModal visible={swap.swapModalAsset !== null || swap.walletRecoveryRequired}
      assetType={swap.swapModalAsset} mode={swap.walletRecoveryRequired ? 'wallet_recovery_required' : 'processing'} />
  );
};
const shown = (tree: renderer.ReactTestRenderer) => tree.root.findByType(Modal).props.visible;
const recovery = (open: boolean) => act(async () => { setDriveRecoveryOpen(open); });
const restored = () => act(async () => { noteWalletRestored(); });
const render = async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<Screen />); });
  return tree;
};

beforeEach(() => {
  jest.useFakeTimers();
  resetAutoSwapAttempts();
  usdc = '5';
  algo = '0';
  jest.spyOn(console, 'error').mockImplementation(() => {});
  setDriveRecoveryOpen(false);
  mockReady.mockReset().mockResolvedValue(true);
  mockBuild.mockReset().mockResolvedValue({ data: { buildAutoSwapTransactions: {
    success: true, transactions: { transactions: ['AAAA'], sponsor_transactions: [], internal_id: 'x' } } } });
  mockSubmit.mockReset().mockResolvedValue({ data: { submitAutoSwapTransactions: { success: true } } });
  mockSign.mockReset().mockResolvedValue(new Uint8Array([1]));
  refresh.mockReset().mockResolvedValue(undefined);
});
afterEach(() => { jest.useRealTimers(); jest.restoreAllMocks(); });

it('converts nothing while the wallet is being recovered, and does right after', async () => {
  await recovery(true);
  const tree = await render();
  expect(mockReady).not.toHaveBeenCalled();
  expect(mockBuild).not.toHaveBeenCalled();
  await recovery(false);
  expect(mockBuild).toHaveBeenCalledTimes(1);
  expect(mockSubmit).toHaveBeenCalledWith({ variables: {
    internalId: 'x', signedTransactions: ['AQ=='], sponsorTransactions: [] } });
  expect(refresh).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it('starts nothing when the recovery came up during its own checks', async () => {
  let ready!: (value: boolean) => void;
  mockReady.mockImplementationOnce(() => new Promise(resolve => { ready = resolve; }));
  const tree = await render();
  await recovery(true);
  await act(async () => { ready(true); });
  expect(mockBuild).not.toHaveBeenCalled();
  expect(shown(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it.each(['signing', 'the server'])(
  'does not wait a minute to convert what %s refused before the recovery, but does after a success', async by => {
    if (by === 'signing') mockSign.mockRejectedValueOnce(new Error('wallet_sender_mismatch'));
    else mockSubmit.mockResolvedValueOnce({ data: { submitAutoSwapTransactions: { success: false, error: 'signature_verification_failed' } } });
    const tree = await render();
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(swap.walletRecoveryRequired).toBe(true);
    await act(async () => { swap.dismissWalletRecovery(); });
    expect(mockBuild).toHaveBeenCalledTimes(1); // closing the warning alone tries nothing
    await recovery(true);
    await recovery(false); // "Ahora no"
    expect(mockBuild).toHaveBeenCalledTimes(1);
    await recovery(true);
    await restored();
    expect(mockBuild).toHaveBeenCalledTimes(1); // its cover is still closing
    await recovery(false);
    expect(mockBuild).toHaveBeenCalledTimes(2);
    expect(refresh).toHaveBeenCalledTimes(1);
    await act(async () => { jest.advanceTimersByTime(1500); });
    await recovery(true);
    await restored();
    await recovery(false);
    expect(mockBuild).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

it('counts as open while on screen, and leaves with its old warning once the wallet is recovered', async () => {
  let sign!: (error: Error) => void;
  mockSign.mockReset().mockImplementationOnce(() => new Promise((_resolve, reject) => { sign = reject; }))
    .mockResolvedValue(new Uint8Array([1]));
  const tree = await render();
  expect(shown(tree)).toBe(true);
  expect(isAutomaticModalOpen()).toBe(true);
  await act(async () => { sign(new Error('No wallet seed in memory')); });
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(swap.walletRecoveryRequired).toBe(true);
  expect(shown(tree)).toBe(true);
  expect(isAutomaticModalOpen()).toBe(false); // the recovery need not wait for it
  await recovery(true);
  expect(shown(tree)).toBe(false);
  expect(isAutomaticModalOpen()).toBe(false);
  await restored();
  await recovery(false);
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(swap.walletRecoveryRequired).toBe(false);
  expect(shown(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it('checks the wallet once per attempt, though that check can refresh the balances itself', async () => {
  mockSubmit.mockResolvedValue({ data: { submitAutoSwapTransactions: { success: false, error: 'later' } } });
  const tree = await render();
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockReady).toHaveBeenCalledTimes(1);
  account = { ...account }; // what a refresh brings
  await act(async () => { tree.update(<Screen />); });
  expect(mockReady).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(60_000); });
  account = { ...account };
  await act(async () => { tree.update(<Screen />); });
  expect(mockReady).toHaveBeenCalledTimes(2);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('asks for the wallet once while an earlier check is still running, but not for good', async () => {
  const waiting: Array<(value: boolean) => void> = [];
  mockReady.mockImplementation(() => new Promise(resolve => waiting.push(resolve)));
  const tree = await render();
  const refreshed = async () => {
    account = { ...account };
    await act(async () => { tree.update(<Screen />); });
  };
  await refreshed();
  expect(mockReady).toHaveBeenCalledTimes(1);
  await act(async () => { waiting[0](false); });
  await refreshed(); // that one ended
  expect(mockReady).toHaveBeenCalledTimes(2);
  await act(async () => { jest.advanceTimersByTime(61_000); });
  await refreshed(); // the second never answers
  expect(mockReady).toHaveBeenCalledTimes(3);
  await act(async () => { waiting[1](true); }); // after all, but the third decides
  expect(mockBuild).not.toHaveBeenCalled();
  await act(async () => { waiting[2](true); });
  expect(mockBuild).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('converts, warning gone, once a wallet check finds the key on this phone', async () => {
  mockSign.mockRejectedValueOnce(new Error('wallet_sender_mismatch'));
  const tree = await render();
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(shown(tree)).toBe(true);
  await restored(); // Block Store: no prompt, no cover
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(shown(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it('does not start on a late yes to a check given up, once a newer one said no', async () => {
  const waiting: Array<(value: boolean) => void> = [];
  mockReady.mockImplementation(() => new Promise(resolve => waiting.push(resolve)));
  const tree = await render();
  await act(async () => { jest.advanceTimersByTime(61_000); });
  account = { ...account };
  await act(async () => { tree.update(<Screen />); });
  await act(async () => { waiting[1](false); });
  await act(async () => { waiting[0](true); });
  expect(mockBuild).not.toHaveBeenCalled();
  await act(async () => { tree.unmount(); });
});

it.each(['before', 'after'])('converts once when the key comes back during the attempt, %s its refusal', async when => {
  let refuse!: (error: Error) => void;
  mockSign.mockImplementationOnce(() => new Promise((_resolve, reject) => { refuse = reject; }));
  const tree = await render();
  const refused = () => act(async () => { refuse(new Error('wallet_sender_mismatch')); });
  if (when === 'before') { await restored(); await refused(); } else { await refused(); await restored(); }
  expect(mockBuild).toHaveBeenCalledTimes(1); // still on screen
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockBuild).toHaveBeenCalledTimes(2);
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(mockBuild).toHaveBeenCalledTimes(2);
  expect(shown(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it('checks once more when the key came back during a check that said no', async () => {
  let answer!: (value: boolean) => void;
  mockReady.mockImplementationOnce(() => new Promise(resolve => { answer = resolve; }));
  const tree = await render();
  await restored();
  expect(mockReady).toHaveBeenCalledTimes(1);
  await act(async () => { answer(false); });
  expect(mockReady).toHaveBeenCalledTimes(2);
  expect(mockBuild).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('converts nothing for a check that ended after its screen was closed', async () => {
  let answer!: (value: boolean) => void;
  mockReady.mockImplementationOnce(() => new Promise(resolve => { answer = resolve; }));
  const tree = await render();
  await act(async () => { tree.unmount(); });
  await act(async () => { answer(true); });
  expect(mockBuild).not.toHaveBeenCalled();
});

it.each([
  ['another account was opened', () => { account = { id: 'business_7_0', index: 0 }; }],
  ['the person signed out', () => { signedIn = false; }],
  ['someone else signed in', () => { mockSession.sessionMark += 1; }],
])('converts nothing for a check that ended after %s', async (_name, change) => {
  const before = account;
  let answer!: (value: boolean) => void;
  mockReady.mockImplementationOnce(() => new Promise(resolve => { answer = resolve; })).mockResolvedValue(false);
  const tree = await render();
  try {
    change();
    await act(async () => { tree.update(<Screen />); });
    await act(async () => { answer(true); });
    expect(mockBuild).not.toHaveBeenCalled();
  } finally {
    await act(async () => { tree.unmount(); });
    account = before;
    signedIn = true;
  }
});

const needsOptIn = { data: { buildAutoSwapTransactions: { success: false, error: 'requires_app_optin' } } };
// The server asks for it until one succeeds.
const untilOptedIn = (firstAnswer: any) => {
  const built = mockBuild.getMockImplementation()!;
  let done = false;
  mockBuild.mockImplementation(async (...args: any[]) => (done ? built(...args) : needsOptIn));
  mockOptIn.mockReset().mockResolvedValueOnce(firstAnswer)
    .mockImplementation(async () => { done = true; return { success: true }; });
};

it('converts after the recovery what the opt-in before it had refused for want of the wallet', async () => {
  untilOptedIn({ success: false, walletMismatch: true });
  const tree = await render();
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockSubmit).not.toHaveBeenCalled();
  expect(swap.walletRecoveryRequired).toBe(false);
  await recovery(true);
  await restored();
  await recovery(false);
  expect(mockOptIn).toHaveBeenCalledTimes(2);
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it.each(['opt-in', 'signature'])('gives the screen back when the %s does not answer, and converts once the key is back', async stuck => {
  let late!: (error: Error) => void;
  const never = () => new Promise((_resolve, reject) => { late = reject; });
  if (stuck === 'opt-in') {
    mockBuild.mockResolvedValueOnce(needsOptIn);
    mockOptIn.mockReset().mockImplementationOnce(never);
  } else mockSign.mockImplementationOnce(never);
  const tree = await render();
  const wanted = stuck === 'opt-in' ? mockOptIn.mock.calls[0][2] : mockSign.mock.calls[0][2];
  expect(wanted()).toBe(true);
  expect(isAutomaticModalOpen()).toBe(true);
  await act(async () => { jest.advanceTimersByTime(46_000); });
  await act(async () => { jest.advanceTimersByTime(1_500); });
  expect(isAutomaticModalOpen()).toBe(false);
  expect(shown(tree)).toBe(false);
  expect(mockSubmit).not.toHaveBeenCalled();
  expect(wanted()).toBe(false); // may do nothing more
  await restored();
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { late(new Error('wallet_sender_mismatch')); });
  expect(swap.walletRecoveryRequired).toBe(false);
  expect(shown(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it.each(['opt-in', 'signature'])('goes no further when another account was opened during the %s', async stage => {
  const before = account;
  let answer!: () => void;
  if (stage === 'opt-in') {
    mockBuild.mockResolvedValueOnce(needsOptIn);
    mockOptIn.mockReset().mockImplementationOnce(() => new Promise(resolve => { answer = () => resolve({ success: true }); }));
  } else mockSign.mockImplementationOnce(() => new Promise(resolve => { answer = () => resolve(new Uint8Array([1])); }));
  const tree = await render();
  try {
    if (stage === 'opt-in') expect(mockOptIn.mock.calls[0][2]()).toBe(true);
    account = { id: 'business_7_0', index: 0 };
    await act(async () => { tree.update(<Screen />); });
    if (stage === 'opt-in') expect(mockOptIn.mock.calls[0][2]()).toBe(false);
    await act(async () => { answer(); });
    expect(mockBuild).toHaveBeenCalledTimes(1);
    expect(mockSubmit).not.toHaveBeenCalled();
    await act(async () => { jest.advanceTimersByTime(1500); });
  } finally {
    await act(async () => { tree.unmount(); });
    account = before;
  }
});

it.each([true, false])('tells the next account nothing about a submission answered late (accepted: %s)', async success => {
  const before = account;
  let answer!: () => void;
  mockSubmit.mockImplementationOnce(() => new Promise(resolve => {
    answer = () => resolve({ data: { submitAutoSwapTransactions: { success, error: 'signature_verification_failed' } } });
  }));
  const tree = await render();
  try {
    expect(shown(tree)).toBe(true);
    account = { id: 'business_7_0', index: 0 };
    await act(async () => { tree.update(<Screen />); });
    expect(shown(tree)).toBe(false); // nor that something of theirs is being converted
    expect(isAutomaticModalOpen()).toBe(false);
    await act(async () => { answer(); });
    expect(swap.walletRecoveryRequired).toBe(false);
    expect(refresh).not.toHaveBeenCalled();
    await act(async () => { jest.advanceTimersByTime(1500); });
  } finally {
    await act(async () => { tree.unmount(); });
    account = before;
  }
});

it.each(['the wallet check', 'a wallet check that said no', 'the conversion'])('converts for the next person, once, after %s of the one before', async stage => {
  let answer!: () => void;
  const stuck = <T,>(value: T) => () => new Promise<T>(resolve => { answer = () => resolve(value); });
  if (stage !== 'the conversion') mockReady.mockImplementationOnce(stuck(stage === 'the wallet check'));
  else mockSign.mockImplementationOnce(stuck(new Uint8Array([1])));
  const tree = await render();
  mockSession.sessionMark += 1; // same account name and balance: nothing else changes
  await act(async () => { tree.update(<Screen />); });
  await act(async () => { answer(); });
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  expect(mockReady).toHaveBeenCalledTimes(2);
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it.each([
  { id: 'business_7_0', index: 0 }, { id: 'personal_1', index: 1 },
])('converts nothing from $id, whose balance is not the one the server would use', async other => {
  const before = account;
  account = other;
  const tree = await render();
  try {
    expect(mockReady).not.toHaveBeenCalled();
    expect(mockBuild).not.toHaveBeenCalled();
    account = before;
    await act(async () => { tree.update(<Screen />); });
    expect(mockSubmit).toHaveBeenCalledTimes(1);
    await act(async () => { jest.advanceTimersByTime(1500); });
  } finally {
    await act(async () => { tree.unmount(); });
    account = before;
  }
});

it.each(['account', 'person'])('takes the warning away for the next %s, and converts only where the server would', async next => {
  const before = account;
  mockSign.mockRejectedValueOnce(new Error('wallet_sender_mismatch'));
  const tree = await render();
  try {
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(swap.walletRecoveryRequired).toBe(true);
    if (next === 'account') account = { id: 'personal_1', index: 1 };
    else mockSession.sessionMark += 1;
    await act(async () => { tree.update(<Screen />); });
    expect(swap.walletRecoveryRequired).toBe(false);
    expect(mockSubmit).toHaveBeenCalledTimes(next === 'account' ? 0 : 1);
    await act(async () => { jest.advanceTimersByTime(1500); });
  } finally {
    await act(async () => { tree.unmount(); });
    account = before;
  }
});

it('converts the balance that arrived during the wallet check, not the one before', async () => {
  const waiting: Array<(value: boolean) => void> = [];
  mockReady.mockImplementation(() => new Promise(resolve => waiting.push(resolve)));
  const tree = await render();
  usdc = '5.50';
  await act(async () => { tree.update(<Screen />); });
  await act(async () => { waiting[0](true); });
  expect(mockBuild).not.toHaveBeenCalled();
  await act(async () => { waiting[1](true); });
  expect(mockBuild).toHaveBeenCalledTimes(1);
  expect(mockBuild).toHaveBeenCalledWith({ variables: { inputAssetType: 'USDC', amount: '5500000' } });
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('converts after the recovery though the wallet check from before never answers', async () => {
  mockReady.mockImplementationOnce(() => new Promise(() => {}));
  const tree = await render();
  await recovery(true);
  await restored();
  await recovery(false);
  expect(mockReady).toHaveBeenCalledTimes(1); // never two at once
  await act(async () => { jest.advanceTimersByTime(60_000); });
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('converts what it checked when only the other balance changed meanwhile', async () => {
  let answer!: (value: boolean) => void;
  mockReady.mockImplementationOnce(() => new Promise(resolve => { answer = resolve; }));
  const tree = await render();
  algo = '0.2';
  await act(async () => { tree.update(<Screen />); });
  await act(async () => { answer(true); });
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it('converts, once the key is back, an amount refused before another one was', async () => {
  mockBuild.mockResolvedValue(needsOptIn);
  mockOptIn.mockReset().mockResolvedValue({ success: false, walletMismatch: true });
  const tree = await render();
  const balance = async (amount: string) => {
    await act(async () => { jest.advanceTimersByTime(1500); });
    usdc = amount;
    await act(async () => { tree.update(<Screen />); });
  };
  await balance('6');
  await balance('5');
  expect(mockOptIn).toHaveBeenCalledTimes(2);
  mockOptIn.mockResolvedValue({ success: true });
  mockBuild.mockResolvedValue({ data: { buildAutoSwapTransactions: {
    success: true, transactions: { transactions: ['AAAA'], sponsor_transactions: [], internal_id: 'x' } } } });
  await restored();
  expect(mockBuild).toHaveBeenLastCalledWith({ variables: { inputAssetType: 'USDC', amount: '5000000' } });
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await act(async () => { tree.unmount(); });
});

it.each(['opt-in', 'signature'])('converts once the key is back whatever the %s failed for', async stage => {
  if (stage === 'opt-in') untilOptedIn({ success: false, error: 'No active wallet scope.' });
  else mockSign.mockRejectedValueOnce(new Error('No active wallet scope.'));
  const tree = await render();
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockSubmit).not.toHaveBeenCalled();
  await restored();
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1500); });
  await restored(); // sent: not again
  expect(mockSubmit).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it('converts what arrived during a conversion that failed', async () => {
  let answer!: () => void;
  mockSubmit.mockImplementationOnce(() => new Promise(resolve => {
    answer = () => resolve({ data: { submitAutoSwapTransactions: { success: false, error: 'busy' } } });
  }));
  const tree = await render();
  usdc = '8';
  await act(async () => { tree.update(<Screen />); });
  await act(async () => { answer(); });
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(mockSubmit).toHaveBeenCalledTimes(2);
  expect(mockBuild.mock.calls.map(([call]) => call.variables.amount)).toEqual(['5000000', '8000000']);
  await act(async () => { tree.unmount(); });
});

describe('with Home under another screen', () => {
  const { Focus } = jest.requireMock('@react-navigation/native');
  // Home stays mounted, without the focus, while the account's screen is open.
  const App = ({ detail }: { detail: 'none' | 'open' | 'other' }) => (
    <>
      <Focus.Provider value={detail === 'none'}><Screen /></Focus.Provider>
      {detail === 'open' && <Focus.Provider value><Screen /></Focus.Provider>}
    </>
  );
  const show = (tree: renderer.ReactTestRenderer, detail: 'none' | 'open' | 'other') =>
    act(async () => { tree.update(<App detail={detail} />); });
  const start = async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<App detail="none" />); });
    return tree;
  };

  it('starts nothing unseen, and converts on coming back', async () => {
    let ready!: () => void;
    mockReady.mockImplementationOnce(() => new Promise(resolve => { ready = () => resolve(true); }));
    const tree = await start();
    await show(tree, 'other');
    await act(async () => { ready(); });
    expect(mockBuild).not.toHaveBeenCalled();
    await show(tree, 'none');
    expect(mockSubmit).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('does not convert the same money again from the other screen', async () => {
    let answer!: () => void;
    mockSubmit.mockImplementationOnce(() => new Promise(resolve => {
      answer = () => resolve({ data: { submitAutoSwapTransactions: { success: true } } });
    }));
    const tree = await start();
    await show(tree, 'open');
    expect(mockBuild).toHaveBeenCalledTimes(1);
    await act(async () => { answer(); });
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(mockBuild).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('waits also on the other screen after an attempt that could not be signed, until the key is back', async () => {
    mockSign.mockRejectedValueOnce(new Error('wallet_sender_mismatch'));
    const tree = await start();
    await act(async () => { jest.advanceTimersByTime(1500); });
    await show(tree, 'open');
    await show(tree, 'none');
    await show(tree, 'open');
    expect(mockBuild).toHaveBeenCalledTimes(1);
    expect(swap.walletRecoveryRequired).toBe(false); // the warning was Home's
    await restored();
    expect(mockSubmit).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it.each([['converts', '5'], ['finds nothing left of', '0']])(
    '%s as much money again, seen on the other screen, once the wait is over', async (_what, now) => {
      const tree = await start();
      await act(async () => { jest.advanceTimersByTime(1500); });
      usdc = '0';
      await show(tree, 'none');
      usdc = '5'; // another deposit, or a balance from before
      await show(tree, 'open');
      expect(mockSubmit).toHaveBeenCalledTimes(1);
      refresh.mockClear().mockImplementation(async () => { usdc = now; });
      await act(async () => { jest.advanceTimersByTime(60_000); });
      expect(refresh).toHaveBeenCalled();
      await act(async () => { jest.advanceTimersByTime(1500); });
      expect(mockSubmit).toHaveBeenCalledTimes(now === '5' ? 2 : 1);
      await act(async () => { tree.unmount(); });
    });

  it.each([['arrives', true], ['never does', false]])(
    'looks at nothing before the new balance %s', async (_what, arrives) => {
      const tree = await start();
      let arrive!: () => void;
      refresh.mockImplementation(() => new Promise<void>(resolve => { arrive = resolve; }));
      await act(async () => { jest.advanceTimersByTime(1500); }); // still says 5: money again, or an old one
      await act(async () => { jest.advanceTimersByTime(60_000); });
      expect(refresh).toHaveBeenCalledTimes(2);
      expect(mockBuild).toHaveBeenCalledTimes(1);
      if (arrives) await act(async () => { arrive(); });
      await act(async () => { jest.advanceTimersByTime(20_000); });
      expect(mockBuild).toHaveBeenCalledTimes(arrives ? 2 : 1);
      await act(async () => { tree.unmount(); });
    });

  it('does not try a refused conversion again every minute', async () => {
    mockSubmit.mockResolvedValue({ data: { submitAutoSwapTransactions: { success: false, error: 'busy' } } });
    const tree = await start();
    await act(async () => { jest.advanceTimersByTime(1500); });
    await show(tree, 'open');
    for (let i = 0; i < 3; i += 1) await act(async () => { jest.advanceTimersByTime(61_000); });
    expect(mockSubmit).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('converts at Home what the server refused to a closed screen, the key being back by then', async () => {
    let answer!: () => void;
    usdc = '0';
    const tree = await start();
    usdc = '5';
    mockSubmit.mockImplementationOnce(() => new Promise(resolve => {
      answer = () => resolve({ data: { submitAutoSwapTransactions: { success: false, error: 'signature_verification_failed' } } });
    }));
    await show(tree, 'open');
    await show(tree, 'none');
    await restored();
    await act(async () => { answer(); });
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(mockSubmit).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('converts at Home what closing the other screen stopped', async () => {
    let answer!: () => void;
    usdc = '0';
    const tree = await start();
    usdc = '5';
    mockBuild.mockImplementationOnce(() => new Promise(resolve => { answer = () => resolve({ data: null }); }));
    await show(tree, 'open');
    expect(mockBuild).toHaveBeenCalledTimes(1);
    await show(tree, 'none');
    expect(mockBuild).toHaveBeenCalledTimes(1);
    await act(async () => { answer(); });
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(mockSubmit).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });
});
