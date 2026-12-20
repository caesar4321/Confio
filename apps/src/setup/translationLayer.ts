import { getLanguage, loadLanguageChoice, refreshDeviceLanguage, subscribeLanguage } from '../i18n/language';
import { translate } from '../i18n/translate';

/**
 * pt-BR at boot. Text and TextInput translate themselves (components/common/AppText);
 * native alerts do not go through them, so Alert.alert translates its title,
 * message and button labels here. Must load after appLockGuard: this hands
 * the translated alert to the lock's Alert.
 */
// require, not `import *`: the override must land on the module every import reads from.
const ReactNative = require('react-native');
const AlertModule: typeof import('react-native').Alert = ReactNative.Alert;
const lockedAlert = AlertModule.alert;

AlertModule.alert = (title, message, buttons, options) => {
  if (getLanguage() === 'es') {
    lockedAlert(title, message, buttons, options);
    return;
  }
  lockedAlert(
    typeof title === 'string' ? translate(title) : title,
    typeof message === 'string' ? translate(message) : message,
    buttons?.map(button =>
      button && typeof button.text === 'string' ? { ...button, text: translate(button.text) } : button),
    options,
  );
};

// The server keeps each phone's language for its push texts: whenever the
// language the app shows differs from the one the server last confirmed
// (Perfil, the phone's setting, the stored choice read at boot), register the
// push token again. Debounced; only once a registration was confirmed (signed
// in, push allowed), and tried again whenever the app comes back if it failed.
let pushTimer: ReturnType<typeof setTimeout> | null = null;
function syncPushLanguage() {
  if (pushTimer) clearTimeout(pushTimer);
  pushTimer = setTimeout(() => {
    pushTimer = null;
    try {
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const messaging = require('../services/messagingService').default;
      const confirmed = messaging?.registeredLanguage?.();
      if (!confirmed || confirmed === getLanguage() || !messaging.hasRegisteredToken?.()) return;
      messaging.getFCMToken(true).catch(() => {});
    } catch {}
  }, 1000);
}
subscribeLanguage(syncPushLanguage);

// The person's own choice, read in the background; the phone's language until then.
loadLanguageChoice();
// The phone's language can change while the app is in the background.
ReactNative.AppState?.addEventListener?.('change', (state: string) => {
  if (state !== 'active') return;
  refreshDeviceLanguage();
  syncPushLanguage();
});
