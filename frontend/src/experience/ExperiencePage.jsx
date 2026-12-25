import { useCallback, useEffect, useRef, useState } from 'react';
import RFB from '@novnc/novnc';
import './styles.css';

const SCENARIO = 'incident-response';

async function request(path, { method = 'GET', csrfToken, key, body } = {}) {
  const headers = {};
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  if (key) headers['Idempotency-Key'] = key;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin',
    cache: 'no-store',
  });
  const contentType = response.headers.get('content-type') || '';
  const data = contentType.includes('application/json')
    ? await response.json().catch(() => null)
    : null;

  if (!response.ok || !data || typeof data !== 'object') {
    const error = new Error(data?.error?.message || data?.error || `Request failed (${response.status})`);
    error.status = response.status;
    error.code = data?.error?.code || (!data ? 'INVALID_RESPONSE' : undefined);
    throw error;
  }
  return data;
}

function displayError(error, copy) {
  if (!error) return '';
  if (
    error.code === 'INVALID_RESPONSE' ||
    error.status === 404 ||
    error.status >= 500 ||
    error instanceof TypeError
  ) {
    return copy.serviceUnavailable;
  }
  return error.message || copy.serviceUnavailable;
}

function Desktop({ leaseId, csrfToken, copy, paused }) {
  const targetRef = useRef(null);
  const [connection, setConnection] = useState('connecting');
  const [connectionError, setConnectionError] = useState('');

  useEffect(() => {
    if (paused) {
      setConnection('ending');
      return undefined;
    }

    let cancelled = false;
    let rfb;
    let reconnectTimer;
    let retryAttempts = 0;
    const maxRetryAttempts = 3;
    setConnection('connecting');
    setConnectionError('');

    function scheduleReconnect() {
      if (cancelled || reconnectTimer) return;
      if (retryAttempts >= maxRetryAttempts) {
        setConnection('disconnected');
        return;
      }
      retryAttempts += 1;
      setConnection('reconnecting');
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = undefined;
        connect();
      }, 750 * (2 ** (retryAttempts - 1)));
    }

    async function connect() {
      if (cancelled) return;
      try {
        const access = await request('/api/session/desktop-access', {
          method: 'POST',
          csrfToken,
          body: { lease_id: leaseId },
        });
        if (cancelled || !targetRef.current) return;
        if (!access.websocket_url) throw new Error('Missing desktop connection address');

        const url = new URL(access.websocket_url, window.location.href);
        if (url.protocol === 'http:') url.protocol = 'ws:';
        if (url.protocol === 'https:') url.protocol = 'wss:';
        const expectedOrigin = window.location.origin.replace(/^http/, 'ws');
        if (url.origin !== expectedOrigin) {
          const error = new Error('The desktop URL does not match this site');
          error.code = 'INVALID_SCREEN_URL';
          throw error;
        }

        let authFailed = false;
        rfb = new RFB(targetRef.current, url.href, {
          credentials: access.vnc_credentials,
          shared: false,
        });
        const currentRfb = rfb;
        rfb.scaleViewport = true;
        rfb.addEventListener('connect', () => {
          if (!cancelled) setConnection('connected');
        });
        rfb.addEventListener('disconnect', () => {
          if (cancelled || rfb !== currentRfb) return;
          rfb = undefined;
          if (!authFailed) scheduleReconnect();
        });
        rfb.addEventListener('securityfailure', () => {
          if (cancelled) return;
          authFailed = true;
          setConnection('authFailed');
        });
      } catch (error) {
        if (!cancelled) {
          setConnectionError(error.code === 'INVALID_SCREEN_URL' ? 'INVALID_SCREEN_URL' : error.message);
          if (error.code === 'INVALID_SCREEN_URL' || [401, 403, 409].includes(error.status)) {
            setConnection('error');
          } else {
            scheduleReconnect();
          }
        }
      }
    }

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      rfb?.disconnect();
    };
  }, [csrfToken, leaseId, paused]);

  const message = connection === 'error'
    ? connectionError === 'INVALID_SCREEN_URL' ? copy.invalidScreenUrl : connectionError
    : connection === 'reconnecting' ? copy.connecting : copy[connection];

  return (
    <div className="experience__desktop-wrap">
      <div className="experience__desktop" ref={targetRef} />
      {connection !== 'connected' && (
        <div className="experience__desktop-overlay" role="status" aria-live="polite">
          <span className="experience__screen-icon" aria-hidden="true">▣</span>
          <strong>{message}</strong>
        </div>
      )}
    </div>
  );
}

