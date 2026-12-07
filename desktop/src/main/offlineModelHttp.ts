import { session, type Session } from 'electron';
import { allowedOfflineModelUrl } from './offlineModelDownload.js';

/** A dedicated, memory-only session checks every redirect before Chromium sends it. */
export function createOfflineModelFetch(owner: Pick<Session, 'webRequest' | 'fetch'>,
  allow: (url: URL) => boolean = allowedOfflineModelUrl) {
  const requests = new Map<number, number>();
  owner.webRequest.onBeforeRequest((details, callback) => {
    const count = (requests.get(details.id) ?? 0) + 1;
    let allowed = false;
    try { allowed = details.method === 'GET' && count <= 6 && allow(new URL(details.url)); } catch {}
    if (allowed) requests.set(details.id, count);
    callback({ cancel: !allowed });
  });
  owner.webRequest.onBeforeSendHeaders((details, callback) => {
    const headers = { ...details.requestHeaders };
    for (const name of Object.keys(headers)) {
      if (['authorization', 'cookie', 'proxy-authorization', 'referer'].includes(name.toLowerCase())) delete headers[name];
    }
    callback({ requestHeaders: headers });
  });
  owner.webRequest.onCompleted((details) => { requests.delete(details.id); });
  owner.webRequest.onErrorOccurred((details) => { requests.delete(details.id); });
  return (url: string, options: RequestInit): Promise<Response> => {
    if (!allow(new URL(url))) return Promise.reject(new Error('OFFLINE_MODEL_DOWNLOAD_FAILED'));
    const headers = new Headers(options.headers);
    for (const name of ['authorization', 'cookie', 'proxy-authorization', 'referer']) headers.delete(name);
    return owner.fetch(url, { ...options, headers, method: 'GET', redirect: 'follow', credentials: 'omit', cache: 'no-store',
      referrerPolicy: 'no-referrer', bypassCustomProtocolHandlers: true });
  };
}

let originalFetch: ReturnType<typeof createOfflineModelFetch> | undefined;
export function fetchOfflineModel(url: string, options: RequestInit): Promise<Response> {
  originalFetch ??= createOfflineModelFetch(session.fromPartition('offline-model-download', { cache: false }));
  return originalFetch(url, options);
}
