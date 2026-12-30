import React from 'react';
import { Linking } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockPush = {
  initialize: jest.fn(), hasPermission: jest.fn().mockResolvedValue(false),
  shouldShowPermissionPrompt: jest.fn().mockResolvedValue(true),
  needsToOpenSettings: jest.fn(), requestPermission: jest.fn(() => new Promise(() => {})), // Google never answers
  getStoredPermissionStatus: jest.fn(() => new Promise(() => {})), // nor does the phone
};
jest.mock('../../services/pushNotificationService', () => ({ get pushNotificationService() { return mockPush; } }));

import { usePushNotificationPrompt } from '../usePushNotificationPrompt';

it.each([['allowed', false], ['allowed', true], ['denied', false]])('leaves the screen as soon as it is %s (through the settings: %s)', async (answer, settings) => {
  jest.spyOn(Linking, 'openSettings').mockResolvedValue(undefined as any);
  mockPush.needsToOpenSettings.mockResolvedValue(settings);
  let prompt!: ReturnType<typeof usePushNotificationPrompt>;
  const Screen = () => { prompt = usePushNotificationPrompt(); return null; };
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<Screen />); });
  await act(async () => { await prompt.checkAndShowPrompt(); });
  expect([prompt.showModal, prompt.needsSettings]).toEqual([true, settings]);
  await act(async () => { void (answer === 'allowed' ? prompt.handleAllow() : prompt.handleDeny()); });
  expect(prompt.showModal).toBe(false);
  expect(answer === 'denied' ? mockPush.getStoredPermissionStatus
    : settings ? Linking.openSettings : mockPush.requestPermission).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});
