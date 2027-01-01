'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { mount } = require('../ucc_viewer/static/login.js');

async function settle() { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }
function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}
const response = (data, status = 200) => ({ status, ok: status >= 200 && status < 300, json: async () => data });

function harness(steps) {
  const host = new EventTarget();
  const elements = new Map(['login-form', 'login-password', 'login-submit', 'login-message'].map((id) => {
    const element = new EventTarget();
    element.value = '';
    element.textContent = id === 'login-submit' ? '로그인' : '';
    element.disabled = false;
    Object.defineProperty(element, 'innerHTML', { set() { throw new Error('HTML injection is forbidden'); } });
    return [id, element];
  }));
  const calls = [];
  const navigations = [];
  const timers = new Map();
  let timerId = 0;
  Object.assign(host, {
    document: { getElementById: (id) => elements.get(id) },
    location: { replace: (value) => navigations.push(value) },
    AbortController,
    setTimeout(callback) { const id = ++timerId; timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
    fetch(url, options) {
      calls.push({ url, options });
      const next = steps.shift();
      assert.ok(next, 'Unexpected login request');
      return next();
    },
  });
  const controller = mount(host);
  const form = elements.get('login-form');
  const password = elements.get('login-password');
  const button = elements.get('login-submit');
  const message = elements.get('login-message');
  return {
    host, controller, calls, navigations, timers, password, button, message,
    lifecycle(name, persisted = false) {
      const event = new Event(name);
      Object.defineProperty(event, 'persisted', { value: persisted });
      host.dispatchEvent(event);
    },
    submit(value = 'PRIVATE_PASSWORD') {
      password.value = value;
      const event = new Event('submit', { cancelable: true });
      form.dispatchEvent(event);
      assert.equal(event.defaultPrevented, true);
    },
  };
}

test('a login form restored from BFCache submits once without a reload', async () => {
  const h = harness([() => response({ ok: true, expires_in: 600 })]);
  h.password.value = 'PRIVATE_PASSWORD';
  h.lifecycle('pagehide', true);
  assert.equal(h.password.value, '');
  h.lifecycle('pageshow', true);
  assert.equal(h.button.disabled, false);
  assert.equal(h.button.textContent, '로그인');
  h.submit();
  await settle();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].url, '/api/login');
  assert.deepEqual(h.navigations, ['/']);
  assert.equal(h.password.value, '');
  assert.equal(h.timers.size, 0);
});

test('repeated BFCache restores keep one submit handler and reset stale messages', async () => {
  const h = harness(Array.from({ length: 3 }, () => () => response(null, 401)));
  for (let i = 1; i <= 3; i += 1) {
    h.lifecycle('pagehide', true);
    h.lifecycle('pageshow', true);
    assert.equal(h.message.textContent, '');
    assert.equal(h.button.disabled, false);
    h.submit();
    await settle();
    assert.equal(h.calls.length, i);
    assert.match(h.message.textContent, /비밀번호를 확인/);
  }
  assert.equal(h.timers.size, 0);
  assert.deepEqual(h.navigations, []);
});

test('a retired fetch cannot read its body or unlock a new in-flight submission', async () => {
  const old = deferred();
  const current = deferred();
  const h = harness([() => old.promise, () => current.promise]);
  h.submit();
  await settle();
  h.lifecycle('pagehide', true);
  assert.equal(h.calls[0].options.signal.aborted, true);
  h.lifecycle('pageshow', true);
  h.submit('NEW_PRIVATE_PASSWORD');
  await settle();
  assert.equal(h.calls.length, 2);
  assert.equal(h.button.disabled, true);
  let bodyReads = 0;
  old.resolve({ status: 200, ok: true, json() { bodyReads += 1; return { ok: true, expires_in: 600 }; } });
  await settle();
  assert.equal(bodyReads, 0);
  assert.equal(h.button.disabled, true);
  assert.equal(h.message.textContent, '');
  assert.deepEqual(h.navigations, []);
  h.submit('DUPLICATE_PRIVATE_PASSWORD');
  await settle();
  assert.equal(h.calls.length, 2);
  current.resolve(response({ ok: true, expires_in: 600 }));
  await settle();
  assert.deepEqual(h.navigations, ['/']);
  assert.equal(h.button.disabled, false);
  assert.equal(h.timers.size, 0);
});

test('late JSON from a retired login cannot navigate or replace the restored error', async () => {
  const oldBody = deferred();
  const h = harness([
    () => ({ status: 200, ok: true, json: () => oldBody.promise }),
    () => response(null, 403),
  ]);
  h.submit();
  await settle();
  h.lifecycle('pagehide', true);
  h.lifecycle('pageshow', true);
  h.submit();
  await settle();
  const message = h.message.textContent;
  assert.match(message, /운영자 접근 권한/);
  oldBody.resolve({ ok: true, expires_in: 600 });
  await settle();
  assert.equal(h.message.textContent, message);
  assert.deepEqual(h.navigations, []);
  assert.equal(h.button.disabled, false);
  assert.equal(h.timers.size, 0);
});

