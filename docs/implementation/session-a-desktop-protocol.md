# A Desktop Protocol Candidate

Date: 2026-12-06. This is the A-owned K6/K7 component handoff for C review.
It does not claim a running backend, completed startup reconcile or safe platform
shutdown. Shared release integration remains with A; frozen v1/v2 are unchanged.

## Files and Construction

- `contracts/schemas/desktop-v1/desktop.schema.json` is the authoritative wire
  schema, with independent ID `https://schemas.devflow.invalid/desktop/v1/desktop.schema.json`.
- `contracts/desktop_v1.py` provides strict UTF-8 JSON encoding, duplicate-member
  rejection, field validation and readiness/shutdown/page cross-field checks.
- `backend/src/devflow/api/desktop.py`: `DesktopSession(health, runtime,
  versions=..., capabilities=...)`, incremental `HandshakeDecoder`,
  `encode_handshake`, and consumer reference `verify_listening`.
- `backend/src/devflow/api/content.py`: `ProjectionContentService(authorization,
  registry, reader)` consumes existing `ArtifactRegistry` and `ProjectionReader`.
- `backend/src/devflow/api/server.py`: `DesktopHttpServer(session, content,
  limits=HttpLimits(), on_safe_response=...)` binds only `127.0.0.1:0`.
- `backend/src/devflow/api/pipe.py`: `read_startup_pipe(sys.stdin.buffer)` and
  `write_listening_pipe(sys.stdout.buffer, response)` own and close each pipe.

No service has a permissive runtime or authorization default. Composition must
inject a real internal `DesktopRuntime` and current Run access checks. Do not
publish execution capabilities until their runtime integration is verified.

## Private Startup Pipe

Main selects the trusted installed executable and app-data directory, creates a
fresh random `launch_id` and 32-byte random token encoded as 64 lowercase hex
characters, and passes one `StartupRequest` through a dedicated inherited pipe.
Do not put this token in environment variables, argv, renderer, URLs, ordinary
logs or persisted business data. C's launcher creates the inherited stdin/stdout
pipes; A's bootstrap gives their exclusive handles to the pipe helpers. The CLI
convention is `python -m devflow --desktop --data-dir <trusted-app-dir>`. The real
entrypoint and runtime assembly remain root integration work.

Each direction carries exactly one frame: four-byte unsigned big-endian payload
length followed by strict UTF-8 JSON. Payload size is 1 through 16,384 bytes.
`HandshakeDecoder.feed(bytes)` handles partial frames without blocking or
unbounded buffering. Extra bytes, a second frame, oversized length and premature
EOF are rejected. The caller must close/discard the pipe/decoder on timeout or
cancellation; `finish()` rejects incomplete EOF.

The real helpers require an OS pipe, switch its descriptor to nonblocking mode,
and use an absolute monotonic deadline (10 seconds by default, at most 120).
They retain no background read/write thread after timeout. Reading requires EOF
after the valid frame, including when the whole frame arrived earlier. Writing
closes the actual inherited descriptor after the response. CPython standard
streams have `closefd=False`, so closing the buffered wrapper alone is insufficient;
the helper explicitly closes the underlying standard descriptor too. stdout must
carry no further output; sanitized logs belong on stderr. The HTTP listener and
process remain alive after this EOF.

The launcher must own the actual installed interpreter executable. In this host's
Anaconda Python 3.13 virtual environment, `Scripts/python.exe` is a redirector
that retains an extra inherited stdout handle until its child exits; it cannot
satisfy this single-frame+EOF contract. Directly launching the trusted real
interpreter passed on both Python 3.12 and 3.13. Do not accept a renderer-selected
path or weaken EOF verification to accommodate a wrapper process.

The backend accepts startup exactly once, after an actual loopback bind.
`accept_startup` receives the observed literal `127.0.0.1` or `[::1]` and port,
and returns `Listening`. It never echoes the token. The response binds launch ID,
fresh instance ID, host/port, separate API/event/HITL/question/tools/graph versions,
capabilities, compatibility and listening phase with HMAC-SHA256. HMAC input is
the ASCII domain `devflow-desktop-listening-v1` followed by NUL and canonical
UTF-8 JSON of every response field except `proof`, with sorted keys and compact
separators. The HMAC key is the decoded 32-byte token.

Main verifies the response came through the original child pipe, verifies child
identity using its owned process handle, then verifies launch ID and HMAC before
constructing C's `BackendBinding`. The Python `verify_listening` function is a
reference consumer, not a replacement for main's process/pipe verification.
Every listed version is checked independently. Missing required capability or
incompatible control version leaves `compatible=false`; the UI must not issue
execution commands in that mode.

The token lasts only for this backend instance. Authenticate HTTP/SSE with exact
`Authorization: Bearer <token>`. `DesktopSession.authenticate` compares fixed-size
decoded values with `hmac.compare_digest`; errors contain stable codes only.
`revoke` invalidates the token when the transport/backend is closed. Reconnect to
the same live instance may reuse its in-memory binding; process restart requires
a new launch and token. No cookie authentication, redirects or renderer-selected
target is permitted.

## Readiness and Shutdown

New endpoints are independently namespaced under `/desktop/v1`; their operation
mapping is in `x-devflow-http` in the schema. They do not alter frozen `/health`
or any of the existing 19 routes. All require the startup bearer token and
`Cache-Control: no-store`.

Every valid protocol response is HTTP 200 with `Content-Type: application/json`
and `Cache-Control: no-store`, including `reconciling` and `draining` observations.
Errors use the independently validated `Error` document with exactly
`protocol_version=1` and `error_code`. `x-devflow-http.error_statuses` owns the
mapping: 400 malformed request, 401 authentication, 403 Origin, 404 unknown or
inaccessible resource, 405 method, 408 read deadline, 409 shutdown state conflict,
413 size, 415 media type, 431 headers, 500 internal failure and 503 unavailable or
unverified storage. Errors never echo paths, request bodies, tokens or exceptions.

