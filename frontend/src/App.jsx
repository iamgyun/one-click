import { useEffect, useState } from 'react';
import { translations } from './shared/translations.js';
import LanguageSwitcher from './shared/LanguageSwitcher.jsx';
import StartPage from './shared/home/StartPage.jsx';
import ExperiencePage from './experience/ExperiencePage.jsx';
import InputRecordingConsent from './shared/InputRecordingConsent.jsx';
import { readEntryConsent, saveEntryConsent } from './shared/tabSession.js';

function viewFromHash(consented) {
  if (window.location.hash !== '#experience') return 'home';
  return consented ? 'experience' : 'consent';
}

export default function App() {
  const [language, setLanguage] = useState(() => {
    try {
      return localStorage.getItem('oneclick-language') === 'ko' ? 'ko' : 'en';
    } catch {
      return 'en';
    }
  });
  const [view, setView] = useState(() => viewFromHash(readEntryConsent()));
  const copy = translations[language];

  useEffect(() => {
    saveEntryConsent(view === 'experience');
  }, [view]);

  useEffect(() => {
    document.documentElement.lang = language;
    try {
      localStorage.setItem('oneclick-language', language);
    } catch {
      // Language switching still works when browser storage is unavailable.
    }
  }, [language]);

  useEffect(() => {
    const syncView = () => setView(current => viewFromHash(current === 'experience'));
    window.addEventListener('hashchange', syncView);
    return () => window.removeEventListener('hashchange', syncView);
  }, []);

  function openExperience() {
    window.location.hash = 'experience';
    setView('experience');
  }

  function closeExperience() {
    window.location.hash = '';
    setView('home');
  }

  return (
    <>
      <header className="site-header">
        <div className="container site-header__inner">
          <a className="brand" href="/" aria-label={copy.homeLabel}>
            ONECLICK
            <svg
              width="14"
              height="14"
              viewBox="0 0 16 16"
              fill="currentColor"
              aria-hidden="true"
              focusable="false"
            >
              <path d="M2.5 1 14 8.5l-4.3.7 1.8 4.2-2.2 1-1.8-4.2-2.6 3L2.5 1Z" />
            </svg>
          </a>
          <LanguageSwitcher language={language} onChange={setLanguage} label={copy.language} />
        </div>
      </header>
      {view === 'experience' ? (
        <ExperiencePage copy={copy.experience} consentCopy={copy.recordingConsent} onBack={closeExperience} />
      ) : (
        <StartPage copy={copy} onStart={() => setView('consent')} />
      )}
      {view === 'consent' && (
        <InputRecordingConsent
          copy={copy.recordingConsent}
          confirmLabel={copy.recordingConsent.continue}
          onConfirm={openExperience}
          onCancel={closeExperience}
        />
      )}
    </>
  );
}
