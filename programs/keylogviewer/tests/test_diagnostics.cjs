'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { createDiagnostics, createRenderer, mount } = require('../ucc_viewer/static/diagnostics.js');

const time = '2026-12-26 20:12:34,567';
const issue = { state: 'error', code: 'SAVE_FAILED', message: '입력 기록을 저장하지 못했습니다.', time };
const clean = {
  state: 'no_errors', code: 'NO_ERRORS',
  message: '최근 진단 로그에 오류 기록이 없습니다. 현재 실행 여부를 보장하지 않습니다.', time,
};
const unavailable = { state: 'unavailable', code: 'LOG_MISSING', message: '진단 로그 파일을 찾을 수 없습니다.', time: null };
const response = (payload) => ({ ok: true, json: async () => payload });
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};
async function settle() {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
}

class Clock {
  constructor() { this.now = 0; this.serial = 0; this.timers = new Map(); }
  setTimeout(callback, delay) {
    const id = ++this.serial;
    this.timers.set(id, { callback, at: this.now + delay });
    return id;
  }
  clearTimeout(id) { this.timers.delete(id); }
  async advance(milliseconds) {
    const end = this.now + milliseconds;
    while (true) {
      const next = [...this.timers].filter(([, timer]) => timer.at <= end)
        .sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      const [id, timer] = next;
      this.now = timer.at;
      this.timers.delete(id);
      timer.callback();
      await settle();
    }
    this.now = end;
  }
}

function harness(steps, overrides = {}) {
  const clock = new Clock();
  const requests = [];
  const snapshots = [];
  const monitor = createDiagnostics({
    fetch: (url, options) => {
      requests.push({ url, options });
      const step = steps.shift();
      assert.ok(step, 'Unexpected diagnostics request');
      return step();
    },
    render: (snapshot) => snapshots.push(snapshot),
    setTimeout: clock.setTimeout.bind(clock),
    clearTimeout: clock.clearTimeout.bind(clock),
    AbortController,
    ...overrides,
  });
  return { clock, requests, snapshots, monitor, latest: () => snapshots.at(-1) };
}

function fakeDocument() {
  const elements = new Map();
  for (const name of ['banner', 'title', 'message', 'time', 'previous']) {
    let text = '';
    const element = { dataset: {}, hidden: false, writes: 0 };
    Object.defineProperties(element, {
      textContent: {
        get: () => text,
        set: (value) => { text = value; element.writes += 1; },
      },
      innerHTML: { set: () => { throw new Error('HTML injection is forbidden'); } },
    });
    elements.set(`diagnostics-${name}`, element);
  }
  return { getElementById: (id) => elements.get(id) };
}

test('network failure is unavailable and never displays private error details or a healthy state', async () => {
  const h = harness([() => Promise.reject(new Error('PRIVATE_LOG_CONTENT'))]);
  await h.monitor.start();
  assert.equal(h.latest().state, 'unavailable');
  assert.equal(h.latest().code, 'REQUEST_FAILED');
  assert.equal(h.latest().time, null);
  assert.equal(h.latest().previous, null);
  assert.doesNotMatch(JSON.stringify(h.snapshots), /PRIVATE_LOG_CONTENT/);
  assert.equal(h.requests[0].url, '/api/diagnostics');
  assert.equal(h.requests[0].options.cache, 'no-store');
  await h.monitor.stop();
});

test('server errors and warnings remain distinct; unavailable retains the last problem until recovery', async () => {
  const warning = { ...issue, state: 'warning', code: 'SAVE_RETRY', message: '저장을 다시 시도하고 있습니다.' };
  const h = harness([
    () => response(issue), () => Promise.reject(new Error('offline')),
    () => response(unavailable), () => response(warning), () => response(clean),
  ]);
  await h.monitor.start();
  assert.equal(h.latest().state, 'error');
  assert.equal(h.latest().previous, null);
  await h.clock.advance(2000);
  assert.equal(h.latest().state, 'unavailable');
  assert.deepEqual(h.latest().previous, issue);
  await h.clock.advance(2000);
  assert.equal(h.latest().message, unavailable.message);
  assert.deepEqual(h.latest().previous, issue);
  await h.clock.advance(2000);
  assert.equal(h.latest().state, 'warning');
  await h.clock.advance(2000);
  assert.equal(h.latest().state, 'no_errors');
  assert.equal(h.latest().message, clean.message);
  assert.equal(h.latest().previous, null);
  await h.monitor.stop();
});

test('malformed response fields produce a fixed unavailable message', async () => {
  for (const payload of [
    null, [], {}, { ...clean, state: 'healthy' }, { ...clean, state: ['error'] }, { ...clean, code: '' },
    { ...clean, message: { raw: 'private input' } }, { ...clean, message: ' ' },
    { ...clean, message: 'x'.repeat(513) }, { ...clean, time: undefined },
    { ...clean, time: '2026-02-31 20:12:34,567' }, { ...clean, time: '<img>' },
  ]) {
    const h = harness([() => response(payload)]);
    await h.monitor.start();
    assert.equal(h.latest().state, 'unavailable');
    assert.equal(h.latest().code, 'INVALID_RESPONSE');
    assert.equal(h.latest().message, '키로거 진단 기록을 확인할 수 없습니다. 잠시 후 다시 확인합니다.');
    await h.monitor.stop();
  }
});

test('HTTP and JSON failures cannot be mistaken for no_errors', async () => {
  for (const result of [
    { ok: false, json: async () => clean },
    { ok: true, json: async () => { throw new SyntaxError('PRIVATE_RESPONSE'); } },
  ]) {
    const h = harness([() => result]);
    await h.monitor.start();
    assert.equal(h.latest().code, 'REQUEST_FAILED');
    assert.equal(h.latest().state, 'unavailable');
    assert.doesNotMatch(h.latest().message, /PRIVATE_RESPONSE/);
    await h.monitor.stop();
  }
});

