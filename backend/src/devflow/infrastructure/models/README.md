# Model Providers

The streaming and non-streaming adapters have separate frozen-six-tool and
generic-tool protocols. Both are consumed by the runtime through explicit
configuration. An adapter does not authorize an attempt or certify a hosted
model; the complete B2 task matrix remains outstanding.

## Boundary

- `OpenAIProvider` maps the fixed `openai.responses.v1` profile to Responses.
- `DeepSeekProvider` maps `deepseek.chat-completions.v1` to Chat Completions.
- `request()` consumes the existing modules v2 `ModelAttemptRequest` and returns
  its `ModelAttemptResult`. Input/output artifacts are validated with the frozen
  v2 validators. Frozen schemas, manifests and release baselines are unchanged.
- `ModelBinding`, `ModelArtifacts`, `ModelCredentials` and `ModelToolSchemas` in
  `application/models/ports.py` are plain integration capabilities. The runtime
  supplies trusted configuration, artifact registration and credential
  implementations. These ports do not expose business SQLite or Run mutation.
- `ModelCredentials.resolve(binding)` must recheck revocation and exact endpoint,
  credential reference, profile and generation purpose on each request. The
  provider uses a defensive copy of the constructor binding; the attempt cannot
  override its endpoint or credential reference.
- Tool schema resolution is injected. The two original adapters accept only
  frozen six-tool v2 identities. Their per-request provider-name mapping is
  retained in each opaque continuation. The separate generic adapters below
  consume published model-v2 and never add generic fields to frozen v2.

## Behavior

The official async SDK has `max_retries=0`, a total request timeout, no redirects,
no inherited proxy environment, and an 8 MiB pre-decode response limit. Compressed
responses are explicitly unsupported to keep this limit valid. Each SDK client
is closed before `request()` returns. Explicit proxy configuration is not yet
supported. `aclose()` rejects future requests and closes its transport; the
caller must first cancel/await any active request. The adapter does not claim
runtime local-retirement or remote billing-stop evidence.

An injected HTTP transport is owned by the SDK transport after construction.
Pre-dispatch failures still require the caller to close the Provider. SDK client
cleanup and explicit close share the same underlying close task; concurrent
callers and repeated cancellation wait for it, and a failed close remains a
failure on subsequent calls. A constructor that fails before returning an
adapter leaves its injected resources with the caller.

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

Non-streaming response bytes pass through the bounded SDK response context and
the strict contract JSON parser before SDK model parsing can collapse duplicate
members. Continuation artifacts preserve those parsed JSON values, unknown
protocol fields, output item order and private reasoning fields. They are `restricted_raw`
and bound to the full profile plus source Run/step/attempt. Artifact size/hash,
codec, source and visible-message/tool-call agreement are rechecked before replay.
Control credential strings are rejected from request content and response
persistence. Required artifact failures propagate; they cannot become success.

Streaming is explicitly selected with `OpenAISDKTransport(streaming=True)`.
The pinned SDK decodes SSE framing; a bounded reducer independently verifies
response identity, sequence, terminal status and, for DeepSeek, `[DONE]`.
Usage-only chunks remain distinct from completion. Partial streams retain a
bounded raw prefix and transport evidence, never executable output. Cancellation
raises `ProviderCancelled` with partial attempt evidence after local stream and
client cleanup; repeated cancellation does not detach cleanup. Replaying a v2
stream continuation re-reduces its original raw bytes and checks its snapshot.

`RunModelArtifacts` adapts A's reader/writer ports with an injected transactional
registration callback. Publication, registration and read-back are joined even
under cancellation. `BoundModelCredentials` pins A's generation binding and
rechecks it on every secret resolution. These bridges do not implement a
business transaction, attempt retirement or authorization.

`project_history(bundle, artifacts=...)` verifies already loaded continuations
without I/O. The [application request projection](../../application/models/request_projection.py)
provides `build_request_payload` and `project_wire_request` for both capacity
measurement and dispatch. Tests compare the projected bytes with actual SDK
serialization for both providers and transport modes.

## Verification

The locked runtime supports CPython 3.12/3.13 with `openai==2.54.0`,
`httpx==0.29.0`, `jsonschema==4.26.0` and existing contracts dependencies.
Dependency manifests remain under A's ownership; round-specific validation
environments and evidence are recorded in the B progress document.

