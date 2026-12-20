import React, { createContext, useContext, useState, useEffect } from 'react';
// Brazilian Portuguese, keyed by each t() call's Spanish text (built with the app's pt-BR catalog).
import PT_BR from '../i18n/pt-BR.json';

const LanguageContext = createContext();

export const useLanguage = () => {
  const context = useContext(LanguageContext);
  if (!context) {
    throw new Error('useLanguage must be used within a LanguageProvider');
  }
  return context;
};

const LANGUAGES = ['es', 'en', 'ko', 'pt'];
// A cookie, not localStorage: the server reads it too (config/views.py), so pages it renders
// (the home page's meta, /terms, /privacy, /deletion) come in the language the visitor chose.
export const LANGUAGE_COOKIE = 'confio_lang';

const savedLanguage = () => {
  const match = document.cookie.match(new RegExp(`(?:^|; )${LANGUAGE_COOKIE}=([a-z]{2})`));
  return match && LANGUAGES.includes(match[1]) ? match[1] : null;
};

const saveLanguage = (lang) => {
  document.cookie = `${LANGUAGE_COOKIE}=${lang}; path=/; max-age=31536000; SameSite=Lax`;
};

// The language a link asks for: confio.lat/pt (the shareable Portuguese site) or ?lang=xx.
export const requestedLanguage = (location = window.location) => {
  if (/^\/pt(\/|$)/.test(location.pathname)) return 'pt';
  const asked = new URLSearchParams(location.search).get('lang');
  return LANGUAGES.includes(asked) ? asked : null;
};

// Browser language decides; never the visitor's IP. Korean, Portuguese, Spanish; English otherwise.
export const browserLanguage = () => {
  const langCode = (navigator.language || navigator.userLanguage || '').toLowerCase();
  if (langCode.startsWith('ko')) return 'ko';
  if (langCode.startsWith('pt')) return 'pt';
  if (langCode.startsWith('es')) return 'es';
  return 'en';
};

// What the visitor sees first: the link's language, then their own earlier choice, then the browser's.
export const initialLanguage = () => requestedLanguage() || savedLanguage() || browserLanguage();

export const LanguageProvider = ({ children }) => {
  const [language, setLanguageState] = useState(initialLanguage);

  useEffect(() => {
    document.documentElement.lang = language === 'pt' ? 'pt-BR' : language;
  }, [language]);

  useEffect(() => {
    // A language link (confio.lat/pt, ?lang=pt) sticks for the next visit, like the switcher.
    const asked = requestedLanguage();
    if (asked) saveLanguage(asked);
  }, []);

  const setLanguage = (lang) => {
    setLanguageState(lang);
    saveLanguage(lang);
  };

  // t(es, en, ko): Spanish is the source and the key of the pt-BR catalog. A string written only
  // in Spanish (pages that never had an English version) stays Spanish for English and Korean.
  const t = (es, en, ko) => {
    if (language === 'ko') return ko || en || es;
    if (language === 'pt') return PT_BR[es] || es; // Spanish when a string has no translation yet
    if (language === 'es') return es;
    return en || es;
  };

  return (
    <LanguageContext.Provider value={{ language, setLanguage, t }}>
      {children}
    </LanguageContext.Provider>
  );
};
