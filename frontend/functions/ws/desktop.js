import { proxyRequest } from '../api/[[path]].js';

export function onRequest(context) {
  return proxyRequest(context, 'websocket');
}
