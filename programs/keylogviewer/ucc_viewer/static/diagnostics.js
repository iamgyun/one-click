(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else {
    root.KeyloggerDiagnostics = api;
    api.mount(root);
  }
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const LABELS = Object.freeze({
    error: '오류', warning: '주의', no_errors: '기록 확인', unavailable: '확인 불가',
  });
  const UNAVAILABLE_MESSAGE = '키로거 진단 기록을 확인할 수 없습니다. 잠시 후 다시 확인합니다.';
  const TIMEOUT_MESSAGE = '키로거 진단 확인 시간이 초과되었습니다. 잠시 후 다시 확인합니다.';

  function validTime(value) {
    if (value === null) return true;
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}$/.test(value)) return false;
    // Validate the fields without treating the log's local time as a timezone conversion.
    const iso = value.replace(' ', 'T').replace(',', '.') + 'Z';
    const date = new Date(iso);
    return Number.isFinite(date.getTime()) && date.toISOString() === iso;
  }

  function normalize(payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)
      || typeof payload.state !== 'string' || !Object.hasOwn(LABELS, payload.state)
      || typeof payload.code !== 'string' || !/^[A-Z0-9_]{1,80}$/.test(payload.code)
      || typeof payload.message !== 'string' || !payload.message.trim() || payload.message.length > 512
      || !validTime(payload.time)) return null;
    return { state: payload.state, code: payload.code, message: payload.message, time: payload.time };
  }

  function createRenderer(document) {
    const elements = Object.fromEntries(['banner', 'title', 'message', 'time', 'previous']
      .map((name) => [name, document.getElementById(`diagnostics-${name}`)]));
    function text(element, value) {
      // Avoid repeating identical live-region announcements on every poll.
      if (element.textContent !== value) element.textContent = value;
    }
    return function render(snapshot) {
      elements.banner.dataset.state = snapshot.state;
      text(elements.title, `키로거 로그 [${LABELS[snapshot.state]}]`);
      text(elements.message, snapshot.message);
      text(elements.time, snapshot.time ? `기록 시각: ${snapshot.time}` : '기록 시각 없음');
      const previous = snapshot.previous;
      text(elements.previous, previous
        ? `마지막 확인한 ${LABELS[previous.state]} (${previous.time || '시각 없음'}): ${previous.message}` : '');
      elements.previous.hidden = !previous;
    };
  }

  function createDiagnostics(options) {
    const fetch = options.fetch;
    const render = options.render;
    const setTimer = options.setTimeout || globalThis.setTimeout.bind(globalThis);
    const clearTimer = options.clearTimeout || globalThis.clearTimeout.bind(globalThis);
    const Controller = options.AbortController || globalThis.AbortController;
    const auth = options.auth;
    let revoked = false;
    const authExpired = () => {
      try { return revoked || Boolean(auth && auth.expired); }
      catch { return true; }
    };
    let running = false;
    let stopped = false;
    let nextTimer = null;
    let active = null;
    let task = Promise.resolve();
    let lastProblem = null;

    function stop() {
      // Stop is terminal: no request completion may restart this poller.
      stopped = true;
      running = false;
      lastProblem = null;
      if (nextTimer !== null) clearTimer(nextTimer);
      nextTimer = null;
      if (active) {
        if (active.timer !== null) clearTimer(active.timer);
        active.timer = null;
        active.cancel();
      }
      return task;
    }

    function revoke() {
      revoked = true;
      stop();
      if (options.onUnauthorized) options.onUnauthorized();
      try { if (auth) auth.expire(); } catch { /* Already stopped independently. */ }
    }

    function publish(snapshot) {
      if (authExpired()) return;
      if (snapshot.state === 'warning' || snapshot.state === 'error') lastProblem = snapshot;
      else if (snapshot.state === 'no_errors') lastProblem = null;
      render({ ...snapshot, previous: snapshot.state === 'unavailable' ? lastProblem : null });
    }

    function unavailable(code, message = UNAVAILABLE_MESSAGE) {
      publish({ state: 'unavailable', code, message, time: null });
    }

    function poll() {
      if (!running || active || authExpired()) return task;
      const controller = new Controller();
      let cancel;
      const cancellation = new Promise((resolve, reject) => {
        cancel = () => {
          controller.abort();
          reject(new Error('Diagnostics request cancelled'));
        };
      });
      const request = { cancel, timer: null, timedOut: false };
      active = request;
      request.timer = setTimer(() => {
        request.timedOut = true;
        request.cancel();
      }, 5000);

      task = (async () => {
        try {
          // The deadline covers both fetching headers and reading the JSON body.
          // Racing cancellation also settles a stalled/custom fetch that ignores abort.
          const response = Promise.resolve()
            .then(() => {
              if (controller.signal.aborted || authExpired()) throw new Error('Diagnostics request cancelled');
              return fetch('/api/diagnostics', { cache: 'no-store', credentials: 'same-origin', mode: 'same-origin', redirect: 'error', signal: controller.signal });
            })
            .then((result) => {
              if (result && result.status === 401) revoke();
              if (authExpired()) throw new Error('Session expired');
              if (!result || !result.ok) throw new Error('Diagnostics response unavailable');
              return result.json();
            });
          const payload = await Promise.race([response, cancellation]);
          if (!running || active !== request || authExpired()) return;
          const snapshot = normalize(payload);
          if (snapshot) publish(snapshot);
          else unavailable('INVALID_RESPONSE');
        } catch {
          if (running && active === request && !authExpired()) {
            unavailable(request.timedOut ? 'REQUEST_TIMEOUT' : 'REQUEST_FAILED',
              request.timedOut ? TIMEOUT_MESSAGE : UNAVAILABLE_MESSAGE);
          }
        } finally {
          if (request.timer !== null) clearTimer(request.timer);
          request.timer = null;
          if (active === request) active = null;
          if (running && !authExpired()) {
            nextTimer = setTimer(() => {
              nextTimer = null;
              poll();
            }, 2000);
          }
        }
      })();
      return task;
    }

    return {
      start() {
        if (running || stopped || authExpired()) return task;
        running = true;
        unavailable('CHECKING', '키로거 진단 기록을 확인하고 있습니다.');
        return poll();
      },
      stop,
    };
  }

  function mount(host) {
    let auth;
    let verified = false;
    let stopped = false;
    let readyTimer = null;
    const guardedAuth = {
      get expired() {
        try { return !verified || stopped || auth.expired !== false; }
        catch { return true; }
      },
      expire() { if (auth) auth.expire(); },
    };
    function fail(notify = true) {
      if (stopped) return;
      stopped = true;
      verified = false;
      host.clearTimeout(readyTimer);
      monitor.stop();
      if (notify) host.dispatchEvent(new host.Event('viewer-auth-failed'));
    }
    const monitor = createDiagnostics({
      fetch: host.fetch.bind(host),
      render: createRenderer(host.document),
      setTimeout: host.setTimeout.bind(host),
      clearTimeout: host.clearTimeout.bind(host),
      AbortController: host.AbortController,
      auth: guardedAuth,
      onUnauthorized: fail,
    });
    host.addEventListener('beforeunload', () => fail(false), { once: true });
    host.addEventListener('viewer-auth-failed', () => fail(false));
    try {
      auth = host.ViewerAuth;
      if (!auth || auth.expired !== false || typeof auth.ready?.then !== 'function'
        || typeof auth.onExpire !== 'function' || typeof auth.expire !== 'function') {
        fail();
        return monitor;
      }
      auth.onExpire(() => fail(false));
      if (stopped) return monitor;
      readyTimer = host.setTimeout(fail, 6000);
      Promise.resolve(auth.ready).then((valid) => {
        host.clearTimeout(readyTimer);
        if (stopped) return;
        if (valid !== true || auth.expired !== false) { fail(); return; }
        verified = true;
        monitor.start();
      }).catch(fail);
    } catch { fail(); }
    return monitor;
  }

  return { createDiagnostics, createRenderer, mount };
}));
