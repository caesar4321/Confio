// bootstrap.ts - Ensures polyfills are loaded before any other imports
import './src/setup/polyfills';   // URL, crypto, slice, Buffer - MUST be first
import './src/setup/silenceLogs'; // Silence noisy logs early in app boot
import './src/setup/appLockGuard'; // No Modal or Alert stays above the app lock
import './src/setup/translationLayer'; // pt-BR: Spanish copy translated where it is drawn (after appLockGuard)
import './src/setup/sessionObserver'; // Session held in memory; keystore writes observed

// Apollo Client setup and error messages (after polyfills)
import { loadErrorMessages, loadDevMessages } from "@apollo/client/dev";
import { Buffer } from 'buffer';

// @ts-ignore
if (__DEV__) {
  // Adds messages only in a dev environment
  loadDevMessages();
  loadErrorMessages();
}

// Apollo is provided inside App.tsx using the project-authenticated client

// Import React Native components
import { AppRegistry, Platform, UIManager } from 'react-native';
import { name as appName } from './app.json';
import { reportEntropySourceAtBoot } from './src/setup/entropyGuard';

// Report whether the native CSPRNG is callable. ES imports are hoisted, so
// this runs after App's module graph evaluates — it is a diagnostic, not a
// barrier. The barrier is secureRandomBytes() at each generation site.
reportEntropySourceAtBoot();

// Ensure Buffer is available globally before anything else
global.Buffer = Buffer;

try {
  (global as any).__confioNativeStringArgCoercion = (
    moduleName: string,
    methodName: string,
    argIndex: number,
    keys: string,
  ) => {
    try {
      // Breadcrumb for the RN bridge guard. If this crash ever reappears, this
      // tells us which native String arg received an object before coercion.
      const crashlytics = require('@react-native-firebase/crashlytics').default;
      crashlytics().log(
        `NativeStringArg.coerce | ${moduleName}.${methodName}[${argIndex}] keys=${keys || 'none'}`,
      );
    } catch (_error) {}
  };
} catch (_error) {}

// Initialize Firebase App Check as early as possible so the first auth request
// already carries a valid header.
try {
  const appCheckService = require('./src/services/appCheckService').default;
  appCheckService.initialize().catch((error: unknown) => {
    console.warn('Failed to pre-initialize App Check:', error);
  });
} catch (error) {
  console.warn('Failed to load App Check service during bootstrap:', error);
}

// Import App component
import App from './src/App';
import React from 'react';

// Register the app
AppRegistry.registerComponent(appName, () => App);

// Configure react-native-screens defensively to avoid sheet prop crashes
try {
  // Require lazily so it doesn't throw if not present
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const Screens = require('react-native-screens');
  // Enable native screens for better performance with native stacks
  Screens.enableScreens(true);
  const cfg = UIManager.getViewManagerConfig('RNSScreen');
  const nativeProps = new Set(Object.keys((cfg && (cfg as any).NativeProps) || {}));
  const supportsSheet = nativeProps.has('sheetLargestUndimmedDetent') || nativeProps.has('sheetLargestUndimmedDetentIndex');
  console.log('[RNScreens] enabled:', Screens.screensEnabled(), 'supportsSheet:', supportsSheet, 'hasViewManager:', !!cfg);
} catch (_e) {
  // If screens isn't available, proceed without enabling it
}

try {
  require('./src/services/backgroundMessaging');
  console.log('Background messaging registered successfully');
} catch (error) {
  console.warn('Failed to register background messaging:', error);
}

// Pre-initialize algosdk to avoid dynamic import delay during sign-in
try {
  const algorandService = require('./src/services/algorandService').default;
  // Trigger initialization but don't await - let it happen in background
  algorandService.preInitialize().catch(console.warn);
  console.log('Algorand SDK pre-initialization started');
} catch (error) {
  console.warn('Failed to pre-initialize Algorand SDK:', error);
}
