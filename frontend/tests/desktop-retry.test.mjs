import assert from 'node:assert/strict';
import test from 'node:test';
import { createDesktopRetry, deferHiddenDesktopResponse } from '../src/experience/desktopRetry.js';
import { createDesktopVisibility } from '../src/experience/desktopVisibility.js';

function harness() {
  const page = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const browser = new EventTarget();
  const timers = new Map();
  const statuses = [];
  const delays = [];
  let nextTimer = 0;
  let requests = 0;
  const retry = createDesktopRetry({
    delays: [750, 1500, 3000],
    setTimer(callback, delay) {
      delays.push(delay);
      const id = ++nextTimer;
      timers.set(id, callback);
      return id;
    },
    clearTimer: id => timers.delete(id),
    ready: () => visibility.visible(),
    onRetry: () => { requests++; },
    onWaiting: () => statuses.push('reconnecting'),
    onExhausted: () => statuses.push('disconnected'),
    onDeferred: () => visibility.defer(),
  });
  const visibility = createDesktopVisibility({
    page, browser, clearRetry: retry.pause,
    connect: () => retry.hasPending() ? retry.resume() : requests++,
  });
  return {
    retry, visibility, statuses, delays,
    requests: () => requests,
    pending: () => timers.size,
    fire() {
      assert.equal(timers.size, 1);
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      callback();
    },
    hide() {
      page.visibilityState = 'hidden';
      page.dispatchEvent(new Event('visibilitychange'));
    },
    show() {
      page.visibilityState = 'visible';
      page.dispatchEvent(new Event('visibilitychange'));
    },
    close() { visibility.close(); retry.close(); },
  };
}

test('hide/show cannot bypass the three retry attempts or their delays', () => {
  const env = harness();
  env.visibility.run();
  assert.equal(env.requests(), 1);
  env.retry.schedule();
  for (let i = 0; i < 5; i++) {
    env.hide();
    assert.equal(env.pending(), 0);
    env.show();
    assert.equal(env.pending(), 1);
    assert.equal(env.requests(), 1);
  }
  assert.deepEqual(env.delays, Array(6).fill(750));
  env.fire();
  assert.equal(env.requests(), 2);

  env.retry.schedule();
  env.hide();
  env.show();
  assert.deepEqual(env.delays.slice(-2), [1500, 1500]);
  env.fire();
  assert.equal(env.requests(), 3);

  env.retry.schedule();
  env.hide();
  env.show();
  assert.deepEqual(env.delays.slice(-2), [3000, 3000]);
  env.fire();
  assert.equal(env.requests(), 4);
  env.retry.schedule();
  assert.equal(env.pending(), 0);
  assert.equal(env.requests(), 4);
  assert.equal(env.statuses.at(-1), 'disconnected');
  env.close();
});

test('disconnect while hidden reports reconnecting before a visible retry', () => {
  const env = harness();
  env.visibility.run();
  env.hide();
  env.retry.schedule();
  assert.deepEqual(env.statuses, ['reconnecting']);
  assert.equal(env.pending(), 0);
  env.show();
  assert.deepEqual(env.delays, [750]);
  assert.equal(env.requests(), 1);
  env.fire();
  assert.equal(env.requests(), 2);
  env.close();
});

test('a successful third retry response received while hidden cannot trigger a fifth access request', () => {
  const env = harness();
  env.visibility.run(); // initial access request
  for (const delay of [750, 1500, 3000]) {
    env.retry.schedule(); // previous access request failed
    assert.equal(env.delays.at(-1), delay);
    env.fire();
  }
  assert.equal(env.requests(), 4);
  assert.deepEqual(env.delays, [750, 1500, 3000]);

  // Retry 3 succeeded after the tab was hidden. The response cannot attach
  // noVNC, but it must not reset or bypass the already exhausted retry budget.
  env.hide();
  assert.equal(deferHiddenDesktopResponse(env.visibility, env.retry), true);
  assert.equal(env.statuses.at(-1), 'disconnected');
  env.show();
  assert.equal(env.pending(), 0);
  assert.equal(env.requests(), 4);
  assert.deepEqual(env.delays, [750, 1500, 3000]);
  env.close();
});

test('a hidden access response waits for the remaining retry delay after returning', () => {
  const env = harness();
  env.visibility.run();
  env.hide();
  assert.equal(deferHiddenDesktopResponse(env.visibility, env.retry), true);
  assert.equal(env.pending(), 0);
  env.show();
  assert.equal(env.pending(), 1);
  assert.equal(env.requests(), 1);
  assert.deepEqual(env.delays, [750]);
  env.fire();
  assert.equal(env.requests(), 2);
  env.close();
});
