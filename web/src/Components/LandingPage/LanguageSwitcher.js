import React from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useLanguage } from '../../contexts/LanguageContext';
import styles from '../../styles/LanguageSwitcher.module.css';

const LanguageSwitcher = () => {
  const { language, setLanguage: chooseLanguage } = useLanguage();
  const { pathname, hash } = useLocation();
  const navigate = useNavigate();

  // On the home page the address follows the choice, so it can be shared:
  // confio.lat/pt for Portuguese, confio.lat/ for the others.
  const setLanguage = (lang) => {
    chooseLanguage(lang);
    if (pathname === '/' || /^\/pt\/?$/.test(pathname)) {
      navigate((lang === 'pt' ? '/pt' : '/') + hash, { replace: true });
    }
  };

  return (
    <div className={styles.languageSwitcher}>
      <button
        className={`${styles.langButton} ${language === 'es' ? styles.active : ''}`}
        onClick={() => setLanguage('es')}
        aria-label="Español"
      >
        ES
      </button>
      <button
        className={`${styles.langButton} ${language === 'pt' ? styles.active : ''}`}
        onClick={() => setLanguage('pt')}
        aria-label="Português"
      >
        PT
      </button>
      <button
        className={`${styles.langButton} ${language === 'en' ? styles.active : ''}`}
        onClick={() => setLanguage('en')}
        aria-label="English"
      >
        EN
      </button>
      <button
        className={`${styles.langButton} ${language === 'ko' ? styles.active : ''}`}
        onClick={() => setLanguage('ko')}
        aria-label="한국어"
      >
        KO
      </button>
    </div>
  );
};

export default LanguageSwitcher;