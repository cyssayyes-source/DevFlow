import assert from 'node:assert/strict';
import { test } from 'node:test';
import { testProviderConnection } from '../dist/electron/main/providerConnection.js';

const configuration = { protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1', credentialEnv: 'TEST_PROVIDER_KEY' };
const environment = { TEST_PROVIDER_KEY: 'test-credential' };
const modelList = () => Response.json({ data: [{ id: 'model-one' }, { id: 'model-two' }] });

test('OpenAI connection tests the model endpoint without following redirects', async () => {
  let observed;
  const result = await testProviderConnection({ ...configuration, baseUrl: 'https://provider.example/gateway/v1///' }, {
    env: environment,
    fetch: async (url, init) => { observed = { url, init }; return modelList(); },
  });
  assert.equal(result.ok, true);
  assert.equal(result.modelCount, 2);
  assert.equal(Number.isInteger(result.latencyMs), true);
  assert.ok(result.latencyMs >= 0);
  assert.equal(observed.url, 'https://provider.example/gateway/v1/models');
  assert.equal(observed.init.method, 'GET');
  assert.equal(observed.init.headers.Authorization, 'Bearer test-credential');
  assert.equal(observed.init.redirect, 'manual');
  assert.equal(observed.init.credentials, 'omit');
  assert.equal(observed.init.cache, 'no-store');
  assert.ok(observed.init.signal instanceof AbortSignal);
});

test('Anthropic paths preserve gateway prefixes and add v1 only once', async () => {
  for (const [baseUrl, expectedUrl] of [
    ['https://provider.example', 'https://provider.example/v1/models'],
    ['https://provider.example/gateway', 'https://provider.example/gateway/v1/models'],
    ['https://provider.example/gateway/v1/', 'https://provider.example/gateway/v1/models'],
  ]) {
    const result = await testProviderConnection({ ...configuration, protocol: 'anthropic', baseUrl }, {
      env: environment,
      fetch: async (url, init) => {
        assert.equal(url, expectedUrl);
        assert.equal(init.headers['x-api-key'], 'test-credential');
        assert.equal(init.headers['anthropic-version'], '2023-06-01');
        assert.equal(init.headers.Authorization, undefined);
        return modelList();
      },
    });
    assert.equal(result.ok, true);
  }
});

test('missing named credentials fail before making a network request', async () => {
  const result = await testProviderConnection(configuration, {
    env: {},
    fetch: async () => { assert.fail('Missing credentials must not make a request'); },
  });
  assert.deepEqual(result, { ok: false, code: 'missing_credential' });
});

test('credentialless local providers do not receive an authorization header', async () => {
  const result = await testProviderConnection({ ...configuration, credentialEnv: '', baseUrl: 'http://localhost:11434/v1' }, {
    env: environment,
    fetch: async (_url, init) => {
      assert.equal(init.headers.Authorization, undefined);
      return Response.json({ data: [] });
    },
  });
  assert.equal(result.ok, true);
  assert.equal(result.modelCount, 0);
});

test('invalid configuration is rejected without a request', async () => {
  const invalid = [
    null, [], 'configuration', {},
    { ...configuration, protocol: 'other' },
    { ...configuration, baseUrl: '' },
    { ...configuration, baseUrl: 'x'.repeat(2049) },
    { ...configuration, baseUrl: 'not a URL' },
    { ...configuration, baseUrl: 'file:///C:/test' },
    { ...configuration, baseUrl: 'ftp://provider.example' },
    { ...configuration, baseUrl: 'https://user:password@provider.example' },
    { ...configuration, baseUrl: 'https://provider.example?api_key=secret' },
    { ...configuration, baseUrl: 'https://provider.example#secret' },
    { ...configuration, credentialEnv: 'BAD NAME' },
    { ...configuration, credentialEnv: '1KEY' },
    { ...configuration, credentialEnv: 'A'.repeat(257) },
  ];
  for (const input of invalid) {
    assert.deepEqual(await testProviderConnection(input, {
      env: environment,
      fetch: async () => { assert.fail('Invalid configuration must not make a request'); },
    }), { ok: false, code: 'invalid_config' });
  }
});

test('credentials require HTTPS except on loopback', async () => {
  for (const hostname of ['provider.example', '192.168.1.5', 'localhost.provider.example']) {
    assert.deepEqual(await testProviderConnection({ ...configuration, baseUrl: `http://${hostname}/v1` }, {
      env: environment,
      fetch: async () => { assert.fail('Remote plaintext credentials must not be sent'); },
    }), { ok: false, code: 'insecure_url' });
  }
  for (const hostname of ['localhost', '127.0.0.1', '[::1]']) {
    const result = await testProviderConnection({ ...configuration, baseUrl: `http://${hostname}/v1` }, {
      env: environment, fetch: async () => modelList(),
    });
    assert.equal(result.ok, true);
  }
});

test('HTTP failures return safe status codes and cancel response bodies', async () => {
  for (const [status, code] of [[401, 'auth'], [403, 'forbidden'], [404, 'not_found'], [429, 'rate_limited'], [500, 'http_error'], [302, 'http_error']]) {
    let cancelled = false;
    const result = await testProviderConnection(configuration, {
      env: environment,
      fetch: async () => new Response(new ReadableStream({ cancel() { cancelled = true; } }), { status }),
    });
    assert.deepEqual(result, { ok: false, code, status });
    assert.equal(cancelled, true);
  }
});

test('malformed or unexpected successful responses are rejected', async () => {
  const bodies = ['<html>Not an API</html>', '{', 'null', '[]', '{}', '{"data":{}}', '{"data":[null]}', '{"data":[{"id":3}]}', '{"data":[{"id":" "}]}'];
  for (const body of bodies) {
    assert.deepEqual(await testProviderConnection(configuration, {
      env: environment, fetch: async () => new Response(body),
    }), { ok: false, code: 'invalid_response' });
  }
  assert.deepEqual(await testProviderConnection(configuration, {
    env: environment, fetch: async () => new Response(null, { status: 204 }),
  }), { ok: false, code: 'invalid_response' });
});

test('the streamed response limit cancels oversized bodies', async () => {
  let cancelled = false;
  const result = await testProviderConnection(configuration, {
    env: environment,
    fetch: async () => new Response(new ReadableStream({
      start(controller) { controller.enqueue(new Uint8Array(1024 * 1024 + 1)); },
      cancel() { cancelled = true; },
    })),
  });
  assert.deepEqual(result, { ok: false, code: 'invalid_response' });
  assert.equal(cancelled, true);
});

test('network failures do not return raw errors or credentials', async () => {
  const result = await testProviderConnection(configuration, {
    env: environment, fetch: async () => { throw new Error('Network error containing test-credential'); },
  });
  assert.deepEqual(result, { ok: false, code: 'network' });
});

test('request timeout aborts the fetch', async () => {
  let signal;
  const result = await testProviderConnection(configuration, {
    env: environment, timeoutMs: 15,
    fetch: async (_url, init) => {
      signal = init.signal;
      return new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true }));
    },
  });
  assert.deepEqual(result, { ok: false, code: 'timeout' });
  assert.equal(signal.aborted, true);
});

