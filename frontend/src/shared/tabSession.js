// Bump the version when the scope or wording of the consent changes.
const ENTRY_KEY = 'oneclick-consent-keylogger-v2-entry';
const VM_KEY = 'oneclick-consent-keylogger-v2-lease';
const VM_CONNECTION_KEY = 'oneclick-vm-connection-lease';
const RESTORING_KEY = 'oneclick-vm-restoring';

function read(key) {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key, value) {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // React state still works when the browser blocks storage.
  }
}

export function readEntryConsent() {
  return read(ENTRY_KEY) === 'accepted';
}

export function saveEntryConsent(accepted) {
  write(ENTRY_KEY, accepted ? 'accepted' : null);
  if (!accepted) write(VM_KEY, null);
}

export function readVmConsent() {
  return readEntryConsent() ? read(VM_KEY) : null;
}

export function saveVmConsent(leaseId) {
  write(VM_KEY, leaseId);
}

export function readVmConnection() {
  // Duplicating a tab may clone sessionStorage. Only a reload of the original
  // document may resume its connection without another explicit user action.
  const navigation = window.performance?.getEntriesByType?.('navigation')?.[0];
  return navigation?.type === 'reload' ? read(VM_CONNECTION_KEY) : null;
}

export function saveVmConnection(leaseId) {
  write(VM_CONNECTION_KEY, leaseId);
}

export function readRestoringStatus() {
  return read(RESTORING_KEY) === '1' ? 'RESETTING' : null;
}

export function saveRestoringStatus(phase) {
  if (phase === 'serviceChecking' || phase === 'serviceUnavailable') return;
  // A reload can happen before the server reports the first RESETTING state.
  const awaitingReset = ['ending', 'expired', 'resetting'].includes(phase);
  write(RESTORING_KEY, awaitingReset ? '1' : null);
}
