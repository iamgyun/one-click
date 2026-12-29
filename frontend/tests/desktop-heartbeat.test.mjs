import assert from 'node:assert/strict';
import test from 'node:test';
import { createDesktopHeartbeat } from '../src/experience/desktopHeartbeat.js';

function environment() {
  const page = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const browser = new EventTarget();
  const intervals = new Map();
  let nextTimer = 1;
  browser.setInterval = (callback, delay) => {
    assert.equal(delay, 15_000);
    const id = nextTimer++;
    intervals.set(id, callback);
    return id;
  };
  browser.clearInterval = id => intervals.delete(id);
  return { page, browser, tick: () => { for (const callback of intervals.values()) callback(); } };
}

async function settle() {
  await new Promise(resolve => setImmediate(resolve));
}

test('only a visible connected desktop refreshes its lease', async () => {
  const { page, browser, tick } = environment();
  const calls = [];
  const heartbeat = createDesktopHeartbeat({
    leaseId: 'lease-1', csrfToken: 'csrf', page, browser,
    send: async (path, options) => { calls.push({ path, options }); return { ok: true }; },
  });

  tick();
  assert.equal(calls.length, 0);
  heartbeat.connected();
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], {
    path: '/api/session/heartbeat',
    options: { method: 'POST', csrfToken: 'csrf', body: { lease_id: 'lease-1' } },
  });
  await settle();
  tick();
  assert.equal(calls.length, 2);

  page.visibilityState = 'hidden';
  page.dispatchEvent(new Event('visibilitychange'));
  await settle();
  tick();
  assert.equal(calls.length, 2);

  page.visibilityState = 'visible';
  page.dispatchEvent(new Event('visibilitychange'));
  assert.equal(calls.length, 3);
  await settle();
  browser.dispatchEvent(new Event('pagehide'));
  tick();
  assert.equal(calls.length, 3);
  browser.dispatchEvent(new Event('pageshow'));
  assert.equal(calls.length, 4);

  heartbeat.disconnected();
  await settle();
  tick();
  assert.equal(calls.length, 4);
  heartbeat.close();
  browser.dispatchEvent(new Event('pageshow'));
  page.dispatchEvent(new Event('visibilitychange'));
  assert.equal(calls.length, 4);
});

test('a slow heartbeat never starts overlapping requests', async () => {
  const { page, browser, tick } = environment();
  let complete;
  let calls = 0;
  const heartbeat = createDesktopHeartbeat({
    leaseId: 'lease-2', csrfToken: 'csrf', page, browser,
    send: () => { calls++; return new Promise(resolve => { complete = resolve; }); },
  });
  heartbeat.connected();
  tick();
  assert.equal(calls, 1);
  complete({ ok: true });
  await settle();
  tick();
  assert.equal(calls, 2);
  heartbeat.close();
  complete({ ok: true });
  await settle();
});
