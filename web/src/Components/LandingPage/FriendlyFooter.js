import React, { useState } from 'react';
import fio from '../../images/fio-social.png';
import tiktok from '../../images/TikTok.png';
import { Link } from 'react-router-dom';
import { useLanguage } from '../../contexts/LanguageContext';
import styles from '../../styles/FriendlyFooter.module.css';
import { copyrightYear } from '../../copyrightYear';

export function OfficialChannels() {
  const { language, t } = useLanguage();
  const [choice, setChoice] = useState(null);
  const brasil = choice ?? (language === 'pt' || (language !== 'es' && /^pt\b/i.test(navigator.language)));
  const handle = brasil ? 'confio4brasil' : 'confio4world';
  const channel = brasil ? 'UCX1uLqWxvP4u1mR3UAtwS6A' : 'UCNiWc8tG8ZRpMjXNlpBXRYg';
  const page = brasil ? '1496253223571435' : '105522788079123';
  const title = brasil ? 'Confío nas redes' : t('Confío en redes', 'Follow Confío', 'Confío 공식 채널');
  return (
    <nav aria-label={title} className={styles.social}>
      <div className={styles.identity}>
        <img src={fio} width="44" height="44" alt="Fío" loading="lazy" />
        <div><strong>{title}</strong><div aria-live="polite">@{handle}</div></div>
      </div>
      <div className={styles.selector}>
        <button type="button" lang="es" aria-pressed={!brasil} onClick={() => setChoice(false)}>Español</button>
        <button type="button" lang="pt-BR" aria-pressed={brasil} onClick={() => setChoice(true)}>Português</button>
      </div>
      <div className={styles.networks}>
        {[
          ['TikTok', tiktok, 'https://www.tiktok.com/@' + handle],
          ['Instagram', '/images/Instagram.png', 'https://www.instagram.com/' + handle + '/'],
          ['YouTube', '/images/YouTube.png', 'https://www.youtube.com/channel/' + channel],
          ['Facebook', '/images/Facebook.png', 'https://www.facebook.com/' + page],
        ].map(([name, icon, url]) => (
          <a key={name} href={url} aria-label={name + (brasil ? ' · Confío Brasil' : ' · Confío')}
            target="_blank" rel="noopener noreferrer" title={name}>
            <img src={icon} alt="" width="24" height="24" loading="lazy" />
          </a>
        ))}
      </div>
    </nav>
  );
}

const FriendlyFooter = () => {
  const { t } = useLanguage();
  
  return (
    <footer className={styles.footer}>
      <div className={styles.container}>
        <div className={styles.content}>
          <div className={styles.brand}>
            <h3 className={styles.logo}>Confío</h3>
            <p className={styles.tagline}>
              {t('Confío en vos.', 'We trust you.', '당신을 믿습니다.')}
            </p>
            <OfficialChannels />
          </div>
          
          <div className={styles.links}>
            <h4 className={styles.linksTitle}>{t('Explorar', 'Explore', '탐색')}</h4>
            <a href="/discover/" className={styles.link}>
              {t('Descubrir', 'Discover', '발견하기')}
            </a>
            <Link to="/terms" className={styles.link}>
              {t('Términos de Servicio', 'Terms of Service', '서비스 약관')}
            </Link>
            <Link to="/privacy" className={styles.link}>
              {t('Política de Privacidad', 'Privacy Policy', '개인정보 보호정책')}
            </Link>
            <Link to="/deletion" className={styles.link}>
              {t('Eliminar Datos', 'Delete Data', '데이터 삭제')}
            </Link>
          </div>
          
          <div className={styles.links}>
            <h4 className={styles.linksTitle}>{t('Sobre', 'About', '소개')}</h4>
            <a href="/about/julian-moon/" className={styles.link}>
              {t('Julian Moon (Fundador)', 'Julian Moon (Founder)', 'Julian Moon (창업자)')}
            </a>
            <a href="/about/confio-news/" className={styles.link}>
              {t('Confío News', 'Confío News', 'Confío News')}
            </a>
          </div>

          <div className={styles.contact}>
            <h4 className={styles.contactTitle}>{t('Contacto', 'Contact', '연락처')}</h4>
            <a href="mailto:support@confio.lat" className={styles.email}>
              support@confio.lat
            </a>
          </div>
        </div>
        
        <div className={styles.bottom}>
          <p className={styles.copyright}>
            {t(
              'Confío es un servicio de CONFÍO GLOBAL, S.A., sociedad constituida en la República de Panamá e inscrita en el Registro Público de Panamá bajo el folio mercantil 155793807.',
              'Confío is operated by CONFÍO GLOBAL, S.A., incorporated in the Republic of Panama and registered in the Public Registry of Panama under commercial folio 155793807.',
              'Confío는 파나마 공화국에 설립된 CONFÍO GLOBAL, S.A.가 운영합니다. 파나마 상업등기번호는 155793807입니다.'
            )}
            <br />
            {t('Dirección del agente residente', 'Resident agent address', '등록대리인 주소')}{' · '}
            PH Neo Plaza, tercer piso, oficina 304, Calle Eusebio A. Morales, El Cangrejo, Panamá, República de Panamá
          </p>
          <p className={styles.copyright}>
            © {copyrightYear()} CONFÍO GLOBAL, S.A. {t('Todos los derechos reservados', 'All rights reserved', '모든 권리 보유')}
          </p>
        </div>
      </div>
    </footer>
  );
};

export default FriendlyFooter;