// Cloudflare Pages keeps the browser on one origin while the VM backend stays
// on the Windows host. Only the fixed API and desktop routes use this proxy.
const API_METHODS = new Map([
  ['/api/browser-session', ['POST']],
  ['/api/availability', ['GET']],
  ['/api/session/start', ['POST']],
  ['/api/session/current', ['GET']],
  ['/api/session/desktop-access', ['POST']],
  ['/api/session/heartbeat', ['POST']],
  ['/api/session/end', ['POST']],
  ['/api/session/result', ['GET']],
  ['/api/session/answer-pairings', ['POST']],
  ['/api/session/answer-pairings/claim', ['POST']],
  ['/api/session/answers', ['GET', 'POST']],
].map(([path, methods]) => [path, new Set(methods)]));
const MAX_API_BODY_BYTES = 1024 * 1024;
const API_BODY_LIMITS = new Map([
  ['/api/session/answer-pairings', 2 * 1024],
  ['/api/session/answer-pairings/claim', 2 * 1024],
  ['/api/session/answers', 8 * 1024],
]);
const NATIVE_POST_PATHS = new Set([
  '/api/session/answer-pairings/claim',
  '/api/session/answers',
]);
const API_HEADERS = [
  'accept',
  'content-type',
  'cookie',
  'origin',
  'x-csrf-token',
  'idempotency-key',
];

function jsonError(status, code, message, extraHeaders = {}) {
  return new Response(JSON.stringify({ error: { code, message } }), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      ...extraHeaders,
    },
  });
}

function upstreamOrigin(env) {
  const value = env?.UPSTREAM_ORIGIN;
  const secret = env?.ORIGIN_SHARED_SECRET;
  if (typeof value !== 'string' || typeof secret !== 'string' ||
      secret.length < 32 || !/^[\x21-\x7e]+$/.test(secret)) {
    return null;
  }

  try {
    const url = new URL(value);
    // The current deployment uses a fixed Tailscale Funnel hostname. Never
    // accept a URL supplied by a visitor, private IP, custom port or path.
    if (url.protocol !== 'https:' || url.username || url.password ||
        url.port || url.pathname !== '/' || url.search || url.hash ||
        !/^[a-z0-9-]+\.[a-z0-9-]+\.ts\.net$/.test(url.hostname)) {
      return null;
    }
    return { origin: url.origin, secret };
  } catch {
    return null;
  }
}

function copyHeaders(source, names) {
  const headers = new Headers();
  for (const name of names) {
    const value = source.get(name);
    if (value !== null) headers.set(name, value);
  }
  return headers;
}

async function readBoundedBody(request, maxBytes) {
  const reader = request.body?.getReader();
  if (!reader) return new ArrayBuffer(0);

  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (size + value.byteLength > maxBytes) {
        // Stop the source before it produces the rest of an oversized upload.
        // A failed cancellation does not turn a known 413 into a 502.
        try {
          await reader.cancel();
        } catch {
          // The body may already have closed while cancellation was pending.
        }
        return null;
      }
      chunks.push(value);
      size += value.byteLength;
    }
  } finally {
    reader.releaseLock();
  }

  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return body.buffer;
}

function apiResponse(upstream, method) {
  // No upstream Location or hop-by-hop headers reach the browser. In
  // particular, a redirect must not reveal or navigate to the Funnel URL.
  if (upstream.status >= 300 && upstream.status < 400) {
    return jsonError(502, 'BAD_UPSTREAM_RESPONSE', 'VM backend returned an unexpected redirect.');
  }
  const headers = copyHeaders(upstream.headers, [
    'content-type',
    'retry-after',
  ]);
  if (upstream.status === 405) {
    const allow = upstream.headers.get('allow');
    if (allow) headers.set('Allow', allow);
  }
  const cookies = upstream.headers.getSetCookie?.() || [];
  if (cookies.length) {
    for (const cookie of cookies) headers.append('Set-Cookie', cookie);
  } else {
    const cookie = upstream.headers.get('set-cookie');
    if (cookie) headers.append('Set-Cookie', cookie);
  }
  headers.set('Cache-Control', 'no-store');
  headers.set('X-Content-Type-Options', 'nosniff');
  const noBody = method === 'HEAD' || upstream.status === 204 || upstream.status === 304;
  return new Response(noBody ? null : upstream.body, {
    status: upstream.status,
    headers,
  });
}

