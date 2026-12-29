import { useEffect, useRef } from 'react';
import { request } from './sessionApi.js';

const RETRY_DELAYS = [750, 1500, 3000];

function desktopUrl(address, leaseId) {
  if (!address) return null;
  const url = new URL(address, window.location.href);
  if (url.protocol === 'http:') url.protocol = 'ws:';
  if (url.protocol === 'https:') url.protocol = 'wss:';

  const expectedOrigin = window.location.origin.replace(/^http/, 'ws');
  if (url.origin !== expectedOrigin || url.username || url.password || url.hash) return null;
  if (url.pathname !== '/ws/desktop' || url.searchParams.size !== 1) return null;
  return url.searchParams.get('lease_id') === leaseId ? url.href : null;
}

export default function Desktop({ leaseId, csrfToken, onConnection }) {
  const targetRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    let rfb;
    let reconnectTimer;
    let attempts = 0;
    onConnection('connecting');

    function scheduleReconnect() {
      if (cancelled || reconnectTimer) return;
      if (attempts >= RETRY_DELAYS.length) {
        onConnection('disconnected');
        return;
      }
      onConnection('reconnecting');
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = undefined;
        connect();
      }, RETRY_DELAYS[attempts++]);
    }

    async function connect() {
      if (cancelled) return;
      try {
        const [{ default: RFB }, access] = await Promise.all([
          import('@novnc/novnc'),
          request('/api/session/desktop-access', {
            method: 'POST',
            csrfToken,
            body: { lease_id: leaseId },
          }),
        ]);
        if (cancelled || !targetRef.current) return;
        const url = desktopUrl(access.websocket_url, leaseId);
        if (!url) {
          onConnection('invalidScreenUrl');
          return;
        }

        const client = new RFB(targetRef.current, url, {
          credentials: access.vnc_credentials,
          shared: false,
        });
        rfb = client;
        client.scaleViewport = true;
        client.addEventListener('connect', () => {
          if (cancelled || rfb !== client) return;
          attempts = 0;
          onConnection('connected');
        });
        client.addEventListener('disconnect', () => {
          if (cancelled || rfb !== client) return;
          rfb = undefined;
          scheduleReconnect();
        });
        function rejectConnection() {
          if (cancelled || rfb !== client) return;
          rfb = undefined;
          onConnection('authFailed');
          client.disconnect();
        }
        client.addEventListener('securityfailure', rejectConnection);
        client.addEventListener('credentialsrequired', rejectConnection);
      } catch (error) {
        if (cancelled) return;
        if ([401, 403].includes(error.status)) onConnection('authFailed');
        else scheduleReconnect();
      }
    }

    // Let StrictMode clean up its initial mount before issuing a request.
    queueMicrotask(connect);
    return () => {
      cancelled = true;
      window.clearTimeout(reconnectTimer);
      rfb?.disconnect();
    };
  }, [csrfToken, leaseId, onConnection]);

  return <div className="experience__desktop" ref={targetRef} />;
}
