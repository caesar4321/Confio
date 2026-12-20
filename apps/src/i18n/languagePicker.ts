import { Alert } from 'react-native';
import { setLanguageChoice, type LanguageChoice } from './language';

/**
 * Perfil → Idioma. Labels are written in Spanish like every screen (the
 * Alert translates them); a language's own name stays in that language.
 * Three buttons: Android shows no more than three in an alert.
 */
export function chooseAppLanguage(onChanged?: (choice: LanguageChoice) => void) {
  const pick = (choice: LanguageChoice) => () => {
    // The push token is registered again with the new language by setup/translationLayer.
    setLanguageChoice(choice).then(() => onChanged?.(choice));
  };
  Alert.alert('Idioma', 'Elige el idioma de la app.', [
    { text: 'Según el teléfono', onPress: pick(null) },
    { text: 'Español', onPress: pick('es') },
    { text: 'Português', onPress: pick('pt') },
  ], { cancelable: true });
}

/** What the Perfil row shows next to «Idioma». */
export function languageRowValue(choice: LanguageChoice): string {
  if (choice === 'pt') return 'Português';
  if (choice === 'es') return 'Español';
  return 'Según el teléfono';
}
