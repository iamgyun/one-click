import { useEffect, useRef } from 'react';
import { attachDesktop } from './desktopClient.js';
import { createDesktopHeartbeat } from './desktopHeartbeat.js';
import { desktopUrl, request } from './sessionApi.js';

const RETRY_DELAYS = [750, 1500, 3000];

export default function Desktop({ leaseId, csrfToken, onConnection, onReplaced }) {
  const targetRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    let stopClient;
    let reconnectTimer;
    let attempts = 0;
    const heartbeat = createDesktopHeartbeat({ leaseId, csrfToken });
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
        const url = desktopUrl(access.websocket_url, leaseId, window.location);
        if (!url) {
          onConnection('invalidScreenUrl');
          return;
        }

        stopClient = attachDesktop(RFB, targetRef.current, url, access.vnc_credentials, status => {
          if (cancelled) return;
          if (status !== 'connected') heartbeat.disconnected();
          if (status === 'replaced') {
            cancelled = true;
            window.clearTimeout(reconnectTimer);
            onReplaced(leaseId);
          } else if (status === 'disconnected') {
            scheduleReconnect();
          } else {
            if (status === 'connected') {
              attempts = 0;
              heartbeat.connected();
            }
            onConnection(status);
          }
        });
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
      heartbeat.close();
      stopClient?.();
    };
  }, [csrfToken, leaseId, onConnection, onReplaced]);

  return <div className="experience__desktop" ref={targetRef} />;
}
