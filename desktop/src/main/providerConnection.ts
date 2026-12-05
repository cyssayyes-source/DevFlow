import { randomUUID } from 'node:crypto';
import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection.js';

const MAX_RESPONSE_BYTES = 1024 * 1024;
const DEFAULT_TIMEOUT_MS = 10_000;

type TestConnectionOptions = {
  fetch?: (input: string, init?: RequestInit) => Promise<Response>;
  env?: Readonly<Record<string, string | undefined>>;
  signal?: AbortSignal;
  timeoutMs?: number;
};

function parseRequest(input: unknown): ProviderConnectionRequest | null {
  if (!input || typeof input !== 'object' || Array.isArray(input)) return null;
  if (Object.keys(input).some((key) => !['protocol', 'baseUrl', 'credentialEnv'].includes(key))) return null;
  const { protocol, baseUrl, credentialEnv } = input as Record<string, unknown>;
  if (protocol !== 'openai-compatible' && protocol !== 'anthropic') return null;
  if (typeof baseUrl !== 'string' || !baseUrl.trim() || baseUrl.length > 2048) return null;
  if (/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(baseUrl)) return null;
  if (typeof credentialEnv !== 'string' || credentialEnv.length > 256) return null;
  const envName = credentialEnv.trim();
  if (envName && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(envName)) return null;
  return { protocol, baseUrl: baseUrl.trim(), credentialEnv: envName };
}

function isLoopback(hostname: string): boolean {
  return hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '[::1]';
}

export type ProviderBindingDetails = Readonly<{
  protocol: ProviderConnectionRequest['protocol'];
  endpoint: string;
  credentialEnv: string;
}>;

type PreparedConnection = {
  request: Readonly<ProviderConnectionRequest>;
  details: ProviderBindingDetails;
};

function prepareConnection(input: unknown): PreparedConnection | Extract<ProviderConnectionResult, { ok: false }> {
  const request = parseRequest(input);
  if (!request) return { ok: false, code: 'invalid_config' };
  let endpoint: URL;
  try {
    endpoint = new URL(request.baseUrl);
    if (!['https:', 'http:'].includes(endpoint.protocol) || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) {
      return { ok: false, code: 'invalid_config' };
    }
  } catch { return { ok: false, code: 'invalid_config' }; }
  if (request.credentialEnv && endpoint.protocol !== 'https:' && !isLoopback(endpoint.hostname)) return { ok: false, code: 'insecure_url' };
  const basePath = endpoint.pathname.replace(/\/+$/, '');
  const normalized = Object.freeze({ ...request, baseUrl: endpoint.href });
  endpoint.pathname = `${basePath}${request.protocol === 'anthropic' && !basePath.endsWith('/v1') ? '/v1' : ''}/models`;
  return { request: normalized, details: Object.freeze({ protocol: request.protocol, endpoint: endpoint.href, credentialEnv: request.credentialEnv }) };
}

export class ProviderConnectionBroker {
  private generation = 0;
  private confirming = false;
  private binding: { id: string; expiresAt: number; connection: PreparedConnection } | undefined;
  private active: AbortController | undefined;

  constructor(private readonly options: TestConnectionOptions = {}, private readonly now: () => number = () => performance.now()) {}

  cancel(): void {
    this.generation += 1;
    this.binding = undefined;
    this.active?.abort();
  }

  async prepare(input: unknown, confirm: (details: ProviderBindingDetails) => Promise<boolean>): Promise<ProviderConnectionBinding> {
    // Keep one native prompt open; cancellation invalidates its eventual result.
    if (this.confirming) return { ok: false, code: 'confirmation_pending' };
    this.cancel();
    const connection = prepareConnection(input);
    if ('ok' in connection) return connection;
    const generation = this.generation;
    if (connection.details.credentialEnv) {
      this.confirming = true;
      try {
        if (!await confirm(connection.details) || generation !== this.generation) return { ok: false, code: 'cancelled' };
      } catch { return { ok: false, code: 'cancelled' }; }
      finally { this.confirming = false; }
    }
    if (generation !== this.generation) return { ok: false, code: 'cancelled' };
    const id = randomUUID();
    this.binding = { id, expiresAt: this.now() + 60_000, connection };
    return { ok: true, bindingId: id };
  }

