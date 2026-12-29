// Enable this only for a VM image that actually contains the input recording demo.
// Vite exposes the value at build time; an absent flag keeps the report demo truthful.
export function recordingConsentRequired(value) {
  return value === 'true';
}

export function entryView(hash, consented, requiresRecordingConsent) {
  if (hash !== '#experience') return 'home';
  return !requiresRecordingConsent || consented ? 'experience' : 'consent';
}

export function startView(requiresRecordingConsent) {
  return requiresRecordingConsent ? 'consent' : 'experience';
}