export default function ExperiencePage({ copy, onBack }) {
  const [csrfToken, setCsrfToken] = useState('');
  const [availability, setAvailability] = useState(null);
  const [session, setSession] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [serviceReady, setServiceReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [endingLeaseId, setEndingLeaseId] = useState(null);
  const [retryIndex, setRetryIndex] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [serverOffset, setServerOffset] = useState(0);
  const startKey = useRef(null);
  const endKey = useRef(null);

  const refresh = useCallback(async () => {
    const [available, current] = await Promise.all([
      request('/api/availability'),
      request('/api/session/current'),
    ]);
    if (typeof available.available !== 'boolean' || !('session' in current)) {
      const invalid = new Error('Invalid experience server response');
      invalid.code = 'INVALID_RESPONSE';
      throw invalid;
    }
    setAvailability(available);
    setSession(current.session);
    const serverTime = Date.parse(current.server_time);
    if (Number.isFinite(serverTime)) setServerOffset(serverTime - Date.now());

    try {
      const saved = await request('/api/session/result');
      setResult(saved.result);
    } catch (cause) {
      if (cause.status !== 409 || cause.code !== 'RESULT_PENDING') throw cause;
    }
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);

    async function initialize() {
      try {
        const data = await request('/api/browser-session', { method: 'POST' });
        if (!active) return;
        if (typeof data.csrf_token !== 'string' || !data.csrf_token) {
          const invalid = new Error('Invalid experience server response');
          invalid.code = 'INVALID_RESPONSE';
          throw invalid;
        }
        setCsrfToken(data.csrf_token);
        await refresh();
        if (active) setServiceReady(true);
      } catch (cause) {
        if (active) {
          setServiceReady(false);
          setError(cause);
        }
      } finally {
        if (active) setLoading(false);
      }
    }

    initialize();
    return () => { active = false; };
  }, [refresh, retryIndex]);

  useEffect(() => {
    if (!csrfToken) return undefined;
    const interval = window.setInterval(() => {
      refresh().then(() => {
        setServiceReady(true);
        setError(null);
      }).catch((cause) => {
        setServiceReady(false);
        setError(cause);
      });
    }, 4000);
    return () => window.clearInterval(interval);
  }, [csrfToken, refresh]);

  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(interval);
  }, []);

  async function start() {
    setBusy(true);
    setEndingLeaseId(null);
    setError(null);
    setResult(null);
    startKey.current ||= crypto.randomUUID();
    try {
      const data = await request('/api/session/start', {
        method: 'POST',
        csrfToken,
        key: startKey.current,
        body: { scenario: SCENARIO },
      });
      setSession(data.session);
      startKey.current = null;
      await refresh();
    } catch (cause) {
      setError(cause);
    } finally {
      setBusy(false);
    }
  }

  async function end() {
    if (!session?.lease_id) return;
    setBusy(true);
    setEndingLeaseId(session.lease_id);
    setError(null);
    endKey.current ||= crypto.randomUUID();
    let ended = false;
    try {
      await request('/api/session/end', {
        method: 'POST',
        csrfToken,
        key: endKey.current,
        body: { lease_id: session.lease_id },
      });
      endKey.current = null;
      await refresh();
      ended = true;
    } catch (cause) {
      setError(cause);
    } finally {
      if (!ended) setEndingLeaseId(null);
      setBusy(false);
    }
  }

  const active = session?.status === 'ACTIVE';
  const remaining = session?.expires_at
    ? Math.max(0, Math.ceil((Date.parse(session.expires_at) - now - serverOffset) / 1000))
    : null;
  const statusText = loading ? copy.serviceChecking
    : !serviceReady ? copy.serviceUnavailable
      : active ? copy.active
        : session?.status === 'PREPARING' ? copy.preparing
          : session?.status === 'RESETTING' ? copy.ending
            : availability?.available ? copy.available
              : ['ACTIVE', 'PREPARING'].includes(availability?.vm_status) ? copy.busy
                : copy.resetting;
  const resultText = result?.status === 'reset_failed' ? copy.resultResetFailed
    : result?.status === 'interrupted' ? copy.resultInterrupted
      : result?.score === null || result?.score === undefined ? copy.resultSaved
        : `${copy.resultScore}: ${result.score}`;
  const errorText = displayError(error, copy);

  return (
    <main className="experience container" aria-labelledby="experience-title">
      <button className="experience__back" type="button" onClick={onBack}>← {copy.back}</button>
      <div className="experience__intro">
        <p className="experience__eyebrow">{copy.eyebrow}</p>
        <h1 id="experience-title">{copy.title}</h1>
        <p>{copy.description}</p>
      </div>

      <section className="experience__stage" aria-label={copy.screenTitle}>
        <div className="experience__toolbar">
          <span className="experience__screen-title"><span className="experience__status-dot" />{copy.screenTitle}</span>
          {remaining !== null && active && (
            <strong className="experience__timer">{copy.remaining} {Math.floor(remaining / 60)}:{String(remaining % 60).padStart(2, '0')}</strong>
          )}
        </div>
        <div className="experience__screen">
          {active ? (
            <Desktop key={session.lease_id} leaseId={session.lease_id} csrfToken={csrfToken} copy={copy} paused={endingLeaseId === session.lease_id} />
          ) : (
            <div className="experience__placeholder" role="status" aria-live="polite">
              <span className="experience__screen-icon" aria-hidden="true">▣</span>
              <strong>{copy.screenPlaceholder}</strong>
              <span>{copy.screenHelp}</span>
            </div>
          )}
        </div>
      </section>

      <div className="experience__controls">
        <p className="experience__status" role="status" aria-live="polite">{statusText}</p>
        {errorText && errorText !== statusText && <p className="experience__error" role="alert">{errorText}</p>}
        {result && !session && (
          <p className="experience__result"><strong>{copy.resultTitle}</strong> · {resultText}</p>
        )}
        <div className="experience__actions">
          {!session && (
            <button className="experience__button" type="button" disabled={!serviceReady || !availability?.available || busy} onClick={start}>
              {result ? copy.startAgain : copy.startVm}
            </button>
          )}
          {active && (
            <button className="experience__button experience__button--secondary" type="button" disabled={busy} onClick={end}>{copy.endVm}</button>
          )}
          {!serviceReady && !loading && (
            <button className="experience__button experience__button--secondary" type="button" onClick={() => setRetryIndex((value) => value + 1)}>{copy.retry}</button>
          )}
        </div>
        <p className="experience__note">{copy.practiceOnly}</p>
      </div>
    </main>
  );
}