The listener accepts one HTTP/1.1 request per connection and always closes it.
The actual bound literal Host including port is mandatory. Origin, duplicate
headers, Transfer-Encoding, Content-Encoding, Expect, Upgrade, obs-fold, control
characters, absolute target URLs and fragment URLs are rejected. No CORS,
redirects, cookies or generic proxy are provided. Limits default to 16 concurrent
connections, 16 KiB headers, 48 headers, 2 KiB target, 16 KiB body and 10-second
read/write phases. Excess connections close immediately without dispatch. Slow
header/body clients receive 408 when the response can still be written. Pipelined
bytes never become a second request or mutation. Protected route and artifact
lookups occur only after authentication.

Synchronous lifecycle/storage callbacks run outside the event loop. Large
projection reads are serialized; this bounds full-file verification memory while
allowing lifecycle requests to proceed. `close()` fences new connections, closes
network waits, awaits dispatched workers, then revokes authentication. It does
not claim those workers stopped merely because the caller disconnected.

`GET /desktop/v1/readiness` delegates to `DesktopSession.readiness`. Listening
alone never returns ready. A trusted runtime observation must confirm held data
lease, initialized business/checkpoint storage, initialized process supervision,
completed reconcile, and the current HealthGate revision. Current health must be
healthy, compatibility true, no maintenance hold and no shutdown request. These
are observations, not permissions for later model/tool execution; each operation
still needs its normal transactional admission checks.

`POST /desktop/v1/shutdown` accepts a stable `request_id` and the sole action
`cancel_and_exit`. The session closes health admission before calling the runtime.
The runtime must idempotently include **every nonterminal Run**, including queued,
paused, waiting input and waiting approval. A failed callback leaves the shutdown
hold intact; retry uses the same request ID. A new ID conflicts while shutdown is
active. `GET /desktop/v1/shutdown` returns current evidence without cancelling
anything a second time.

`ShutdownStatus.safe_to_exit` requires an empty complete active-Run list, all seven
drain facts true, nonempty evidence references and evidence bound to the original
shutdown request. Facts cover graph/checkpoint writers, model tasks, process trees,
startup reservations, business/checkpoint/artifact flushes. Root PID disappearance,
coroutine cancellation, listener closure or accepting the request is insufficient.
No timeout silently converts draining to safe. Keep the token usable while
draining so main can show progress/retry. Return-to-workbench does not undo the
already accepted Run cancellations or automatically reopen shutdown admission.

The current `DesktopRuntime` is an injected interface. A2/A6 must supply real
startup/drain evidence and the server must remain alive until main receives the
safe response; socket shutdown and process exit are still bootstrap work.

`on_safe_response` is an internal synchronous notification invoked only after
`StreamWriter.drain()` succeeds for the complete safe response. It should set the
bootstrap owner's exit event; it must not synchronously run another event loop
or call `close()` from the handler. This proves a transport flush, not that main
has acted on the response. Main continues verifying the body and retaining its
owned process handle as described above.

## Projection Content

`GET /desktop/v1/runs/{run_id}/projections/{artifact_id}` uses query fields
`sha256`, `offset`, `limit` and returns `ProjectionPage`. Parse query numbers as
strict nonnegative integers, construct the exact `ProjectionReadRequest`, then
call `ProjectionContentService.read`. The route must not accept any local path,
URL, raw classification or arbitrary reader capability.

Authorization authenticates first and checks the current desktop principal's
Run access before and after file I/O. The committed registration must match Run,
artifact ID, expected hash and `redacted_projection`. Actual reader bytes must
match registered size/hash and strict UTF-8. Raw, foreign-Run, uncommitted,
changed, missing and binary objects are rejected. Hash is required so a message
snapshot reference cannot silently resolve to a different body.

Offsets and limits count Unicode code points, consistent with message deltas.
Limit is 1 through 16,384 code points; bytes are independently bounded by the
store and service (configurable up to 64 MiB). `next_offset=null` and
`truncated=false` mean the immutable object is fully consumed. Pagination never
silently clips source data. Current ArtifactStore verifies the whole bounded
object on each read; this is explicit bounded I/O, not streaming large raw logs.
The service also returns total code points, original size/hash and projection
rule version. The caller receives neither raw source ID nor filesystem paths.

The four desktop-v1 method/path entries have real HTTP handlers. The existing
19 business routes, actual CLI assembly, startup reconcile and runtime shutdown
remain separate A integration work; unsupported routes return 404.

## Verification

Commands from repository root:

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests/api -v
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_v1 -v
.venv/Scripts/python.exe -m mypy --follow-imports=silent backend/src/devflow/api/desktop.py backend/src/devflow/api/content.py
```

28 API cases and 6 independent contract cases pass on Python 3.12. Content cases use
actual SQLite registrations and LocalArtifactStore files, including Unicode
pagination, revoked access, raw/cross-Run/uncommitted rejection, hash tampering,
size bounds and malformed UTF-8. Lifecycle tests use a deliberately injected test
coordinator and verify byte framing, signed startup binding, replay rejection,
authentication/revocation, stale health revision, version mismatch and paused
wait shutdown. Real socket tests also cover HTTP parsing/authentication/limits,
shutdown flush notification, worker drain and registered projection reads. A real
owned Python child verifies stdin frame+EOF, signed stdout frame+EOF and continued
process life; the full output pipe case verifies bounded write failure. These do
not substitute for real Electron, process tree, graph writer or complete bootstrap
lifecycle integration.
