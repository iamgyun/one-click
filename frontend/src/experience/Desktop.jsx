import { useEffect, useRef } from 'react';
import { attachDesktop } from './desktopClient.js';
import { createDesktopHeartbeat } from './desktopHeartbeat.js';
import { createDesktopRetry } from './desktopRetry.js';
import { createDesktopVisibility } from './desktopVisibility.js';
import { desktopUrl, request } from './sessionApi.js';

const RETRY_DELAYS = [750, 1500, 3000];

export default function Desktop({ leaseId, csrfToken, onConnection, onReplaced }) {
  const targetRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    let stopClient;
    let connecting = false;
    const heartbeat = createDesktopHeartbeat({ leaseId, csrfToken });
    onConnection('connecting');

    const retry = createDesktopRetry({
      delays: RETRY_DELAYS,
      setTimer: (callback, delay) => window.setTimeout(callback, delay),
      clearTimer: timer => window.clearTimeout(timer),
      ready: () => visibility.visible() && !connecting,
      onRetry: connect,
      onWaiting: () => onConnection('reconnecting'),
      onExhausted: () => onConnection('disconnected'),
      onDeferred: () => visibility.defer(),
    });

    const visibility = createDesktopVisibility({
      connect: () => retry.hasPending() ? retry.resume() : connect(),
      clearRetry: retry.pause,
      isBusy: () => connecting,
    });

    function scheduleReconnect() {
      if (!cancelled) retry.schedule();
    }

    async function connect() {
      if (cancelled || connecting) return;
      if (!visibility.visible()) {
        visibility.defer();
        return;
      }
      connecting = true;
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
        if (!visibility.visible()) {
          visibility.defer();
          return;
        }
        const url = desktopUrl(access.websocket_url, leaseId, window.location);
        if (!url) {
          visibility.clearDeferred();
          onConnection('invalidScreenUrl');
          return;
        }

        visibility.clearDeferred();
        stopClient = attachDesktop(RFB, targetRef.current, url, access.vnc_credentials, status => {
          if (cancelled) return;
          if (status !== 'connected') heartbeat.disconnected();
          if (status === 'replaced') {
            cancelled = true;
            retry.close();
            onReplaced(leaseId);
          } else if (status === 'disconnected') {
            scheduleReconnect();
          } else {
            if (status === 'connected') {
              retry.reset();
              heartbeat.connected();
            }
            onConnection(status);
          }
        });
      } catch (error) {
        if (cancelled) return;
        if ([401, 403].includes(error.status)) {
          visibility.clearDeferred();
          onConnection('authFailed');
        }
        else scheduleReconnect();
      } finally {
        connecting = false;
        visibility.resumeDeferred();
      }
    }

    // Let StrictMode clean up its initial mount before issuing a request.
    queueMicrotask(() => visibility.run());
    return () => {
      cancelled = true;
      retry.close();
      visibility.close();
      heartbeat.close();
      stopClient?.();
    };
  }, [csrfToken, leaseId, onConnection, onReplaced]);

  return <div className="experience__desktop" ref={targetRef} />;
}
