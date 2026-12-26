import React, { useRef, useEffect, useState } from 'react';
import { ApolloProvider } from '@apollo/client';
import { NavigationContainer, NavigationContainerRef } from '@react-navigation/native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { AppState, Keyboard, StatusBar, StyleSheet, View, ActivityIndicator, TouchableOpacity } from 'react-native';
import { Text } from './components/common/AppText';
import { getAnalytics, logScreenView } from '@react-native-firebase/analytics';
import { colors } from './config/theme';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import apolloClient from './apollo/client';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { useEmergencyExitOpen } from './hooks/useEmergencyExitOpen';
import { EmergencyRecoveryScreen, emergencyRecoveryOptions } from './screens/EmergencyRecoveryScreen';
import { HeaderProvider } from './contexts/HeaderContext';
import { ScanProvider } from './contexts/ScanContext';
import { AccountProvider } from './contexts/AccountContext';
import { CountryProvider } from './contexts/CountryContext';
import { AuthNavigator } from './navigation/AuthNavigator';
import { MainNavigator } from './navigation/MainNavigator';
import { RootStackParamList } from './types/navigation';
import { initializeApp } from './services/appInitializer';
import messagingService from './services/messagingService';
import { pushNotificationService } from './services/pushNotificationService';
import { navigationRef } from './navigation/RootNavigation';
import { initializeNotifee } from './services/notifeeConfig';
import linking from './navigation/linking'; // Import linking config
import { deepLinkHandler } from './utils/deepLinkHandler';
import { PushNotificationProvider } from './hooks/usePushNotificationContext';
import { FaceCheckProvider } from './components/FaceCheckProvider';
import { FioArrival } from './assistant/FioArrival';
import { cancelFioLaunch } from './assistant/fioLaunchGate';
import { BrandSplash } from './components/BrandSplash';
import { AppLockScreen } from './components/AppLockScreen';
import { setAppLocked } from './setup/appLockGuard';
import { biometricAuthService } from './services/biometricAuthService';
import { logBreadcrumb } from './services/crashLog';
import { NumberLocaleProvider } from './contexts/NumberLocaleProvider';
import { AppUpdatePrompt } from './components/AppUpdatePrompt';
// Dev: attach derivation verifier helper
if (__DEV__) {
  import('./dev/derivationVerifier').catch(() => { });
}

// Native screens are enabled in bootstrap.ts for better performance

// Initialize app services immediately
console.log('[PERF] App.tsx loaded, initializing app services');
initializeApp();

// Initialize Notifee
initializeNotifee().catch(error => {
  console.error('Failed to initialize Notifee:', error);
});

const Stack = createNativeStackNavigator<RootStackParamList>();

