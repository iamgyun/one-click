'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createSession, clearDisplay } = require('../ucc_viewer/static/auth-session.js');
const { createLogin } = require('../ucc_viewer/static/login.js');

async function settle() { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}
const response = (data, status = 200) => ({ status, ok: status >= 200 && status < 300, json: async () => data });

class Clock {
  constructor() { this.now = 0; this.serial = 0; this.timers = new Map(); }
  setTimeout(callback, delay) { const id = ++this.serial; this.timers.set(id, { callback, at: this.now + delay }); return id; }
  clearTimeout(id) { this.timers.delete(id); }
  async advance(delay) {
    const target = this.now + delay;
    while (true) {
      const next = [...this.timers].filter(([, timer]) => timer.at <= target).sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      this.now = next[1].at;
      this.timers.delete(next[0]);
      next[1].callback();
      await settle();
    }
    this.now = target;
  }
}

function element() {
  let text = '';
  const node = {
    children: [], dataset: {}, value: '45', hidden: false, listeners: new Map(),
    classList: { add() {}, remove() {}, toggle() {} }, style: { setProperty() {} },
    append(...children) { children.forEach((child) => { child.remove?.(); child.parentNode = this; this.children.push(child); }); },
    prepend(...children) { children.reverse().forEach((child) => { child.remove?.(); child.parentNode = this; this.children.unshift(child); }); },
    replaceChildren(...children) { text = ''; this.children.forEach((child) => { child.parentNode = null; }); this.children = []; this.append(...children); },
    remove() { if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; },
    insertBefore(child, reference) { child.remove?.(); const index = this.children.indexOf(reference); child.parentNode = this; this.children.splice(index < 0 ? this.children.length : index, 0, child); },
    appendData(value) { text += value; }, getBoundingClientRect() { return { top: 0, bottom: 100 }; },
    scrollTop: 0, scrollHeight: 100, clientHeight: 100,
    addEventListener(name, callback) { this.listeners.set(name, callback); },
    setAttribute() {}, focus() {}, closest() { return null; }, querySelector() { return element(); },
  };
  Object.defineProperties(node, {
    textContent: { get: () => text + node.children.map((child) => child.textContent || '').join(''), set(value) { text = String(value); node.children = []; } },
    innerHTML: { set() { throw new Error('HTML injection is forbidden'); } },
    data: { get: () => text, set(value) { text = String(value); } },
    firstElementChild: { get: () => node.children[0] },
    lastElementChild: { get: () => node.children.at(-1) },
  });
  return node;
}

function documentFixture() {
  const elements = new Map();
  const body = element();
  body.textContent = 'PRIVATE_RECORDED_INPUT';
  return {
    body, title: 'Monitor', documentElement: element(),
    getElementById(id) { if (!elements.has(id)) { elements.set(id, element()); body.append(elements.get(id)); } return elements.get(id); },
    createElement: element,
    createTextNode(value) { const node = element(); node.textContent = value; return node; },
    addEventListener() {},
  };
}

function sessionHarness(steps) {
  const clock = new Clock();
  const document = documentFixture();
  const calls = [];
  const navigations = [];
  const locks = [];
  const session = createSession({
    fetch(url, options) {
      calls.push({ url, options });
      const step = steps.shift();
      assert.ok(step, 'Unexpected auth request');
      return step();
    },
    clearDisplay(message, retry) { locks.push({ message, retry }); clearDisplay(document, message, retry); },
    navigate: (destination) => navigations.push(destination), now: () => clock.now,
    setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock), AbortController,
  });
  return { clock, document, calls, navigations, locks, session };
}

