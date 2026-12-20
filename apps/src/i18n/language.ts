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

export type AppLanguage = 'es' | 'pt';
/** null = follow the phone. */
export type LanguageChoice = AppLanguage | null;

const SERVICE = 'com.confio.app.language';
// Loaded when used: every Text reads this module, and tests and early boot
// code must not need the keychain's native module just to render.
// eslint-disable-next-line @typescript-eslint/no-var-requires
const keychain = (): typeof import('react-native-keychain') => require('react-native-keychain');
const listeners = new Set<() => void>();

let choice: LanguageChoice = null;
let device: AppLanguage = readDeviceLanguage();
let current: AppLanguage = device;
// Bumped by every explicit choice: a slower boot read must not undo a newer choice.
let choiceRevision = 0;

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
  const revision = choiceRevision;
  let loaded: LanguageChoice = null;
  try {
    const stored = await keychain().getGenericPassword({ service: SERVICE });
    const value = stored ? stored.password : null;
    loaded = value === 'es' || value === 'pt' ? value : null;
  } catch {
    loaded = null;
  }
  if (revision !== choiceRevision) return;
  choice = loaded;
  apply(true);
}

/** Saves the person's choice (null = follow the phone) and switches the app now. */
export async function setLanguageChoice(next: LanguageChoice): Promise<void> {
  choiceRevision += 1;
  choice = next;
  apply(true);
  try {
    if (next) {
      const Keychain = keychain();
      await Keychain.setGenericPassword('language', next, {
        service: SERVICE, accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
      });
    } else {
      await keychain().resetGenericPassword({ service: SERVICE });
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
