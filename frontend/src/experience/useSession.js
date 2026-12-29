import { useCallback, useEffect, useRef, useState } from 'react';
import { readRestoringStatus, readVmConsent, saveRestoringStatus, saveVmConsent } from '../shared/tabSession.js';
import { fetchResult, fetchSession, request } from './sessionApi.js';
import { canStart, experiencePhase, remainingSeconds, vmState } from './sessionState.js';

const POLL_INTERVAL = 4000;

export default function useSession() {
  const [csrfToken, setCsrfToken] = useState('');
  const [now, setNow] = useState(Date.now);
  const [snapshot, setSnapshot] = useState({});
  const { availability, session, result, serverOffset = 0 } = snapshot;
  const [serviceStatus, setServiceStatus] = useState('serviceChecking');
  const [operation, setOperation] = useState(null);
  const [failure, setFailure] = useState(null);
  const [endedLeaseId, setEndedLeaseId] = useState(null);
  const [retryIndex, setRetryIndex] = useState(0);
  const [consentedLeaseId, setConsentedLeaseId] = useState(readVmConsent);
  const [lastSessionStatus, setLastSessionStatus] = useState(readRestoringStatus);
  const [hadSession, setHadSession] = useState(lastSessionStatus === 'RESETTING');
  const startKey = useRef(null);
  const endRequest = useRef(null);
  const refreshEpoch = useRef(0);
  const refreshing = useRef(false);
  const hasResultApi = useRef(true);

  useEffect(() => saveVmConsent(consentedLeaseId), [consentedLeaseId]);

  // Ignore pre-mutation responses and don't overlap slow polls.
  const refresh = useCallback(async () => {
    if (refreshing.current) return;
    refreshing.current = true;
    const epoch = refreshEpoch.current;
    try {
      const { availability, session, serverTime } = await fetchSession();
      if (epoch !== refreshEpoch.current) return;

      const receivedAt = Date.now();
      const state = vmState(availability);
      if (session) {
        setHadSession(true);
        hasResultApi.current = true;
      } else if (state === 'ACTIVE' || state === 'PREPARING') {
        setHadSession(false);
      }
      // The server can clear the lease before the first reset poll.
      if (session || state !== 'RESETTING') setLastSessionStatus(session?.status ?? null);

      let result = null;
      if (hasResultApi.current && (state === 'ERROR' || (!session && state === 'READY'))) {
        const response = await fetchResult();
        if (epoch !== refreshEpoch.current) return;
        hasResultApi.current = response.supported;
        result = response.result;
      }

      setNow(receivedAt);
      setSnapshot(previous => ({
        availability, session, result,
        serverOffset: Number.isFinite(serverTime) ? serverTime - receivedAt : previous.serverOffset,
      }));
      setServiceStatus(null);
      const canResume = ['PREPARING', 'ACTIVE'].includes(session?.status) &&
        state !== 'ERROR' && state !== 'RESETTING';
      setConsentedLeaseId(id => canResume && id === session.lease_id ? id : null);
    } catch {
      if (epoch === refreshEpoch.current) setServiceStatus('serviceUnavailable');
    } finally {
      if (epoch === refreshEpoch.current) refreshing.current = false;
    }
  }, []);

  useEffect(() => {
    const epoch = refreshEpoch.current;
    setServiceStatus('serviceChecking');
    setFailure(null);
    setCsrfToken('');
    hasResultApi.current = true;

    async function initialize() {
      if (epoch !== refreshEpoch.current) return;
      try {
        const { csrf_token } = await request('/api/browser-session', { method: 'POST' });
        if (epoch !== refreshEpoch.current) return;
        if (typeof csrf_token !== 'string' || !csrf_token) throw new Error('Invalid session');
        setCsrfToken(csrf_token);
        await refresh();
      } catch {
        if (epoch === refreshEpoch.current) setServiceStatus('serviceUnavailable');
      }
    }

    queueMicrotask(initialize);
    return () => {
      refreshEpoch.current++;
      refreshing.current = false;
    };
  }, [refresh, retryIndex]);

  useEffect(() => {
    if (!csrfToken || operation) return;
    const timer = window.setInterval(refresh, POLL_INTERVAL);
    return () => window.clearInterval(timer);
  }, [csrfToken, operation, refresh]);

  const remaining = remainingSeconds(session?.expires_at, now + serverOffset);
  const ticking = session?.status === 'ACTIVE' && remaining > 0;

  useEffect(() => {
    if (!ticking) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);

  const phase = serviceStatus ?? operation ?? experiencePhase({
    availability, session, result, remaining, endedLeaseId, lastSessionStatus,
  });
  const needsConsent = (phase === 'active' || phase === 'preparing') &&
    session.lease_id !== consentedLeaseId;
  const canBegin = canStart(phase, availability);

  useEffect(() => saveRestoringStatus(phase), [phase]);

  useEffect(() => {
    if (phase !== 'expired') return;
    setConsentedLeaseId(null);
    refresh();
  }, [phase, refresh]);

  useEffect(() => setFailure(null), [session?.lease_id, session?.status, availability?.available]);

  async function submit(action) {
    const starting = action === 'start';
    if (operation || !csrfToken || (starting ? !canBegin : phase !== 'active')) return;
    setFailure(null);
    setOperation(starting ? 'starting' : 'ending');
    const epoch = ++refreshEpoch.current;
    refreshing.current = false;

    // A retry of the same operation must use the same idempotency key.
    if (starting) {
      startKey.current ??= crypto.randomUUID();
    } else {
      setConsentedLeaseId(null);
      if (endRequest.current?.lease !== session.lease_id) {
        endRequest.current = { lease: session.lease_id, key: crypto.randomUUID() };
      }
    }
    try {
      const data = await request('/api/session/' + action, {
        method: 'POST',
        csrfToken,
        key: starting ? startKey.current : endRequest.current.key,
        body: starting ? { scenario: 'incident-response' } : { lease_id: session.lease_id },
      });
      if (epoch !== refreshEpoch.current) return;
      if (starting) {
        if (!data?.session?.lease_id) throw new Error('Missing lease');
        setHadSession(true);
        setLastSessionStatus(data.session.status);
        hasResultApi.current = true;
        startKey.current = null;
        setEndedLeaseId(null);
        setSnapshot(previous => ({ ...previous, session: data.session, result: null }));
        setConsentedLeaseId(data.session.lease_id);
      } else {
        setEndedLeaseId(session.lease_id);
        setLastSessionStatus('ENDED');
      }
    } catch (cause) {
      if (epoch !== refreshEpoch.current) return;
      if (starting && cause.status === 409) startKey.current = null;
      if (!['VM_BUSY', 'VM_NOT_READY', 'SESSION_EXPIRED'].includes(cause.code)) {
        setFailure(starting ? 'startFailed' : 'endFailed');
      }
    } finally {
      if (epoch === refreshEpoch.current) {
        await refresh();
        if (epoch === refreshEpoch.current) setOperation(null);
      }
    }
  }

  function confirmConsent() {
    if (needsConsent) setConsentedLeaseId(session.lease_id);
    else submit('start');
  }

  return {
    phase, remaining, csrfToken, canBegin, needsConsent,
    leaseId: session?.lease_id,
    failure: serviceStatus ? null : failure,
    restarting: canBegin && (hadSession || Boolean(result)),
    confirmConsent,
    endSession: () => submit('end'),
    retry: () => setRetryIndex(value => value + 1),
  };
}
