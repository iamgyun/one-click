(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else api.mount(root);
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function createLogin(options) {
    const setTimer = options.setTimeout || globalThis.setTimeout.bind(globalThis);
    const clearTimer = options.clearTimeout || globalThis.clearTimeout.bind(globalThis);
    const Controller = options.AbortController || globalThis.AbortController;
    let busy = false;
    let stopped = false;
    let cancel = null;
    return {
      async submit(password) {
        if (busy || stopped) return false;
        if (typeof password !== 'string' || password.length < 1 || password.length > 256) {
          options.clearPassword();
          options.message('비밀번호를 확인해 주세요.');
          return false;
        }
        busy = true;
        options.busy(true);
        options.message('');
        const body = JSON.stringify({ password });
        password = null;
        options.clearPassword();
        const controller = new Controller();
        let timer;
        const cancellation = new Promise((resolve, reject) => {
          cancel = () => { controller.abort(); reject(new Error('Login cancelled')); };
          timer = setTimer(cancel, 10000);
        });
        try {
          const request = Promise.resolve().then(async () => {
            if (controller.signal.aborted) throw new Error('Login cancelled');
            const response = await options.fetch('/api/login', {
              method: 'POST', mode: 'same-origin', credentials: 'same-origin', redirect: 'error',
              cache: 'no-store', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
              body, signal: controller.signal,
            });
            if (response.status !== 200 || !response.ok) return { status: response.status };
            return { status: 200, data: await response.json() };
          });
          const result = await Promise.race([request, cancellation]);
          if (stopped) return false;
          if (result.status === 200 && result.data?.ok === true
            && typeof result.data.expires_in === 'number' && Number.isFinite(result.data.expires_in)
            && result.data.expires_in > 0 && result.data.expires_in <= 600) {
            options.navigate('/');
            return true;
          }
          options.message(result.status === 429
            ? '로그인 시도가 많습니다. 잠시 후 다시 시도해 주세요.'
            : '로그인하지 못했습니다. 비밀번호를 확인해 주세요.');
          return false;
        } catch {
          if (!stopped) options.message('연결을 확인한 뒤 다시 시도해 주세요.');
          return false;
        } finally {
          clearTimer(timer);
          cancel = null;
          busy = false;
          if (!stopped) options.busy(false);
        }
      },
      stop() {
        stopped = true;
        options.clearPassword();
        if (cancel) cancel();
      },
    };
  }

  function mount(host) {
    const document = host.document;
    const form = document.getElementById('login-form');
    const password = document.getElementById('login-password');
    const button = document.getElementById('login-submit');
    const message = document.getElementById('login-message');
    const login = createLogin({
      fetch: host.fetch.bind(host), navigate: (path) => host.location.replace(path),
      clearPassword: () => { password.value = ''; },
      message: (value) => { message.textContent = value; },
      busy: (value) => { button.disabled = value; button.textContent = value ? '확인 중…' : '로그인'; },
      setTimeout: host.setTimeout.bind(host), clearTimeout: host.clearTimeout.bind(host),
      AbortController: host.AbortController,
    });
    form.addEventListener('submit', (event) => { event.preventDefault(); login.submit(password.value); });
    host.addEventListener('beforeunload', () => login.stop(), { once: true });
    return login;
  }
  return { createLogin, mount };
}));
