(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ViewerAuth = api.mount(root);
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function createSession(options) {
    const setTimer = options.setTimeout || globalThis.setTimeout.bind(globalThis);
    const clearTimer = options.clearTimeout || globalThis.clearTimeout.bind(globalThis);
    const now = options.now || Date.now;
    const Controller = options.AbortController || globalThis.AbortController;
    const listeners = new Set();
    let resolveReady;
    const ready = new Promise((resolve) => { resolveReady = resolve; });
    let expired = false;
    let stopped = false;
    let started = false;
    let expiresAt = null;
    let expiryTimer = null;
    let nextTimer = null;
    let active = null;
    let logoutRequest = null;
    let logoutTask = null;

    function request(path, method, consume) {
      const controller = new Controller();
      let cancel;
      let timer;
      const cancellation = new Promise((resolve, reject) => {
        cancel = () => { controller.abort(); reject(new Error('Session request cancelled')); };
        timer = setTimer(cancel, 5000);
      });
      const operation = Promise.resolve().then(async () => {
        if (controller.signal.aborted) throw new Error('Session request cancelled');
        const response = await options.fetch(path, {
          method, credentials: 'same-origin', mode: 'same-origin', redirect: 'error',
          cache: 'no-store', headers: { Accept: 'application/json' }, signal: controller.signal,
        });
        return consume(response);
      });
      return { cancel, promise: Promise.race([operation, cancellation]).finally(() => clearTimer(timer)) };
    }

    function stop() {
      stopped = true;
      if (nextTimer !== null) clearTimer(nextTimer);
      if (expiryTimer !== null) clearTimer(expiryTimer);
      nextTimer = expiryTimer = null;
      if (active) active.cancel();
      if (logoutRequest) logoutRequest.cancel();
    }

    function lock(message) {
      if (expired) return;
      expired = true;
      stop();
      resolveReady(false);
      options.clearDisplay(message);
      for (const listener of listeners) {
        try { listener(); } catch { /* A failed cleanup must not retain the visible records. */ }
      }
      listeners.clear();
    }

    function expire() {
      if (expired) return;
      lock('로그인 시간이 만료되었거나 인증을 확인할 수 없습니다. 다시 로그인해 주세요.');
      options.navigate('/login');
    }

    async function check() {
      if (stopped || expired || active) return;
      const requestedAt = now();
      const current = request('/api/auth/status', 'GET', (response) => {
        if (response.status === 401) { expire(); throw new Error('Session expired'); }
        if (!response.ok || response.status !== 200) throw new Error('Session unavailable');
        return response.json();
      });
      active = current;
      try {
        const data = await current.promise;
        if (stopped || expired) return;
        if (!data || typeof data.expires_in !== 'number' || !Number.isFinite(data.expires_in)
          || data.expires_in < 0 || data.expires_in > 600) { expire(); return; }
        // Use request start conservatively; subsequent polls must never extend the session.
        const candidate = requestedAt + data.expires_in * 1000;
        expiresAt = expiresAt === null ? candidate : Math.min(expiresAt, candidate);
        if (expiryTimer !== null) clearTimer(expiryTimer);
        if (expiresAt <= now()) { expire(); return; }
        expiryTimer = setTimer(expire, expiresAt - now());
        if (options.remaining) options.remaining((expiresAt - now()) / 1000);
        resolveReady(true);
      } catch {
        // A verified session keeps its absolute deadline through a temporary outage.
        if (!stopped && !expired && expiresAt === null) expire();
      } finally {
        if (active === current) active = null;
        if (!stopped && !expired) nextTimer = setTimer(() => { nextTimer = null; check(); }, 2000);
      }
    }

    function logout() {
      if (logoutTask) return logoutTask;
      lock('로그아웃 중입니다.');
      options.clearDisplay('로그아웃 중입니다.');
      logoutRequest = request('/api/logout', 'POST', (response) => response.status);
      logoutTask = (async () => {
        try {
          const status = await logoutRequest.promise;
          if (status !== 204 && status !== 401) throw new Error('Logout unavailable');
          options.navigate('/login');
        } catch {
          options.clearDisplay('로그아웃을 완료하지 못했습니다. 연결을 확인하고 다시 시도해 주세요.', logout);
        } finally {
          logoutRequest = null;
          logoutTask = null;
        }
      })();
      return logoutTask;
    }

    return {
      ready,
      get expired() { return expired; },
      expire, logout, stop,
      onExpire(listener) {
        if (expired) listener();
        else listeners.add(listener);
        return () => listeners.delete(listener);
      },
      start() {
        if (!started && !stopped) { started = true; check(); }
        return ready;
      },
    };
  }

  function clearDisplay(document, message, retry) {
    const panel = document.createElement('main');
    panel.className = 'session-ended';
    const title = document.createElement('h1');
    title.textContent = '화면이 잠겼습니다';
    const description = document.createElement('p');
    description.textContent = message;
    panel.append(title, description);
    if (retry) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = '로그아웃 다시 시도';
      button.addEventListener('click', retry);
      panel.append(button);
    }
    document.body.classList.remove('film-mode');
    document.body.replaceChildren(panel);
    document.title = '로그인이 필요합니다 · HACKER\'S MONITOR';
  }

  function mount(host) {
    const remaining = host.document.getElementById('session-remaining');
    const logout = host.document.getElementById('logout-button');
    const session = createSession({
      fetch: host.fetch.bind(host), navigate: (path) => host.location.replace(path),
      clearDisplay: (message, retry) => clearDisplay(host.document, message, retry),
      remaining: (seconds) => { if (remaining) remaining.textContent = `자동 로그아웃 약 ${Math.ceil(seconds / 60)}분`; },
      setTimeout: host.setTimeout.bind(host), clearTimeout: host.clearTimeout.bind(host),
      AbortController: host.AbortController,
    });
    if (logout) logout.addEventListener('click', () => session.logout());
    host.addEventListener('beforeunload', session.stop, { once: true });
    host.addEventListener('pageshow', (event) => { if (event.persisted) session.expire(); });
    session.start();
    return session;
  }
  return { createSession, clearDisplay, mount };
}));
