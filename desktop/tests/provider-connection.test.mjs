import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ProviderConnectionBroker, testProviderConnection } from '../dist/electron/main/providerConnection.js';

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

test('inherited object properties are not treated as environment credentials', async () => {
  for (const credentialEnv of ['__proto__', 'constructor', 'toString']) {
    assert.deepEqual(await testProviderConnection({ ...configuration, credentialEnv }, {
      env: {},
      fetch: async () => { assert.fail('Inherited properties must not make a request'); },
    }), { ok: false, code: 'missing_credential' });
  }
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

test('credentialless remote HTTP providers can be tested without sending credentials', async () => {
  for (const protocol of ['openai-compatible', 'anthropic']) {
    const result = await testProviderConnection({ protocol, credentialEnv: '', baseUrl: 'http://provider.example/v1' }, {
      env: environment,
      fetch: async (url, init) => {
        assert.equal(url, 'http://provider.example/v1/models');
        assert.equal(init.headers.Authorization, undefined);
        assert.equal(init.headers['x-api-key'], undefined);
        assert.equal(init.credentials, 'omit');
        return modelList();
      },
    });
    assert.equal(result.ok, true);
  }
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

test('unknown IDs and unconfirmed arbitrary environment names never read credentials or send requests', async () => {
  const env = Object.defineProperty({}, 'UNRELATED_CLOUD_SECRET', { get() { assert.fail('No credential read before confirmation'); } });
  const broker = new ProviderConnectionBroker({ env, fetch: async () => assert.fail('No request before confirmation') });
  assert.deepEqual(await broker.test('unknown'), { ok: false, code: 'binding_invalid' });
  assert.deepEqual(await broker.test(configuration), { ok: false, code: 'binding_invalid' });
  const denied = await broker.prepare({ ...configuration, credentialEnv: 'UNRELATED_CLOUD_SECRET', baseUrl: 'https://untrusted.example' }, async (details) => {
    assert.deepEqual(details, { protocol: 'openai-compatible', endpoint: 'https://untrusted.example/models', credentialEnv: 'UNRELATED_CLOUD_SECRET' });
    assert.ok(Object.isFrozen(details));
    return false;
  });
  assert.deepEqual(denied, { ok: false, code: 'cancelled' });
});

test('confirmed binding fixes endpoint, protocol and credential and is consumed only once', async () => {
  const draft = { ...configuration };
  const calls = [];
  const broker = new ProviderConnectionBroker({ env: environment, fetch: async (url, init) => { calls.push({ url, init }); return modelList(); } });
  const binding = await broker.prepare(draft, async (details) => {
    assert.equal(details.endpoint, 'https://provider.example/v1/models');
    return true;
  });
  assert.equal(binding.ok, true);
  Object.assign(draft, { baseUrl: 'https://other.example', protocol: 'anthropic', credentialEnv: 'OTHER_KEY' });
  assert.deepEqual(await broker.test({ bindingId: binding.bindingId, ...draft }), { ok: false, code: 'binding_invalid' });
  assert.equal((await broker.test(binding.bindingId)).ok, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, 'https://provider.example/v1/models');
  assert.equal(calls[0].init.headers.Authorization, 'Bearer test-credential');
  assert.equal(calls[0].init.headers['x-api-key'], undefined);
  assert.deepEqual(await broker.test(binding.bindingId), { ok: false, code: 'binding_invalid' });
});

test('changing a provider binding requires a new confirmation and invalidates the old ID', async () => {
  let confirmations = 0;
  const broker = new ProviderConnectionBroker({ env: environment, fetch: async (url, init) => {
    assert.equal(url, 'https://second.example/v1/models');
    assert.equal(init.headers['x-api-key'], 'test-credential');
    assert.equal(init.headers.Authorization, undefined);
    return modelList();
  } });
  const confirm = async () => { confirmations++; return true; };
  const first = await broker.prepare(configuration, confirm);
  const second = await broker.prepare({ ...configuration, protocol: 'anthropic', baseUrl: 'https://second.example' }, confirm);
  assert.equal(confirmations, 2);
  assert.deepEqual(await broker.test(first.bindingId), { ok: false, code: 'binding_invalid' });
  assert.equal((await broker.test(second.bindingId)).ok, true);
});

test('cancel and expiry revoke unused bindings before any environment access', async () => {
  let now = 0;
  const env = Object.defineProperty({}, 'TEST_PROVIDER_KEY', { get() { assert.fail('Revoked bindings cannot read credentials'); } });
  const broker = new ProviderConnectionBroker({ env, fetch: async () => assert.fail('No request') }, () => now);
  const first = await broker.prepare(configuration, async () => true);
  broker.cancel();
  assert.deepEqual(await broker.test(first.bindingId), { ok: false, code: 'binding_invalid' });
  const second = await broker.prepare(configuration, async () => true);
  now = 60_000;
  assert.deepEqual(await broker.test(second.bindingId), { ok: false, code: 'binding_invalid' });
});

test('concurrent preparations cannot replace a native confirmation and late approval is discarded', async () => {
  let approve;
  const broker = new ProviderConnectionBroker({ env: environment, fetch: async () => assert.fail('No request') });
  const pending = broker.prepare(configuration, () => new Promise((resolve) => { approve = resolve; }));
  assert.deepEqual(await broker.prepare({ ...configuration, baseUrl: 'https://other.example' }, async () => assert.fail('Only one confirmation')), { ok: false, code: 'confirmation_pending' });
  broker.cancel();
  approve(true);
  assert.deepEqual(await pending, { ok: false, code: 'cancelled' });
  assert.equal((await broker.prepare(configuration, async () => true)).ok, true);
});

test('broker cancellation stops its in-flight probe', async () => {
  let requested;
  const started = new Promise((resolve) => { requested = resolve; });
  const broker = new ProviderConnectionBroker({ env: environment, fetch: async (_url, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true });
    requested();
  }) });
  const binding = await broker.prepare(configuration, async () => true);
  const response = broker.test(binding.bindingId);
  await started;
  broker.cancel();
  assert.deepEqual(await response, { ok: false, code: 'cancelled' });
});

test('credentialless binding does not request credential consent or inspect the environment', async () => {
  const broker = new ProviderConnectionBroker({ env: new Proxy({}, { get() { assert.fail('No environment read'); } }), fetch: async (_url, init) => {
    assert.equal(init.headers.Authorization, undefined);
    return modelList();
  } });
  const binding = await broker.prepare({ ...configuration, credentialEnv: '' }, async () => assert.fail('No credential consent needed'));
  assert.equal((await broker.test(binding.bindingId)).ok, true);
});

test('invalid or insecure candidates are rejected before native confirmation', async () => {
  const broker = new ProviderConnectionBroker();
  for (const candidate of [
    { ...configuration, baseUrl: 'http://provider.example' },
    { ...configuration, baseUrl: 'https://provider.example\n' },
    { ...configuration, baseUrl: 'https://provider.example/\u202efake' },
    { ...configuration, approved: true },
  ]) {
    assert.equal((await broker.prepare(candidate, async () => assert.fail('Invalid draft cannot prompt'))).ok, false);
  }
});
