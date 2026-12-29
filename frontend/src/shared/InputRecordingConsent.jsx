import { useEffect, useId, useRef, useState } from 'react';
import './input-recording-consent.css';

export default function InputRecordingConsent({ copy, confirmLabel, onConfirm, onCancel, canConfirm = true, notice }) {
  const dialogRef = useRef(null);
  const titleRef = useRef(null);
  const [checked, setChecked] = useState(false);
  const canSubmit = checked && canConfirm;
  const titleId = useId();
  const noticeId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    const previousFocus = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    dialog.showModal();
    titleRef.current.focus();
    document.body.style.overflow = 'hidden';
    return () => {
      dialog.close();
      document.body.style.overflow = previousOverflow;
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus();
    };
  }, []);

  function submit(event) {
    event.preventDefault();
    if (canSubmit) onConfirm();
  }

  return (
    <dialog
      className="recording-consent"
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); onCancel(); }}
    >
      <form className="recording-consent__form" onSubmit={submit}>
        <div className="recording-consent__heading">
          <h2 id={titleId} ref={titleRef} tabIndex={-1}>{copy.title}</h2>
        </div>

        <div className="recording-consent__body" tabIndex={0} role="region" aria-label={copy.title}>
          <p className="recording-consent__intro">{copy.intro}</p>
          <dl className="recording-consent__details">
            {copy.items.map(({ label, text }) => (
              <div className="recording-consent__row" key={label}>
                <dt>{label}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="recording-consent__footer">
          <label className="recording-consent__check">
            <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} required />
            <span>{copy.agreement}</span>
          </label>
          {notice && <p className="recording-consent__notice" id={noticeId} role="status">{notice}</p>}
          <div className="recording-consent__actions">
            <button className="recording-consent__cancel" type="button" onClick={onCancel}>{copy.cancel}</button>
            <button
              className="recording-consent__confirm"
              type="submit"
              disabled={!canSubmit}
              aria-describedby={notice ? noticeId : undefined}
            >
              {confirmLabel}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
