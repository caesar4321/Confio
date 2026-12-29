import { Platform } from 'react-native';
import DeviceInfo from 'react-native-device-info';
import { getKeychainDiagnostic } from './keychainDiagnostic';
import { ASSISTANT_MEMORY_ENABLED } from '../assistant/memory/flag';
import { CONVERSATION_HOME_ENABLED } from '../config/features';
import { getLanguage } from '../i18n/language';

// Compatibility hints only: the backend independently requires and grades
// Rekognition sessions. Never send a client-side "face passed" assertion.
export const mobileClientHeaders = (): Record<string, string> => {
  const headers: Record<string, string> = {
    'X-Confio-Platform': Platform.OS,
    'X-Confio-Version': DeviceInfo.getVersion(),
    'X-Confio-Build': DeviceInfo.getBuildNumber(),
    'X-Confio-Face-Capable': '1',
    // The app's language (es or pt): the assistant's first words, the push texts
    // and the legal documents follow it until the person writes in another one.
    'X-Confio-Language': getLanguage(),
  };
  // This build has the Memoria screen: without it the server keeps no memory for the person.
  if (ASSISTANT_MEMORY_ENABLED) headers['X-Confio-Memory'] = '1';
  // How long this phone's keystore took to hand over the session, so a
  // phone where it is slow shows up in the server log (timings only).
  // Which Inicio this build has, so the assistant describes the app the
  // person is actually looking at (no tab bar, the menu, where Pagar is).
  if (CONVERSATION_HOME_ENABLED) headers['X-Fio-Projects'] = '1';
  if (CONVERSATION_HOME_ENABLED) headers['X-Confio-Home'] = 'conversation';
  // This build draws the assistant's purchases in the chat (agentTasks/PurchaseCard):
  // without it the assistant never starts a store purchase.
  headers['X-Confio-Browser-Tasks'] = '1';
  // It also has the store's screen (agentTasks/StoreScreen), where the person passes a CAPTCHA.
  headers['X-Confio-Store-Screen'] = '1';
  // And a government document's card (agentTasks/PurchaseCard: "Ver documento"), and the sign-in on that screen.
  headers['X-Confio-Documents'] = '1';
  // And the Confío IA mailbox (assistant/mailbox): only then does the agent give her Confío address on a booking.
  headers['X-Confio-Mailbox'] = '1';
  // And the bank withdrawal made in the conversation (assistant/WithdrawForm).
  headers['X-Confio-Withdraw-Form'] = '1';
  const keychainDiagnostic = getKeychainDiagnostic();
  if (keychainDiagnostic) headers['X-Confio-KC-Diag'] = keychainDiagnostic;
  return headers;
};

export const createMobileWebSocket = (url: string): WebSocket => {
  // React Native supports request headers in argument 3. The project's DOM
  // WebSocket declaration only describes browsers, so type the native overload
  // here rather than weakening each financial transport with `any`.
  const NativeWebSocket = WebSocket as unknown as {
    new (uri: string, protocols: undefined, options: { headers: Record<string, string> }): WebSocket;
  };
  return new NativeWebSocket(url, undefined, { headers: mobileClientHeaders() });
};
