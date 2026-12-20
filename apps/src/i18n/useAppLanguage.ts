import { useSyncExternalStore } from 'react';
import { getLanguage, getLanguageChoice, subscribeLanguage } from './language';

/** 'es' or 'pt': re-renders when the app's language changes. */
export const useAppLanguage = () => useSyncExternalStore(subscribeLanguage, getLanguage);

/** The person's choice in Perfil → Idioma (null = the phone's language). */
export const useAppLanguageChoice = () => useSyncExternalStore(subscribeLanguage, getLanguageChoice);
