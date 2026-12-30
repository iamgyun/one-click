// The API owns allocation and reset. A client timer may stop input, never free a VM.
export function remainingSeconds(expiresAt, serverNow) {
  const expires = typeof expiresAt === 'string' ? Date.parse(expiresAt) : NaN;
  if (!Number.isFinite(expires) || !Number.isFinite(serverNow)) return null;
  return Math.max(0, Math.ceil((expires - serverNow) / 1000));
}

export function vmState(availability) {
  return availability?.state ?? availability?.vm_status;
}

export function experiencePhase({
  availability, session, result, resultFailed, remaining, endedLeaseId, lastSessionStatus,
}) {
  const state = vmState(availability);
  if (state === 'ERROR') return result?.status === 'reset_failed' ? 'resultResetFailed' : 'vmError';
  // A new VM also reports RESETTING before its first readiness check.
  if (state === 'RESETTING' || session?.status === 'RESETTING') {
    const afterSession = ['ACTIVE', 'ENDED', 'EXPIRED', 'RESETTING'].includes(session?.status ?? lastSessionStatus);
    return afterSession ? 'resetting' : 'waiting';
  }

  if (session) {
    if (endedLeaseId && session.lease_id === endedLeaseId) return 'ending';
    if (session.status === 'EXPIRED') return 'expired';
    if (session.status === 'ENDED') return 'ending';
    if (session.status === 'PREPARING') return 'preparing';
    if (session.status !== 'ACTIVE' || !Number.isFinite(remaining)) return 'serviceUnavailable';
    return remaining === 0 ? 'expired' : 'active';
  }

  if (state === 'ACTIVE' || state === 'PREPARING') return 'busy';
  if (result?.status === 'reset_failed') return 'resultResetFailed';
  if (result?.status === 'interrupted' && result.reason === 'PREPARATION_TIMEOUT') return 'preparationFailed';
  if (result?.status === 'interrupted' && result.reason === 'RECONNECT_TIMEOUT') return 'resultConnectionTimeout';
  if (result?.status === 'interrupted') return 'resultInterrupted';
  if (!availability?.available || state !== 'READY') return 'serviceUnavailable';
  if (!result) return resultFailed ? 'resultUnavailable' : 'available';
  if (['completed', 'saved'].includes(result.status)) return 'resultSaved';
  return 'resultUnavailable';
}

export function canStart(phase, availability) {
  return availability?.available === true && vmState(availability) === 'READY'
    && ['available', 'resultSaved', 'resultInterrupted', 'resultConnectionTimeout',
      'resultUnavailable', 'preparationFailed'].includes(phase);
}
