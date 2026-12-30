import React from 'react';
import { Modal } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockFocus = React.createContext(true);
const mockPolicy = jest.fn();
let mockPush = false;
let mockAsk: Record<string, (value?: any) => void> = {};
jest.mock('@apollo/client', () => ({ useApolloClient: () => ({ mutate: jest.fn() }) }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 0, bottom: 0 }) }));
jest.mock('@react-navigation/native', () => ({
  useIsFocused: () => jest.requireActual('react').useContext(mockFocus),
}));
jest.mock('../../hooks/useEmergencyExitOpen', () => ({ useEmergencyExitOpen: () => false }));
jest.mock('../../services/appUpdate', () => ({
  fetchAppUpdatePolicy: (...args: any[]) => mockPolicy(...args), openAppStore: jest.fn(),
  appUpdateView: (policy: any, dismissed: any) => (policy && policy.latestVersion !== dismissed ? policy.view : null),
}));
jest.mock('../../hooks/usePushNotificationPrompt', () => ({ usePushNotificationPrompt: () => ({ showModal: mockPush }) }));
jest.mock('../../components/PushNotificationModal', () => {
  const { Modal: NativeModal } = jest.requireActual('react-native');
  return { PushNotificationModal: ({ visible }: any) => <NativeModal visible={visible} /> };
});
jest.mock('../../services/topUpExit', () => ({
  shuffledExitReasons: () => [['a', 'A']],
  subscribeTopUpExitQuestion: (ask: any) => { mockAsk.topUp = ask; return () => {}; },
}));
jest.mock('../../services/smartAccountExit', () => ({
  subscribeSmartAccountExitQuestion: (ask: any) => { mockAsk.smart = ask; return () => {}; },
}));

import { AppUpdatePrompt } from '../../components/AppUpdatePrompt';
import { TopUpExitQuestionHost } from '../../components/ramps/TopUpExitQuestionHost';
import { SmartAccountExitQuestionHost } from '../../components/smartAccount/SmartAccountExitQuestionHost';
import { PushNotificationProvider } from '../../hooks/usePushNotificationContext';
import AutoSwapModal from '../../components/AutoSwapModal';
import { isAutomaticModalOpen, setDriveRecoveryOpen } from '../modalTurns';

const update = (view: string) => () => {
  mockPolicy.mockResolvedValue({ view, latestVersion: '9.9.9', message: '', status: 'x' });
};
const nothing = () => {};

it.each([
  ['a new version', <AppUpdatePrompt />, update('prompt'), nothing],
  ['the notifications', <PushNotificationProvider>{null}</PushNotificationProvider>, () => { mockPush = true; }, nothing],
  ['why a top-up was left', <TopUpExitQuestionHost />, nothing, () => mockAsk.topUp()],
  ['why the account was not opened', <SmartAccountExitQuestionHost />, nothing,
    () => mockAsk.smart({ title: 't', reasons: [['a', 'A']], plan: null })],
])('takes turns with the wallet recovery: %s', async (_name, element, before, after) => {
  before();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(element); });
  await act(async () => { after(); });
  const shown = () => tree.root.findAllByType(Modal).some(modal => modal.props.visible);
  expect([shown(), isAutomaticModalOpen()]).toEqual([true, true]);
  await act(async () => { setDriveRecoveryOpen(true); });
  expect([shown(), isAutomaticModalOpen()]).toEqual([false, false]);
  await act(async () => { setDriveRecoveryOpen(false); });
  expect([shown(), isAutomaticModalOpen()]).toEqual([true, true]);
  await act(async () => { tree.unmount(); });
  expect(isAutomaticModalOpen()).toBe(false);
});

it('keeps asking for a required version during the wallet recovery, and after', async () => {
  update('blocked')();
  setDriveRecoveryOpen(true);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<AppUpdatePrompt />); });
  const over = tree.root.findByType(Modal);
  expect(over.props.visible).toBe(true);
  await act(async () => { setDriveRecoveryOpen(false); });
  expect(tree.root.findByType(Modal)).toBe(over);
  expect([over.props.visible, isAutomaticModalOpen()]).toEqual([true, true]);
  await act(async () => { tree.unmount(); });
});

it.each(['processing', 'wallet_recovery_required'] as const)('shows the conversion on the screen in front, not on the one under it (%s)', async mode => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<>
      <mockFocus.Provider value={false}><AutoSwapModal visible assetType="USDT" mode={mode} /></mockFocus.Provider>
      <AutoSwapModal visible assetType="USDT" mode={mode} />
    </>);
  });
  expect(tree.root.findAllByType(AutoSwapModal).map(one => one.findByType(Modal).props.visible)).toEqual([false, true]);
  await act(async () => { tree.unmount(); });
});
