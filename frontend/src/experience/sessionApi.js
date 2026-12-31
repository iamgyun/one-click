export async function request(path, { method = 'GET', csrfToken, key, body } = {}) {
  const headers = {};
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  if (key) headers['Idempotency-Key'] = key;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const response = await fetch(path, {
    method,
    headers,
    body: JSON.stringify(body),
    credentials: 'same-origin',
    cache: 'no-store',
    signal: AbortSignal.timeout(10000),
    redirect: 'error',
  });
  const contentType = response.headers.get('content-type') || '';
  const data = contentType.includes('application/json')
    ? await response.json().catch(() => null)
    : null;

  if (response.status === 204 && path === '/api/session/end') return null;
  if (!response.ok || !data || typeof data !== 'object' || Array.isArray(data)) {
    const error = new Error(`Request failed (${response.status})`);
    error.status = response.status;
    error.code = data?.error?.code || (!data ? 'INVALID_RESPONSE' : undefined);
    throw error;
  }
  return data;
}

export function desktopUrl(address, leaseId, location) {
  if (!address) return null;
  const url = new URL(address, location.href);
  if (url.protocol === 'http:') url.protocol = 'ws:';
  if (url.protocol === 'https:') url.protocol = 'wss:';

  const expectedOrigin = location.origin.replace(/^http/, 'ws');
  if (url.origin !== expectedOrigin || url.username || url.password || url.hash) return null;
  // Safari 16 supports iteration but lacks URLSearchParams.size.
  if (url.pathname !== '/ws/desktop' || Array.from(url.searchParams).length !== 1) return null;
  return url.searchParams.get('lease_id') === leaseId ? url.href : null;
}

export async function fetchSession() {
  // The server clock belongs to /current. Availability may arrive seconds later.
  const [availability, { current, receivedAt }] = await Promise.all([
    request('/api/availability'),
    request('/api/session/current').then(current => ({ current, receivedAt: Date.now() })),
  ]);
  const { session } = current;
  if (typeof availability.available !== 'boolean' ||
      (session !== null && (!session?.lease_id || !session.status))) {
    throw new Error('Invalid session state');
  }

  const serverTime = Date.parse(current.server_time);
  if (session?.status === 'ACTIVE' && !Number.isFinite(serverTime)) {
    throw new Error('Missing server time');
  }
  return { availability, session, serverTime, receivedAt };
}

export async function fetchResult() {
  try {
    const { result } = await request('/api/session/result');
    return { supported: true, result: result ?? null };
  } catch (error) {
    // Older servers have no result endpoint. A pending result can be polled again.
    if (error.status === 404 || error.status === 405) return { supported: false, result: null };
    if (error.code === 'RESULT_PENDING') return { supported: true, result: null };
    throw error;
  }
}

export const ANSWER_CONTRACT = 'incident-response.v1';

function validId(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function requireAnswerSession({ sessionId, leaseId, contractVersion }) {
  if (!validId(sessionId) || !validId(leaseId) || contractVersion !== ANSWER_CONTRACT) {
    throw new Error('Invalid answer session');
  }
}

function sameAnswerSession(data, sessionId, leaseId) {
  return data?.session_id === sessionId && data.lease_id === leaseId &&
    data.contract_version === ANSWER_CONTRACT;
}

function validExpiry(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)$/.test(value)) return false;
  const time = Date.parse(value);
  // Date.parse normalizes some invalid calendar dates, such as February 30.
  return Number.isFinite(time) && new Date(time).toISOString().startsWith(value.slice(0, 19));
}

export async function issueAnswerCode(session) {
  requireAnswerSession(session);
  const { sessionId, leaseId, contractVersion, csrfToken } = session;
  if (!csrfToken) throw new Error('Missing CSRF token');
  const data = await request('/api/session/answer-pairings', {
    method: 'POST', csrfToken,
    body: { session_id: sessionId, lease_id: leaseId, contract_version: contractVersion },
  });
  const { pairing_code: code, pairing_expires_at: expiresAt } = data;
  if (!sameAnswerSession(data, sessionId, leaseId) || !validExpiry(expiresAt) ||
      typeof code !== 'string' || !/^[0123456789ABCDEFGHJKMNPQRSTVWXYZ]{12}$/.test(code)) {
    throw new Error('Invalid pairing response');
  }
  return { code, expiresAt };
}

// Missing or mismatched receipts must never be treated as an explicit non-submission.
function answerStatus(submission, sessionId, leaseId) {
  if (submission === null) return 'not_submitted';
  if (submission?.status === 'submitted' && sameAnswerSession(submission, sessionId, leaseId)) {
    return 'submitted';
  }
  return null;
}

export async function fetchAnswerStatus(session) {
  requireAnswerSession(session);
  const { sessionId, leaseId } = session;
  const { submission } = await request(`/api/session/answers?session_id=${encodeURIComponent(sessionId)}`);
  const status = answerStatus(submission, sessionId, leaseId);
  if (!status) throw new Error('Invalid submission response');
  return status;
}

export function resultAnswerStatus(result) {
  if (!validId(result?.session_id) || !validId(result.lease_id) || result.scoring_pending) return null;
  const status = answerStatus(result.game_result, result.session_id, result.lease_id);
  if (!status || result.answer_status !== status) return null;
  const restored = status === 'submitted' ? 'completed' : 'interrupted';
  return result.status === restored || result.status === 'reset_failed' ? status : null;
}
