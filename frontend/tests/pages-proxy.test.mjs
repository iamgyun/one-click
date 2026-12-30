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

test('answer pairing issuance preserves owner authentication and still requires Origin', async () => {
  let calls = 0;
  const options = {
    method: 'POST',
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_session=owner',
      'X-CSRF-Token': 'owner-csrf',
      Authorization: 'Bearer must-not-forward',
      'X-Edge-Secret': 'must-not-forward',
    },
    body: '{"contract_version":"incident-response.v1"}',
  };
  const result = await proxyRequest(context('/api/session/answer-pairings', options), 'api', async (target, init) => {
    calls += 1;
    assert.equal(target, `${FUNNEL_ORIGIN}/api/session/answer-pairings`);
    assert.equal(init.headers.get('origin'), PAGE_ORIGIN);
    assert.equal(init.headers.get('cookie'), 'oneclick_session=owner');
    assert.equal(init.headers.get('x-csrf-token'), 'owner-csrf');
    assert.equal(init.headers.get('authorization'), null);
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    return Response.json({ pairing_code: 'SYNTHETIC123' }, { status: 201 });
  });
  assert.equal(result.status, 201);
  assert.equal(calls, 1);

  const rejected = await proxyRequest(context('/api/session/answer-pairings', {
    method: 'POST', body: '{}',
  }), 'api', () => { throw new Error('owner issuance requires Origin'); });
  assert.equal(rejected.status, 403);
  assert.equal((await rejected.json()).error.code, 'ORIGIN_FORBIDDEN');
});

test('native claim and submission omit Origin while only submission forwards Bearer', async () => {
  for (const path of ['/api/session/answer-pairings/claim', '/api/session/answers']) {
    const result = await proxyRequest(context(path, {
      method: 'POST',
      headers: {
        Authorization: 'Bearer synthetic-per-session-grant',
        'Content-Type': 'application/json',
        'Idempotency-Key': 'synthetic-final-request',
      },
      body: '{"synthetic":true}',
    }), 'api', async (target, init) => {
      assert.equal(target, `${FUNNEL_ORIGIN}${path}`);
      assert.equal(init.method, 'POST');
      assert.equal(init.headers.get('origin'), null);
      assert.equal(init.headers.get('authorization'), path === '/api/session/answers'
        ? 'Bearer synthetic-per-session-grant' : null);
      assert.equal(init.headers.get('idempotency-key'), 'synthetic-final-request');
      assert.equal(init.headers.get('x-edge-secret'), SECRET);
      assert.equal(init.redirect, 'manual');
      assert.equal(new TextDecoder().decode(init.body), '{"synthetic":true}');
      return Response.json({ submitted: true });
    });
    assert.equal(result.status, 200, path);
    assert.equal(result.headers.get('cache-control'), 'no-store');
  }
});

test('answers GET preserves owner query and cookies but strips Bearer credentials', async () => {
  const path = '/api/session/answers?session_id=11111111-1111-4111-8111-111111111111';
  const result = await proxyRequest(context(path, {
    headers: { Cookie: 'oneclick_session=owner', Authorization: 'Bearer must-not-forward' },
  }), 'api', async (target, init) => {
    assert.equal(target, `${FUNNEL_ORIGIN}${path}`);
    assert.equal(init.method, 'GET');
    assert.equal(init.headers.get('cookie'), 'oneclick_session=owner');
    assert.equal(init.headers.get('authorization'), null);
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    assert.equal(init.body, undefined);
    return Response.json({ submission: null });
  });
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), { submission: null });
});

test('native Origin exemptions and Bearer forwarding never extend to browser routes', async () => {
  for (const path of [
    '/api/browser-session', '/api/session/start', '/api/session/desktop-access',
    '/api/session/heartbeat', '/api/session/end', '/api/session/answer-pairings',
  ]) {
    const rejected = await proxyRequest(context(path, {
      method: 'POST', headers: { Authorization: 'Bearer synthetic-grant' }, body: '{}',
    }), 'api', () => { throw new Error('browser POST still requires Origin'); });
    assert.equal(rejected.status, 403, path);

    const accepted = await proxyRequest(context(path, {
      method: 'POST',
      headers: { Origin: PAGE_ORIGIN, Authorization: 'Bearer synthetic-grant' },
      body: '{}',
    }), 'api', async (_target, init) => {
      assert.equal(init.headers.get('authorization'), null, path);
      return Response.json({ ok: true });
    });
    assert.equal(accepted.status, 200, path);
  }
  for (const path of ['/api/availability', '/api/session/current', '/api/session/result']) {
    const result = await proxyRequest(context(path, {
      headers: { Authorization: 'Bearer synthetic-grant' },
    }), 'api', async (_target, init) => {
      assert.equal(init.headers.get('authorization'), null, path);
      return Response.json({ ok: true });
    });
    assert.equal(result.status, 200, path);
  }
});

