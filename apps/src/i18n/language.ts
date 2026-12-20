/**
 * The app's language: Spanish (the source every screen is written in) or
 * Brazilian Portuguese. The phone's language picks it; a choice made in
 * Perfil → Idioma overrides that and is kept in the keychain.
 *
 * The override is read in the background at boot: a slow keystore must
 * never hold the first screen (see keystore slow-read notes), so the app
 * starts in the phone's language and switches if the stored choice differs.
 */
import { NativeModules, Platform } from 'react-native';
import * as Keychain from 'react-native-keychain';

export type AppLanguage = 'es' | 'pt';
/** null = follow the phone. */
export type LanguageChoice = AppLanguage | null;

const SERVICE = 'com.confio.app.language';
const listeners = new Set<() => void>();

let choice: LanguageChoice = null;
let device: AppLanguage = readDeviceLanguage();
let current: AppLanguage = device;

/** 'pt' for any Portuguese locale (pt-BR, pt-PT, pt_BR), else 'es'. */
export function languageOfLocale(locale: string | null | undefined): AppLanguage {
  return /^pt([-_]|$)/i.test(String(locale || '').trim()) ? 'pt' : 'es';
}

function readDeviceLanguage(): AppLanguage {
  try {
    const settings = NativeModules.SettingsManager?.settings;
    const ios = settings?.AppleLanguages?.[0] || settings?.AppleLocale;
    const android = NativeModules.I18nManager?.localeIdentifier;
    const fromNative = Platform.OS === 'ios' ? ios : android;
    if (fromNative) return languageOfLocale(fromNative);
    return languageOfLocale(Intl.DateTimeFormat().resolvedOptions().locale);
  } catch {
    return 'es';
  }
}

/** notifyChoice: the choice changed even if the language did not (Perfil shows it). */
function apply(notifyChoice = false) {
  const next = choice ?? device;
  if (next === current && !notifyChoice) return;
  current = next;
  listeners.forEach(listener => listener());
}

export function getLanguage(): AppLanguage {
  return current;
}

export function getLanguageChoice(): LanguageChoice {
  return choice;
}

export function subscribeLanguage(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Reads the stored choice. Unreadable or absent means "follow the phone". */
export async function loadLanguageChoice(): Promise<void> {
  try {
    const stored = await Keychain.getGenericPassword({ service: SERVICE });
    const value = stored ? stored.password : null;
    choice = value === 'es' || value === 'pt' ? value : null;
  } catch {
    choice = null;
  }
  apply(true);
}

/** Saves the person's choice (null = follow the phone) and switches the app now. */
export async function setLanguageChoice(next: LanguageChoice): Promise<void> {
  choice = next;
  apply(true);
  try {
    if (next) {
      await Keychain.setGenericPassword('language', next, {
        service: SERVICE, accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
      });
    } else {
      await Keychain.resetGenericPassword({ service: SERVICE });
    }
  } catch {
    // The app already switched; only the next launch would forget the choice.
  }
}

/** The phone's language changed while the app was in the background. */
export function refreshDeviceLanguage(): void {
  device = readDeviceLanguage();
  apply();
}

/** For tests only. */
export function __setLanguageForTests(next: AppLanguage, nextChoice: LanguageChoice = null): void {
  device = next;
  choice = nextChoice;
  current = nextChoice ?? next;
  listeners.forEach(listener => listener());
}