test('timeout also applies while reading a successful response body', async () => {
  let cancelled = false;
  const result = await testProviderConnection(configuration, {
    env: environment, timeoutMs: 15,
    fetch: async () => new Response(new ReadableStream({ cancel() { cancelled = true; } })),
  });
  assert.deepEqual(result, { ok: false, code: 'timeout' });
  assert.equal(cancelled, true);
});

test('caller cancellation aborts an in-flight request', async () => {
  const controller = new AbortController();
  const result = await testProviderConnection(configuration, {
    env: environment, signal: controller.signal,
    fetch: async (_url, init) => new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true });
      controller.abort();
    }),
  });
  assert.deepEqual(result, { ok: false, code: 'cancelled' });
});

test('already cancelled calls do not make a request', async () => {
  assert.deepEqual(await testProviderConnection(configuration, {
    env: environment, signal: AbortSignal.abort(),
    fetch: async () => { assert.fail('Cancelled calls must not make a request'); },
  }), { ok: false, code: 'cancelled' });
});

test('a completed request releases its timeout and caller cancellation listener', async () => {
  const controller = new AbortController();
  let requestSignal;
  await testProviderConnection(configuration, {
    env: environment, signal: controller.signal, timeoutMs: 15,
    fetch: async (_url, init) => { requestSignal = init.signal; return modelList(); },
  });
  controller.abort();
  await new Promise((resolve) => setTimeout(resolve, 25));
  assert.equal(requestSignal.aborted, false);
});
