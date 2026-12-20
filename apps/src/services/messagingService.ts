import { DEX_TRADING_UI_ENABLED } from '../config/features';
import { transactionDetailRoute } from '../utils/transactionRoutes';
import { AuthorizationStatus, getAPNSToken, getInitialNotification, getMessaging, getToken, hasPermission, isDeviceRegisteredForRemoteMessages, onMessage, onNotificationOpenedApp, onTokenRefresh, registerDeviceForRemoteMessages, requestPermission } from '@react-native-firebase/messaging';
import notifee, { AndroidImportance, AndroidStyle, EventType } from '@notifee/react-native';
import { Platform } from 'react-native';
import {localTransferRoute} from './localTransferNavigation';
import * as Keychain from 'react-native-keychain';
import DeviceInfo from 'react-native-device-info';
import { apolloClient } from '../apollo/client';
import { REGISTER_FCM_TOKEN, UNREGISTER_FCM_TOKEN } from '../graphql/mutations/notifications';
import { getLanguage } from '../i18n/language';
import { navigationRef } from '../navigation/RootNavigation';
import notificationDedup from './notificationDeduplication';
import {
  hasUsableInternetCredentials,
  softClearInternetCredentials,
} from '../utils/keychainInternetCredentials';
import { describeTypes, logBreadcrumb, recordCrashError } from './crashLog';
import { extractFcmTransactionData } from '../utils/fcmData';
import { smartNotificationRoute, smartNotificationSwitchTarget } from '../utils/smartAccountNotificationRoute';
import { inviteRouteForNotificationType, inviteRouteForScreen, inviteRouteForUrl } from '../utils/inviteRoutes';
import { agentTaskNotificationRoute } from '../agentTasks/helpers';
import { routeWhatsAppNotification } from '../assistant/whatsapp/route';
import { androidChannelFor, createCommunityChannel } from './notificationChannels';
import { isCalendarNudge } from '../assistant/calendar/nudge';

const FCM_TOKEN_SERVICE = 'confio_fcm_token';
const DEVICE_ID_SERVICE = 'confio_device_id';

const normalizeRampNotificationPayload = (data: any, notifType?: string, id?: string) => {
  const direction = (data?.direction || data?.ramp_direction || data?.rampDirection || '').toString().toLowerCase();
  const fiatAmount = data?.ramp_fiat_amount ?? data?.rampFiatAmount;
  const fiatCurrency = data?.ramp_fiat_currency ?? data?.rampFiatCurrency;
  const walletAmount = data?.wallet_amount ?? data?.walletAmount ?? data?.amount;
  const walletCurrency = data?.wallet_currency ?? data?.walletCurrency ?? 'cUSD';

  return {
    ...data,
    ...(id ? { id } : {}),
    notification_type: notifType || data?.notification_type,
    transaction_type: 'ramp',
    ramp_direction: direction,
    rampDirection: direction,
    amount: direction === 'on_ramp' ? (fiatAmount ?? data?.amount) : walletAmount,
    currency: direction === 'on_ramp'
      ? (fiatCurrency ?? data?.currency ?? data?.token_type ?? data?.tokenType)
      : 'cUSD',
    token_type: direction === 'on_ramp'
      ? (fiatCurrency ?? data?.currency ?? data?.token_type ?? data?.tokenType)
      : 'cUSD',
    ramp_fiat_amount: fiatAmount,
    ramp_fiat_currency: fiatCurrency,
    wallet_amount: walletAmount,
    wallet_currency: walletCurrency,
  };
};

// Global singleton to prevent multiple instances across reloads
let globalMessagingInstance: MessagingService | null = null;

class MessagingService {
  private static instance: MessagingService;
  private fcmToken: string | null = null;
  private deviceId: string | null = null;
  private displayedMessageIds: Set<string> = new Set();
  private displayedNotificationIds: Set<string> = new Set();
  private messageHandlersSetup: boolean = false;
  private unsubscribeHandlers: (() => void)[] = [];
  private instanceId: string;
  private channelCreated: boolean = false;
  private pendingNotificationData: any | null = null;
  private pendingNotificationRetryTimer: ReturnType<typeof setTimeout> | null = null;
  private registrationInFlight: { key: string; promise: Promise<void> } | null = null;
  private confirmedLanguage: string | null = null;