test('status 401 immediately clears all visible records and redirects only to the local login page', async () => {
  let cleaned = false;
  const h = sessionHarness([() => ({ status: 401, ok: false, json() { throw new Error('Never read unauthorized data'); } })]);
  h.session.onExpire(() => { cleaned = true; });
  assert.equal(await h.session.start(), false);
  await settle();
  assert.equal(h.session.expired, true);
  assert.equal(cleaned, true);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  assert.match(h.document.body.textContent, /화면이 잠겼습니다/);
  assert.deepEqual(h.navigations, ['/login']);
  assert.equal(h.clock.timers.size, 0);
  assert.equal(h.calls[0].options.redirect, 'error');
  assert.equal(h.calls[0].options.mode, 'same-origin');
});

test('later status responses never extend the original absolute session expiry', async () => {
  const h = sessionHarness([() => response({ expires_in: 3 }), () => response({ expires_in: 600, next: 'https://evil.invalid/' })]);
  assert.equal(await h.session.start(), true);
  await settle();
  await h.clock.advance(2000);
  assert.equal(h.calls.length, 2);
  assert.equal(h.session.expired, false);
  await h.clock.advance(1000);
  assert.equal(h.session.expired, true);
  assert.deepEqual(h.navigations, ['/login']);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  assert.equal(h.clock.timers.size, 0);
});

test('absolute expiry still clears the screen while status polling is stalled', async () => {
  const h = sessionHarness([() => response({ expires_in: 5 }), () => new Promise(() => {})]);
  await h.session.start();
  await settle();
  await h.clock.advance(2000);
  assert.equal(h.calls.length, 2);
  await h.clock.advance(3000);
  assert.equal(h.calls[1].options.signal.aborted, true);
  assert.equal(h.session.expired, true);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  assert.equal(h.clock.timers.size, 0);
});

test('unverified or malformed status cannot unlock the viewer or leak server errors', async () => {
  for (const step of [
    () => Promise.reject(new Error('PRIVATE_SERVER_ERROR')),
    () => response({ expires_in: '600' }), () => response({ expires_in: 601 }),
    () => response({ expires_in: -1 }), () => response({ expires_in: 0 }),
    () => response({ expires_in: 600, next: 'https://evil.invalid/' }, 302),
  ]) {
    const h = sessionHarness([step]);
    assert.equal(await h.session.start(), false);
    await settle();
    assert.deepEqual(h.navigations, ['/login']);
    assert.doesNotMatch(h.document.body.textContent, /PRIVATE_SERVER_ERROR|PRIVATE_RECORDED_INPUT|evil.invalid/);
    assert.equal(h.clock.timers.size, 0);
  }
});

test('logout locks the screen immediately but waits for server acknowledgement before navigating', async () => {
  const pending = deferred();
  const h = sessionHarness([() => response({ expires_in: 600 }), () => pending.promise]);
  await h.session.start();
  const task = h.session.logout();
  assert.equal(h.session.expired, true);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  assert.deepEqual(h.navigations, []);
  await settle();
  assert.equal(h.calls[1].url, '/api/logout');
  assert.equal(h.calls[1].options.method, 'POST');
  assert.equal(h.calls[1].options.credentials, 'same-origin');
  pending.resolve(response(null, 204));
  await task;
  assert.deepEqual(h.navigations, ['/login']);
  assert.equal(h.clock.timers.size, 0);
});

test('failed logout remains locked and offers retry without claiming the cookie was cleared', async () => {
  const h = sessionHarness([() => response({ expires_in: 600 }), () => response(null, 503), () => response(null, 204)]);
  await h.session.start();
  await h.session.logout();
  assert.deepEqual(h.navigations, []);
  assert.equal(h.session.expired, true);
  assert.match(h.document.body.textContent, /로그아웃을 완료하지 못했습니다/);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  await h.locks.at(-1).retry();
  assert.deepEqual(h.navigations, ['/login']);
});

function loginHarness(steps) {
  const clock = new Clock();
  const calls = [];
  const messages = [];
  const navigations = [];
  let field = 'temporary password';
  const login = createLogin({
    fetch(url, options) { calls.push({ url, options }); return steps.shift()(); },
    clearPassword() { field = ''; }, message: (value) => messages.push(value), busy() {},
    navigate: (value) => navigations.push(value),
    setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock), AbortController,
  });
  return { clock, calls, messages, navigations, login, field: () => field };
}

