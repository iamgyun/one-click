import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import Icon from '../shared/Icon.jsx';
import InputRecordingConsent from '../shared/InputRecordingConsent.jsx';
import Desktop from './Desktop.jsx';
import { fitDesktop } from './desktopClient.js';
import StateArt from './StateArt.jsx';
import useSession from './useSession.js';
import './styles.css';

function formatTime(seconds) {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`;
}

export default function ExperiencePage({ copy, consentCopy, requiresRecordingConsent = true, onBack }) {
  const {
    phase, remaining, csrfToken, leaseId, failure, canBegin, restarting,
    needsConsent, needsConnection, desktopAllowed, desktopReplaced, onDesktopReplaced,
    confirmConsent, connectDesktop, endSession, retry,
  } = useSession({ requiresRecordingConsent });
  const [consentOpen, setConsentOpen] = useState(false);
  const [connection, setConnection] = useState('connecting');
  const screenRef = useRef(null);
  const active = phase === 'active';
  const showDesktop = desktopAllowed;
  const canOpenConsent = needsConsent || canBegin;
  const canConfirm = Boolean(csrfToken) && canOpenConsent;
  const canRetry = phase === 'serviceUnavailable';
  const startLabel = restarting ? copy.startAgain : copy.startVm;

  let screenPhase = phase;
  if (needsConsent) screenPhase = 'consent';
  else if (needsConnection) screenPhase = desktopReplaced ? 'replaced' : 'connectionReady';
  else if (showDesktop && connection !== 'connected') screenPhase = connection;
  const title = needsConsent ? consentCopy.required : copy[screenPhase];

  useLayoutEffect(() => {
    if (screenPhase === 'active') return fitDesktop(screenRef.current);
  }, [screenPhase, leaseId]);

  useEffect(() => {
    if (!showDesktop) setConnection('connecting');
  }, [showDesktop]);

  function handleConfirm() {
    if (!canConfirm) return;
    setConsentOpen(false);
    confirmConsent();
  }

  const practiceNote = (
    <p className="experience__note"><Icon name="shield" size={15} />{copy.practiceOnly}</p>
  );

  return (
    <main className="experience container" aria-labelledby="experience-title">
      <button className="experience__back" type="button" onClick={onBack}>
        <Icon name="back" size={16} />{copy.back}
      </button>
      <div className="experience__intro">
        <p className="experience__eyebrow">{copy.eyebrow}</p>
        <h1 id="experience-title">{copy.title}</h1>
        <p>{copy.description}</p>
      </div>

      <section className="experience__stage" aria-label={copy.screenTitle}>
        <div className="experience__toolbar">
          <span className="experience__screen-title">
            <Icon name="monitor" size={19} />{copy.screenTitle}
          </span>
          {practiceNote}
          {active && (
            <strong className="experience__timer">
              <Icon name="clock" size={16} />{copy.remaining} {formatTime(remaining)}
            </strong>
          )}
        </div>
        <div className="experience__screen" ref={screenRef}>
          {showDesktop && (
            <Desktop
              key={leaseId}
              leaseId={leaseId}
              csrfToken={csrfToken}
              onConnection={setConnection}
              onReplaced={onDesktopReplaced}
            />
          )}
          {screenPhase !== 'active' && (
            <div className={showDesktop ? 'experience__desktop-overlay' : 'experience__placeholder'}>
              <StateArt phase={screenPhase} />
              <strong>{title}</strong>
            </div>
          )}
        </div>
      </section>

      <div className="experience__controls">
        <p className="experience__status" role="status" aria-atomic="true">
          {screenPhase === 'active' && <strong>{copy.active} · </strong>}
          {needsConsent ? consentCopy.beforeConnection : copy.help[screenPhase]}
        </p>
        {active && <p className="experience__visibility-note">{copy.hiddenSessionNotice}</p>}
        {failure && (
          <p className="experience__error" role="alert">
            <Icon name="error" size={17} />{copy[failure]}
          </p>
        )}
        {(canOpenConsent || needsConnection || active || canRetry) && (
          <div className="experience__actions">
            {canOpenConsent && (
              <button
                className="action-button experience__button"
                type="button"
                onClick={requiresRecordingConsent ? () => setConsentOpen(true) : confirmConsent}
                disabled={!requiresRecordingConsent && !canConfirm}
              >
                <Icon name={restarting ? 'retry' : 'monitor'} size={19} />
                {needsConsent ? consentCopy.connect : startLabel}
                {canBegin && !restarting && <Icon name="arrow" />}
              </button>
            )}
            {needsConnection && (
              <button
                className="action-button experience__button"
                type="button"
                onClick={connectDesktop}
                disabled={!csrfToken}
              >
                <Icon name="monitor" size={19} />{desktopReplaced ? copy.reconnectHere : copy.connectVm}
              </button>
            )}
            {active && (
              <button
                className="action-button experience__button experience__button--secondary"
                type="button"
                onClick={endSession}
              >
                <Icon name="stop" size={19} />{copy.endVm}
              </button>
            )}
            {canRetry && (
              <button className="action-button experience__button" type="button" onClick={retry}>
                <Icon name="retry" size={19} />{copy.retry}
              </button>
            )}
          </div>
        )}
        {practiceNote}
        {screenPhase === 'active' && <p className="experience__touch">{copy.touch}</p>}
      </div>
      {requiresRecordingConsent && consentOpen && (
        <InputRecordingConsent
          key={needsConsent ? leaseId : 'start'}
          copy={consentCopy}
          confirmLabel={needsConsent ? consentCopy.connect : consentCopy.start}
          onConfirm={handleConfirm}
          onCancel={() => setConsentOpen(false)}
          canConfirm={canConfirm}
          notice={canConfirm ? undefined : title}
        />
      )}
    </main>
  );
}
