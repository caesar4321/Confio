module.exports = {
  project: {
    android: {
      sourceDir: './android',
      appName: 'app',
      packageName: 'com.Confio.Confio',
    },
    ios: {
      sourceDir: './ios',
    },
  },
  dependencies: {
    // Autolinking is ON for both platforms (re-enabled 2026-07 after the
    // RN 0.7x-era bugs that forced manual Android linking were fixed).
    // Only deliberate exclusions live here:
    'react-native-worklets-core': {
      platforms: {
        ios: null, // only needed for Android frame processors
      },
    },
    '@didit-protocol/sdk-react-native': {
      // Android is linked manually (settings.gradle, app/build.gradle, MainApplication.kt).
      // Didit's Maven repo is still required, but as of 4.16.2 the wrapper registers it
      // for every project itself, so manual linking is no longer needed for that. It now
      // only keeps the didit-sdk-wallet exclude in app/build.gradle (a guard if the
      // variant returns to `all`).
      // iOS must remain enabled so React Native generates SdkReactNativeSpec.
      platforms: {
        android: null,
      },
    },
  },
};