  async test(bindingId: unknown): Promise<ProviderConnectionResult> {
    const binding = this.binding;
    if (typeof bindingId !== 'string' || !binding || binding.id !== bindingId) return { ok: false, code: 'binding_invalid' };
    this.binding = undefined;
    if (this.now() >= binding.expiresAt) return { ok: false, code: 'binding_invalid' };
    const controller = new AbortController();
    this.active = controller;
    try { return await testProviderConnection(binding.connection.request, { ...this.options, signal: controller.signal }); }
    finally { if (this.active === controller) this.active = undefined; }
  }
}

async function readJson(response: Response, signal: AbortSignal): Promise<unknown> {
  if (!response.body) throw new Error('Invalid response');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = '';
  let completed = false;
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    while (true) {
      signal.throwIfAborted();
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) {
        completed = true;
        break;
      }
      bytes += value.byteLength;
      if (bytes > MAX_RESPONSE_BYTES) throw new Error('Response too large');
      text += decoder.decode(value, { stream: true });
    }
    text += decoder.decode();
    return JSON.parse(text) as unknown;
  } finally {
    signal.removeEventListener('abort', cancel);
    if (!completed) await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

function httpFailure(status: number): ProviderConnectionResult {
  const codes = { 401: 'auth', 403: 'forbidden', 404: 'not_found', 429: 'rate_limited' } as const;
  return { ok: false, code: codes[status as keyof typeof codes] ?? 'http_error', status };
}

// Trusted transport helper. Renderer requests must go through the broker.
export async function testProviderConnection(input: unknown, options: TestConnectionOptions = {}): Promise<ProviderConnectionResult> {
  const connection = prepareConnection(input);
  if ('ok' in connection) return connection;
  if (options.signal?.aborted) return { ok: false, code: 'cancelled' };
  const request = connection.request;

  const environment = options.env ?? process.env;
  const environmentValue = request.credentialEnv && Object.hasOwn(environment, request.credentialEnv)
    ? environment[request.credentialEnv] : undefined;
  const credential = typeof environmentValue === 'string' ? environmentValue.trim() : undefined;
  if (request.credentialEnv && !credential) return { ok: false, code: 'missing_credential' };

  const controller = new AbortController();
  const abort = () => controller.abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  if (options.signal?.aborted) controller.abort();
  let timedOut = false;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
  const startedAt = performance.now();
  try {
    controller.signal.throwIfAborted();
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (request.protocol === 'anthropic') {
      headers['anthropic-version'] = '2023-06-01';
      if (credential) headers['x-api-key'] = credential;
    } else if (credential) headers.Authorization = `Bearer ${credential}`;
    const response = await (options.fetch ?? globalThis.fetch)(connection.details.endpoint, {
      method: 'GET', headers, redirect: 'manual', credentials: 'omit', cache: 'no-store', signal: controller.signal,
    });
    if (!response.ok) {
      await response.body?.cancel().catch(() => undefined);
      return httpFailure(response.status);
    }
    let payload: unknown;
    try { payload = await readJson(response, controller.signal); }
    catch {
      if (controller.signal.aborted) throw new Error('Aborted');
      return { ok: false, code: 'invalid_response' };
    }
    if (!payload || typeof payload !== 'object' || !('data' in payload) || !Array.isArray(payload.data)
      || !payload.data.every((model: unknown) => model !== null && typeof model === 'object' && 'id' in model && typeof model.id === 'string' && model.id.trim().length > 0)) {
      return { ok: false, code: 'invalid_response' };
    }
    return { ok: true, modelCount: payload.data.length, latencyMs: Math.round(performance.now() - startedAt) };
  } catch {
    return { ok: false, code: timedOut ? 'timeout' : controller.signal.aborted ? 'cancelled' : 'network' };
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abort);
  }
}