test('login clears the field, sends password only in same-origin POST, and ignores external redirect data', async () => {
  const pending = deferred();
  const h = loginHarness([() => pending.promise]);
  const task = h.login.submit('chosen-password');
  assert.equal(h.field(), '');
  assert.equal(await h.login.submit('second-password'), false);
  await settle();
  assert.equal(h.calls.length, 1);
  const { url, options } = h.calls[0];
  assert.equal(url, '/api/login');
  assert.equal(options.method, 'POST');
  assert.equal(options.mode, 'same-origin');
  assert.equal(options.redirect, 'error');
  assert.deepEqual(JSON.parse(options.body), { password: 'chosen-password' });
  pending.resolve(response({ ok: true, expires_in: 600, redirect: 'https://evil.invalid/' }));
  assert.equal(await task, true);
  assert.deepEqual(h.navigations, ['/']);
  assert.doesNotMatch(h.messages.join(' '), /chosen-password|second-password/);
  assert.equal(h.clock.timers.size, 0);
});

test('login rejects invalid lengths and shows only fixed generic messages for rejected responses', async () => {
  const invalid = loginHarness([]);
  assert.equal(await invalid.login.submit(''), false);
  assert.equal(await invalid.login.submit('x'.repeat(257)), false);
  assert.equal(invalid.calls.length, 0);
  for (const status of [400, 401, 429, 302, 500]) {
    const h = loginHarness([() => ({ status, ok: false, json() { throw new Error('PRIVATE_PASSWORD'); } })]);
    assert.equal(await h.login.submit('x'.repeat(256)), false);
    assert.deepEqual(h.navigations, []);
    assert.doesNotMatch(h.messages.join(' '), /PRIVATE_PASSWORD|x{256}/);
    assert.match(h.messages.at(-1), status === 429 ? /잠시 후/ : status >= 500 ? /다시 시도/ : /비밀번호를 확인/);
  }
});

test('login timeout and unload abort pending requests without navigation', async () => {
  for (const stop of [false, true]) {
    const h = loginHarness([() => new Promise(() => {})]);
    const task = h.login.submit('temporary-password');
    await settle();
    if (stop) h.login.stop();
    else await h.clock.advance(10000);
    assert.equal(await task, false);
    assert.equal(h.calls[0].options.signal.aborted, true);
    assert.equal(h.field(), '');
    assert.deepEqual(h.navigations, []);
    assert.equal(h.clock.timers.size, 0);
  }
});

function appHarness(fetch, options = {}) {
  const document = documentFixture();
  const clock = new Clock();
  const callbacks = [];
  const navigations = [];
  const defaultAuth = {
    expired: false, ready: Promise.resolve(true),
    onExpire(callback) { callbacks.push(callback); },
    expire() {
      if (this.expired) return;
      this.expired = true;
      clearDisplay(document, '로그인이 필요합니다.');
      callbacks.forEach((callback) => callback());
      navigations.push('/login');
    },
  };
  const auth = options.authFactory ? options.authFactory(document, clock)
    : Object.hasOwn(options, 'auth') ? options.auth : Object.assign(defaultAuth, options.authOverrides);
  const events = new Map();
  const calls = [];
  const context = {
    ViewerAuth: auth, document, fetch(...args) { calls.push(args); return fetch(...args); },
    addEventListener(name, callback) { if (!events.has(name)) events.set(name, []); events.get(name).push(callback); },
    dispatchEvent(event) { for (const callback of events.get(event.type) || []) callback(event); },
    AbortController, DOMException, Event, Intl, ReplayKeys: require('../ucc_viewer/static/replay-keys.js'), requestAnimationFrame() {},
    setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock),
  };
  context.window = context;
  if (options.diagnostics) vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../ucc_viewer/static/diagnostics.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../ucc_viewer/static/app.js'), 'utf8'), context);
  return { auth, clock, document, navigations, calls, context };
}

