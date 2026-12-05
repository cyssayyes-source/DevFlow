# Model Adapter B0/B2 Slice

This implementation is an independently testable, non-streaming subset of B2.
It does not certify a hosted model, complete B0/B2, or authorize an attempt.

## Boundary

- `OpenAIProvider` maps the fixed `openai.responses.v1` profile to Responses.
- `DeepSeekProvider` maps `deepseek.chat-completions.v1` to Chat Completions.
- `request()` consumes the existing modules v2 `ModelAttemptRequest` and returns
  its `ModelAttemptResult`. Input/output artifacts are validated with the frozen
  v2 validators. Frozen schemas, manifests and release baselines are unchanged.
- `ModelBinding`, `ModelArtifacts`, `ModelCredentials` and `ModelToolSchemas` in
  `runtime/ports/model.py` are candidate integration capabilities. A must review
  their composition with its trusted configuration, artifact and credential
  implementations. They do not expose business SQLite or Run mutation.
- `ModelCredentials.resolve(binding)` must recheck revocation and exact endpoint,
  credential reference, profile and generation purpose on each request. The
  provider uses a defensive copy of the constructor binding; the attempt cannot
  override its endpoint or credential reference.
- Tool schema resolution is injected. Only the frozen six-tool v2 identities are
  accepted. The per-request provider-name mapping is retained in each opaque
  continuation. Generic catalog/exposure digests require a newly published
  contract and are not silently added to frozen v2.

## Behavior

The official async SDK has `max_retries=0`, a total request timeout, no redirects,
no inherited proxy environment, and an 8 MiB pre-decode response limit. Compressed
responses are explicitly unsupported to keep this limit valid. Each SDK client
is closed before `request()` returns. Explicit proxy configuration is not yet
supported. `aclose()` rejects future requests and closes its transport; the
caller must first cancel/await any active request. The adapter does not claim
runtime local-retirement or remote billing-stop evidence.

OpenAI uses `store=false`, explicit history, encrypted reasoning continuation,
and `parallel_tool_calls=false` when tools are present. DeepSeek explicitly fixes
thinking on/off from the constructor binding; strict Beta and optional model
parameters are unsupported. Multiple returned calls remain an ordered proposal;
the adapter never executes them.

Only terminal, valid responses produce `ModelOutput` and replayable continuation.
Incomplete, invalid or truncated tool arguments never form a plan. Missing usage
does not invalidate an otherwise complete result and remains `unknown`, never
zero. Cache/reasoning subcounts are not added to native totals. HTTP errors use
sanitized codes; retry decisions remain with ModelGateway.

Continuation artifacts preserve the full SDK-decoded response, unknown protocol
fields, output item order and private reasoning fields. They are `restricted_raw`
and bound to the full profile plus source Run/step/attempt. Artifact size/hash,
codec, source and visible-message/tool-call agreement are rechecked before replay.
Control credential strings are rejected from request content and response
persistence. Required artifact failures propagate; they cannot become success.

## Verification

Verified environment: CPython 3.13, `openai==2.54.0`, `httpx==0.29.0`,
`jsonschema==4.26.0` and existing contracts dependencies. Dependency manifests
remain under A's ownership.

From the repository root in PowerShell:

```powershell
$env:PYTHONPATH = 'backend/src'
.\.venv-b\Scripts\python.exe -m unittest tests.models.test_sdk_transport tests.adapter_contracts.test_providers -v
```

The shared assertions run against both adapter classes with synthetic protocol
fixtures. SDK tests use `httpx.MockTransport`; no test reads real credentials or
contacts paid APIs. Current coverage includes single dispatch, retry disabled,
redirect refusal, endpoint/credential/profile binding, complete-without-usage,
partial-with-usage, invalid arguments, continuation replay/corruption/source,
local cancellation cleanup, response limits and required storage failure.

## Remaining Gates

Streaming end evidence and usage-only chunks, partial transport byte preservation,
strict/model-specific capability matrices, trusted persistent configuration,
formal artifact/credential wiring, runtime acceptance/retirement, real provider
tool loops and G3/T23 evaluation remain unverified. No live model/profile support
is inferred from these fixtures. The SDK serializes decoded objects for replay;
these artifacts are not a wire-level HTTP body archive.
