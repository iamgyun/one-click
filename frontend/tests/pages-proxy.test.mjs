import assert from 'node:assert/strict';
import { test } from 'node:test';
import { proxyRequest } from '../functions/api/[[path]].js';

const PAGE_ORIGIN = 'https://one-click-lcf.pages.dev';
const FUNNEL_ORIGIN = 'https://cosmohack.tail1234.ts.net';
const SECRET = 'local-test-secret-that-is-at-least-32-characters';

function context(path, { method = 'GET', headers = {}, body, duplex, env = {} } = {}) {
  return {
    request: new Request(`${PAGE_ORIGIN}${path}`, { method, headers, body, duplex }),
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
      Cookie: 'oneclick_session=abc',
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
    assert.equal(init.headers.get('cookie'), 'oneclick_session=abc');
    assert.equal(init.headers.get('x-csrf-token'), 'csrf');
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    assert.equal(init.headers.get('x-forwarded-host'), null);
    assert.equal(new TextDecoder().decode(init.body), '{}');
    return new Response('{"csrf_token":"ok"}', {
      headers: {
        'Content-Type': 'application/json',
        'Set-Cookie': 'oneclick_session=abc; Secure; HttpOnly; SameSite=Lax',
      },
    });
  });
  assert.equal(calls, 1);
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('cache-control'), 'no-store');
  assert.match(result.headers.get('set-cookie'), /oneclick_session=abc/);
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
    assert.equal((await result.json()).error.code, 'VM_UNAVAILABLE', value);
  }
});

test('path escapes, unsupported methods, and cross-site origins never reach upstream', async () => {
  const badRequests = [
    [context('/api/%2e%2e/internal/desktop-auth'), 'api', 404],
    [context('/internal/desktop-auth'), 'api', 404],
    [context('/api/admin/reset'), 'api', 404],
    [context('/api/availability', { method: 'OPTIONS' }), 'api', 405],
    [context('/api/session/start', { method: 'GET' }), 'api', 405],
    [context('/api/session/heartbeat', { method: 'GET' }), 'api', 405],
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
    assert.equal(typeof (await result.json()).error.code, 'string');
  }
});

test('desktop heartbeat forwards only the authenticated fixed route', async () => {
  const ctx = context('/api/session/heartbeat', {
    method: 'POST',
    headers: { Origin: PAGE_ORIGIN, Cookie: 'oneclick_session=abc', 'X-CSRF-Token': 'csrf' },
    body: JSON.stringify({ lease_id: 'lease-1' }),
  });
  const result = await proxyRequest(ctx, 'api', async (target, init) => {
    assert.equal(target, `${FUNNEL_ORIGIN}/api/session/heartbeat`);
    assert.equal(init.method, 'POST');
    assert.equal(init.headers.get('cookie'), 'oneclick_session=abc');
    assert.equal(init.headers.get('x-csrf-token'), 'csrf');
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    return Response.json({ ok: true });
  });
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), { ok: true });
});

