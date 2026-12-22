import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {Alert, Text, TextInput, TouchableOpacity} from 'react-native';

let mockStatus = 'forwarded';
let mockFocused = true;
const mockNavListeners: Record<string, (event?: any) => void> = {};
// One object, as React Navigation gives a screen on every render.
const mockNavigation = {goBack: jest.fn(), isFocused: () => mockFocused,
  addListener: (event: string, callback: () => void) => { mockNavListeners[event] = callback; return () => {}; }};
const mockPoll = jest.fn();
const mockRefetch = jest.fn().mockResolvedValue({});
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('@apollo/client', () => ({useQuery: (query: string) => ({
  data: query === 'request' ? {limitIncreaseRequest: {id: 'edd-1', status: mockStatus}}
    : query === 'limits' ? {localMoneyLimits: {known: true, limit: '25000'}} : {},
  refetch: mockRefetch, startPolling: mockPoll, stopPolling: jest.fn(),
})}));
jest.mock('@react-navigation/native', () => ({useNavigation: () => mockNavigation}));
jest.mock('../../contexts/AccountContext', () => ({useAccount: () => ({activeAccount: {type: 'personal'}})}));
jest.mock('../../apollo/queries', () => ({GET_MY_RAMP_ADDRESS: 'address'}));
jest.mock('../../services/localMoney', () => ({
  LIMIT_INCREASE_REQUEST: 'request', LIMIT_INCREASE_REQUIREMENTS: 'requirements', LOCAL_MONEY_LIMITS: 'limits',
  startLimitIncreaseVerification: jest.fn(), syncLimitIncreaseVerification: jest.fn(),
}));
jest.mock('../../services/diditService', () => ({startDiditVerification: jest.fn()}));
jest.mock('../../components/ramps/RampActionBar', () => ({RampActionBar: 'ActionBar'}));
jest.mock('../../components/ramps/RampHero', () => ({RampHero: 'Hero'}));
jest.mock('../../components/ramps/RampReveal', () => ({RampReveal: 'Reveal'}));
jest.mock('../../components/ramps/RampStepHeader', () => ({RampStepHeader: 'Step'}));
import Screen from '../LocalLimitIncreaseScreen';
import {startLimitIncreaseVerification} from '../../services/localMoney';
import {startDiditVerification} from '../../services/diditService';

beforeEach(() => {jest.clearAllMocks(); mockStatus = 'forwarded'; mockFocused = true;});

it('treats forwarding as completed submission without claiming provider approval', async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {tree = renderer.create(<Screen />);});
  const texts = tree.root.findAllByType(Text).map(node => node.props.children);
  expect(texts).toContain('Tus documentos ya están adjuntos a tu cuenta de pagos locales. El procesador determina si corresponde aumentar tu límite.');
  expect(texts.join(' ')).not.toContain('Tu solicitud fue aprobada');
  expect(mockPoll).not.toHaveBeenCalled();
  const update = tree.root.findAllByType(TouchableOpacity).find(node =>
    node.findAllByType(Text).some(text => text.props.children === 'Enviar nuevos documentos'))!;
  await act(async () => {update.props.onPress();});
  expect(tree.root.findAllByType(TextInput).length).toBeGreaterThan(0);
  await act(async () => tree.unmount());
});

it.each(['submitted', 'in_review'])('keeps polling while handoff is pending (%s)', async status => {
  mockStatus = status;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {tree = renderer.create(<Screen />);});
  expect(mockPoll).toHaveBeenCalledWith(30000);
  expect(tree.root.findAllByType(Text).map(node => node.props.children)).not.toContain('Enviar nuevos documentos');
  await act(async () => tree.unmount());
});

it.each([
  ['stays', true, false, 1],
  ['leaves', false, false, 0],
  ['leaves and comes back', true, 'blur', 0],
  ['is still swiping back', true, 'closing', 0],
  ['starts swiping back, then cancels', true, 'swipe cancelled', 0],
  ['is unmounted without a blur', true, 'unmount', 0],
] as const)('opens Didit only if the user stays while the session is being created (%s)', async (_case, focused, leave, launches) => {
  mockStatus = 'started';
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  (startDiditVerification as jest.Mock).mockResolvedValue({type: 'cancelled'});
  let create!: (value: any) => void;
  (startLimitIncreaseVerification as jest.Mock).mockReturnValue(new Promise(resolve => { create = resolve; }));
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {tree = renderer.create(<Screen />);});
  const option = (label: string) => tree.root.findAllByType(TouchableOpacity).find(node =>
    node.findAllByType(Text).some(text => text.props.children === label))!;
  await act(async () => {option('Empleado').props.onPress();});
  await act(async () => {option('Sueldo').props.onPress();});
  const [occupation, expected] = tree.root.findAllByType(TextInput);
  await act(async () => {occupation.props.onChangeText('contadora'); expected.props.onChangeText('500');});
  let pressed!: Promise<void>;
  await act(async () => {pressed = tree.root.findByType('ActionBar' as any).props.onPrimaryPress();});
  expect(startLimitIncreaseVerification).toHaveBeenCalledTimes(1);
  if (leave === 'blur') act(() => mockNavListeners.blur());
  if (leave === 'closing' || leave === 'swipe cancelled') act(() => mockNavListeners.transitionStart({data: {closing: true}}));
  // Back again, or the swipe was cancelled (iOS then sends only gestureCancel): neither revives the press.
  if (leave === 'blur') act(() => { mockNavListeners.focus?.(); mockNavListeners.transitionStart({data: {closing: false}}); });
  if (leave === 'swipe cancelled') act(() => mockNavListeners.gestureCancel?.());
  if (leave === 'unmount') act(() => tree.unmount());
  mockFocused = focused;
  await act(async () => {create({sessionId: 'edd-session', sessionToken: 'token-1'}); await pressed;});
  expect(startDiditVerification).toHaveBeenCalledTimes(launches);
  if (launches) expect(startDiditVerification).toHaveBeenCalledWith('token-1');
  if (leave !== 'unmount') await act(async () => tree.unmount());
  alert.mockRestore();
});
