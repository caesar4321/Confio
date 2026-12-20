import { __setLanguageForTests } from '../language';
import { dateLocale, inAppLanguage } from '../dates';

const ES_SHORT = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
const ES_LONG = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
  'noviembre', 'diciembre'];
const ES_WEEKDAYS = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'];

describe('dates in the app language', () => {
  afterEach(() => __setLanguageForTests('es'));

  it('keeps Spanish code as written in Spanish', () => {
    __setLanguageForTests('es');
    expect(dateLocale('es-BO')).toBe('es-BO');
    expect(dateLocale()).toBe('es');
    expect(inAppLanguage(ES_SHORT)).toBe(ES_SHORT);
  });

  it('switches locale and month and weekday lists in Portuguese, long or short as given', () => {
    __setLanguageForTests('pt');
    expect(dateLocale('es-ES')).toBe('pt-BR');
    expect(inAppLanguage(ES_SHORT)[11]).toBe('dez');
    expect(inAppLanguage(ES_LONG)[2]).toBe('março');
    expect(inAppLanguage(ES_WEEKDAYS)[1]).toBe('seg');
    expect(inAppLanguage(['a', 'b'])).toEqual(['a', 'b']);
  });
});
