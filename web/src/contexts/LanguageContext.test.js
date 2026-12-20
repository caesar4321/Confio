import React from 'react';
import fs from 'fs';
import path from 'path';
import { parse } from '@babel/parser';
import traverse from '@babel/traverse';
import { render, screen, act } from '@testing-library/react';
import { LanguageProvider, useLanguage, LANGUAGE_COOKIE } from './LanguageContext';
import PT_BR from '../i18n/pt-BR.json';

const Probe = () => {
  const { t, language, setLanguage } = useLanguage();
  return (
    <div>
      <span data-testid="lang">{language}</span>
      <span data-testid="text">{t('Cargando...', 'Loading...', '로딩 중...')}</span>
      <span data-testid="unknown">{t('Texto sin traducción', 'Untranslated', '')}</span>
      <span data-testid="spanish-only">{t('Link incompleto')}</span>
      <button onClick={() => setLanguage('pt')}>pt</button>
    </div>
  );
};

const clearCookie = () => {
  document.cookie = `${LANGUAGE_COOKIE}=; path=/; max-age=0`;
};

const setBrowserLanguage = (lang) => {
  Object.defineProperty(window.navigator, 'language', { value: lang, configurable: true });
};

describe('LanguageContext pt-BR', () => {
  afterEach(() => {
    window.history.replaceState({}, '', '/');
    clearCookie();
    setBrowserLanguage('en-US');
  });

  it('?lang=pt picks Portuguese, and untranslated text falls back to Spanish', () => {
    window.history.replaceState({}, '', '/?lang=pt');
    render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('pt');
    expect(screen.getByTestId('text').textContent).toBe('Carregando...');
    expect(screen.getByTestId('unknown').textContent).toBe('Texto sin traducción');
    expect(document.documentElement.lang).toBe('pt-BR');
  });

  it('confio.lat/pt is Portuguese whatever the browser says, and sticks for the next visit', () => {
    setBrowserLanguage('es-AR');
    window.history.replaceState({}, '', '/pt');
    const { unmount } = render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('pt');
    expect(document.cookie).toContain(`${LANGUAGE_COOKIE}=pt`);
    unmount();

    window.history.replaceState({}, '', '/terms');
    render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('pt');
  });

  it('a Brazilian browser gets Portuguese; a Spanish one gets Spanish', () => {
    setBrowserLanguage('pt-BR');
    const { unmount } = render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('pt');
    unmount();

    setBrowserLanguage('es-VE');
    render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('es');
  });

  it('the PT button switches to Portuguese and remembers it', () => {
    render(<LanguageProvider><Probe /></LanguageProvider>);
    act(() => screen.getByText('pt').click());
    expect(screen.getByTestId('text').textContent).toBe('Carregando...');
    expect(document.cookie).toContain(`${LANGUAGE_COOKIE}=pt`);
  });

  it('a Spanish-only string stays Spanish in English and becomes Portuguese in pt', () => {
    const { unmount } = render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('lang').textContent).toBe('en');
    expect(screen.getByTestId('spanish-only').textContent).toBe('Link incompleto');
    unmount();
    window.history.replaceState({}, '', '/?lang=pt');
    render(<LanguageProvider><Probe /></LanguageProvider>);
    expect(screen.getByTestId('spanish-only').textContent).toBe(PT_BR['Link incompleto']);
  });
});

// Every t('…') in the site has a Portuguese entry: a new string without one fails here
// instead of showing Spanish to Brazilian visitors.
describe('pt-BR catalog coverage', () => {
  const srcDir = path.join(__dirname, '..');
  const sourceFiles = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(full);
    return /\.(js|jsx|ts|tsx)$/.test(entry.name) && !/\.test\./.test(entry.name) ? [full] : [];
  });

  const tKeys = () => {
    const keys = [];
    sourceFiles(srcDir).forEach((file) => {
      const ast = parse(fs.readFileSync(file, 'utf8'), { sourceType: 'module', plugins: ['jsx', 'typescript'] });
      (traverse.default || traverse)(ast, {
        CallExpression({ node }) {
          if (node.callee.type !== 'Identifier' || node.callee.name !== 't') return;
          const first = node.arguments[0];
          const where = `${path.relative(srcDir, file)}:${node.loc.start.line}`;
          if (first && first.type === 'StringLiteral') keys.push([first.value, where]);
          else if (first && first.type === 'TemplateLiteral' && first.expressions.length === 0) {
            keys.push([first.quasis[0].value.cooked, where]);
          } else keys.push([null, where]); // a computed key cannot be checked: write the Spanish text in place
        },
      });
    });
    return keys;
  };

  it('finds the site strings', () => {
    expect(tKeys().length).toBeGreaterThan(200);
  });

  it('every t() call is a literal Spanish string with a Portuguese translation', () => {
    const missing = tKeys()
      .filter(([key]) => key === null || typeof PT_BR[key] !== 'string' || !PT_BR[key].trim())
      .map(([key, where]) => `${where} ${JSON.stringify(key)}`);
    expect(missing).toEqual([]);
  });
});