From the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.models.test_sdk_transport tests.models.test_streaming tests.models.test_runtime_bindings tests.models.test_request_projection tests.adapter_contracts.test_providers -v
```

The shared assertions run against both adapter classes with synthetic protocol
fixtures. SDK tests use `httpx.MockTransport`; no test reads real credentials or
contacts paid APIs. Current coverage includes single dispatch, retry disabled,
redirect refusal, endpoint/credential/profile binding, complete-without-usage,
partial-with-usage, invalid arguments, continuation replay/corruption/source,
local cancellation cleanup, response limits and required storage failure.

## Remaining Gates

An opt-in live probe is available as `python -m tests.models.live_probe`; it
requires explicit provider/model and a local credential file. It sends only
synthetic text, reads one generated probe file, reopens on-disk artifacts, and
creates a second adapter to verify continuation. It is excluded from offline
test discovery. See `docs/implementation/session-b-progress.md` for dated results.

ModelGateway acceptance/retirement, persisted retry, original-owner cleanup,
and actual AgentRuntime reconstruction have offline integration evidence.
DeepSeek has also completed one actual native-read semantic result through the
formal Finalizer; that probe is not the G3 task matrix. Production pump/bootstrap
assembly, full model-specific capability matrices and G3/T23 evaluation remain
outstanding. Live OpenAI is deferred and no further paid calls are currently
authorized for this work.
Non-streaming artifacts serialize strictly parsed response JSON values;
streaming artifacts preserve bounded SSE body bytes, not HTTP headers or a
complete network archive. The reducer uses a private decoder API from the
explicitly pinned SDK, so SDK upgrades require these protocol checks again.
## Independent Model Domain

`contracts/schemas/model-v1/model.schema.json` references frozen v2 provider
payloads without changing their wire format. `documents.py` provides bounded
encode/decode and optional original-attempt binding; Provider construction also
uses its non-secret `ModelBinding` check. This is not credential authorization,
budget admission or local/remote retirement evidence.

`FixedToolProjection(profile, schemas)` in `tool_projection.py` provides the
trusted `verify_projection` callback for C's `ToolRegistry.provider_exposures`.
Use C's bounded `SchemaCatalog`, backed by already loaded authorized bytes when
called during context preparation. The projection keeps every input constraint,
rejects schema references through the catalog, and binds the exact profile and
provider name. It omits optional descriptions. Publish returned projection bytes
through A and bind their references to the original exposure before any request.
Generic ToolRef calls use the separately versioned Provider boundary below;
the original frozen-v2 adapters continue to accept only their six-tool contract.

## Generic Boundary

`generic_providers.GenericOpenAIProvider` and `GenericDeepSeekProvider` consume
the independent `model.v2` marker, never frozen six-tool request documents.
`documents_v2` validates the corresponding request, result, input, output and
continuation. The authoritative schema under `contracts/schemas/model-v2/`
uses the shared offline registry and was frozen in release 2.2.0 alongside
context-v2 and agent-v2. Publication alone does not enable a public capability.

Every step and input binds its role, full catalog, exposure artifact and digest.
The constructor receives an authorized immutable `tool_artifacts` byte map;
Registry and SchemaCatalog read only that copied map. Verified provider schemas
are sent verbatim. Calls return `provider_call_id`, `provider_name` and the full
`ToolRef` with validated arguments. The maximum remains six calls per response.
Runtime must retain the original step/exposure ownership and assign internal
call IDs; schema validation alone cannot establish either fact.

Continuation binds its original catalog/exposure/profile/Run/step/attempt.
Reopening an adapter resolves that historical exposure even when the current
request has a different mapping for the same provider name. Missing historical
material, changed projection, tampered mapping and incomplete replay groups
are rejected before credential resolution. Current availability remains a
separate runtime admission obligation, not a reason to reinterpret history.

`context.meter_v2.GenericRequestMeter` uses the same pure projector with pinned
role/catalog/exposure, output limit, thinking and transport mode. Byte counts
match the actual pinned SDK for both profiles and streaming modes, including
opaque continuation. Token values remain explicit estimates. Stream evidence
is also independently reduced and checked before either adapter family can
publish completed output; incomplete evidence remains available for diagnosis.

The runtime's GenericModelDispatch, ModelGateway and GenericContextBuilder consume
this boundary with persisted dispatch settings, measured inputs and source
checks. RoleCandidateService assigns internal calls from the original provider
mapping. Replay sources supply authorized accepted model/tool material. These
services have actual dual-store, offline-SDK and native-tool consumer evidence;
they do not independently enable public Run creation or the production pump.

The separate model-retry-v1 domain was frozen in release 2.3.0. Retry-After
advice is bounded to 0..60 seconds and bound to the original request and attempt.
ModelGateway validates its registered artifact and fixes the original retry time;
the Provider never waits, retries or turns a hint into dispatch permission.

## Component Reuse

The implementation follows three-session-plan LC01-LC04. LangGraph remains the
graph/interrupt/checkpointer engine; langchain-core is currently used for its
internal RunnableConfig type. No separate ChatModel, LCEL retry/fallback,
Deep Agents scheduler or automatic output-repair loop is enabled. Existing
prompt/schema projection code is pure and validated against published contracts.
There is no demonstrated duplicate implementation requiring another wrapper in
this round. A new provider integration must preserve exact projection, opaque
continuation, native usage and cleanup evidence before replacing an SDK adapter.

Current role output uses fixed trusted instructions and strict post-response
validation. Provider-native structured-output enforcement remains a profile
evaluation item; it is not implied by the validated local role schema. B6/B7
summary and index functionality stays behind its existing contracts and job gates.