test('polling does not overlap and waits two seconds after each completed request', async () => {
  const slow = deferred();
  const h = harness([() => slow.promise, () => response(clean)]);
  const pending = h.monitor.start();
  h.monitor.start();
  await settle();
  await h.clock.advance(4000);
  assert.equal(h.requests.length, 1);
  slow.resolve(response(issue));
  await pending;
  assert.equal(h.latest().state, 'error');
  await h.clock.advance(1999);
  assert.equal(h.requests.length, 1);
  await h.clock.advance(1);
  assert.equal(h.requests.length, 2);
  assert.equal(h.latest().state, 'no_errors');
  await h.monitor.stop();
});

for (const stage of ['fetch', 'json']) {
  test(`five-second deadline aborts stalled ${stage}, settles even if abort is ignored, and allows retry`, async () => {
    const never = new Promise(() => {});
    const h = harness([
      () => stage === 'fetch' ? never : { ok: true, json: () => never },
      () => response(clean),
    ]);
    const pending = h.monitor.start();
    await settle();
    await h.clock.advance(4999);
    assert.equal(h.requests[0].options.signal.aborted, false);
    await h.clock.advance(1);
    await pending;
    assert.equal(h.requests[0].options.signal.aborted, true);
    assert.equal(h.latest().state, 'unavailable');
    assert.equal(h.latest().code, 'REQUEST_TIMEOUT');
    assert.equal(h.clock.timers.size, 1, 'Only the next poll should remain');
    await h.clock.advance(2000);
    assert.equal(h.latest().state, 'no_errors');
    await h.monitor.stop();
    assert.equal(h.clock.timers.size, 0);
  });
}

test('stop aborts an in-flight request, ignores its late result, and never reschedules', async () => {
  const late = deferred();
  const h = harness([() => late.promise]);
  h.monitor.start();
  await settle();
  const count = h.snapshots.length;
  await h.monitor.stop();
  assert.equal(h.requests[0].options.signal.aborted, true);
  assert.equal(h.clock.timers.size, 0);
  late.resolve(response(issue));
  await settle();
  await h.clock.advance(10000);
  await h.monitor.start();
  assert.equal(h.snapshots.length, count);
  assert.equal(h.requests.length, 1);
  assert.equal(h.clock.timers.size, 0);
});

test('stopping immediately after start prevents a request from being dispatched', async () => {
  const h = harness([]);
  h.monitor.start();
  await h.monitor.stop();
  await h.clock.advance(10000);
  assert.equal(h.requests.length, 0);
  assert.equal(h.clock.timers.size, 0);
  assert.equal(h.latest().code, 'CHECKING');
});

test('renderer uses literal text and avoids repeating identical live-region updates', () => {
  const document = fakeDocument();
  const render = createRenderer(document);
  const message = '<img src=x onerror=alert(1)> & 입력';
  const snapshot = { ...issue, message, previous: null };
  render(snapshot);
  assert.equal(document.getElementById('diagnostics-title').textContent, '키로거 로그 [오류]');
  assert.equal(document.getElementById('diagnostics-message').textContent, message);
  assert.equal(document.getElementById('diagnostics-time').textContent, `기록 시각: ${time}`);
  assert.equal(document.getElementById('diagnostics-previous').hidden, true);
  render(snapshot);
  assert.equal(document.getElementById('diagnostics-message').writes, 1);
  render({ ...unavailable, previous: snapshot });
  assert.equal(document.getElementById('diagnostics-title').textContent, '키로거 로그 [확인 불가]');
  assert.equal(document.getElementById('diagnostics-previous').hidden, false);
  assert.ok(document.getElementById('diagnostics-previous').textContent.includes(message));
  render({ ...clean, previous: null });
  assert.equal(document.getElementById('diagnostics-title').textContent, '키로거 로그 [기록 확인]');
  assert.equal(document.getElementById('diagnostics-previous').hidden, true);
});

test('browser mounting installs beforeunload cleanup for the independent poller', async () => {
  const clock = new Clock();
  const listeners = new Map();
  const host = {
    document: fakeDocument(), fetch: async () => response(clean), AbortController,
    ViewerAuth: { expired: false, ready: Promise.resolve(true), onExpire() {}, expire() {} },
    Event, dispatchEvent() {},
    setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock),
    addEventListener: (name, callback) => listeners.set(name, callback),
  };
  mount(host);
  await settle();
  assert.equal(clock.timers.size, 1);
  await listeners.get('beforeunload')();
  await settle();
  assert.equal(clock.timers.size, 0);
  await clock.advance(10000);
  assert.equal(clock.timers.size, 0);
});

test('diagnostics 401 expires authentication without reading or rendering the unauthorized body', async () => {
  const auth = { expired: false, expire() { this.expired = true; } };
  const h = harness([() => ({ status: 401, ok: false, json() { throw new Error('Unauthorized body'); } })], { auth });
  await h.monitor.start();
  assert.equal(auth.expired, true);
  assert.equal(h.snapshots.length, 1, 'Only the initial checking message was rendered');
  assert.equal(h.clock.timers.size, 0);
});

test('diagnostics never renders a late JSON body after authentication expires', async () => {
  const late = deferred();
  const auth = { expired: false, expire() { this.expired = true; } };
  const h = harness([() => ({ status: 200, ok: true, json: () => late.promise })], { auth });
  const task = h.monitor.start();
  await settle();
  auth.expire();
  late.resolve(issue);
  await task;
  assert.equal(h.snapshots.length, 1);
  assert.equal(h.clock.timers.size, 0);
});
