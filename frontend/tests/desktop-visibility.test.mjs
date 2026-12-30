import assert from 'node:assert/strict';
import test from 'node:test';
import { createDesktopVisibility } from '../src/experience/desktopVisibility.js';

function environment(initialState = 'visible', isBusy = () => false) {
  const page = Object.assign(new EventTarget(), { visibilityState: initialState });
  const browser = new EventTarget();
  const requests = [];
  let retry;
  let cancelled = 0;
  const gate = createDesktopVisibility({
    page, browser,
    connect: () => requests.push('desktop-access'),
    isBusy,
    clearRetry: () => {
      if (!retry) return false;
      retry = undefined;
      cancelled++;
      return true;
    },
  });
  return {
    page, browser, gate, requests,
    setRetry(callback) { retry = callback; },
    fireRetry() { retry?.(); retry = undefined; },
    cancelled: () => cancelled,
    show() {
      page.visibilityState = 'visible';
      page.dispatchEvent(new Event('visibilitychange'));
    },
    hide() {
      page.visibilityState = 'hidden';
      page.dispatchEvent(new Event('visibilitychange'));
    },
  };
}

test('an initially hidden or remounted tab waits until visible before requesting desktop access', () => {
  const env = environment('hidden');
  env.gate.run();
  assert.deepEqual(env.requests, []);
  env.show();
  assert.deepEqual(env.requests, ['desktop-access']);
  env.show();
  assert.equal(env.requests.length, 1);
  env.gate.close();
});

test('hidden A polling recovery remount cannot retake the desktop from B', () => {
  const page = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const browser = new EventTarget();
  let activeOwner;
  let aAccessRequests = 0;
  const mountA = () => createDesktopVisibility({
    page, browser, clearRetry: () => false,
    connect: () => { aAccessRequests++; activeOwner = 'A'; },
  });

  // A loses its status polling response and unmounts its desktop while hidden.
  const firstMount = mountA();
  firstMount.run();
  assert.equal(activeOwner, 'A');
  page.visibilityState = 'hidden';
  page.dispatchEvent(new Event('visibilitychange'));
  firstMount.close();
  activeOwner = 'B';

  // Polling recovers: the new Desktop mount must not request access or evict B.
  const recoveredMount = mountA();
  recoveredMount.run();
  assert.equal(aAccessRequests, 1);
  assert.equal(activeOwner, 'B');
  page.visibilityState = 'visible';
  page.dispatchEvent(new Event('visibilitychange'));
  assert.equal(aAccessRequests, 2);
  recoveredMount.close();
});

test('a hidden tab with a disconnected desktop defers reconnection until visible', () => {
  const env = environment();
  env.hide();
  env.gate.defer();
  env.gate.run();
  assert.deepEqual(env.requests, []);
  env.show();
  assert.deepEqual(env.requests, ['desktop-access']);
  env.gate.close();
});

test('hiding after scheduling a retry cancels it and resumes only once on return', () => {
  const env = environment();
  env.setRetry(() => env.gate.run());
  env.hide();
  assert.equal(env.cancelled(), 1);
  env.fireRetry();
  assert.deepEqual(env.requests, []);
  env.show();
  assert.deepEqual(env.requests, ['desktop-access']);
  env.gate.close();
});

test('pagehide also prevents a new desktop connection until pageshow', () => {
  const env = environment();
  env.browser.dispatchEvent(new Event('pagehide'));
  env.gate.run();
  assert.deepEqual(env.requests, []);
  env.browser.dispatchEvent(new Event('pageshow'));
  assert.deepEqual(env.requests, ['desktop-access']);
  env.gate.close();
});

test('a visible return during an in-flight access remains deferred until the request settles', () => {
  let busy = true;
  const env = environment('hidden', () => busy);
  env.gate.run();
  env.show();
  assert.deepEqual(env.requests, []);
  busy = false;
  env.gate.resumeDeferred();
  assert.deepEqual(env.requests, ['desktop-access']);
  env.gate.resumeDeferred();
  assert.equal(env.requests.length, 1);
  env.gate.close();
});
