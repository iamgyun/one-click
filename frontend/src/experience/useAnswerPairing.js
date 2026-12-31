import { useEffect, useRef, useState } from 'react';
import { ANSWER_CONTRACT, fetchAnswerStatus, issueAnswerCode } from './sessionApi.js';
import { remainingSeconds } from './sessionState.js';

const initial = { status: 'checking', issuing: false, error: null, grant: null, expired: false };

function issueError(code) {
  if (code === 'RATE_LIMITED') return 'rateLimited';
  if (code === 'CONTRACT_NOT_PINNED' || code === 'CONTRACT_VERSION_MISMATCH') return 'unsupported';
  if (code === 'SESSION_NOT_ACTIVE' || code === 'SESSION_EXPIRED') return 'inactive';
  return 'issueFailed';
}

// The VM receives the submission token. This tab only needs a short-lived code
// and a yes/no receipt, independent of desktop and lifecycle polling.
export default function useAnswerPairing(session, csrfToken, serverNow, remaining) {
  const { session_id: sessionId, lease_id: leaseId, contract_version: contractVersion } = session ?? {};
  const enabled = Boolean(sessionId && leaseId && csrfToken && contractVersion === ANSWER_CONTRACT);
  const owner = useRef(null);
  const [state, setState] = useState(initial);

  useEffect(() => {
    if (!enabled) {
      setState(initial);
      return;
    }
    const scope = { sessionId, leaseId, contractVersion, csrfToken, verifying: false };
    owner.current = scope;
    setState({ ...initial, leaseId });
    let timer;

    async function poll() {
      const verifying = scope.verifying;
      let status;
      try {
        status = await fetchAnswerStatus(scope);
      } catch {
        status = 'unavailable';
      }
      if (owner.current !== scope || verifying !== scope.verifying) return;
      if (status === 'submitted') {
        // A late issue response must never bring back an already consumed code.
        owner.current = null;
        setState({ ...initial, leaseId, status });
        return;
      }
      if (verifying) status = 'unavailable';
      setState(current => current.status === status ? current : { ...current, status });
      timer = window.setTimeout(poll, 4000);
    }

    // After a submission conflict only a fresh receipt can resolve the status.
    scope.verifySubmission = () => {
      scope.verifying = true;
      window.clearTimeout(timer);
      poll();
    };
    poll();
    return () => {
      owner.current = null;
      window.clearTimeout(timer);
    };
  }, [enabled, sessionId, leaseId, contractVersion, csrfToken]);

  const current = enabled && state.leaseId === leaseId ? state : initial;
  const { grant, issuing, error, expired } = current;
  const seconds = grant ? Math.min(120, remaining, remainingSeconds(grant.expiresAt, serverNow)) : 0;

  useEffect(() => {
    if (grant && !seconds) {
      setState(previous => previous.grant === grant ? { ...previous, grant: null, expired: true } : previous);
    }
  }, [grant, seconds]);

  async function issue() {
    const scope = owner.current;
    if (!scope || scope.leaseId !== leaseId || scope.issuing || scope.verifying || current.status !== 'not_submitted') return;
    scope.issuing = true;
    setState(previous => ({ ...previous, issuing: true, error: null }));
    try {
      const next = await issueAnswerCode(scope);
      if (owner.current === scope) {
        setState(previous => ({ ...previous, issuing: false, grant: next, expired: false }));
      }
    } catch (cause) {
      if (owner.current !== scope) return;
      if (cause.code === 'RESULT_ALREADY_SUBMITTED') {
        setState({ ...initial, leaseId });
        scope.verifySubmission();
        return;
      }
      // A lost response may have rotated the old code. Never reissue automatically.
      setState(previous => ({
        ...previous, issuing: false,
        grant: cause.code === 'RATE_LIMITED' ? previous.grant : null,
        error: issueError(cause.code),
      }));
    } finally {
      scope.issuing = false;
    }
  }

  return {
    status: enabled ? current.status : 'unsupported', issuing, issue, error,
    code: seconds > 0 && !issuing ? grant.code : null, seconds,
    expired, reissue: Boolean(grant || expired || error),
  };
}