export async function proxyRequest(context, kind, fetchUpstream = fetch) {
  const { request, env } = context;
  const config = upstreamOrigin(env);
  if (!config) return jsonError(503, 'VM_UNAVAILABLE', 'VM backend is not configured.');

  const incoming = new URL(request.url);
  const isSocket = kind === 'websocket';
  if (isSocket ? incoming.pathname !== '/ws/desktop' : !API_METHODS.has(incoming.pathname)) {
    return jsonError(404, 'NOT_FOUND', 'Route not found.');
  }

  const origin = request.headers.get('origin');
  if (origin !== null && origin !== incoming.origin) {
    return jsonError(403, 'ORIGIN_FORBIDDEN', 'Invalid request origin.');
  }
  if (isSocket) {
    if (request.method !== 'GET' || !origin ||
        request.headers.get('upgrade')?.toLowerCase() !== 'websocket') {
      return jsonError(400, 'WEBSOCKET_REQUIRED', 'WebSocket upgrade required.');
    }
  } else if (!API_METHODS.get(incoming.pathname).has(request.method)) {
    return jsonError(405, 'METHOD_NOT_ALLOWED', 'Method not allowed.', {
      Allow: [...API_METHODS.get(incoming.pathname)].join(', '),
    });
  } else if (request.method === 'POST' && origin === null && !NATIVE_POST_PATHS.has(incoming.pathname)) {
    return jsonError(403, 'ORIGIN_FORBIDDEN', 'Request origin required.');
  }

  const headers = copyHeaders(request.headers, isSocket
    ? ['cookie', 'origin', 'sec-websocket-protocol']
    : API_HEADERS);
  headers.set('X-Edge-Secret', config.secret);
  if (isSocket) headers.set('Upgrade', 'websocket');
  if (!isSocket && incoming.pathname === '/api/session/answers' && request.method === 'POST') {
    const authorization = request.headers.get('authorization');
    if (authorization !== null) headers.set('Authorization', authorization);
  }

  const target = `${config.origin}${incoming.pathname}${incoming.search}`;
  try {
    if (isSocket) {
      // Workers return an upstream 101 Response with its webSocket attached.
      // Returning it directly keeps both directions of the VNC stream intact.
      const upstream = await fetchUpstream(target, {
        method: 'GET',
        headers,
        redirect: 'manual',
      });
      if (upstream.status !== 101 || !upstream.webSocket) {
        return jsonError(502, 'VM_UNAVAILABLE', 'VM desktop is unavailable.');
      }
      return upstream;
    }

    let body;
    if (request.method === 'POST') {
      const maxBytes = API_BODY_LIMITS.get(incoming.pathname) ?? MAX_API_BODY_BYTES;
      const declaredLength = Number(request.headers.get('content-length'));
      if (Number.isFinite(declaredLength) && declaredLength > maxBytes) {
        return jsonError(413, 'PAYLOAD_TOO_LARGE', 'Request body is too large.');
      }
      body = await readBoundedBody(request, maxBytes);
      if (body === null) {
        return jsonError(413, 'PAYLOAD_TOO_LARGE', 'Request body is too large.');
      }
    }
    const upstream = await fetchUpstream(target, {
      method: request.method,
      headers,
      body,
      redirect: 'manual',
    });
    return apiResponse(upstream, request.method);
  } catch {
    return jsonError(502, 'VM_UNAVAILABLE', 'VM backend is unavailable.');
  }
}

export function onRequest(context) {
  return proxyRequest(context, 'api');
}
