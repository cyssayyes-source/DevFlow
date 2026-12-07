import { randomUUID } from 'node:crypto';
import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection.js';
import { validProviderApiKey } from './providerCredentials.js';

const MAX_RESPONSE_BYTES = 1024 * 1024;
const DEFAULT_TIMEOUT_MS = 10_000;
const MODEL_TIMEOUT_MS = 15_000;

function validModelId(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 120 && /^[A-Za-z0-9][A-Za-z0-9._:/-]*$/.test(value)
    && value.split('/').every((part) => part && part !== '.' && part !== '..');
}

type TestConnectionOptions = {
  fetch?: (input: string, init?: RequestInit) => Promise<Response>;
  env?: Readonly<Record<string, string | undefined>>;
  signal?: AbortSignal;
  timeoutMs?: number;
  readCredential?: (reference: string, request: Readonly<ProviderConnectionRequest>) => Promise<string>;
};

function parseRequest(input: unknown): ProviderConnectionRequest | null {
  if (!input || typeof input !== 'object' || Array.isArray(input)) return null;
  if (Object.keys(input).some((key) => !['protocol', 'baseUrl', 'credentialEnv', 'apiKey', 'credentialRef', 'operation', 'model'].includes(key))) return null;
  const { protocol, baseUrl, credentialEnv, apiKey, credentialRef, operation, model } = input as Record<string, unknown>;
  if (protocol !== 'openai-compatible' && protocol !== 'anthropic' && protocol !== 'gemini') return null;
  if (operation !== undefined && operation !== 'list' && operation !== 'test') return null;
  if (model !== undefined && !validModelId(model)) return null;
  if (operation === 'test' && !validModelId(model)) return null;
  if (typeof baseUrl !== 'string' || !baseUrl.trim() || baseUrl.length > 2048) return null;
  if (/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(baseUrl)) return null;
  if (typeof credentialEnv !== 'string' || credentialEnv.length > 256) return null;
  const envName = credentialEnv.trim();
  if (envName && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(envName)) return null;
  if (apiKey !== undefined && !validProviderApiKey(apiKey)) return null;
  if (credentialRef !== undefined && (typeof credentialRef !== 'string'
    || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(credentialRef))) return null;
  if ([Boolean(envName), apiKey !== undefined, credentialRef !== undefined].filter(Boolean).length > 1) return null;
  return { protocol, baseUrl: baseUrl.trim(), credentialEnv: envName,
    ...(apiKey !== undefined ? { apiKey } : {}), ...(credentialRef !== undefined ? { credentialRef } : {}),
    ...(operation !== undefined ? { operation } : {}), ...(model !== undefined ? { model } : {}) };
}

function isLoopback(hostname: string): boolean {
  return hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '[::1]';
}

export type ProviderBindingDetails = Readonly<{
  protocol: ProviderConnectionRequest['protocol'];
  endpoint: string;
  credentialEnv: string;
  method?: 'POST';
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
  if ((request.credentialEnv || request.apiKey || request.credentialRef) && endpoint.protocol !== 'https:' && !isLoopback(endpoint.hostname)) return { ok: false, code: 'insecure_url' };
  const basePath = endpoint.pathname.replace(/\/+$/, '');
  const normalized = Object.freeze({ ...request, baseUrl: endpoint.href });
  const apiPath = `${basePath}${request.protocol === 'anthropic' && !basePath.endsWith('/v1') ? '/v1' : ''}`;
  endpoint.pathname = request.operation === 'test'
    ? `${apiPath}${request.protocol === 'gemini' ? `/models/${encodeURIComponent(request.model!)}:generateContent`
      : request.protocol === 'anthropic' ? '/messages' : '/chat/completions'}`
    : `${apiPath}/models`;
  return { request: normalized, details: Object.freeze({ protocol: request.protocol, endpoint: endpoint.href,
    credentialEnv: request.credentialEnv, ...(request.operation === 'test' ? { method: 'POST' as const } : {}) }) };
}

export class ProviderConnectionBroker {
  private generation = 0;
  private confirming = false;
  private binding: { id: string; expiresAt: number; connection: PreparedConnection } | undefined;
  private expiryTimer: ReturnType<typeof setTimeout> | undefined;
  private active: AbortController | undefined;

  constructor(private readonly options: TestConnectionOptions = {}, private readonly now: () => number = () => performance.now()) {}

  cancel(): void {
    this.generation += 1;
    clearTimeout(this.expiryTimer);
    this.expiryTimer = undefined;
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
    this.expiryTimer = setTimeout(() => { this.binding = undefined; this.expiryTimer = undefined; }, 60_000);
    this.expiryTimer.unref();
    return { ok: true, bindingId: id };
  }