const Navigation: React.FC<{ splash: boolean }> = ({ splash }) => {
  const [recoveryOnly, setRecoveryOnly] = React.useState(false);
  const { isAuthenticated, isLoading, isLocked, unlockApp, signOut } = useAuth();
  console.log('Navigation render:', { isAuthenticated, isLoading });

  // Main can stay mounted under the lock: nothing beneath it stays reachable.
  const lockVisible = isLocked && !recoveryOnly;
  React.useLayoutEffect(() => {
    setAppLocked(lockVisible, { dropHeldAlerts: !isAuthenticated || recoveryOnly });
    if (lockVisible) Keyboard.dismiss();
  }, [lockVisible]);

  useEffect(() => {
    if (isAuthenticated) {
      // Initialize messaging service when user is authenticated
      // Force server registration to repair any missing/stale user-token row.
      console.log('[App] User authenticated, initializing messaging service...');
      messagingService.initialize(true).catch(error => {
        console.error('Failed to initialize messaging service:', error);
      });

      // Initialize push notification service
      console.log('[App] Initializing push notification service...');
      pushNotificationService.initialize().catch(error => {
        console.error('Failed to initialize push notification service:', error);
      });
    }
  }, [isAuthenticated]);

  console.log('Rendering navigation stack, isAuthenticated:', isAuthenticated, 'isLoading:', isLoading);

  return (
    <View style={{ flex: 1 }} onTouchStart={!splash && !isLoading && !lockVisible ? cancelFioLaunch : undefined}>
      <View
        style={{ flex: 1 }}
        accessibilityElementsHidden={lockVisible}
        importantForAccessibility={lockVisible ? 'no-hide-descendants' : 'auto'}
      >
      {/* Always mount the navigator to avoid tree swap on Android */}
      <Stack.Navigator
        screenOptions={{
          headerShown: false,
          animation: 'none'
        }}
      >
        {recoveryOnly ? (
          <Stack.Screen name="EmergencyRecovery" options={emergencyRecoveryOptions}>
            {() => <EmergencyRecoveryScreen onClose={() => setRecoveryOnly(false)} />}
          </Stack.Screen>
        ) : !isAuthenticated ? (
          <Stack.Screen name="Auth" component={AuthNavigator} />
        ) : (
          <Stack.Screen name="Main" component={MainNavigator} />
        )}
      </Stack.Navigator>
      </View>
      {!splash && isAuthenticated && !isLoading && !lockVisible && !recoveryOnly && <FioArrival />}
      {/* Loading overlay — covers navigator while auth resolves, then disappears */}
      {isLoading && !recoveryOnly && <LoadingOverlay onEmergencyExit={() => setRecoveryOnly(true)} />}
      <AppLockScreen visible={lockVisible} onUnlock={unlockApp} onSignOut={signOut}
        onEmergencyExit={() => setRecoveryOnly(true)} />
    </View>
  );
};

// When Confío has stopped operating, loading may never finish (servers gone),
// so the emergency exit must be reachable from here — but ONLY then: the
// button appears only while the on-chain heartbeat says the exit is open
// (useEmergencyExitOpen). A normal start or biometric unlock shows only the
// spinner. Even when open, the button waits until loading is slow;
// time spent on the phone's unlock prompt is the user's, not a slow start,
// so the clock starts over when a prompt closes. A prompt that never
// settles (some Android builds, an activity recreated mid-prompt) must not
// hide the exit for good: past EMERGENCY_EXIT_CAP_MS it shows regardless.
const EMERGENCY_EXIT_AFTER_MS = 8000;
const EMERGENCY_EXIT_CAP_MS = 45000;

const LoadingOverlay: React.FC<{ onEmergencyExit: () => void }> = ({ onEmergencyExit }) => {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const restart = () => {
      if (timer) clearTimeout(timer);
      timer = undefined;
      setSlow(false);
      if (!biometricAuthService.isPromptOpen()) {
        timer = setTimeout(() => setSlow(true), EMERGENCY_EXIT_AFTER_MS);
      }
    };
    let capped = false;
    const cap = setTimeout(() => {
      capped = true;
      setSlow(true);
    }, EMERGENCY_EXIT_CAP_MS);
    restart();
    const unsubscribe = biometricAuthService.onPromptChange(() => {
      if (!capped) restart();
    });
    return () => {
      unsubscribe();
      clearTimeout(cap);
      if (timer) clearTimeout(timer);
    };
  }, []);
  const exitOpen = useEmergencyExitOpen(slow);
  return (
    <View style={loadingStyles.overlay}>
      <ActivityIndicator size="large" color={colors.primaryDark} />
      {slow && exitOpen && (
        <TouchableOpacity onPress={onEmergencyExit} accessibilityRole="button" style={loadingStyles.exitButton}>
          <Text style={loadingStyles.exitText}>Salida de emergencia</Text>
        </TouchableOpacity>
      )}
    </View>
  );
};

const loadingStyles = StyleSheet.create({
  overlay: {
    ...StyleSheet.absoluteFillObject,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#fff',
    zIndex: 10,
  },
  exitButton: { marginTop: 32, paddingVertical: 12, paddingHorizontal: 20 },
  exitText: { color: colors.textSecondary, fontSize: 15, fontWeight: '500' },
});

