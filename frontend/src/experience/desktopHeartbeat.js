import { request } from './sessionApi.js';

const HEARTBEAT_INTERVAL_MS = 15_000;

// Only a visible, connected desktop may keep an ACTIVE lease alive. A closed
// tab, suspended page or disconnected noVNC client stops refreshing presence.
export function createDesktopHeartbeat({
  leaseId,
  csrfToken,
  send = request,
  page = document,
  browser = window,
}) {
  let connected = false;
  let pageHidden = false;
  let closed = false;
  let pending = false;
  let timer;

  function beat() {
    if (closed || !connected || pageHidden || page.visibilityState === 'hidden' || pending) return;
    pending = true;
    Promise.resolve(send('/api/session/heartbeat', {
      method: 'POST',
      csrfToken,
      body: { lease_id: leaseId },
    })).catch(() => {
      // The backend's absolute lease deadline and reconnect grace are authoritative.
    }).finally(() => { pending = false; });
  }

  function onVisibilityChange() {
    if (page.visibilityState !== 'hidden') beat();
  }

  function onPageHide() { pageHidden = true; }
  function onPageShow() {
    pageHidden = false;
    beat();
  }

  page.addEventListener('visibilitychange', onVisibilityChange);
  browser.addEventListener('pagehide', onPageHide);
  browser.addEventListener('pageshow', onPageShow);

  return {
    connected() {
      if (closed || connected) return;
      connected = true;
      timer = browser.setInterval(beat, HEARTBEAT_INTERVAL_MS);
      beat();
    },
    disconnected() {
      connected = false;
      browser.clearInterval(timer);
      timer = undefined;
    },
    close() {
      if (closed) return;
      closed = true;
      connected = false;
      browser.clearInterval(timer);
      page.removeEventListener('visibilitychange', onVisibilityChange);
      browser.removeEventListener('pagehide', onPageHide);
      browser.removeEventListener('pageshow', onPageShow);
    },
  };
}
