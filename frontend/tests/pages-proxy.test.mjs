import assert from 'node:assert/strict';
import { test } from 'node:test';
import { proxyRequest } from '../functions/api/[[path]].js';

const PAGE_ORIGIN = 'https://one-click-lcf.pages.dev';
const FUNNEL_ORIGIN = 'https://cosmohack.tail1234.ts.net';
const SECRET = 'local-test-secret-that-is-at-least-32-characters';

function context(path, { method = 'GET', headers = {}, body, env = {} } = {}) {
  return {
    request: new Request(`${PAGE_ORIGIN}${path}`, { method, headers, body }),
    env: {
      UPSTREAM_ORIGIN: FUNNEL_ORIGIN,
      ORIGIN_SHARED_SECRET: SECRET,
      ...env,
    },
  };
}

test('API requests keep the Pages origin and only forward approved headers', async () => {
  const ctx = context('/api/browser-session?source=demo', {
    method: 'POST',
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_browser=abc',
      'Content-Type': 'application/json',
      'X-CSRF-Token': 'csrf',
      'X-Edge-Secret': 'forged-by-browser',
      'X-Forwarded-Host': 'attacker.invalid',
    },
    body: '{}',
  });
  let calls = 0;
  const result = await proxyRequest(ctx, 'api', async (target, init) => {
    calls += 1;
    assert.equal(target, `${FUNNEL_ORIGIN}/api/browser-session?source=demo`);
    assert.equal(init.redirect, 'manual');
    assert.equal(init.headers.get('origin'), PAGE_ORIGIN);
    assert.equal(init.headers.get('cookie'), 'oneclick_browser=abc');
    assert.equal(init.headers.get('x-csrf-token'), 'csrf');
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    assert.equal(init.headers.get('x-forwarded-host'), null);
    assert.equal(new TextDecoder().decode(init.body), '{}');
    return new Response('{"csrf_token":"ok"}', {
      headers: {
        'Content-Type': 'application/json',
        'Set-Cookie': 'oneclick_browser=abc; Secure; HttpOnly; SameSite=Lax',
      },
    });
  });
  assert.equal(calls, 1);
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('cache-control'), 'no-store');
  assert.match(result.headers.get('set-cookie'), /oneclick_browser=abc/);
  assert.deepEqual(await result.json(), { csrf_token: 'ok' });
});

test('only a canonical fixed Funnel origin is accepted', async () => {
  const rejected = [
    'http://cosmohack.tail1234.ts.net',
    'https://127.0.0.1',
    'https://cosmohack.tail1234.ts.net:8443',
    'https://cosmohack.tail1234.ts.net/other',
    'https://cosmohack.tail1234.ts.net.evil.invalid',
    'https://user@cosmohack.tail1234.ts.net',
  ];
  for (const value of rejected) {
    const result = await proxyRequest(
      context('/api/availability', { env: { UPSTREAM_ORIGIN: value } }),
      'api',
      () => { throw new Error('must not fetch'); },
    );
    assert.equal(result.status, 503, value);
  }
});

test('path escapes, unsupported methods, and cross-site origins never reach upstream', async () => {
  const badRequests = [
    [context('/api/%2e%2e/internal/desktop-auth'), 'api', 404],
    [context('/internal/desktop-auth'), 'api', 404],
    [context('/api/admin/reset'), 'api', 404],
    [context('/api/availability', { method: 'OPTIONS' }), 'api', 405],
    [context('/api/session/start', { method: 'GET' }), 'api', 405],
    [context('/api/session/start', {
      method: 'POST',
      headers: { Origin: 'https://attacker.invalid' },
    }), 'api', 403],
    [context('/api/session/start', { method: 'POST' }), 'api', 403],
    [context('/ws/desktop', { headers: { Origin: PAGE_ORIGIN } }), 'websocket', 400],
  ];
  for (const [ctx, kind, status] of badRequests) {
    const result = await proxyRequest(ctx, kind, () => { throw new Error('must not fetch'); });
    assert.equal(result.status, status);
  }
});

test('oversized API bodies and upstream redirects are blocked', async () => {
  const tooLarge = await proxyRequest(context('/api/session/start', {
    method: 'POST',
    headers: { Origin: PAGE_ORIGIN },
    body: 'x'.repeat(1024 * 1024 + 1),
  }), 'api', () => { throw new Error('must not fetch'); });
  assert.equal(tooLarge.status, 413);

  const redirect = await proxyRequest(context('/api/availability'), 'api', async () =>
    new Response(null, {
      status: 302,
      headers: { Location: 'https://private.example.invalid/path' },
    }));
  assert.equal(redirect.status, 502);
  assert.equal(redirect.headers.get('location'), null);
});

test('desktop WebSocket preserves authentication and passes through only 101', async () => {
  const ctx = context('/ws/desktop?lease_id=lease-1', {
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_browser=abc',
      Upgrade: 'websocket',
      'Sec-WebSocket-Protocol': 'binary',
      'X-Edge-Secret': 'forged-by-browser',
    },
  });
  const upgraded = { status: 101, webSocket: {} };
  const result = await proxyRequest(ctx, 'websocket', async (target, init) => {
    assert.equal(target, `${FUNNEL_ORIGIN}/ws/desktop?lease_id=lease-1`);
    assert.equal(init.redirect, 'manual');
    assert.equal(init.headers.get('upgrade'), 'websocket');
    assert.equal(init.headers.get('origin'), PAGE_ORIGIN);
    assert.equal(init.headers.get('cookie'), 'oneclick_browser=abc');
    assert.equal(init.headers.get('sec-websocket-protocol'), 'binary');
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    return upgraded;
  });
  assert.equal(result, upgraded);

  const unavailable = await proxyRequest(ctx, 'websocket', async () =>
    new Response(null, { status: 403 }));
  assert.equal(unavailable.status, 502);
});
