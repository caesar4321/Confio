import React from 'react';
import { Alert, Text as RNText, TextInput as RNTextInput } from 'react-native';
import { act, create } from 'react-test-renderer';
import { Text, TextInput } from '../../components/common/AppText';
import { __setLanguageForTests, languageOfLocale } from '../language';
import { setCatalog, translate, translateChildren } from '../translate';

jest.mock('react-native-keychain', () => ({
  ACCESSIBLE: { AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY: 'x' },
  getGenericPassword: jest.fn(async () => false),
  setGenericPassword: jest.fn(async () => true),
  resetGenericPassword: jest.fn(async () => true),
}));

const CATALOG = {
  exact: { Enviar: 'Enviar dinheiro', 'Saldo disponible': 'Saldo disponível', Pendiente: 'Pendente', Cancelar: 'Cancelar' },
  patterns: {
    'Hola {0}': 'Oi {0}',
    'Enviaste {0} a {1}': 'Você enviou {0} para {1}',
    'Estado: {0}': 'Status: {0}',
    'Roto {0}': 'Quebrado {1}', // wrong placeholders: never used
  },
};

// Translation layer schedules push registration when the test language changes.
beforeAll(() => { jest.useFakeTimers(); });
afterAll(() => {
  jest.clearAllTimers();
  jest.useRealTimers();
});

beforeEach(() => {
  setCatalog(CATALOG);
  __setLanguageForTests('es');
});

describe('languageOfLocale', () => {
  it.each([['pt-BR', 'pt'], ['pt_BR', 'pt'], ['pt', 'pt'], ['PT-pt', 'pt'], ['es-AR', 'es'], ['en-US', 'es'], ['', 'es'],
    [undefined, 'es'], ['ptx', 'es']])('%p -> %s', (locale, language) => {
    expect(languageOfLocale(locale as any)).toBe(language);
  });
});

describe('translate', () => {
  it('leaves Spanish as written', () => {
    expect(translate('Saldo disponible')).toBe('Saldo disponible');
  });

  it('translates exact text, keeping outer spaces and collapsing inner ones', () => {
    expect(translate(' Saldo   disponible ', 'pt')).toBe(' Saldo disponível ');
  });

  it('carries values through patterns, reordering them', () => {
    expect(translate('Enviaste $5 a Ana', 'pt')).toBe('Você enviou $5 para Ana');
  });

  it('carries values over verbatim, even when one equals catalog text', () => {
    expect(translate('Estado: Pendiente', 'pt')).toBe('Status: Pendiente');
  });

  it('never reads Object.prototype as a translation', () => {
    for (const text of ['constructor', 'toString', '__proto__', 'hasOwnProperty']) {
      expect(translate(text, 'pt')).toBe(text);
    }
  });

  it('does not pattern-match long text', () => {
    const long = `Hola ${'a'.repeat(400)}`;
    expect(translate(long, 'pt')).toBe(long);
  });

  it('shows unknown text as written, and never uses a pattern whose values do not match', () => {
    expect(translate('Texto nuevo', 'pt')).toBe('Texto nuevo');
    expect(translate('Roto 5', 'pt')).toBe('Roto 5');
  });

  it('leaves numbers alone', () => {
    expect(translate('1.234,50', 'pt')).toBe('1.234,50');
  });
});

describe('translateChildren', () => {
  it('reads text with values as one sentence', () => {
    expect(translateChildren(['Hola ', 'Ana'], 'pt')).toBe('Oi Ana');
  });

  it('translates the copy around an unknown value, never a lone value', () => {
    expect(translateChildren([' Saldo disponible ', 'Pendiente', 3], 'pt')).toEqual([' Saldo disponível ', 'Pendiente', 3]);
  });
});

describe('AppText in Portuguese', () => {
  const rendered = (tree: ReturnType<typeof create>) => tree.root.findByType(RNText).props;

  it('translates Text and follows a language change', () => {
    let tree: ReturnType<typeof create>;
    act(() => { tree = create(<Text accessibilityLabel="Enviar">Saldo disponible</Text>); });
    expect(rendered(tree!).children).toBe('Saldo disponible');
    act(() => { __setLanguageForTests('pt'); });
    expect(rendered(tree!).children).toBe('Saldo disponível');
    expect(rendered(tree!).accessibilityLabel).toBe('Enviar dinheiro');
    act(() => tree!.unmount());
  });

  it('keeps noTranslate text as written and does not pass the prop on', () => {
    __setLanguageForTests('pt');
    let tree: ReturnType<typeof create>;
    act(() => { tree = create(<Text noTranslate>Saldo disponible</Text>); });
    expect(rendered(tree!).children).toBe('Saldo disponible');
    expect(rendered(tree!).noTranslate).toBeUndefined();
    act(() => tree!.unmount());
  });

  it('translates TextInput placeholders', () => {
    __setLanguageForTests('pt');
    let tree: ReturnType<typeof create>;
    act(() => { tree = create(<TextInput placeholder="Saldo disponible" />); });
    expect(tree!.root.findByType(RNTextInput).props.placeholder).toBe('Saldo disponível');
    act(() => tree!.unmount());
  });
});

describe('Alert in Portuguese', () => {
  it('translates title, message and buttons', () => {
    const original = jest.fn();
    (Alert as any).alert = original;
    // Same module registry as the test, so it shares the language and catalog set here.
    require('../../setup/translationLayer');
    __setLanguageForTests('pt');
    Alert.alert('Enviar', 'Saldo disponible', [{ text: 'Pendiente' }]);
    expect(original).toHaveBeenCalledWith('Enviar dinheiro', 'Saldo disponível', [{ text: 'Pendente' }], undefined);
  });
});

describe('the shipped pt-BR catalog', () => {
  it('loads, and every pattern keeps its values', () => {
    const shipped = require('../pt-BR.json');
    setCatalog(shipped);
    expect(translate('Recibir', 'pt')).toBe('Receber');
    for (const [source, target] of Object.entries<string>(shipped.patterns)) {
      const slots = (s: string) => (s.match(/\{\d+\}/g) || []).sort().join();
      expect([source, slots(target)]).toEqual([source, slots(source)]);
    }
  });
  it('reads the payment card countdown as time left, not a price (2026-12-20)', () => {
    setCatalog(require('../pt-BR.json'));
    expect(translateChildren(['Vale ', '4:52'], 'pt')).toBe('Válido por 4:52');
    expect(translateChildren(
      ['Este precio vale ', '4:52', ' más. Confío te pide tu rostro y nada se paga antes de eso.'], 'pt',
    )).toBe('Este preço vale por mais 4:52. O Confío pede seu rosto e nada é pago antes disso.');
  });
});

test('Fío translates pairing recovery and receipt amounts without changing values', () => {
  setCatalog(require('../pt-BR.json'));
  expect(translate('Usa solo el código nuevo. Nunca lo envíes por chat.', 'pt')).toBe('Use apenas o novo código. Nunca o envie pelo chat.');
  expect(translate('ABONO CONFIRMADO', 'pt')).toBe('CRÉDITO CONFIRMADO');
  expect(translate('US$ 1,25 menos de lo estimado', 'pt')).toBe('US$ 1,25 a menos que a estimativa');
  expect(translate('US$ 1,25 más de lo estimado', 'pt')).toBe('US$ 1,25 a mais que a estimativa');
  expect(translate('ABONO CONFIRMADO', 'es')).toBe('ABONO CONFIRMADO');
});
