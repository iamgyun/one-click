import assert from 'node:assert/strict';
import test from 'node:test';
import { createDesktopRetry } from '../src/experience/desktopRetry.js';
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
