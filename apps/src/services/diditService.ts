type DiditSdkModule = {
  startVerification?: (sessionToken: string, config?: Record<string, unknown> | null) => Promise<any>;
  default?: {
    startVerification?: (sessionToken: string, config?: Record<string, unknown> | null) => Promise<any>;
  };
};

import { Linking, NativeModules, Platform } from 'react-native';

// Only Didit's own hosted verification page is ever opened in the browser.
const DIDIT_SESSION_URL = /^https:\/\/verify\.didit\.me(?::443)?\/(?:[a-z]{2}\/)?session\/[A-Za-z0-9_-]+\/?(?:[?#].*)?$/i;

export async function openDiditSessionUrl(url: unknown, unsafeMessage: string): Promise<void> {
  if (typeof url !== 'string' || !DIDIT_SESSION_URL.test(url)) throw new Error(unsafeMessage);
  try {
    await Linking.openURL(url);
  } catch {
    // The native error quotes the URL, a bearer link: never show it.
    throw new Error('No encontramos un navegador para abrir la verificación.');
  }
}

function normalizeDiditSessionToken(sessionToken: unknown): string {
  if (typeof sessionToken === 'string') {
    const trimmed = sessionToken.trim();
    if (trimmed) {
      return trimmed;
    }
  }

  if (sessionToken && typeof sessionToken === 'object') {
    const nestedToken = (sessionToken as Record<string, unknown>).sessionToken
      ?? (sessionToken as Record<string, unknown>).token
      ?? (sessionToken as Record<string, unknown>).value;

    if (typeof nestedToken === 'string' && nestedToken.trim()) {
      return nestedToken.trim();
    }
  }

  throw new Error('Didit session token is missing or invalid.');
}

function resolveDiditStartFunction(): (sessionToken: string) => Promise<any> {
  if (Platform.OS === 'ios') {
    const nativeModule = NativeModules?.SdkReactNative;
    const startVerification = nativeModule?.startVerification;

    if (!startVerification) {
      throw new Error('Didit SDK is not installed in the iOS app build.')
    }

    return (sessionToken: string) => startVerification.call(nativeModule, sessionToken, null);
  }

  let sdkModule: DiditSdkModule;
  try {
    sdkModule = require('@didit-protocol/sdk-react-native');
  } catch (error) {
    throw new Error('Didit SDK is not installed in the mobile app build.')
  }

  const startVerification =
    sdkModule?.startVerification ||
    sdkModule?.default?.startVerification;

  if (!startVerification) {
    throw new Error(`Didit SDK startVerification(sessionToken) is unavailable on ${Platform.OS}.`)
  }

  return (sessionToken: string) => startVerification(sessionToken, undefined);
}

let androidVerificationInFlight = false;

/**
 * `onLaunch` marks a launch attempt: it runs once the token is a non-empty
 * string and the start entry point is there (on iOS the bridge method; on
 * Android the JS wrapper's export, whose import already looks up the native
 * module, so one that isn't registered fails first). It doesn't mean Didit's
 * screen appeared: an expired token, for one, is only rejected by Didit after.
 *
 * Android: one verification at a time, refused here before `onLaunch`. While
 * one is open the wrapper itself opens nothing new: a different token gets
 * failed/unknown, the same token shares the open verification's result (which
 * would sync it twice). This lock is taken before `onLaunch` and released once
 * the wrapper's promise settles, just after the wrapper's own lock ends.
 *
 * iOS: no such lock. A refused presentation settles as failed by itself, but
 * one left attached and stalled settles (as cancelled) only when a new start
 * replaces it or a JS reload retires its bridge, so blocking new starts could
 * strand the user until a restart.
 */
export async function startDiditVerification(sessionToken: unknown, onLaunch?: () => void): Promise<any> {
  const normalizedSessionToken = normalizeDiditSessionToken(sessionToken);

  const startVerification = resolveDiditStartFunction();
  if (Platform.OS !== 'android') {
    onLaunch?.();
    return startVerification(normalizedSessionToken);
  }
  if (androidVerificationInFlight) {
    throw new Error('Ya hay una verificación abierta. Termínala antes de empezar otra.');
  }
  androidVerificationInFlight = true;
  try {
    onLaunch?.();
    return await startVerification(normalizedSessionToken);
  } finally {
    androidVerificationInFlight = false;
  }
}

export function getDiditResultSessionId(result: any, fallbackSessionId?: string | null): string | null {
  return (
    result?.sessionId ||
    result?.session_id ||
    // The JS wrapper (Android) nests it: { type, session: { sessionId, status } }.
    result?.session?.sessionId ||
    result?.data?.sessionId ||
    result?.data?.session_id ||
    fallbackSessionId ||
    null
  );
}

// iOS resolves the native result ({ errorType }); the Android JS wrapper maps it
// to { error: { type } }. The SDK's own messages are English, so only known
// types get a Spanish message; anything else falls back to the caller's text.
const DIDIT_ERROR_MESSAGES: Record<string, string> = {
  sessionExpired: 'La sesión de verificación expiró. Inténtalo de nuevo.',
  networkError: 'Revisa tu conexión a internet e inténtalo de nuevo.',
  cameraAccessDenied: 'Permite el acceso a la cámara en los ajustes de tu teléfono para continuar.',
  retryBlocked: 'Alcanzaste el máximo de intentos de verificación. Contacta a soporte para continuar.',
};

export function getDiditErrorMessage(result: any): string | null {
  const type = result?.errorType || result?.error?.type;
  return (type && DIDIT_ERROR_MESSAGES[type]) || null;
}