test('a present Origin must match exactly even on native answer routes', async () => {
  for (const path of ['/api/session/answer-pairings/claim', '/api/session/answers']) {
    for (const origin of ['', 'null', 'https://attacker.invalid', `${PAGE_ORIGIN}/`, `${PAGE_ORIGIN}, ${PAGE_ORIGIN}`]) {
      const result = await proxyRequest(context(path, {
        method: 'POST', headers: { Origin: origin }, body: '{}',
      }), 'api', () => { throw new Error('invalid Origin must not reach upstream'); });
      assert.equal(result.status, 403, `${path}: ${origin}`);
      assert.equal((await result.json()).error.code, 'ORIGIN_FORBIDDEN');
    }
    const duplicateOrigin = new Headers();
    duplicateOrigin.append('Origin', PAGE_ORIGIN);
    duplicateOrigin.append('Origin', PAGE_ORIGIN);
    const duplicate = await proxyRequest(context(path, {
      method: 'POST', headers: duplicateOrigin, body: '{}',
    }), 'api', () => { throw new Error('duplicate Origin must not reach upstream'); });
    assert.equal(duplicate.status, 403);

    const accepted = await proxyRequest(context(path, {
      method: 'POST', headers: { Origin: PAGE_ORIGIN }, body: '{}',
    }), 'api', async () => Response.json({ ok: true }));
    assert.equal(accepted.status, 200);
  }
});

test('new answer routes expose their exact allowed methods', async () => {
  for (const [path, method, allowed] of [
    ['/api/session/answer-pairings', 'GET', 'POST'],
    ['/api/session/answer-pairings/claim', 'GET', 'POST'],
    ['/api/session/answers', 'PATCH', 'GET, POST'],
    ['/api/session/heartbeat', 'GET', 'POST'],
    ['/api/session/heartbeat', 'PATCH', 'POST'],
  ]) {
    const result = await proxyRequest(context(path, { method }), 'api', () => {
      throw new Error('unsupported method must not reach upstream');
    });
    assert.equal(result.status, 405, `${method} ${path}`);
    assert.equal(result.headers.get('allow'), allowed);
  }
});

test('new answer body limits accept the boundary and reject excess regardless of declared length', async () => {
  for (const [path, limit] of [
    ['/api/session/answer-pairings', 2 * 1024],
    ['/api/session/answer-pairings/claim', 2 * 1024],
    ['/api/session/answers', 8 * 1024],
  ]) {
    const accepted = await proxyRequest(context(path, {
      method: 'POST', headers: { Origin: PAGE_ORIGIN }, body: 'x'.repeat(limit),
    }), 'api', async (_target, init) => {
      assert.equal(init.body.byteLength, limit);
      return Response.json({ ok: true });
    });
    assert.equal(accepted.status, 200, path);
    for (const [headers, body] of [
      [{}, 'x'.repeat(limit + 1)],
      [{ 'Content-Length': '1' }, 'x'.repeat(limit + 1)],
      [{ 'Content-Length': String(limit + 1) }, '{}'],
    ]) {
      const rejected = await proxyRequest(context(path, {
        method: 'POST', headers: { Origin: PAGE_ORIGIN, ...headers }, body,
      }), 'api', () => { throw new Error('oversized body must not reach upstream'); });
      assert.equal(rejected.status, 413, path);
      assert.equal((await rejected.json()).error.code, 'PAYLOAD_TOO_LARGE');
    }
  }
});