test('the actual playback app handles a 401 before reading its body and stops polling', async () => {
  let calls = 0;
  const h = appHarness(async () => {
    calls += 1;
    if (calls === 1) return response({ mode: 'demo' });
    return { status: 401, ok: false, json() { throw new Error('Unauthorized body must not be read'); } };
  });
  await settle();
  await h.clock.advance(0);
  assert.equal(h.auth.expired, true);
  assert.deepEqual(h.navigations, ['/login']);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT/);
  assert.equal(h.clock.timers.size, 0);
});

test('the actual playback app discards a response body that completes after expiry', async () => {
  const pending = deferred();
  const h = appHarness(async () => ({ ok: true, status: 200, json: () => pending.promise }));
  await settle();
  h.auth.expire();
  pending.resolve({ mode: 'demo', source_label: 'LATE_PRIVATE_INPUT' });
  await settle();
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT|LATE_PRIVATE_INPUT/);
  assert.doesNotMatch(h.document.getElementById('source-name').textContent, /LATE_PRIVATE_INPUT/);
  assert.equal(h.clock.timers.size, 0);
});

test('missing, malformed, rejected or false authentication cannot start either browser consumer', async () => {
  for (const options of [
    { auth: undefined }, { auth: {} }, { authOverrides: { ready: true } },
    { authOverrides: { expire: undefined } }, { authOverrides: { expired: true } },
    { authOverrides: { onExpire() { throw new Error('PRIVATE_INITIALIZATION_FAILURE'); } } },
    { authOverrides: { ready: Promise.resolve(false) } },
    { authOverrides: { ready: Promise.resolve('true') } },
    { authOverrides: { ready: { then(resolve, reject) { reject(new Error('PRIVATE_INITIALIZATION_FAILURE')); } } } },
  ]) {
    const h = appHarness(() => { throw new Error('No data request is allowed'); }, { ...options, diagnostics: true });
    await settle();
    await h.clock.advance(10000);
    assert.equal(h.calls.length, 0);
    assert.equal(h.clock.timers.size, 0);
    assert.match(h.document.body.textContent, /화면이 잠겼습니다/);
    assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT|PRIVATE_INITIALIZATION_FAILURE/);
  }
});

test('pending authentication blocks controls and times out permanently even if ready resolves later', async () => {
  const pending = deferred();
  const h = appHarness(() => { throw new Error('No data request is allowed'); }, {
    authOverrides: { ready: pending.promise, expire() {} }, diagnostics: true,
  });
  for (const [id, event] of [['retry-button', 'click'], ['latest-button', 'click'], ['replay-mode', 'change']]) {
    h.document.getElementById(id).listeners.get(event)();
  }
  await settle();
  assert.equal(h.calls.length, 0);
  assert.equal(h.clock.timers.size, 2, 'Only the two authentication deadlines are allowed');
  await h.clock.advance(6000);
  assert.match(h.document.body.textContent, /화면이 잠겼습니다/);
  assert.equal(h.clock.timers.size, 0);
  pending.resolve(true);
  await settle();
  await h.clock.advance(10000);
  assert.equal(h.calls.length, 0);
  assert.equal(h.clock.timers.size, 0);
});