test('late rejection from the retired request cannot disturb the restored form', async () => {
  const old = deferred();
  const current = deferred();
  const h = harness([() => old.promise, () => current.promise]);
  h.submit();
  await settle();
  h.lifecycle('pagehide', true);
  h.lifecycle('pageshow', true);
  h.submit();
  await settle();
  old.reject(new Error('PRIVATE_SERVER_ERROR'));
  await settle();
  assert.equal(h.button.disabled, true);
  assert.equal(h.message.textContent, '');
  assert.deepEqual(h.navigations, []);
  current.resolve(response(null, 401));
  await settle();
  assert.match(h.message.textContent, /비밀번호를 확인/);
  assert.doesNotMatch(h.message.textContent, /PRIVATE_SERVER_ERROR|PRIVATE_PASSWORD/);
  assert.equal(h.timers.size, 0);
});

test('pagehide cancels requests for both cached and uncached navigation', async () => {
  for (const persisted of [false, true]) {
    const h = harness([() => new Promise(() => {})]);
    h.submit();
    await settle();
    h.lifecycle('pagehide', persisted);
    await settle();
    assert.equal(h.calls[0].options.signal.aborted, true);
    assert.equal(h.password.value, '');
    assert.equal(h.timers.size, 0);
    assert.deepEqual(h.navigations, []);
    assert.equal(await h.controller.submit('PRIVATE_PASSWORD'), false);
    assert.equal(h.calls.length, 1);
  }
});

test('a persisted pageshow retires any remaining controller even without a pagehide event', async () => {
  const h = harness([() => new Promise(() => {}), () => response(null, 401)]);
  h.submit();
  await settle();
  h.lifecycle('pageshow', true);
  assert.equal(h.calls[0].options.signal.aborted, true);
  assert.equal(h.button.disabled, false);
  h.submit();
  await settle();
  assert.equal(h.calls.length, 2);
  assert.match(h.message.textContent, /비밀번호를 확인/);
  assert.equal(h.timers.size, 0);
});

test('ordinary pageshow leaves an active submission intact and prevents duplicates', async () => {
  const pending = deferred();
  const h = harness([() => pending.promise]);
  h.submit();
  await settle();
  h.lifecycle('pageshow', false);
  h.submit();
  await settle();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].options.signal.aborted, false);
  assert.equal(h.button.disabled, true);
  pending.resolve(response(null, 401));
  await settle();
  assert.equal(h.button.disabled, false);
  assert.equal(h.timers.size, 0);
});

const failures = [
  [401, '로그인하지 못했습니다. 비밀번호를 확인해 주세요.'],
  [403, '이 환경에서는 로그인할 수 없습니다. 운영자 접근 권한과 접속 설정을 확인해 주세요.'],
  [429, '로그인 시도가 많습니다. 잠시 후 다시 시도해 주세요.'],
  [500, '서버 오류로 로그인하지 못했습니다. 잠시 후 다시 시도해 주세요.'],
  [503, '서버 오류로 로그인하지 못했습니다. 잠시 후 다시 시도해 주세요.'],
  [599, '서버 오류로 로그인하지 못했습니다. 잠시 후 다시 시도해 주세요.'],
];
for (const [status, expected] of failures) {
  test(`login status ${status} displays the fixed status-specific message without reading the body`, async () => {
    let bodyReads = 0;
    const h = harness([() => ({
      status, ok: false,
      json() { bodyReads += 1; return { error: '<script>PRIVATE_SERVER_ERROR</script>', password: 'PRIVATE_PASSWORD' }; },
    })]);
    h.submit();
    await settle();
    assert.equal(h.message.textContent, expected);
    assert.equal(bodyReads, 0);
    assert.doesNotMatch(h.message.textContent, /PRIVATE_|<script>/);
    assert.equal(h.password.value, '');
    assert.equal(h.button.disabled, false);
    assert.equal(h.timers.size, 0);
    assert.deepEqual(h.navigations, []);
  });
}

test('a restored request still times out and only shows the fixed connection message', async () => {
  const h = harness([() => new Promise(() => {})]);
  h.lifecycle('pagehide', true);
  h.lifecycle('pageshow', true);
  h.submit();
  await settle();
  for (const callback of [...h.timers.values()]) callback();
  await settle();
  assert.equal(h.calls[0].options.signal.aborted, true);
  assert.equal(h.message.textContent, '연결을 확인한 뒤 다시 시도해 주세요.');
  assert.equal(h.button.disabled, false);
  assert.equal(h.password.value, '');
  assert.equal(h.timers.size, 0);
  assert.deepEqual(h.navigations, []);
});
