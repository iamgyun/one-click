const DESKTOP_REPLACED = 4001;

// noVNC 1.7 only reports "clean" on disconnect. Observe the native close
// before it attaches its own handler, including during the RFB handshake.
export function attachDesktop(RFB, target, url, credentials, onStatus) {
  const socket = new WebSocket(url, ['binary']);
  let replaced = false;
  let stopped = false;
  let client;

  socket.addEventListener('close', event => {
    replaced = event.code === DESKTOP_REPLACED;
  }, { once: true });

  function stop() {
    if (stopped) return;
    stopped = true;
    client?.disconnect();
    if (socket.readyState < WebSocket.CLOSING) socket.close();
  }

  try {
    client = new RFB(target, socket, { credentials, shared: false });
    client.scaleViewport = true;
  } catch (error) {
    stop();
    throw error;
  }

  client.addEventListener('connect', () => {
    if (!stopped) onStatus('connected');
  });
  client.addEventListener('disconnect', () => {
    if (stopped) return;
    stopped = true;
    onStatus(replaced ? 'replaced' : 'disconnected');
  });
  function reject() {
    if (stopped) return;
    stop();
    onStatus('authFailed');
  }
  client.addEventListener('securityfailure', reject);
  client.addEventListener('credentialsrequired', reject);
  return stop;
}
