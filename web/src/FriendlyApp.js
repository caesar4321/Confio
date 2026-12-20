import React, { useEffect } from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { ApolloProvider } from '@apollo/client';
import client from './apollo/client';
import { LanguageProvider, useLanguage } from './contexts/LanguageContext';

// Friendly Fintech Components
import FriendlyHeader from './Components/LandingPage/FriendlyHeader';
import FriendlyHeroSection from './Components/LandingPage/FriendlyHeroSection';
import FriendlyProducts from './Components/LandingPage/FriendlyProducts';
import FriendlyHowItWorks from './Components/LandingPage/FriendlyHowItWorks';
import FriendlyAssets from './Components/LandingPage/FriendlyAssets';
import FriendlyVision from './Components/LandingPage/FriendlyVision';
import FriendlyFounder from './Components/LandingPage/FriendlyFounder';
import FriendlyFooter from './Components/LandingPage/FriendlyFooter';

// Legal pages
import TermsPage from './Components/LegalDocument/TermsPage';
import PrivacyPage from './Components/LegalDocument/PrivacyPage';
import DeletionPage from './Components/LegalDocument/DeletionPage';
import TransactionVerificationPage from './Components/Verification/TransactionVerificationPage';
import PaymentRedirectionPage from './Components/Payment/PaymentRedirectionPage';
import LinkSendPage from './Components/LinkSend/LinkSendPage';
import ReviewLinkPage from './Components/LinkSend/ReviewLinkPage';
import PortalConsole from './Components/Portal/PortalConsole';

import './FriendlyApp.css';

// The home page's tab title, in the visitor's language (the server sends the same one in the HTML).
const LANDING_TITLES = {
  es: 'Confío: pedíselo y listo',
  pt: 'Confío: peça e pronto',
  en: 'Confío: just ask, and it’s done',
  ko: 'Confío: 말만 하면 끝',
};

function LandingTitle() {
  const { language } = useLanguage();
  useEffect(() => {
    document.title = LANDING_TITLES[language] || LANDING_TITLES.es;
  }, [language]);
  return null;
}

function FriendlyApp() {
  useEffect(() => {
    // Add smooth scrolling
    document.documentElement.style.scrollBehavior = 'smooth';

    // Theme color for mobile browsers
    const metaThemeColor = document.querySelector('meta[name="theme-color"]');
    if (metaThemeColor) {
      metaThemeColor.content = '#34d399'; // Friendly green
    }

    // Fonts load from public/index.html (single path — see DESIGN.md).
  }, []);

  const backendOrigin = (() => {
    if (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') {
      return 'http://localhost:8000';
    }
    const graphqlUrl = process.env.REACT_APP_GRAPHQL_URL;
    if (graphqlUrl) {
      try {
        return new URL(graphqlUrl, window.location.origin).origin;
      } catch (error) {
        console.warn('Failed to parse REACT_APP_GRAPHQL_URL', error);
      }
    }
    return window.location.origin;
  })();
  const isLocalDevServer =
    (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') &&
    window.location.port === '3000';

  const RedirectToBackend = ({ path }) => {
    useEffect(() => {
      window.location.replace(`${backendOrigin}${path}`);
    }, [path]);
    return null;
  };

  return (
    <ApolloProvider client={client}>
      <LanguageProvider>
        <Router>
          <div className="FriendlyApp">
            <Routes>
              {['/', '/pt'].map((path) => (
              <Route key={path} path={path} element={
                <>
                  <LandingTitle />
                  <FriendlyHeader />
                  <main>
                    <FriendlyHeroSection />
                    <FriendlyProducts />
                    <FriendlyHowItWorks />
                    <FriendlyVision />
                    <FriendlyAssets />
                    <FriendlyFounder />
                  </main>
                  <FriendlyFooter />
                </>
              } />
              ))}
              <Route path="/terms" element={<TermsPage />} />
              <Route path="/privacy" element={<PrivacyPage />} />
              <Route path="/deletion" element={<DeletionPage />} />
              <Route path="/verify/:hash" element={<TransactionVerificationPage />} />
              <Route path="/pay/:id" element={<PaymentRedirectionPage />} />
              <Route path="/r/:ref" element={<LinkSendPage />} />
              <Route path="/review" element={<ReviewLinkPage />} />
              <Route
                path="/portal"
                element={isLocalDevServer ? <RedirectToBackend path="/portal" /> : <PortalConsole />}
              />
              <Route
                path="/portal/login/"
                element={<RedirectToBackend path="/portal/login/" />}
              />
              <Route
                path="/portal/logout/"
                element={<RedirectToBackend path="/portal/logout/" />}
              />
            </Routes>
          </div>
        </Router>
      </LanguageProvider>
    </ApolloProvider>
  );
}

export default FriendlyApp;