const AppContent: React.FC = () => {
  const previousScreenRef = useRef<string | undefined>(undefined);
  // Stage two of the splash: native static splash → this JS brand motion.
  // Mounts once per cold start; unmounts itself when the choreography ends.
  const [splash, setSplash] = useState(true);
  useEffect(() => {
    if (!splash) return;
    const sub = AppState.addEventListener('change', state => {
      if (state === 'background') cancelFioLaunch();
    });
    return () => sub.remove();
  }, [splash]);

  useEffect(() => {
    console.log('[App] Bootstrapping messaging handlers before auth');
    messagingService.initialize(false, false).catch(error => {
      console.error('Failed to bootstrap messaging handlers:', error);
    });
    deepLinkHandler.init().catch(error => {
      console.error('[App] Failed to initialize deep link attribution:', error);
    });
  }, []);

  return (
    <SafeAreaProvider>
      {/* Global default status bar; individual screens can override */}
      <StatusBar barStyle="dark-content" backgroundColor="#FFFFFF" translucent={false} />
      {/* Apply bottom safe area globally; leave top to headers/screens */}
      <SafeAreaView style={{ flex: 1, backgroundColor: colors.neutralDark }} edges={['bottom']}>
        <NavigationContainer
          ref={navigationRef}
          linking={linking as any}
          onReady={() => {
            console.log('[App] NavigationContainer ready, wiring deep link handler');
            // Cold-start ban check: a banned user's flag survives restarts
            // (every request they make keeps 403ing), so route them to the
            // announcement screen instead of a wall of failing queries.
            import('./services/emergencyExit/banSignal').then(async ({ isBanSignaled }) => {
              const { emergencyStore } = await import('./services/emergencyExit/store');
              if (await isBanSignaled(emergencyStore)) {
                const { navigate } = await import('./navigation/RootNavigation');
                navigate('BlockedAccount');
              }
            }).catch(() => {});
            deepLinkHandler.setNavigation(navigationRef as NavigationContainerRef<any>);
            deepLinkHandler.checkDeferredLinks().catch(error => {
              console.error('[App] Failed to process deferred deep link on navigation ready:', error);
            });
            const initialRoute = navigationRef.current?.getCurrentRoute();
            if (initialRoute?.name) {
              previousScreenRef.current = initialRoute.name;
              logBreadcrumb(`screen_view | ${initialRoute.name}`);
              logScreenView(getAnalytics(), {
                  screen_name: initialRoute.name,
                  screen_class: initialRoute.name,
                })
                .catch(() => {});
            }
          }}
          onStateChange={() => {
            const route = navigationRef.current?.getCurrentRoute();
            const name = route?.name;
            if (name && name !== previousScreenRef.current) {
              previousScreenRef.current = name;
              logBreadcrumb(`screen_view | ${name}`);
              logScreenView(getAnalytics(), { screen_name: name, screen_class: name })
                .catch(() => {});
            }
          }}
        >
          <AuthProvider
            navigationRef={navigationRef as any}
          >
            <AccountProvider>
              <CountryProvider>
                <NumberLocaleProvider>
                <HeaderProvider>
                  <ScanProvider>
                    <PushNotificationProvider>
                      <FaceCheckProvider>
                        <View style={{ flex: 1 }}>
                          <View style={{ flex: 1 }}>
                            <Navigation splash={splash} />
                          </View>
                        </View>
                      </FaceCheckProvider>
                    </PushNotificationProvider>
                  </ScanProvider>
                </HeaderProvider>
                </NumberLocaleProvider>
              </CountryProvider>
            </AccountProvider>
          </AuthProvider>
        </NavigationContainer>
      </SafeAreaView>
      {splash && <BrandSplash onDone={() => setSplash(false)} />}
      {/* After the splash, so the update prompt is the first thing seen, not hidden behind it. */}
      {!splash && <AppUpdatePrompt />}
    </SafeAreaProvider>
  );
};

const App: React.FC = () => {
  if (!apolloClient) {
    console.error('Apollo client is undefined');
    return null;
  }

  return (
    <ApolloProvider client={apolloClient}>
      <AppContent />
    </ApolloProvider>
  );
};

export default App; 
