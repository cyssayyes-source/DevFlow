import { net, protocol, type Session } from 'electron';
import { realpath } from 'node:fs/promises';
import { isAbsolute, join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

export const PRODUCTION_URL = 'devflow://app/';

export function rendererURL(developmentURL: string | undefined): string {
  if (!developmentURL) return PRODUCTION_URL;
  const url = new URL(developmentURL);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || url.username || url.password
    || url.pathname !== '/' || url.search || url.hash) throw new Error('Invalid desktop development URL');
  return url.href;
}

export function isRendererPage(value: string, entryURL: string): boolean {
  try {
    const url = new URL(value);
    const entry = new URL(entryURL);
    return url.protocol === entry.protocol && url.host === entry.host && !url.username && !url.password
      && (url.pathname === '/' || url.pathname === '/index.html');
  } catch { return false; }
}

export function rendererCSP(entryURL: string): string {
  const isDev = entryURL !== PRODUCTION_URL;
  const socketOrigin = isDev ? new URL(entryURL).origin.replace('http:', 'ws:') : '';
  return [
    "default-src 'self'",
    `script-src 'self'${isDev ? " 'unsafe-inline'" : ''}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self' data:",
    `connect-src 'self' ${socketOrigin}`.trim(),
    "object-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-src 'none'", "frame-ancestors 'none'",
  ].join('; ');
}

export function secureSession(session: Session, entryURL: string): void {
  session.setPermissionRequestHandler((contents, permission, callback, details) => {
    callback(permission === 'clipboard-sanitized-write' && details.isMainFrame && isRendererPage(contents.getURL(), entryURL));
  });
  session.setPermissionCheckHandler((contents, permission) =>
    permission === 'clipboard-sanitized-write' && Boolean(contents && isRendererPage(contents.getURL(), entryURL)));
  session.webRequest.onHeadersReceived((details, callback) => {
    if (isRendererPage(details.url, entryURL)) {
      callback({ responseHeaders: { ...details.responseHeaders, 'Content-Security-Policy': [rendererCSP(entryURL)] } });
    } else callback({});
  });
}

export async function registerRendererProtocol(rendererDirectory: string): Promise<void> {
  const root = await realpath(rendererDirectory);
  protocol.handle('devflow', async (request) => {
    const url = new URL(request.url);
    if (url.host !== 'app' || url.username || url.password || !['GET', 'HEAD'].includes(request.method)) {
      return new Response(null, { status: 403 });
    }
    const resource = url.pathname === '/' || url.pathname === '/index.html' ? 'index.html'
      : /^\/assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*$/.test(url.pathname) ? url.pathname.slice(1) : null;
    if (!resource) return new Response(null, { status: 404 });
    try {
      // Resolve links as well as path segments before serving a bundled resource.
      const file = await realpath(join(root, resource));
      const fromRoot = relative(root, file);
      if (isAbsolute(fromRoot) || fromRoot === '..' || fromRoot.startsWith(`..${sep}`)) return new Response(null, { status: 403 });
      const response = await net.fetch(pathToFileURL(file).href);
      const headers = new Headers(response.headers);
      headers.set('Content-Security-Policy', rendererCSP(PRODUCTION_URL));
      headers.set('X-Content-Type-Options', 'nosniff');
      return new Response(request.method === 'HEAD' ? null : response.body, { status: response.status, headers });
    } catch { return new Response(null, { status: 404 }); }
  });
}