test('proxy method errors and upstream 405 preserve the API error contract', async () => {
  for (const [path, method, allowed] of [
    ['/api/session/start', 'GET', 'POST'],
    ['/api/availability', 'POST', 'GET'],
  ]) {
    const result = await proxyRequest(
      context(path, { method, headers: { Origin: PAGE_ORIGIN } }),
      'api',
      () => { throw new Error('unsupported method must not reach upstream'); },
    );
    assert.equal(result.status, 405);
    assert.equal(result.headers.get('allow'), allowed);
    assert.deepEqual(await result.json(), {
      error: { code: 'METHOD_NOT_ALLOWED', message: 'Method not allowed.' },
    });
  }

  const upstreamError = { error: { code: 'METHOD_NOT_ALLOWED', message: 'Backend method error.' } };
  const forwarded = await proxyRequest(context('/api/availability'), 'api', async () =>
    new Response(JSON.stringify(upstreamError), {
      status: 405,
      headers: { 'Content-Type': 'application/json', Allow: 'GET, HEAD' },
    }));
  assert.equal(forwarded.status, 405);
  assert.equal(forwarded.headers.get('allow'), 'GET, HEAD');
  assert.deepEqual(await forwarded.json(), upstreamError);

  const unconfigured = await proxyRequest(
    context('/api/availability', { env: { ORIGIN_SHARED_SECRET: '' } }),
    'api',
    () => { throw new Error('missing configuration must not reach upstream'); },
  );
  assert.equal(unconfigured.status, 503);
  assert.equal(unconfigured.headers.get('cache-control'), 'no-store');
  assert.equal((await unconfigured.json()).error.code, 'VM_UNAVAILABLE');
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

test('streaming POST stops at the 1MiB limit without reading the remaining chunks', async () => {
  for (const extraHeaders of [{}, { 'Content-Length': '1' }]) {
    let pulled = 0;
    let cancelled = false;
    let upstreamCalls = 0;
    const stream = new ReadableStream({
      pull(controller) {
        pulled += 1;
        controller.enqueue(new Uint8Array(256 * 1024));
        if (pulled === 16) controller.close();
      },
      cancel() { cancelled = true; },
    });
    const result = await proxyRequest(context('/api/session/start', {
      method: 'POST',
      headers: { Origin: PAGE_ORIGIN, ...extraHeaders },
      body: stream,
      duplex: 'half',
    }), 'api', () => { upstreamCalls += 1; });
    assert.equal(result.status, 413);
    assert.equal((await result.json()).error.code, 'PAYLOAD_TOO_LARGE');
    assert.equal(upstreamCalls, 0);
    assert.equal(cancelled, true);
    assert.ok(pulled < 16, `read all ${pulled} chunks before rejecting`);
  }
});

test('streaming POST forwards every byte when under the 1MiB limit', async () => {
  const pieces = [Uint8Array.of(0, 1, 255), Uint8Array.of(42, 43, 44, 45)];
  const expected = Uint8Array.from(pieces.flatMap(piece => [...piece]));
  let index = 0;
  const stream = new ReadableStream({
    pull(controller) {
      if (index === pieces.length) controller.close();
      else controller.enqueue(pieces[index++]);
    },
  });
  const result = await proxyRequest(context('/api/session/start', {
    method: 'POST', headers: { Origin: PAGE_ORIGIN }, body: stream, duplex: 'half',
  }), 'api', async (_target, init) => {
    assert.deepEqual(new Uint8Array(init.body), expected);
    return Response.json({ ok: true });
  });
  assert.equal(result.status, 200);
});

test('a streaming POST of exactly 1MiB is accepted', async () => {
  const chunk = new Uint8Array(256 * 1024).fill(7);
  let count = 0;
  const stream = new ReadableStream({
    pull(controller) {
      if (count === 4) controller.close();
      else { controller.enqueue(chunk); count += 1; }
    },
  });
  const result = await proxyRequest(context('/api/session/start', {
    method: 'POST', headers: { Origin: PAGE_ORIGIN }, body: stream, duplex: 'half',
  }), 'api', async (_target, init) => {
    assert.equal(init.body.byteLength, 1024 * 1024);
    assert.equal(new Uint8Array(init.body)[1024 * 1024 - 1], 7);
    return Response.json({ ok: true });
  });
  assert.equal(result.status, 200);
});

test('a POST without a body forwards an empty body', async () => {
  const result = await proxyRequest(context('/api/browser-session', {
    method: 'POST', headers: { Origin: PAGE_ORIGIN },
  }), 'api', async (_target, init) => {
    assert.equal(init.body.byteLength, 0);
    return Response.json({ csrf_token: 'ok' });
  });
  assert.equal(result.status, 200);
});

test('failed stream cancellation still returns the known 413 error', async () => {
  const stream = new ReadableStream({
    pull(controller) { controller.enqueue(new Uint8Array(1024 * 1024 + 1)); },
    cancel() { throw new Error('cancel failed'); },
  });
  const result = await proxyRequest(context('/api/session/start', {
    method: 'POST', headers: { Origin: PAGE_ORIGIN }, body: stream, duplex: 'half',
  }), 'api', () => { throw new Error('must not fetch'); });
  assert.equal(result.status, 413);
  assert.equal((await result.json()).error.code, 'PAYLOAD_TOO_LARGE');
});

test('desktop WebSocket preserves authentication and passes through only 101', async () => {
  const ctx = context('/ws/desktop?lease_id=lease-1', {
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_session=abc',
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
    assert.equal(init.headers.get('cookie'), 'oneclick_session=abc');
    assert.equal(init.headers.get('sec-websocket-protocol'), 'binary');
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    return upgraded;
  });
  assert.equal(result, upgraded);

  const unavailable = await proxyRequest(ctx, 'websocket', async () =>
    new Response(null, { status: 403 }));
  assert.equal(unavailable.status, 502);
});
