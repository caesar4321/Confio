/// <reference types="jest" />

const mockCheckPermission = jest.fn();
const mockRequestPermission = jest.fn();

jest.mock('react-native-contacts', () => ({
  getAll: jest.fn(),
  checkPermission: (...args: any[]) => mockCheckPermission(...args),
  requestPermission: (...args: any[]) => mockRequestPermission(...args),
}));

jest.mock('react-native-keychain', () => ({
  getInternetCredentials: jest.fn().mockResolvedValue(false),
  setInternetCredentials: jest.fn().mockResolvedValue(true),
}));

jest.mock('react-native', () => ({
  Platform: { OS: 'ios' },
  PermissionsAndroid: { PERMISSIONS: {}, RESULTS: {} },
}));

import { contactService } from '../contactService';

describe('contact permission request on iOS', () => {
  beforeEach(() => {
    mockCheckPermission.mockReset();
    mockRequestPermission.mockReset();
  });

  it('asks when never asked, and reports the answer', async () => {
    mockCheckPermission.mockResolvedValue('undefined');
    mockRequestPermission.mockResolvedValueOnce('authorized');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('granted');
    mockRequestPermission.mockResolvedValueOnce('denied');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('denied');
  });

  it('does not ask again after an earlier no: only Settings can turn it on', async () => {
    mockCheckPermission.mockResolvedValue('denied');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('blocked');
    expect(mockRequestPermission).not.toHaveBeenCalled();
  });

  // Limited access (iOS 18) reaches JS as 'authorized' through the native
  // patch, which these tests cannot run.
  it('is granted when access is already on', async () => {
    mockCheckPermission.mockResolvedValue('authorized');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('granted');
  });
});
