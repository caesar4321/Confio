import { Linking, NativeModules, Platform } from 'react-native';

// Regular WhatsApp first: with both installed, the personal one is the likelier one to link.
const ANDROID_PACKAGES = ['com.whatsapp', 'com.whatsapp.w4b'];

/**
 * Brings the person's WhatsApp to the front; true when it opened.
 *
 * On Android the bare link "whatsapp://" is not relied on: the app is started the way its own icon
 * starts it (ConfioAppLauncher), and the link is only what is left when that is not there (an older
 * build) or found no WhatsApp. On iOS the link opens the app.
 */
export async function openWhatsApp(business = false): Promise<boolean> {
  if (Platform.OS === 'android') {
    try {
      if (await NativeModules.ConfioAppLauncher?.open?.(business ? ['com.whatsapp.w4b'] : ANDROID_PACKAGES)) {
        return true;
      }
    } catch {
      // The link below is tried next.
    }
  }
  // A generic link could take a Business user to their personal account.
  if (business) return false;
  try {
    await Linking.openURL('whatsapp://');
    return true;
  } catch {
    return false;
  }
}