  constructor() {
    this.instanceId = `msg_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
    console.log(`[MessagingService] Creating instance: ${this.instanceId}`);
  }

  static getInstance(): MessagingService {
    // Use global singleton to persist across hot reloads
    if (!globalMessagingInstance) {
      globalMessagingInstance = new MessagingService();
      // Store reference on window for debugging
      if (typeof window !== 'undefined') {
        (window as any).__messagingService = globalMessagingInstance;
      }
    }
    return globalMessagingInstance;
  }

  async initialize(forceServerRegistration: boolean = false, registerCurrentUser: boolean = true) {
    try {
      console.log(
        `[MessagingService] Initializing with forceServerRegistration=${forceServerRegistration}, registerCurrentUser=${registerCurrentUser}`
      );

      // Check current permission status
      const authStatus = await hasPermission(getMessaging());
      const enabled =
        authStatus === AuthorizationStatus.AUTHORIZED ||
        authStatus === AuthorizationStatus.PROVISIONAL;

      if (!enabled) {
        console.log('[MessagingService] Notification permission not granted, skipping initialization');
        return;
      }

      // For iOS, also ensure Notifee permissions
      if (Platform.OS === 'ios') {
        await notifee.requestPermission();
      }

      // Set up message handlers only once
      if (!this.messageHandlersSetup) {
        this.setupMessageHandlers();
      }

      // Create notification channel for Android
      if (Platform.OS === 'android' && !this.channelCreated) {
        await this.createNotificationChannel();
        this.channelCreated = true;
      }

      if (registerCurrentUser) {
        // Get or generate device ID
        this.deviceId = await this.getOrCreateDeviceId();
        console.log(`[MessagingService] Using device ID: ${this.deviceId}`);

        // Always get a fresh token and register it for the current user
        // This is crucial for multi-user support on the same device
        console.log('[MessagingService] Getting FCM token for current user...');
        await this.getFCMToken(forceServerRegistration);
      }

      console.log('[MessagingService] Initialization complete');
    } catch (error) {
      console.error('[MessagingService] Error during initialization:', error);
    }
  }

  public handleNotificationPayload(data: any, skipAccountCheck: boolean = false) {
    void this.handleNotificationData(data, skipAccountCheck);
  }

  processPendingNotification() {
    if (!this.pendingNotificationData) {
      return;
    }
    if (!this.canNavigateIntoMain()) {
      console.log('[MessagingService] Main navigator still not ready for pending notification');
      if (!this.pendingNotificationRetryTimer) {
        this.pendingNotificationRetryTimer = setTimeout(() => {
          this.pendingNotificationRetryTimer = null;
          this.processPendingNotification();
        }, 300);
      }
      return;
    }

    const pendingData = this.pendingNotificationData;
    this.pendingNotificationData = null;
    if (this.pendingNotificationRetryTimer) {
      clearTimeout(this.pendingNotificationRetryTimer);
      this.pendingNotificationRetryTimer = null;
    }
    console.log('[MessagingService] Processing pending notification after app became ready');
    void this.handleNotificationData(pendingData);
  }

  private canNavigateIntoMain() {
    if (!navigationRef.current || !navigationRef.current.isReady()) {
      return false;
    }
    return this.isMainRouteActive();
  }

  private isMainRouteActive() {
    if (!navigationRef.current || !navigationRef.current.isReady()) {
      return false;
    }
    const rootState = navigationRef.current.getRootState();
    const activeRootRoute = rootState?.routes?.[rootState.index ?? 0];
    return activeRootRoute?.name === 'Main';
  }

  private navigateInsideMain(name: string, params?: any) {
    if (!navigationRef.current || !navigationRef.current.isReady()) {
      return;
    }

    if (this.isMainRouteActive()) {
      navigationRef.current.navigate(name as never, params as never);
      return;
    }

    navigationRef.current.navigate('Main' as never, {
      screen: name,
      params,
    } as never);
  }

  private async getOrCreateDeviceId(): Promise<string> {
    try {
      // Try to get stored device ID from keychain
      const credentials = await Keychain.getInternetCredentials(DEVICE_ID_SERVICE);

      if (hasUsableInternetCredentials(credentials)) {
        return credentials.password;
      }

      // Generate new device ID
      const rawDeviceId = await DeviceInfo.getUniqueId();
      const deviceId = typeof rawDeviceId === 'string' ? rawDeviceId : String(rawDeviceId);
      logBreadcrumb(
        `getOrCreateDeviceId.set | ${describeTypes({
          server: DEVICE_ID_SERVICE,
          deviceId,
        })}`
      );
      await Keychain.setInternetCredentials(
        String(DEVICE_ID_SERVICE),
        'device_id',
        deviceId
      );

      return deviceId;
    } catch (error) {
      console.error('Error getting device ID:', error);
      recordCrashError(error);
      // Fallback to a random ID
      const randomId = `device_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
      logBreadcrumb(`getOrCreateDeviceId.fallback | ${describeTypes({ randomId })}`);
      try {
        await Keychain.setInternetCredentials(
          String(DEVICE_ID_SERVICE),
          'device_id',
          randomId
        );
      } catch (e) {
        recordCrashError(e);
      }
      return randomId;
    }
  }

  /** A push token is known on this phone (signed in, push allowed): re-registering makes sense. */
  hasRegisteredToken(): boolean {
    return !!this.fcmToken;
  }

  /** The language the server last confirmed for this phone's pushes; null before any registration. */
  registeredLanguage(): string | null {
    return this.confirmedLanguage;
  }

  async getFCMToken(forceServerRegistration: boolean = false): Promise<string | null> {
    try {
      // Check if we have a stored token
      let storedToken: string | null = null;
      try {
        const credentials = await Keychain.getInternetCredentials(FCM_TOKEN_SERVICE);
        if (hasUsableInternetCredentials(credentials)) {
          storedToken = credentials.password;
        }
      } catch (e) {
        // No stored token
      }

      // For iOS, we need to register for remote notifications first
      if (Platform.OS === 'ios' && !isDeviceRegisteredForRemoteMessages(getMessaging())) {
        await registerDeviceForRemoteMessages(getMessaging());
      }

      // Get APNs token for iOS (required for Firebase to work)
      if (Platform.OS === 'ios') {
        const apnsToken = await getAPNSToken(getMessaging());
        if (!apnsToken) {
          console.log('Failed to get APNs token - notifications may not work');
        }
      }

      // Get current token from Firebase
      const currentToken = await getToken(getMessaging());

      // Register changed tokens and honor explicit server re-registration.
      // The latter repairs a missing server row even when Firebase kept the
      // same device token in Keychain.
      if (currentToken && (forceServerRegistration || currentToken !== storedToken)) {
        await this.registerToken(currentToken);
        await Keychain.setInternetCredentials(
          FCM_TOKEN_SERVICE,
          'fcm_token',
          currentToken
        );
        this.fcmToken = currentToken;
      }

      return currentToken;
    } catch (error) {
      console.error('Error getting FCM token:', error);
      return null;
    }
  }

  private async registerToken(token: string): Promise<void> {
    if (!this.deviceId) {
      const error = new Error('No device ID available');
      recordCrashError(error);
      throw error;
    }

    // The language is part of the key: a registration for the new language is not the one in flight.
    const registrationKey = `${this.deviceId}:${token}:${getLanguage()}`;
    if (this.registrationInFlight) {
      if (this.registrationInFlight.key === registrationKey) {
        return this.registrationInFlight.promise;
      }

      // Preserve token-refresh ordering: an older token must finish before a
      // newer token is registered and deactivates it on the same device.
      try {
        await this.registrationInFlight.promise;
      } catch {
        // A newer token should still get its own registration attempt.
      }
      return this.registerToken(token);
    }

    const deviceId = this.deviceId;
    const registrationPromise = (async () => {
      const deviceName = await DeviceInfo.getDeviceName();
      const appVersion = DeviceInfo.getVersion();
      // The X-Confio-Language header of this request is the language the server stores.
      const language = getLanguage();

      const result = await apolloClient.mutate({
        mutation: REGISTER_FCM_TOKEN,
        variables: {
          token,
          deviceType: Platform.OS,
          deviceId,
          deviceName,
          appVersion,
        },
      });

      if (result.data?.registerFcmToken?.success !== true) {
        throw new Error('Server did not confirm FCM token registration');
      }
      this.confirmedLanguage = language;

      console.log('FCM token registered successfully');
    })();
    this.registrationInFlight = { key: registrationKey, promise: registrationPromise };

    try {
      await registrationPromise;
    } catch (error) {
      console.error('Error registering FCM token:', error);
      recordCrashError(error);
      throw error;
    } finally {
      if (this.registrationInFlight?.promise === registrationPromise) {
        this.registrationInFlight = null;
      }
    }
  }

  async unregisterToken() {
    try {
      if (!this.deviceId) {
        return;
      }

      await apolloClient.mutate({
        mutation: UNREGISTER_FCM_TOKEN,
        variables: {
          deviceId: this.deviceId,
        },
      });

      await softClearInternetCredentials(FCM_TOKEN_SERVICE);
      this.fcmToken = null;

      console.log('FCM token unregistered successfully');
    } catch (error) {
      console.error('Error unregistering FCM token:', error);
    }
  }

  async ensureTokenRegisteredForCurrentUser() {
    try {
      console.log('[MessagingService] Ensuring token is registered for current user...');

      // Check if we have permission
      const authStatus = await hasPermission(getMessaging());
      const enabled =
        authStatus === AuthorizationStatus.AUTHORIZED ||
        authStatus === AuthorizationStatus.PROVISIONAL;

      if (!enabled) {
        console.log('[MessagingService] No notification permission, skipping token registration');
        return false;
      }

      // Get device ID
      if (!this.deviceId) {
        this.deviceId = await this.getOrCreateDeviceId();
      }

      // Get current FCM token from Firebase
      const currentToken = await getToken(getMessaging());
      if (!currentToken) {
        console.log('[MessagingService] No FCM token available');
        return false;
      }

      // Register the token for the current user
      console.log('[MessagingService] Registering FCM token for current user...');
      await this.registerToken(currentToken);

      // Store the token locally
      this.fcmToken = currentToken;
      await Keychain.setInternetCredentials(
        FCM_TOKEN_SERVICE,
        'fcm_token',
        currentToken
      );

      console.log('[MessagingService] Token successfully registered for current user');
      return true;
    } catch (error) {
      console.error('[MessagingService] Error ensuring token registration:', error);
      return false;
    }
  }

  private setupMessageHandlers() {
    console.log(`[${this.instanceId}] Setting up message handlers`);

    // Always clean up previous handlers first
    this.cleanup();

    // Check if another instance already has handlers set up
    if (typeof window !== 'undefined' && (window as any).__activeMessagingInstance) {
      const activeInstance = (window as any).__activeMessagingInstance;
      if (activeInstance !== this.instanceId) {
        console.log(`[${this.instanceId}] Another instance (${activeInstance}) is already handling messages, skipping setup`);
        return;
      }
    }

    // Mark this instance as the active one
    if (typeof window !== 'undefined') {
      (window as any).__activeMessagingInstance = this.instanceId;
    }

    this.messageHandlersSetup = true;

    // Handle messages when app is in foreground
    const unsubscribeOnMessage = onMessage(getMessaging(), async remoteMessage => {
      const timestamp = new Date().toISOString();
      const messageId = remoteMessage.data?.message_id;
      const notificationId = remoteMessage.data?.notification_id;
      const firebaseMessageId = remoteMessage.messageId; // This is the unique ID from Firebase

      console.log(`[${timestamp}] [${this.instanceId}] Foreground message received:`, {
        messageId,
        notificationId,
        firebaseMessageId,
        title: remoteMessage.notification?.title,
        sentTime: remoteMessage.sentTime,
        data: remoteMessage.data
      });

      // CRITICAL: Use Firebase messageId for deduplication since it's always present
      const deduplicationKey = firebaseMessageId || notificationId || `${timestamp}_${remoteMessage.notification?.title}`;

      console.log(`[${timestamp}] [${this.instanceId}] Checking global dedup with key:`, deduplicationKey);

      if (notificationDedup.isDuplicate(deduplicationKey, notificationId)) {
        console.log(`[${timestamp}] [${this.instanceId}] Global dedup: Duplicate notification detected, skipping`);
        return;
      }

      // Still check local cache as backup
      if (messageId && this.displayedMessageIds.has(messageId)) {
        console.log(`[${timestamp}] Local dedup: Duplicate notification detected with message_id: ${messageId}, skipping`);
        return;
      }

      if (notificationId && this.displayedNotificationIds.has(notificationId)) {
        console.log(`[${timestamp}] Local dedup: Duplicate notification detected with notification_id: ${notificationId}, skipping`);
        return;
      }

      // Add to local cache as well
      if (messageId) {
        this.displayedMessageIds.add(messageId);
        setTimeout(() => this.displayedMessageIds.delete(messageId), 5 * 60 * 1000);
      }

      if (notificationId) {
        this.displayedNotificationIds.add(notificationId);
        setTimeout(() => this.displayedNotificationIds.delete(notificationId), 5 * 60 * 1000);
      }

      await this.displayNotification(remoteMessage);

      // Trigger notification count update
      this.triggerNotificationCountUpdate();
    });
    this.unsubscribeHandlers.push(unsubscribeOnMessage);

    // Handle notification opened from background state
    const unsubscribeOnNotificationOpened = onNotificationOpenedApp(getMessaging(), remoteMessage => {
      console.log('[MessagingService] ===== NOTIFICATION OPENED FROM BACKGROUND =====');
      console.log('[MessagingService] Remote message:', JSON.stringify(remoteMessage, null, 2));
      this.handleNotificationOpen(remoteMessage);
    });
    this.unsubscribeHandlers.push(unsubscribeOnNotificationOpened);

    // Check if app was opened from a notification (killed state)
    getInitialNotification(getMessaging())
      .then(remoteMessage => {
        if (remoteMessage) {
          console.log('App opened from notification (killed state):', remoteMessage);
          this.handleNotificationOpen(remoteMessage);
          return;
        }

        notifee.getInitialNotification().then(initialNotification => {
          if (initialNotification?.notification?.data && !isCalendarNudge(initialNotification.notification.id)) {
            console.log('[MessagingService] App opened from Notifee notification (killed state):', initialNotification.notification);
            this.handleNotificationData(initialNotification.notification.data);
          }
        });
      });

    // Handle token refresh
    const unsubscribeOnTokenRefresh = onTokenRefresh(getMessaging(), async token => {
      console.log('FCM token refreshed:', token);
      const safeToken = typeof token === 'string' ? token : String(token ?? '');
      logBreadcrumb(
        `onTokenRefresh | ${describeTypes({
          server: FCM_TOKEN_SERVICE,
          token: safeToken,
          rawTokenType: typeof token,
        })}`
      );
      try {
        await this.registerToken(safeToken);
        await Keychain.setInternetCredentials(
          String(FCM_TOKEN_SERVICE),
          'fcm_token',
          safeToken
        );
        this.fcmToken = safeToken;
      } catch (error) {
        recordCrashError(error);
      }
    });
    this.unsubscribeHandlers.push(unsubscribeOnTokenRefresh);

    // Handle Notifee events
    notifee.onForegroundEvent(({ type, detail }) => {
      console.log('[MessagingService] ===== NOTIFEE FOREGROUND EVENT =====');
      console.log('[MessagingService] Event type:', type);
      // Calendar nudges: their id and time come from the person's agenda.
      if (isCalendarNudge(detail.notification?.id)) {
        return;
      }
      console.log('[MessagingService] Event detail:', JSON.stringify(detail, null, 2));

      if (type === EventType.PRESS) {
        console.log('[MessagingService] Notifee notification pressed:', detail.notification);
        if (detail.notification?.data) {
          this.handleNotificationData(detail.notification.data);
        }
      }
    });
  }

  private async displayNotification(remoteMessage: any) {
    const timestamp = new Date().toISOString();
    const messageId = remoteMessage.data?.message_id;
    const notificationId = remoteMessage.data?.notification_id || messageId || `notif_${Date.now()}`;

    console.log(`[${timestamp}] displayNotification called with:`, {
      notificationId,
      messageId,
      title: remoteMessage.notification?.title
    });

    // For Android, ensure channel exists
    if (Platform.OS === 'android') {
      await notifee.createChannel({
        id: 'default',
        name: 'Default Channel',
        importance: AndroidImportance.HIGH,
      });
      await createCommunityChannel();
    }

    // Construct platform-specific config to avoid native type errors. Coerce
    // every string-typed field — some Android builds raise ReadableNativeMap→
    // String during bridge arg extraction if any of these is unexpectedly an
    // object.
    const safeId = typeof notificationId === 'string' ? notificationId : String(notificationId);
    const safeTitle = String(remoteMessage.notification?.title || 'Confío');
    const safeBody = String(remoteMessage.notification?.body || '');
    const notificationConfig: any = {
      id: safeId,
      title: safeTitle,
      body: safeBody,
      data: remoteMessage.data || {}, // Ensure data is an object
    };

    logBreadcrumb(
      `displayNotification | ${describeTypes({
        id: safeId,
        title: safeTitle,
        body: safeBody,
        hasData: remoteMessage.data != null,
      })}`
    );

    if (Platform.OS === 'android') {
      notificationConfig.android = {
        channelId: androidChannelFor(remoteMessage.data),
        smallIcon: 'ic_stat_ic_notification',
        // largeIcon: 'ic_launcher', // Temporarily remove to rule out resource issues
        color: '#8b5cf6',
        pressAction: {
          id: 'default',
          launchActivity: 'default',
        },
        groupId: 'confio_notifications',
        groupSummary: false,
        tag: safeId,
      };
    } else {
      notificationConfig.ios = {
        foregroundPresentationOptions: {
          badge: true,
          sound: true,
          banner: true,
          list: true,
        },
        categoryId: 'default',
      };
    }

    try {
      // Display the notification
      await notifee.displayNotification(notificationConfig);
      console.log(`[${timestamp}] Notification displayed successfully with ID: ${notificationId}`);
    } catch (error) {
      console.error(`[${timestamp}] Error displaying notification:`, error);
      recordCrashError(error);
    }
  }

  private async createNotificationChannel() {
    // Create default notification channel for Android
    await notifee.createChannel({
      id: 'default',
      name: 'Confío Notifications',
      importance: AndroidImportance.HIGH,
      sound: 'default',
      vibration: true,
      lights: true,
      lightColor: '#72D9BC',  // Notification mint color for LED
    });
    await createCommunityChannel();
  }

  private handleNotificationOpen(remoteMessage: any) {
    console.log('Notification opened:', remoteMessage);
    const data = remoteMessage.data;
    if (data) {
      console.log('Notification data:', data);
      this.handleNotificationData(data);
    } else {
      console.log('No data in notification');
    }
  }

  private async handleNotificationData(data: any, skipAccountCheck: boolean = false) {
    console.log('[MessagingService] handleNotificationData called with:', data, { skipAccountCheck });

    logBreadcrumb(
      `handleNotificationData | ${describeTypes({
        action_url: data?.action_url,
        notification_type: data?.notification_type,
        related_type: data?.related_type,
        related_id: data?.related_id,
      })}`
    );

    if (!skipAccountCheck && !this.canNavigateIntoMain()) {
      console.log('[MessagingService] Deferring notification until Main navigator is available');
      this.pendingNotificationData = data;
      return;
    }

    // LEGACY FORMAT DETECTION:
    // Handle old push notifications that may have been sent with the previous screen name.
    // Some notifications in the system might still reference 'P2PTradeDetail' which no longer exists.
    // We convert these to the proper action_url format that will navigate to ActiveTrade.
    // This ensures users with old notifications can still open them without errors.
    if (data.name === 'P2PTradeDetail' && data.params?.tradeId) {
      console.log('[MessagingService] Handling legacy P2PTradeDetail navigation');
      // Convert to new format
      data.action_url = `confio://p2p/trade/${data.params.tradeId}`;
      delete data.name;
      delete data.params;
    }

    // Extract account context from notification data
    const accountContext = data.account_context;
    const businessId = data.business_id;
    const accountType = data.account_type;
    const accountIndex = data.account_index;

    console.log('[MessagingService] Account context from notification:', {
      accountContext,
      businessId,
      accountType,
      accountIndex
    });

    // For foreground notifications, also defer account switching
    // to avoid conflicts with UI state
    // A Cuenta inteligente notification is checked even without an
    // account_context: from a business context it must switch first.
    if ((accountContext || smartNotificationRoute(data)) && !skipAccountCheck) {
      try {
        // Import AuthService to check current context
        const { AuthService } = await import('./authService');
        const { PushNotificationService } = await import('./pushNotificationService');
        const authService = new AuthService();

        // Get current active account context
        const currentContext = await authService.getActiveAccountContext();
        console.log('[MessagingService] Current active account context:', {
          type: currentContext?.type,
          index: currentContext?.index,
          businessId: currentContext?.businessId
        });

        // Check if we need to switch
        let needSwitch = false;
        let targetAccountId = '';
        const smartSwitch = smartNotificationSwitchTarget(data, currentContext);

        if (smartSwitch) {
          // A Cuenta inteligente screen from a business context: personal_0
          // (or the inherited smart_N) first, then the screen.
          needSwitch = true;
          targetAccountId = smartSwitch;
        } else if (accountContext === 'business' && businessId) {
          // Check if current account is the correct business account
          needSwitch = currentContext?.type !== 'business' ||
            currentContext?.businessId !== businessId;

          if (needSwitch) {
            // Business account ID format: business_{businessId}_0
            targetAccountId = `business_${businessId}_0`;
            console.log('[MessagingService] Need to switch to business account:', targetAccountId);
          }
        } else if (accountContext === 'personal') {
          // Check if current account is a personal account (a Cuenta
          // inteligente notification opens from the smart context too).
          needSwitch = currentContext?.type !== 'personal'
            && !(currentContext?.type === 'smart' && smartNotificationRoute(data));

          if (needSwitch) {
            // Personal account ID format: personal_{index}
            const index = accountIndex || '0';
            targetAccountId = `personal_${index}`;
            console.log('[MessagingService] Need to switch to personal account:', targetAccountId);
          }
        }

        // Store the account switch for HomeScreen to handle
        if (needSwitch && targetAccountId) {
          console.log('[MessagingService] Storing pending account switch for HomeScreen:', {
            targetAccountId,
            needSwitch
          });
          PushNotificationService.pendingAccountSwitchGlobal = targetAccountId;

          // Store the navigation to execute after account switch
          PushNotificationService.pendingNavigationAfterSwitch = () => {
            console.log('[MessagingService] Executing deferred navigation after account switch');
            // Re-process the notification data for navigation, skipping account check
            this.handleNotificationData(data, true);
          };

          // Navigate to HomeScreen first to trigger account switch
          console.log('[MessagingService] Navigating to HomeScreen for account switch');
          if (navigationRef.current && navigationRef.current.isReady()) {
            navigationRef.current.navigate('Main' as never, {
              screen: 'BottomTabs',
              params: {
                screen: 'Home'
              }
            } as never);
          }

          // Don't continue with normal navigation
          return;
        }
      } catch (error) {
        console.error('[MessagingService] Error checking account context:', error);
        // Continue with navigation even if account check fails
      }
    }

    // The person's WhatsApp (linked, unlinked, important messages, link again): its screen, on Inicio.
    if (routeWhatsAppNotification(data, () => {
      if (navigationRef.current && navigationRef.current.isReady()) {
        (navigationRef.current as any).navigate('Main', { screen: 'BottomTabs', params: { screen: 'Home' } });
      }
    })) {
      return;
    }

    // A purchase the assistant is making: its card is in the conversation, on Inicio (the
    // account switch above already put the person on the purchase's personal account).
    if (agentTaskNotificationRoute(data)) {
      if (navigationRef.current && navigationRef.current.isReady()) {
        (navigationRef.current as any).navigate('Main', { screen: 'BottomTabs', params: { screen: 'Home' } });
      }
      return;
    }

    // Cuenta inteligente: the server names the screen in the data.
    const smartTarget = smartNotificationRoute(data);
    if (smartTarget) {
      if (navigationRef.current && navigationRef.current.isReady()) {
        (navigationRef.current as any).navigate('Main', {
          screen: smartTarget.screen,
          params: smartTarget.params,
        });
      }
      return;
    }

    // Navigate based on notification data
    const { action_url, notification_type, related_type, related_id } = data;

    // Extract transaction data from data_ prefixed fields. Shared with
    // pushNotificationService: this path used to copy the values raw, so a
    // server-sent false arrived as the truthy string "False" and every boolean
    // flag meant the opposite here than it did there.
    const transactionData: any = extractFcmTransactionData(data);

    // Also include the notification_type in transaction data for type detection
    if (notification_type) {
      transactionData.notification_type = notification_type;
    }
    if (
      notification_type === 'RAMP_PENDING' ||
      notification_type === 'RAMP_COMPLETED' ||
      notification_type === 'RAMP_FAILED'
    ) {
      Object.assign(
        transactionData,
        normalizeRampNotificationPayload(transactionData, notification_type, transactionData.internal_id || transactionData.internalId || transactionData.id),
      );
    }

    console.log('[MessagingService] Extracted transaction data:', transactionData);
    console.log('[MessagingService] Navigation params:', { action_url, notification_type, related_type, related_id });

    // Auto-initiate P2P escrow for SELLER on trade start (server-sponsored)
    try {
      if (notification_type === 'P2P_TRADE_STARTED' && transactionData.trade_id) {
        const tradeType = (transactionData.trade_type || '').toLowerCase();
        const tokenType = String(transactionData.token_type || transactionData.token || 'CUSD');
        const amountNum = parseFloat(String(transactionData.amount || transactionData.crypto_amount || '0'));
        // Only the seller should deposit escrow
        if (tradeType === 'sell' && amountNum > 0) {
          const { p2pSponsoredService } = await import('./p2pSponsoredService');
          // Fire-and-forget; UI will still navigate as normal
          p2pSponsoredService.createEscrowIfSeller(String(transactionData.trade_id), amountNum, tokenType)
            .then(res => {
              if (!res.success) {
                console.warn('[MessagingService] P2P escrow auto-create failed:', res.error);
              } else {
                console.log('[MessagingService] P2P escrow auto-created txid:', res.txid);
              }
            })
            .catch(e => console.warn('[MessagingService] P2P escrow auto-create error:', e));
        }
      }
    } catch (e) {
      console.warn('[MessagingService] P2P escrow auto-create guard error:', e);
    }

    // Ensure navigation is ready before attempting to navigate
    const attemptNavigation = () => {
      if (!this.canNavigateIntoMain()) {
        console.log('Navigation not ready, retrying in 100ms...');
        setTimeout(attemptNavigation, 100);
        return;
      }

      // Inviting: commission notices open their history (old ones carry
      // confio://achievements); old referral notices open Invitar.
      const inviteTarget = inviteRouteForNotificationType(notification_type);
      if (inviteTarget) {
        this.navigateInsideMain(inviteTarget);
        return;
      }

      if (action_url) {
        const local = localTransferRoute(action_url);
        if (local) {
          this.navigateInsideMain(local.screen, local.params);
          return;
        }
        // Parse deep link and navigate
        this.navigateToDeepLink(action_url, transactionData);
      } else if (related_type && related_id) {
        // Navigate based on related object
        this.navigateToRelatedObject(related_type, related_id, transactionData);
      } else if (notification_type) {
        // Navigate to notifications screen using nested navigation
        navigationRef.current?.navigate('Main' as never, {
          screen: 'Notifications'
        } as never);
      }
    };

    attemptNavigation();
  }

  private navigateToDeepLink(url: string, transactionData?: any) {
    console.log('[MessagingService] navigateToDeepLink called with:', { url, transactionData });

    logBreadcrumb(
      `navigateToDeepLink | ${describeTypes({ url, hasTxData: transactionData != null })}`
    );

    // Defensive: if `url` arrived as a non-string from a malformed FCM payload,
    // coerce so downstream string ops (split, replace) don't blow up.
    if (typeof url !== 'string') {
      logBreadcrumb(`navigateToDeepLink: non-string url, coercing (was ${typeof url})`);
      url = String(url ?? '');
    }

    // Inviting has one place, Invitar: confio://invite, the retired
    // confio://achievements and confio://referrals/…; confio://commissions
    // opens the commission history.
    const inviteTarget = inviteRouteForUrl(url);
    if (inviteTarget) {
      this.navigateInsideMain(inviteTarget);
      return;
    }

    // Parse deep link format: confio://screen/params OR /screen/params
    let path = url;

    // Handle confio:// prefix if present
    const confioMatch = url.match(/confio:\/\/(.+)/);
    if (confioMatch) {
      path = confioMatch[1];
    } else if (url.startsWith('/')) {
      // Handle URLs that start with / (like /transaction/123)
      path = url.substring(1); // Remove leading slash
    }

    const parts = path.split('/');
    console.log('[MessagingService] Parsed path parts:', parts);

    if (parts[0] === 'app' && parts[1] === 'deeplink' && parts[2]) {
      const deeplinkPayload = decodeURIComponent(parts.slice(2).join('/'));
      const [screen, ...params] = deeplinkPayload.split('|');
      const rawParam = params.join('|');

      console.log('[MessagingService] Handling app/deeplink payload:', {
        deeplinkPayload,
        screen,
        rawParam,
      });

      const retired = inviteRouteForScreen(screen);
      if (retired) {
        this.navigateInsideMain(retired);
        return;
      }

      switch (screen) {
        case 'DiscoverPostDetail':
          this.navigateInsideMain('DiscoverPostDetail', {
            contentItemId: Number(rawParam),
          });
          return;
        case 'FuturesPosition':
          // Futuros notices: only ever about the member's own position. A
          // binary without the DEX surfaces has nowhere to go: open Home.
          if (!DEX_TRADING_UI_ENABLED) return;
          this.navigateInsideMain('FuturesPosition', { positionId: rawParam });
          return;
        case 'ActiveTrade':
          this.navigateInsideMain('ActiveTrade', {
            trade: {
              id: rawParam,
            },
            allowAccountSwitch: true,
          });
          return;
        default:
          this.navigateInsideMain(screen, rawParam ? { params: rawParam } : undefined);
          return;
      }
    }

    if (parts.length > 0) {
      const pendingAutoSwap =
        transactionData?.pending_auto_swap === true ||
        transactionData?.pending_auto_swap === 'true' ||
        transactionData?.data_pending_auto_swap === true ||
        transactionData?.data_pending_auto_swap === 'true';

      if (pendingAutoSwap) {
        navigationRef.current?.navigate('Main' as never, {
          screen: 'BottomTabs',
          params: {
            screen: 'Home'
          }
        } as never);
        return;
      }

      switch (parts[0]) {
        case 'memberships':
          this.navigateInsideMain('Memberships', {
            obligationId: typeof transactionData?.obligation === 'string' ? transactionData.obligation : undefined,
          });
          break;
        case 'verification':
          // Navigate to Verification explanation screen
          navigationRef.current?.navigate('Main' as never, {
            screen: 'Verification'
          } as never);
          break;
        case 'transaction':
          if (parts[1]) {
            // Navigate with transaction data if available, otherwise minimal data
            const navData = transactionData && Object.keys(transactionData).length > 0
              ? transactionData
              : { id: parts[1] };

            // Determine transaction type
            let transactionType = transactionData?.transaction_type || 'send';

            // Check if this is a payment transaction based on notification data
            const notificationType = transactionData?.notification_type;
            if (notificationType === 'PAYMENT_SENT' || notificationType === 'PAYMENT_RECEIVED') {
              transactionType = 'payment';
            }

            // Check if this is a USDC transaction
            if (notificationType === 'USDC_DEPOSIT_COMPLETED') {
              transactionType = 'deposit';
            } else if (notificationType === 'USDC_WITHDRAWAL_COMPLETED') {
              transactionType = 'withdrawal';
            } else if (notificationType === 'CONVERSION_COMPLETED') {
              transactionType = 'conversion';
            } else if (notificationType === 'RAMP_PENDING' || notificationType === 'RAMP_COMPLETED' || notificationType === 'RAMP_FAILED') {
              transactionType = 'ramp';
              Object.assign(navData, normalizeRampNotificationPayload(navData, notificationType, parts[1]));
            }

            console.log('[MessagingService] Navigating to TransactionDetail:', {
              transactionType,
              navData,
              notificationType
            });

            // Use nested navigation for TransactionDetail
            navigationRef.current?.navigate('Main' as never, {
              screen: 'TransactionDetail',
              params: transactionDetailRoute({
                transactionType,
                transactionData: navData
              })
            } as never);
          }
          break;
        case 'p2p':
          if (parts[1] === 'trade' && parts[2]) {
            navigationRef.current?.navigate('Main' as never, {
              screen: 'ActiveTrade',
              params: {
                trade: {
                  id: parts[2]
                },
                // Allow TradeChatScreen to auto-switch context only for push-origin navigation
                allowAccountSwitch: true
              }
            } as never);
          } else if (parts[1] === 'offer' && parts[2]) {
            // Exchange is not exposed in the app shell; fall back to Discover.
            navigationRef.current?.navigate('Main' as never, {
              screen: 'Discover',
            } as never);
          }
          break;
        case 'business':
          if (parts[1]) {
            // Navigate to Business tab for business-related notifications
            navigationRef.current?.navigate('Main' as never, {
              screen: 'BottomTabs',
              params: {
                screen: 'Business'
              }
            } as never);
          }
          break;
        case 'messages':
          this.navigateInsideMain('HomeMessages', {
            initialChannelId: parts[1] === 'confio-news' ? 'confio' : parts[1]
          });
          break;
        case 'community':
          if (parts[1] === 'my-posts') {
            this.navigateInsideMain('MyCommunityPosts');
          } else if (parts[1] === 'chat' && parts[2]) {
            // COMMUNITY_DIRECT_MESSAGE: confio://community/chat/{conversationId}
            this.navigateInsideMain('DirectChat', { conversationId: String(parts[2]) });
          } else if (parts[1] === 'team-invite' && parts[2]) {
            // COMMUNITY_TEAM_INVITE: confio://community/team-invite/{token}
            this.navigateInsideMain('TeamJoinInvite', { token: String(parts[2]) });
          } else if (parts[1] === 'messages') {
            this.navigateInsideMain('DirectInbox');
          } else if (parts[1] === 'member' && parts[2]) {
            // COMMUNITY_NEW_FOLLOWER: confio://community/member/{userId}
            this.navigateInsideMain('CommunityMemberProfile', { userId: String(parts[2]) });
          } else if (transactionData?.member_id) {
            this.navigateInsideMain('CommunityMemberProfile', { userId: String(transactionData.member_id) });
          } else {
            this.navigateInsideMain('Discover');
          }
          break;
        case 'comprar':
          // MARKETPLACE_ORDER_UPDATED: confio://comprar/order/{publicId}
          if (parts[1] === 'order' && parts[2]) {
            this.navigateInsideMain('MarketOrder', { orderId: String(parts[2]) });
          } else {
            this.navigateInsideMain('BottomTabs', { screen: 'Comprar' });
          }
          break;
        case 'discover':
          if (parts[1] === 'post' && parts[2]) {
            this.navigateInsideMain('DiscoverPostDetail', {
              contentItemId: Number(parts[2]),
            });
          } else {
            this.navigateInsideMain('Discover');
          }
          break;
        case 'settings':
          if (parts[1] === 'security') {
            // Navigate to Settings tab
            navigationRef.current?.navigate('Main' as never, {
              screen: 'BottomTabs',
              params: {
                screen: 'Settings'
              }
            } as never);
          }
          break;
        default:
          navigationRef.current?.navigate('Main' as never, {
            screen: 'Notifications'
          } as never);
      }
    }
  }

  private navigateToRelatedObject(type: string, id: string, transactionData?: any) {
    console.log('[MessagingService] navigateToRelatedObject called with:', { type, id, transactionData });

    // Handle legacy P2PTradeDetail navigation (for old notifications)
    if (type === 'P2PTradeDetail') {
      console.log('[MessagingService] Redirecting legacy P2PTradeDetail to ActiveTrade');
      type = 'P2PTrade';
    }

    switch (type) {
      case 'SendTransaction':
      case 'PaymentTransaction':
      case 'payment':
        // Navigate with transaction data if available, otherwise minimal data
        const navData = transactionData && Object.keys(transactionData).length > 0
          ? { ...transactionData, id }
          : { id };

        // Determine transaction type
        let transactionType = transactionData?.transaction_type || 'send';
        const notifType = transactionData?.notification_type;
        // Force receiver perspective for invitation received
        // External BSC deposits are represented by a SendTransaction receipt.
        // Treat them as received sends so TransactionDetail re-fetches the
        // persisted conversion snapshot (including its historical fee), rather
        // than trusting the pre-conversion push payload's `deposit` hint.
        if (notifType === 'INVITE_RECEIVED' || notifType === 'SEND_RECEIVED' || notifType === 'SEND_FROM_EXTERNAL') {
          transactionType = 'received';
          navData.transaction_type = 'received';
          navData.type = 'received';
        }
        if (type === 'PaymentTransaction' || type === 'payment') {
          transactionType = 'payment';
        }
        if (notifType === 'RAMP_PENDING' || notifType === 'RAMP_COMPLETED' || notifType === 'RAMP_FAILED') {
          transactionType = 'ramp';
          Object.assign(navData, normalizeRampNotificationPayload(navData, notifType, id));
        }

        navigationRef.current?.navigate('Main' as never, {
          screen: 'TransactionDetail',
          params: transactionDetailRoute({
            transactionType,
            transactionData: navData
          })
        } as never);
        break;
      case 'P2PTrade':
        navigationRef.current?.navigate('Main' as never, {
          screen: 'ActiveTrade',
          params: {
            trade: {
              id: id
            }
          }
        } as never);
        break;
      case 'P2POffer':
        // Exchange is not exposed in the app shell; fall back to Discover.
        navigationRef.current?.navigate('Main' as never, {
          screen: 'Discover',
        } as never);
        break;
      case 'Business':
        // Navigate to Business tab
        navigationRef.current?.navigate('Main' as never, {
          screen: 'BottomTabs',
          params: {
            screen: 'Business'
          }
        } as never);
        break;
      default:
        navigationRef.current?.navigate('Main' as never, {
          screen: 'Notifications'
        } as never);
    }
  }

  // Check if notifications are enabled
  async areNotificationsEnabled(): Promise<boolean> {
    const authStatus = await hasPermission(getMessaging());
    return authStatus === AuthorizationStatus.AUTHORIZED ||
      authStatus === AuthorizationStatus.PROVISIONAL;
  }

  // Request notification permissions
  async requestPermissions(): Promise<boolean> {
    try {
      const authStatus = await requestPermission(getMessaging());
      const enabled =
        authStatus === AuthorizationStatus.AUTHORIZED ||
        authStatus === AuthorizationStatus.PROVISIONAL;

      if (enabled) {
        // Re-initialize to register token
        await this.initialize();
      }

      return enabled;
    } catch (error) {
      console.error('Error requesting permissions:', error);
      return false;
    }
  }

  // Clean up handlers to prevent duplicates
  private triggerNotificationCountUpdate() {
    try {
      console.log('[MessagingService] Triggering notification count update...');

      // Use Apollo Client to refetch the notification count
      apolloClient.refetchQueries({
        include: ['GetUnreadNotificationCount'],
      }).then(() => {
        console.log('[MessagingService] Notification count refetch triggered');
      }).catch(error => {
        console.error('[MessagingService] Error refetching notification count:', error);
      });
    } catch (error) {
      console.error('[MessagingService] Error triggering notification count update:', error);
    }
  }

  private cleanup() {
    console.log(`[${this.instanceId}] Cleaning up messaging handlers`);

    // Clear active instance marker if it's this instance
    if (typeof window !== 'undefined' && (window as any).__activeMessagingInstance === this.instanceId) {
      (window as any).__activeMessagingInstance = null;
    }

    this.unsubscribeHandlers.forEach(unsubscribe => {
      try {
        unsubscribe();
      } catch (error) {
        console.error('Error unsubscribing handler:', error);
      }
    });
    this.unsubscribeHandlers = [];
    this.messageHandlersSetup = false;
  }
}

export default MessagingService.getInstance();