for (const expire of [() => {}, () => { throw new Error('PRIVATE_AUTH_FAILURE'); }]) {
  test(`401 clears rendered records and previews independently of ${expire.toString().includes('throw') ? 'throwing' : 'inactive'} auth expiry`, async () => {
    let snapshots = 0;
    const h = appHarness(async (url) => {
      if (url === '/api/config') return response({ mode: 'demo', typing_interval_ms: 10 });
      snapshots += 1;
      if (snapshots === 1) return response({ total: 1, records: [{ id: '1', text: 'SECRET', created_at: null, session_id: null }] });
      return { status: 401, ok: false, json() { throw new Error('Unauthorized body must not be read'); } };
    }, { authOverrides: { expire } });
    await settle();
    await h.clock.advance(200);
    const output = h.document.getElementById('record-output');
    const recent = h.document.getElementById('recent-list');
    assert.match(output.textContent, /SECRET/);
    assert.match(recent.textContent, /SECRET/);
    await h.clock.advance(800);
    assert.equal(output.textContent, '');
    assert.equal(recent.textContent, '');
    assert.match(h.document.body.textContent, /화면이 잠겼습니다/);
    assert.doesNotMatch(h.document.body.textContent, /SECRET|PRIVATE_AUTH_FAILURE/);
    for (const [id, event] of [['retry-button', 'click'], ['play-button', 'click'], ['latest-button', 'click'], ['replay-mode', 'change']]) {
      h.document.getElementById(id).listeners.get(event)();
    }
    await h.clock.advance(30000);
    assert.equal(h.calls.length, 3);
    assert.equal(h.clock.timers.size, 0);
  });
}

test('diagnostics 401 revokes playback and discards a late body even if auth.expire fails', async () => {
  const pending = deferred();
  let diagnosticCalls = 0;
  const h = appHarness(async (url) => {
    if (url === '/api/diagnostics') {
      diagnosticCalls += 1;
      if (diagnosticCalls === 1) return response({ state: 'no_errors', code: 'NO_ERRORS', message: '확인 완료', time: null });
      return { status: 401, ok: false, json() { throw new Error('Unauthorized body'); } };
    }
    return { status: 200, ok: true, json: () => pending.promise };
  }, { diagnostics: true, authOverrides: { expire() { throw new Error('PRIVATE_AUTH_FAILURE'); } } });
  await settle();
  await h.clock.advance(2000);
  assert.match(h.document.body.textContent, /화면이 잠겼습니다/);
  assert.equal(h.calls.find(([url]) => url === '/api/config')[1].signal.aborted, true);
  pending.resolve({ mode: 'demo', source_label: 'LATE_PRIVATE_INPUT' });
  await settle();
  await h.clock.advance(30000);
  assert.equal(h.calls.length, 3);
  assert.equal(h.clock.timers.size, 0);
  assert.doesNotMatch(h.document.body.textContent, /PRIVATE_RECORDED_INPUT|PRIVATE_AUTH_FAILURE|LATE_PRIVATE_INPUT/);
  assert.doesNotMatch(h.document.getElementById('source-name').textContent, /LATE_PRIVATE_INPUT/);
});

test('browser consumers preserve a failed logout retry panel and keep their timers stopped', async () => {
  const navigations = [];
  const steps = [response({ expires_in: 600 }), response(null, 503), response(null, 204)];
  const h = appHarness(async (url) => url === '/api/config' ? response({ mode: 'demo' })
    : url === '/api/snapshot' ? response({ total: 0, records: [] })
    : response({ state: 'no_errors', code: 'NO_ERRORS', message: '확인 완료', time: null }), {
    diagnostics: true,
    authFactory(document, clock) {
      const auth = createSession({
        fetch: async () => steps.shift(),
        clearDisplay: (message, retry) => clearDisplay(document, message, retry),
        navigate: (path) => navigations.push(path), now: () => clock.now,
        setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock), AbortController,
      });
      auth.start();
      return auth;
    },
  });
  await settle();
  await h.clock.advance(0);
  await h.auth.logout();
  assert.match(h.document.body.textContent, /로그아웃을 완료하지 못했습니다/);
  assert.match(h.document.body.textContent, /로그아웃 다시 시도/);
  assert.deepEqual(navigations, []);
  assert.equal(h.clock.timers.size, 0);
  const retry = h.document.body.children[0].children.at(-1);
  await retry.listeners.get('click')();
  assert.deepEqual(navigations, ['/login']);
  assert.equal(h.clock.timers.size, 0);
});
