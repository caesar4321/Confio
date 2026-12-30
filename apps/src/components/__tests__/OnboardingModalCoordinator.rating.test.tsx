import React from 'react';
import { Linking, Text, TouchableOpacity } from 'react-native';
import renderer, { act } from 'react-test-renderer';

let mockMe = { id: '1', pendingModal: 'RATING' };
const mockSubmit = jest.fn();
const mockRefetch = jest.fn().mockResolvedValue({});
jest.mock('@apollo/client', () => ({
  gql: (text: TemplateStringsArray) => text.join(''),
  useQuery: () => ({ data: { me: mockMe }, refetch: mockRefetch }),
  useMutation: () => [mockSubmit, { loading: false }],
}));
jest.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ isAuthenticated: true }) }));
jest.mock('react-native-vector-icons/MaterialCommunityIcons', () => 'Icon');
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 0, bottom: 0 }) }));

import { OnboardingModalCoordinator } from '../OnboardingModalCoordinator';
import { isAutomaticModalOpen } from '../../setup/modalTurns';

let tree: renderer.ReactTestRenderer;
const open = () => act(async () => { tree = renderer.create(<OnboardingModalCoordinator />); });
const close = () => act(async () => { tree.unmount(); });
const button = (label: string) => tree.root.findAllByType(TouchableOpacity).find(one =>
  one.props.accessibilityLabel === label || one.findAllByType(Text).some(text => [text.props.children].flat().join('') === label))!;
const tap = (label: string) => act(async () => { button(label).props.onPress(); });
const gone = () => {
  expect(tree.toJSON()).toBeNull();
  expect(isAutomaticModalOpen()).toBe(false);
};
beforeEach(() => mockSubmit.mockReset().mockImplementation(() => new Promise(() => {}))); // never answers

it('leaves the screen with "Saltar" and no stars, though the server still asks, also after signing in again', async () => {
  await open();
  expect(isAutomaticModalOpen()).toBe(true);
  await tap('Saltar');
  expect(mockSubmit).not.toHaveBeenCalled();
  gone();
  await close();
  await open();
  gone();
  mockMe = { ...mockMe, id: '2' }; // someone else is asked theirs
  await act(async () => { tree.update(<OnboardingModalCoordinator />); });
  expect(isAutomaticModalOpen()).toBe(true);
  await close();
});

it.each([
  ['a rating', '3', 'RATING', ['Calificar con 4 estrellas', 'Saltar'], { stars: 4, action: 'SKIP', feedbackText: null }],
  ['a visit to the store', '4', 'RATING', ['Calificar con 5 estrellas', 'Continuar', 'Calificar en App Store'],
    { stars: 5, action: 'STORE', feedbackText: null }],
  ['a survey', '5', 'ICP', ['Saltar'], { tags: [], otherText: null }],
])('sends %s without waiting for an answer that never arrives', async (_name, id, pendingModal, taps, variables) => {
  jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  mockMe = { id, pendingModal };
  await open();
  for (const label of taps) await tap(label);
  expect(mockSubmit).toHaveBeenCalledWith({ variables });
  expect(mockRefetch).not.toHaveBeenCalled(); // the server may not know yet
  gone();
  await close();
});
