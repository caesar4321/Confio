import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {Linking, Text, TouchableOpacity} from 'react-native';
import AdditionalDocumentScreen from '../AdditionalDocumentScreen';
import {createAdditionalDocumentBrowserSession, createAdditionalDocumentSession} from '../../services/localMoney';
import {startDiditVerification} from '../../services/diditService';
import {RampActionBar} from '../../components/ramps/RampActionBar';

let mockFocused = true;
const mockNavListeners: Record<string, (event?: any) => void> = {};
const mockReportEnd = jest.fn();
const mockReportLaunched = jest.fn();
// One object, as React Navigation gives a screen on every render.
const mockNavigation = {goBack: jest.fn(), isFocused: () => mockFocused,
  addListener: (event: string, callback: () => void) => { mockNavListeners[event] = callback; return () => {}; }};

jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('react-native-safe-area-context', () => ({useSafeAreaInsets: () => ({top: 0, bottom: 0, left: 0, right: 0})}));
jest.mock('@react-navigation/native', () => ({
  useNavigation: () => mockNavigation,
  useRoute: () => ({params: {idCountry: 'COL', documentTypes: ['P']}}),
}));
jest.mock('../../services/localMoney', () => ({
  createAdditionalDocumentSession: jest.fn(),
  createAdditionalDocumentBrowserSession: jest.fn(),
  syncAdditionalDocument: jest.fn(),
}));
jest.mock('../../services/verificationReport', () => ({
  verificationReport: () => ({launched: mockReportLaunched, end: mockReportEnd}),
}));
jest.mock('../../services/diditService', () => ({
  getDiditErrorMessage: jest.fn(),
  getDiditResultSessionId: jest.fn(),
  startDiditVerification: jest.fn(),
  openDiditSessionUrl: jest.requireActual('../../services/diditService').openDiditSessionUrl,
}));

beforeEach(() => { mockFocused = true; mockReportEnd.mockClear(); mockReportLaunched.mockClear(); (startDiditVerification as jest.Mock).mockReset(); });

const browserButton = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAll(n => n.type === TouchableOpacity
    && n.findAllByType(Text).some(t => String(t.props.children).includes('navegador')), {deep: false});

it('verifies the same document on Didit\'s page in the browser', async () => {
  (createAdditionalDocumentBrowserSession as jest.Mock).mockResolvedValue(
    {sessionId: 'sess', sessionUrl: 'https://verify.didit.me/session/sess'});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<AdditionalDocumentScreen />); });
  expect(browserButton(tree)).toHaveLength(1);
  await act(async () => { await browserButton(tree)[0].props.onPress(); });
  expect(createAdditionalDocumentBrowserSession).toHaveBeenCalledWith('COL', ['P']);
  expect(open).toHaveBeenCalledWith('https://verify.didit.me/session/sess');
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('never opens a link that is not Didit\'s', async () => {
  (createAdditionalDocumentBrowserSession as jest.Mock).mockResolvedValue(
    {sessionId: 'sess', sessionUrl: 'https://evil.example/session/sess'});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<AdditionalDocumentScreen />); });
  await act(async () => { await browserButton(tree)[0].props.onPress(); });
  expect(open).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('never shows a raw transport error', async () => {
  (createAdditionalDocumentBrowserSession as jest.Mock).mockRejectedValue(
    Object.assign(new Error('Response not successful: Received status code 400'), {networkError: {statusCode: 400}}));
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<AdditionalDocumentScreen />); });
  await act(async () => { await browserButton(tree)[0].props.onPress(); });
  const texts = tree.root.findAllByType(Text).map(t => String(t.props.children));
  expect(texts.some(t => t.includes('status code'))).toBe(false);
  expect(texts).toContain('No se pudo abrir la verificación en el navegador.');
  await act(async () => tree.unmount());
});

describe.each([
  ['stays', true, false, true],
  ['leaves', false, false, false],
  ['leaves and comes back', true, 'blur', false],
  ['is still swiping back', true, 'closing', false],
  ['starts swiping back, then cancels', true, 'swipe cancelled', false],
  ['is arriving as the entry animation starts', true, 'opening', true],
  ['is unmounted without a blur', true, 'unmount', false],
] as const)('when the user %s while the session is being created', (_case, focused, leave, opens) => {
  const during = async (session: jest.Mock, value: any, press: (tree: renderer.ReactTestRenderer) => any) => {
    let create!: (v: any) => void;
    session.mockReset().mockReturnValue(new Promise(resolve => { create = resolve; }));
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<AdditionalDocumentScreen />); });
    let pressed!: Promise<void>;
    await act(async () => { pressed = press(tree); });
    if (leave === 'blur') act(() => mockNavListeners.blur());
    if (leave === 'closing' || leave === 'swipe cancelled') act(() => mockNavListeners.transitionStart({data: {closing: true}}));
    if (leave === 'opening') act(() => mockNavListeners.transitionStart({data: {closing: false}}));
    // Back again, or the swipe was cancelled (iOS then sends only gestureCancel): neither revives the press.
    if (leave === 'blur') act(() => { mockNavListeners.focus?.(); mockNavListeners.transitionStart({data: {closing: false}}); });
    if (leave === 'swipe cancelled') act(() => mockNavListeners.gestureCancel?.());
    if (leave === 'unmount') act(() => tree.unmount());
    mockFocused = focused;
    await act(async () => { create(value); await pressed; });
    if (leave !== 'unmount') await act(async () => tree.unmount());
  };

  it(`${opens ? 'opens' : 'does not open'} Didit`, async () => {
    (startDiditVerification as jest.Mock).mockResolvedValue({type: 'cancelled'});
    await during(createAdditionalDocumentSession as jest.Mock, {sessionId: 'sess', sessionToken: 'token-1'},
      tree => tree.root.findByType(RampActionBar).props.onPrimaryPress());
    expect(startDiditVerification).toHaveBeenCalledTimes(opens ? 1 : 0);
    if (opens) expect(startDiditVerification).toHaveBeenCalledWith('token-1', mockReportLaunched);
    // An abandoned start still ends its report, and never as launched.
    if (!opens) expect(mockReportLaunched).not.toHaveBeenCalled();
    expect(mockReportEnd.mock.calls).toEqual([[opens ? 'cancelled' : 'failed']]);
  });

  it(`${opens ? 'opens' : 'does not open'} the browser`, async () => {
    const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
    await during(createAdditionalDocumentBrowserSession as jest.Mock,
      {sessionId: 'sess', sessionUrl: 'https://verify.didit.me/session/sess'},
      tree => browserButton(tree)[0].props.onPress());
    expect(open).toHaveBeenCalledTimes(opens ? 1 : 0);
    open.mockRestore();
  });
});