test('streamed answer bodies cancel early at each route limit despite a short declared length', async () => {
  for (const path of [
    '/api/session/answer-pairings', '/api/session/answer-pairings/claim', '/api/session/answers',
  ]) {
    let pulled = 0;
    let cancelled = false;
    const stream = new ReadableStream({
      pull(controller) {
        pulled += 1;
        controller.enqueue(new Uint8Array(1024));
        if (pulled === 32) controller.close();
      },
      cancel() { cancelled = true; },
    });
    const result = await proxyRequest(context(path, {
      method: 'POST',
      headers: { Origin: PAGE_ORIGIN, 'Content-Length': '1' },
      body: stream,
      duplex: 'half',
    }), 'api', () => { throw new Error('oversized streamed body must not reach upstream'); });
    assert.equal(result.status, 413, path);
    assert.equal(cancelled, true, path);
    assert.ok(pulled < 32, `${path} read all ${pulled} chunks before rejecting`);
  }
});

test('native submission redirects never reveal grant or upstream configuration', async () => {
  const token = 'synthetic-per-session-grant';
  const result = await proxyRequest(context('/api/session/answers', {
    method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: '{}',
  }), 'api', async (_target, init) => {
    assert.equal(init.redirect, 'manual');
    return new Response(null, { status: 307, headers: { Location: `${FUNNEL_ORIGIN}/private?token=${token}` } });
  });
  assert.equal(result.status, 502);
  assert.equal(result.headers.get('location'), null);
  const body = await result.text();
  for (const secret of [token, SECRET, FUNNEL_ORIGIN]) assert.ok(!body.includes(secret));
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
  const body = JSON.stringify({ lease_id: 'lease-1' });
  const ctx = context('/api/session/heartbeat', {
    method: 'POST',
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_session=abc',
      'X-CSRF-Token': 'csrf',
      Authorization: 'Bearer must-not-authorize-heartbeat',
      'X-Edge-Secret': 'forged-by-browser',
    },
    body,
  });
  const result = await proxyRequest(ctx, 'api', async (target, init) => {
    assert.equal(target, `${FUNNEL_ORIGIN}/api/session/heartbeat`);
    assert.equal(init.method, 'POST');
    assert.equal(init.headers.get('origin'), PAGE_ORIGIN);
    assert.equal(init.headers.get('cookie'), 'oneclick_session=abc');
    assert.equal(init.headers.get('x-csrf-token'), 'csrf');
    assert.equal(init.headers.get('authorization'), null);
    assert.equal(init.headers.get('x-edge-secret'), SECRET);
    assert.equal(init.redirect, 'manual');
    assert.equal(new TextDecoder().decode(init.body), body);
    return Response.json({ ok: true });
  });
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), { ok: true });
});

test('heartbeat cannot use native Origin exemptions even with a submission token', async () => {
  for (const origin of [undefined, '', 'null', 'https://attacker.invalid', `${PAGE_ORIGIN}, ${PAGE_ORIGIN}`]) {
    const headers = {
      Cookie: 'oneclick_session=abc',
      'X-CSRF-Token': 'csrf',
      Authorization: 'Bearer must-not-authorize-heartbeat',
    };
    if (origin !== undefined) headers.Origin = origin;
    const rejected = await proxyRequest(context('/api/session/heartbeat', {
      method: 'POST', headers, body: '{"lease_id":"lease-1"}',
    }), 'api', () => { throw new Error('invalid heartbeat Origin must not reach upstream'); });
    assert.equal(rejected.status, 403, String(origin));
    assert.equal((await rejected.json()).error.code, 'ORIGIN_FORBIDDEN');
  }
});

test('heartbeat preserves a backend CSRF rejection without a Bearer fallback', async () => {
  const error = { error: { code: 'CSRF_INVALID', message: 'Request verification failed.' } };
  const result = await proxyRequest(context('/api/session/heartbeat', {
    method: 'POST',
    headers: {
      Origin: PAGE_ORIGIN,
      Cookie: 'oneclick_session=abc',
      Authorization: 'Bearer must-not-authorize-heartbeat',
    },
    body: '{"lease_id":"lease-1"}',
  }), 'api', async (_target, init) => {
    assert.equal(init.headers.get('x-csrf-token'), null);
    assert.equal(init.headers.get('authorization'), null);
    return Response.json(error, { status: 403 });
  });
  assert.equal(result.status, 403);
  assert.deepEqual(await result.json(), error);
  assert.equal(result.headers.get('cache-control'), 'no-store');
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
      Authorization: 'Bearer must-not-forward',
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
    assert.equal(init.headers.get('authorization'), null);
    return upgraded;
  });
  assert.equal(result, upgraded);

  const unavailable = await proxyRequest(ctx, 'websocket', async () =>
    new Response(null, { status: 403 }));
  assert.equal(unavailable.status, 502);
});
