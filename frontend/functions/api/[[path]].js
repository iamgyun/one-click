// Cloudflare Pages keeps the browser on one origin while the VM backend stays
// on the Windows host. Only the fixed API and desktop routes use this proxy.
const API_METHODS = new Map([
  ['/api/browser-session', 'POST'],
  ['/api/availability', 'GET'],
  ['/api/session/start', 'POST'],
  ['/api/session/current', 'GET'],
  ['/api/session/desktop-access', 'POST'],
  ['/api/session/end', 'POST'],
  ['/api/session/result', 'GET'],
]);
const MAX_API_BODY_BYTES = 1024 * 1024;
const API_HEADERS = [
  'accept',
  'content-type',
  'cookie',
  'origin',
  'x-csrf-token',
  'idempotency-key',
];

function jsonError(status, message) {
  return new Response(JSON.stringify({ error: { message } }), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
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

function apiResponse(upstream, method) {
  // No upstream Location or hop-by-hop headers reach the browser. In
  // particular, a redirect must not reveal or navigate to the Funnel URL.
  if (upstream.status >= 300 && upstream.status < 400) {
    return jsonError(502, 'VM backend returned an unexpected redirect.');
  }
  const headers = copyHeaders(upstream.headers, [
    'content-type',
    'retry-after',
  ]);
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
  if (!config) return jsonError(503, 'VM backend is not configured.');

  const incoming = new URL(request.url);
  const isSocket = kind === 'websocket';
  if (isSocket ? incoming.pathname !== '/ws/desktop' : !API_METHODS.has(incoming.pathname)) {
    return jsonError(404, 'Route not found.');
  }

  const origin = request.headers.get('origin');
  if (origin && origin !== incoming.origin) {
    return jsonError(403, 'Invalid request origin.');
  }
  if (isSocket) {
    if (request.method !== 'GET' || !origin ||
        request.headers.get('upgrade')?.toLowerCase() !== 'websocket') {
      return jsonError(400, 'WebSocket upgrade required.');
    }
  } else if (request.method !== API_METHODS.get(incoming.pathname)) {
    return jsonError(405, 'Method not allowed.');
  } else if (request.method === 'POST' && !origin) {
    return jsonError(403, 'Request origin required.');
  }

  const headers = copyHeaders(request.headers, isSocket
    ? ['cookie', 'origin', 'sec-websocket-protocol']
    : API_HEADERS);
  headers.set('X-Edge-Secret', config.secret);
  if (isSocket) headers.set('Upgrade', 'websocket');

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
        return jsonError(502, 'VM desktop is unavailable.');
      }
      return upstream;
    }

    let body;
    if (request.method === 'POST') {
      const declaredLength = Number(request.headers.get('content-length'));
      if (Number.isFinite(declaredLength) && declaredLength > MAX_API_BODY_BYTES) {
        return jsonError(413, 'Request body is too large.');
      }
      body = await request.arrayBuffer();
      if (body.byteLength > MAX_API_BODY_BYTES) {
        return jsonError(413, 'Request body is too large.');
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
    return jsonError(502, 'VM backend is unavailable.');
  }
}

export function onRequest(context) {
  return proxyRequest(context, 'api');
}
