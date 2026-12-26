// Pushes about inviting land on Invitar (2026-12-07); commissions on their history.
const mockMessagingInstance = {
  hasPermission: jest.fn(),
  isDeviceRegisteredForRemoteMessages: true,
  registerDeviceForRemoteMessages: jest.fn(),
  getAPNSToken: jest.fn(),
  getToken: jest.fn(),
  onMessage: jest.fn(() => jest.fn()),
  onNotificationOpenedApp: jest.fn(() => jest.fn()),
  getInitialNotification: jest.fn(() => Promise.resolve(null)),
  onTokenRefresh: jest.fn(() => jest.fn()),
};

const mockMutate = jest.fn();
const mockGetInternetCredentials = jest.fn();
const mockSetInternetCredentials = jest.fn();
const mockRecordCrashError = jest.fn();

jest.mock('@react-native-firebase/messaging', () => {
  const messaging = () => mockMessagingInstance;
  messaging.AuthorizationStatus = {
    AUTHORIZED: 1,
    PROVISIONAL: 2,
  };
  return {
    __esModule: true,
    default: messaging,
    getMessaging: messaging,
    AuthorizationStatus: messaging.AuthorizationStatus,
    isDeviceRegisteredForRemoteMessages: () => mockMessagingInstance.isDeviceRegisteredForRemoteMessages,
    hasPermission: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.hasPermission as jest.Mock)(...args),
    registerDeviceForRemoteMessages: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.registerDeviceForRemoteMessages as jest.Mock)(...args),
    getAPNSToken: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.getAPNSToken as jest.Mock)(...args),
    getToken: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.getToken as jest.Mock)(...args),
    onMessage: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.onMessage as jest.Mock)(...args),
    onNotificationOpenedApp: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.onNotificationOpenedApp as jest.Mock)(...args),
    getInitialNotification: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.getInitialNotification as jest.Mock)(...args),
    onTokenRefresh: (_instance: unknown, ...args: unknown[]) => (mockMessagingInstance.onTokenRefresh as jest.Mock)(...args),

  };
});

jest.mock('@notifee/react-native', () => ({
  __esModule: true,
  default: {
    requestPermission: jest.fn(),
    onForegroundEvent: jest.fn(),
    getInitialNotification: jest.fn(() => Promise.resolve(null)),
    createChannel: jest.fn(),
  },
  AndroidImportance: { HIGH: 4 },
  AndroidStyle: {},
  EventType: { PRESS: 1 },
}));

jest.mock('react-native-keychain', () => ({
  __esModule: true,
  getInternetCredentials: (...args: unknown[]) => mockGetInternetCredentials(...args),
  setInternetCredentials: (...args: unknown[]) => mockSetInternetCredentials(...args),
  resetInternetCredentials: jest.fn(),
}));

jest.mock('react-native-device-info', () => ({
  __esModule: true,
  default: {
    getUniqueId: jest.fn(() => Promise.resolve('device-1')),
    getDeviceName: jest.fn(() => Promise.resolve('Test Device')),
    getVersion: jest.fn(() => '4.5.2'),
  },
}));

jest.mock('../../apollo/client', () => ({
  __esModule: true,
  apolloClient: { mutate: (...args: unknown[]) => mockMutate(...args) },
}));

const mockNavigate = jest.fn();
jest.mock('../../navigation/RootNavigation', () => ({
  navigate: (...args: unknown[]) => mockNavigate(...args),
  navigationRef: {
    current: {
      isReady: () => true,
      navigate: (...a: unknown[]) => mockNavigate(...a),
      getRootState: () => ({ routes: [{ name: 'Main' }], index: 0 }),
      getCurrentRoute: () => ({ name: 'Home' }),
    },
  },
}));
const mockContext = jest.fn();
jest.mock('../authService', () => ({
  AuthService: { getInstance: () => ({ getActiveAccountContext: () => mockContext() }) },
}));
jest.mock('../pushNotificationService', () => ({
  PushNotificationService: {
    pendingAccountSwitchGlobal: null as string | null,
    pendingNavigationAfterSwitch: null as (() => void) | null,
    deferSwitchThenNavigate(id: string, navigate: () => void) {
      this.pendingAccountSwitchGlobal = id;
      this.pendingNavigationAfterSwitch = navigate;
    },
  },
}));
jest.mock('../notificationDeduplication', () => ({
  __esModule: true,
  default: { isDuplicate: jest.fn(() => false) },
}));
jest.mock('../crashLog', () => ({
  describeTypes: jest.fn(() => ''),
  logBreadcrumb: jest.fn(),
  recordCrashError: (...args: unknown[]) => mockRecordCrashError(...args),
}));

import messagingService from '../messagingService';
import { PushNotificationService } from '../pushNotificationService';

const pending = PushNotificationService as any;
const handle = (data: any) => (messagingService as any).handleNotificationData(data, false);

describe('pushes about inviting', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    pending.pendingAccountSwitchGlobal = null;
    pending.pendingNavigationAfterSwitch = null;
    mockContext.mockResolvedValue({ type: 'personal', index: 0 });
    jest.spyOn(messagingService as any, 'canNavigateIntoMain').mockReturnValue(true);
  });

  it.each([
    [{ action_url: 'confio://invite' }, 'Invite'],
    [{ action_url: 'confio://commissions' }, 'FeeReferralCommissions'],
    [{ action_url: 'confio://achievements' }, 'Invite'],
    [{ action_url: 'confio://referrals/friend-joined' }, 'Invite'],
    [{ action_url: 'confio://referrals/action?event=top_up' }, 'Invite'],
    [{ action_url: 'confio://referrals/event-detail?event=send&role=referrer' }, 'Invite'],
    [{ action_url: 'confio://referrals/reward-claim' }, 'ReferralRewardClaim'],
    [{ action_url: 'confio://app/deeplink/Achievements' }, 'Invite'],
    [{ action_url: 'confio://app/deeplink/ReferralEventDetail%7Csend' }, 'Invite'],
    // Old commission notices carry confio://achievements: the type decides.
    [{ notification_type: 'REFERRAL_COMMISSION_EARNED', action_url: 'confio://achievements' }, 'FeeReferralCommissions'],
    [{ notification_type: 'REFERRAL_FRIEND_JOINED' }, 'Invite'],
    [{ notification_type: 'REFERRAL_ACTION_REMINDER' }, 'Invite'],
    [{ notification_type: 'REFERRAL_EVENT_TOP_UP', related_type: 'Referral', related_id: '4' }, 'Invite'],
  ])('%j opens %s', async (data, screen) => {
    await handle(data);
    expect(mockNavigate).toHaveBeenLastCalledWith(screen, undefined);
    expect(mockNavigate).not.toHaveBeenCalledWith('Achievements', expect.anything());
  });
});
