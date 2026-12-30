import { useEffect, useState } from 'react';
import { translations } from './shared/translations.js';
import LanguageSwitcher from './shared/LanguageSwitcher.jsx';
import StartPage from './shared/home/StartPage.jsx';
import ExperiencePage from './experience/ExperiencePage.jsx';
import InputRecordingConsent from './shared/InputRecordingConsent.jsx';
import { readEntryConsent, saveEntryConsent, saveVmConnection } from './shared/tabSession.js';
import { entryView, recordingConsentRequired, startView } from './shared/recordingFeature.js';

const requiresRecordingConsent = recordingConsentRequired(import.meta.env?.VITE_INPUT_RECORDING_ENABLED);

export default function App() {
  const [language, setLanguage] = useState(() => {
    try {
      return localStorage.getItem('oneclick-language') === 'ko' ? 'ko' : 'en';
    } catch {
      return 'en';
    }
  });
  const [view, setView] = useState(() => entryView(window.location.hash, readEntryConsent(), requiresRecordingConsent));
  const copy = translations[language];

  useEffect(() => {
    saveEntryConsent(requiresRecordingConsent && view === 'experience');
    if (view !== 'experience') saveVmConnection(null);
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
    const syncView = () => setView(current => entryView(window.location.hash, current === 'experience', requiresRecordingConsent));
    window.addEventListener('hashchange', syncView);
    return () => window.removeEventListener('hashchange', syncView);
  }, []);

  function openExperience() {
    window.location.hash = 'experience';
    setView('experience');
  }

  function startExperience() {
    if (startView(requiresRecordingConsent) === 'experience') openExperience();
    else setView('consent');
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
        <ExperiencePage
          copy={copy.experience}
          consentCopy={copy.recordingConsent}
          requiresRecordingConsent={requiresRecordingConsent}
          onBack={closeExperience}
        />
      ) : (
        <StartPage copy={copy} onStart={startExperience} />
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