  async test(bindingId: unknown): Promise<ProviderConnectionResult> {
    const binding = this.binding;
    if (typeof bindingId !== 'string' || !binding || binding.id !== bindingId) return { ok: false, code: 'binding_invalid' };
    clearTimeout(this.expiryTimer);
    this.expiryTimer = undefined;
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

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function modelResponse(payload: unknown, protocol: ProviderConnectionRequest['protocol']): boolean {
  if (!isObject(payload) || 'error' in payload) return false;
  if (protocol === 'anthropic') {
    return payload.type === 'message' && payload.role === 'assistant' && Array.isArray(payload.content)
      && payload.content.every((part: unknown) => isObject(part) && typeof part.type === 'string');
  }
  if (protocol === 'gemini') {
    if (!Array.isArray(payload.candidates) || !payload.candidates.length) return false;
    return payload.candidates.some((candidate: unknown) => isObject(candidate) && (
      (isObject(candidate.content) && Array.isArray(candidate.content.parts) && candidate.content.parts.length > 0
        && candidate.content.parts.every((part: unknown) => isObject(part) && typeof part.text === 'string'))
      || (candidate.finishReason === 'MAX_TOKENS' && isObject(payload.usageMetadata)
        && typeof payload.usageMetadata.totalTokenCount === 'number' && payload.usageMetadata.totalTokenCount > 0)));
  }
  if (!Array.isArray(payload.choices) || !payload.choices.length) return false;
  return payload.choices.some((choice: unknown) => isObject(choice) && isObject(choice.message)
    && choice.message.role === 'assistant' && (typeof choice.message.content === 'string'
      || choice.message.content === null || typeof choice.message.reasoning_content === 'string'));
}

function listedModels(payload: unknown, protocol: ProviderConnectionRequest['protocol'], credential: string | undefined): string[] | null {
  if (!isObject(payload)) return null;
  const items = payload[protocol === 'gemini' ? 'models' : 'data'];
  if (!Array.isArray(items) || items.length > 1000) return null;
  const names: string[] = [];
  for (const item of items) {
    if (!isObject(item)) return null;
    let name = item[protocol === 'gemini' ? 'name' : 'id'];
    if (protocol === 'gemini') {
      if (typeof name !== 'string' || !name.startsWith('models/') || !Array.isArray(item.supportedGenerationMethods)
        || !item.supportedGenerationMethods.every((method: unknown) => typeof method === 'string')) return null;
      name = name.slice('models/'.length);
      if (!item.supportedGenerationMethods.includes('generateContent')) continue;
    }
    if (!validModelId(name) || (credential && name.includes(credential))) return null;
    names.push(name);
  }
  return [...new Set(names)];
}

function modelTestBody(request: Readonly<ProviderConnectionRequest>): string {
  if (request.protocol === 'gemini') return JSON.stringify({ contents: [{ role: 'user', parts: [{ text: 'hi' }] }], generationConfig: { maxOutputTokens: 16 } });
  const limit = request.protocol === 'openai-compatible' && new URL(request.baseUrl).hostname === 'api.openai.com'
    ? { max_completion_tokens: 16 } : { max_tokens: 16 };
  return JSON.stringify({ model: request.model, messages: [{ role: 'user', content: 'hi' }], ...limit });
}

// Trusted transport helper. Renderer requests must go through the broker.
export async function testProviderConnection(input: unknown, options: TestConnectionOptions = {}): Promise<ProviderConnectionResult> {
  const connection = prepareConnection(input);
  if ('ok' in connection) return connection;
  if (options.signal?.aborted) return { ok: false, code: 'cancelled' };
  const request = connection.request;

  let credential = request.apiKey;
  if (request.credentialRef) {
    try {
      credential = await options.readCredential?.(request.credentialRef, request);
      if (!validProviderApiKey(credential)) return { ok: false, code: 'credential_storage' };
    } catch { return { ok: false, code: 'credential_storage' }; }
  } else if (request.credentialEnv) {
    const environment = options.env ?? process.env;
    const environmentValue = Object.hasOwn(environment, request.credentialEnv) ? environment[request.credentialEnv] : undefined;
    credential = typeof environmentValue === 'string' ? environmentValue.trim() : undefined;
  }
  if (request.credentialEnv && !credential) return { ok: false, code: 'missing_credential' };
  if (credential && !validProviderApiKey(credential)) return { ok: false, code: 'invalid_config' };
  if (credential && request.model?.includes(credential)) return { ok: false, code: 'invalid_config' };

  const controller = new AbortController();
  const abort = () => controller.abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  if (options.signal?.aborted) controller.abort();
  let timedOut = false;
  const timeoutMs = options.timeoutMs ?? (request.operation === 'test' ? MODEL_TIMEOUT_MS : DEFAULT_TIMEOUT_MS);
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
  const startedAt = performance.now();
  try {
    controller.signal.throwIfAborted();
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (request.protocol === 'anthropic') {
      headers['anthropic-version'] = '2023-06-01';
      if (credential) headers['x-api-key'] = credential;
    } else if (request.protocol === 'gemini') {
      if (credential) headers['x-goog-api-key'] = credential;
    } else if (credential) headers.Authorization = `Bearer ${credential}`;
    if (request.operation === 'test') headers['Content-Type'] = 'application/json';
    const response = await (options.fetch ?? globalThis.fetch)(connection.details.endpoint, {
      method: connection.details.method ?? 'GET', headers, redirect: 'manual', credentials: 'omit', cache: 'no-store', signal: controller.signal,
      ...(request.operation === 'test' ? { body: modelTestBody(request) } : {}),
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
    if (request.operation === 'test') {
      if (!modelResponse(payload, request.protocol)) return { ok: false, code: 'invalid_response' };
      return { ok: true, modelCount: 1, models: [request.model!], latencyMs: Math.round(performance.now() - startedAt) };
    }
    const models = listedModels(payload, request.protocol, credential);
    if (models === null) return { ok: false, code: 'invalid_response' };
    return { ok: true, modelCount: models.length, models, latencyMs: Math.round(performance.now() - startedAt) };
  } catch {
    return { ok: false, code: timedOut ? 'timeout' : controller.signal.aborted ? 'cancelled' : 'network' };
  } finally {
    credential = undefined;
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abort);
  }
}
