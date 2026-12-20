/**
 * Dates in the app's language. Spanish code keeps its own month and weekday
 * lists and locales ('es', 'es-BO', …); in Portuguese they become pt-BR.
 * Numbers and money keep their country's format: only words change.
 */
import { getLanguage } from './language';

const PT_MONTHS_LONG = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro',
  'outubro', 'novembro', 'dezembro'];
const PT_MONTHS_SHORT = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
const PT_WEEKDAYS_SHORT = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
const PT_WEEKDAYS_LONG = ['domingo', 'segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira',
  'sábado'];

/** The locale to format a date with: Portuguese (Brazil) when the app is in Portuguese, else the given one. */
export function dateLocale(spanishLocale: string = 'es'): string {
  return getLanguage() === 'pt' ? 'pt-BR' : spanishLocale;
}

/**
 * A Spanish month (12) or weekday (7, Sunday first) list in the app's language,
 * long or short like the list given ('enero' / 'ene', 'domingo' / 'dom').
 */
export function inAppLanguage(spanish: readonly string[]): readonly string[] {
  if (getLanguage() !== 'pt') return spanish;
  const long = (spanish[0] || '').length > 4;
  if (spanish.length === 12) return long ? PT_MONTHS_LONG : PT_MONTHS_SHORT;
  if (spanish.length === 7) return long ? PT_WEEKDAYS_LONG : PT_WEEKDAYS_SHORT;
  return spanish;
}
