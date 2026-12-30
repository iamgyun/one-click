const DESKTOP_REPLACED = 4001;
const VIEWPORT_GAP = 8;

// noVNC scales the canvas with CSS. Its intrinsic size tracks the VM resolution.
export function fitDesktop(screen) {
  const canvas = screen.querySelector('canvas');
  if (!canvas) return;
  const stage = screen.parentElement;
  const toolbar = stage.querySelector('.experience__toolbar');
  let frame;

  function syncSize() {
    if (!canvas.width || !canvas.height) return;
    // Constrain the entire card, including the toolbar and both borders.
    const height = Math.max(1, window.innerHeight - toolbar.offsetHeight - 2 * (stage.clientTop + VIEWPORT_GAP));
    const width = Math.floor(height * canvas.width / canvas.height);
    stage.style.maxWidth = `${width + 2 * stage.clientLeft}px`;
    screen.style.aspectRatio = `${canvas.width} / ${canvas.height}`;
    screen.style.minHeight = '0';

    // noVNC handles wheel input itself. Reveal the desktop without moving focus.
    const { top, bottom } = stage.getBoundingClientRect();
    if (top < 0 || bottom > window.innerHeight) {
      stage.scrollIntoView({ block: 'nearest' });
    }
  }

  function scheduleFit() {
    window.cancelAnimationFrame(frame);
    frame = window.requestAnimationFrame(syncSize);
  }

  syncSize();
  const observer = new MutationObserver(scheduleFit);
  observer.observe(canvas, { attributes: true, attributeFilter: ['width', 'height'] });
  const toolbarObserver = new ResizeObserver(scheduleFit);
  toolbarObserver.observe(toolbar);
  window.addEventListener('resize', scheduleFit);
  return () => {
    observer.disconnect();
    toolbarObserver.disconnect();
    window.removeEventListener('resize', scheduleFit);
    window.cancelAnimationFrame(frame);
    stage.style.maxWidth = '';
    screen.style.aspectRatio = '';
    screen.style.minHeight = '';
  };
}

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
