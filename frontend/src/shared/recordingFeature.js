// Only a verified no-recording build may skip the input recording consent.
// Missing, empty, and malformed build flags fail closed.
export function recordingConsentRequired(value) {
  return value !== 'false';
}

export function entryView(hash, consented, requiresRecordingConsent) {
  if (hash !== '#experience') return 'home';
  return !requiresRecordingConsent || consented ? 'experience' : 'consent';
}

export function startView(requiresRecordingConsent) {
  return requiresRecordingConsent ? 'consent' : 'experience';
}
