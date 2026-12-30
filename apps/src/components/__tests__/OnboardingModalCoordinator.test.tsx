import React from 'react';
import renderer, { act } from 'react-test-renderer';

let mockMe: any = null;
let mockSignedIn = true;
jest.mock('@apollo/client', () => ({ useQuery: () => ({ data: { me: mockMe }, refetch: jest.fn().mockResolvedValue({}) }) }));
jest.mock('../../apollo/queries', () => ({ GET_ME: 'me' }));
jest.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ isAuthenticated: mockSignedIn }) }));
jest.mock('../ConfioIcpModal', () => ({ ConfioIcpModal: ({ visible }: any) => (visible ? 'ICP' : null) }));
jest.mock('../ConfioRatingModal', () => ({ ConfioRatingModal: ({ visible }: any) => (visible ? 'RATING' : null) }));

import { OnboardingModalCoordinator } from '../OnboardingModalCoordinator';
import { isAutomaticModalOpen, setDriveRecoveryOpen } from '../../setup/modalTurns';

it('says a modal is open only while one is on screen', async () => {
  let tree: renderer.ReactTestRenderer;
  const show = async (pendingModal: string, signedIn = true) => {
    mockMe = { pendingModal };
    mockSignedIn = signedIn;
    await act(async () => {
      if (tree) tree.update(<OnboardingModalCoordinator />);
      else tree = renderer.create(<OnboardingModalCoordinator />);
    });
  };
  await show('NONE');
  expect(isAutomaticModalOpen()).toBe(false);
  for (const modal of ['ICP', 'RATING']) {
    await show(modal);
    expect(tree!.toJSON()).toBe(modal);
    expect(isAutomaticModalOpen()).toBe(true);
    await show('NONE');
    expect(tree!.toJSON()).toBeNull();
    expect(isAutomaticModalOpen()).toBe(false);
  }
  await show('ICP');
  await show('ICP', false); // signed out
  expect(isAutomaticModalOpen()).toBe(false);
  await show('ICP');
  await act(async () => { tree.unmount(); });
  expect(isAutomaticModalOpen()).toBe(false);
});

it.each(['ICP', 'RATING'])('waits for the wallet recovery to leave the screen, and comes back after it (%s)', async modal => {
  mockMe = { pendingModal: modal };
  mockSignedIn = true;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<OnboardingModalCoordinator />); });
  expect(tree.toJSON()).toBe(modal);
  await act(async () => { setDriveRecoveryOpen(true); });
  expect(tree.toJSON()).toBeNull();
  expect(isAutomaticModalOpen()).toBe(false);
  await act(async () => { setDriveRecoveryOpen(false); });
  expect(tree.toJSON()).toBe(modal);
  expect(isAutomaticModalOpen()).toBe(true);
  await act(async () => { tree.unmount(); });
});
