# Native Generation Exchange (A60)

## Delivered Scope

This round consumes A54 creation intents, A56 authorization, A58 original-owner
shutdown and A59 memory credentials. It adds an internal coordinator and an
explicit authenticated HTTP adapter. Contract release 2.5.0 adds only
`desktop-generation-v1`; existing released schema files remain unchanged.

The installed bootstrap does not advertise this capability. A trusted main
Provider/configuration mapping, native confirmation dialog, actual active
bootstrap composition and installed generation acceptance remain outstanding.
No paid Provider request, real credential, new dependency or distribution build
was used in this round.

## Composition And Calls

`GenerationService(owner, intents, shutdown, *, instance_id)` requires the exact
original `AgentExecutionOwner`, `RunCreationIntentService`, `RunCredentialStore`
and `ExecutionShutdown`. `instance_id` is the current authenticated
`DesktopSession` instance, distinct from the original BackendOwner instance
stored inside each intent.

`GenerationApi(session, service)` verifies that same desktop instance, shared
health and the session's original `DesktopLifecycle`/shutdown bridge.
`DesktopHttpServer(..., generation=api)` verifies the original session object.
These constructors do not themselves advertise a capability.

| Capability and route | Request | Result |
| --- | --- | --- |
| `desktop-generation.v1`, POST `/desktop-generation/v1/prepare` | `PrepareRequest` | `PreparedGeneration` |
| POST `/desktop-generation/v1/confirm` | `ConfirmRequest` | `GenerationStatus` |
| POST `/desktop-generation/v1/resolve` | `ResolveRequest` | `GenerationStatus` |
| POST `/desktop-generation/v1/revoke` | `RevokeRequest` | `GenerationStatus` |

All successful responses use HTTP 200. This includes queries and an accepted
confirmation whose later installation/start failed; inspect the returned
status. The independent capability does not imply `run.control` or authorize
fallback to frozen `createRun`/`retryRun`. Future bootstrap composition must also
provide existing Run observation so consumed revocation can obtain a current
version.

The Python methods are `await prepare(request)`,
`await confirm(reference, confirmation_id=..., secret=SecretValue(...))`,
`resolve(reference)` and
`await revoke(reference, expected_run_version=..., idempotency_key=...)`.
Resolve is read-only and never acquires credentials or starts execution.

## Immutable Intent And Confirmation

Prepare retains the actual external root/configuration worker until it ends.
Its summary is a deterministic projection of the original immutable intent:
request/key/session, ordered source IDs/versions/content hashes, canonical root
and identity, full provider/model binding, profile ID/version/hash, tool catalog,
execution mode, permission preset, capabilities and all seven budgets. The
intent hash covers the complete original internal document. Main validates the
summary's schema and binding but must not recompute that hash from the summary.
Prepare replay returns the original intent and a current status observation,
which may already be consumed, revoked or expired.

Confirm only accepts the original intent reference, one confirmation ID and a
secret. It cannot override the endpoint, model, sources, tools or budgets. The
original owner retains a single coroutine that:

1. Rechecks original owner, scope, intent and confirmation validity.
2. Commits a nonsecret receive marker in `command_receipts` under
   `generation_confirm:<intent_id>` / `receive`.
3. Joins the original confirmation thread, which atomically consumes the intent
   and creates one queued Run with its original creation receipt.
4. Installs the exact A59 Run credential slot and calls `start_confirmed`.

The receive marker records only original reference, confirmation ID, desktop
instance and version. Neither the secret nor its hash is persisted. Repeated
or late uploads are refused even after the local service is rebuilt. A durable
marker accepted before a later confirmation failure still blocks a second
upload. Main must keep its own confirm-attempt latch before sending; timeout or
disconnect permits only resolve. `confirmable`/`not_received` are observations,
not permission to retransmit after an uncertain send.

Client cancellation does not cancel the retained worker. Cancellation of the
actual control coroutine still joins its original thread and then prevents
subsequent installation/start. A committed creation receipt survives startup
failure, reply loss and credential unavailability. Rebuilding the process does
not rebind the old credential slot or resume the Run.

## Status And Revocation

Status combines sequential observations, not an atomic cross-store snapshot.
`observation_id` orders observations only within the same outer desktop instance.

| Field | Meaning |
| --- | --- |
| `state` | Original persistent intent: prepared, consumed or revoked. |
| `expired` | Original native confirmation TTL has elapsed; a consumed grant is not thereby revoked. |
| `confirmable` | This observation permits a first attempt for the original owner; the main attempt latch still takes precedence. |
| `run` | Original historical creation receipt, never the current Run projection. |
| `worker_state` | Local confirmation observation, independent of Run completion. |
| `execution=started` | `start_confirmed` returned and the original driver was submitted, not evidence of the first SDK send or terminal state. |
| `credential_state` | Local memory state; absent/unavailable never authorizes installation or retry. |
| `authorization=revoked` | Revocation/cancellation committed, not proof that the SDK or tools have drained. |

At most 64 nonsecret confirmation observations are retained. Finished
observations can be evicted on later acceptance; their durable receive and
creation receipts remain. Thus worker/execution observations can become
unavailable without changing the original Run or granting a new attempt.

Unused revoke requires `expected_run_version=null`. Consumed revoke requires the
current version obtained from `getRun`, not the historical receipt version.
It uses the original `RunAuthorizationService`, which commits cancellation and
revocation together before signaling original owners. An in-progress original
confirm/revoke returns `GENERATION_OPERATION_PENDING`; it is not silently
superseded. SQLite/version races return refusal and require fresh observation.

## Bounds And Secret Handling

Requests are at most 16,384 actual UTF-8 JSON bytes, including escaping/envelope.
Secrets contain 1..4096 ASCII characters in `0x21..0x7e`; oversized input is
rejected without truncation. Responses are at most 262,144 bytes. Strict codecs
reject duplicate members, unknown fields, non-finite values, floats in integer
positions, invalid bindings and malformed Run projections.

The existing direct loopback server authenticates before accepting request
bodies and retains its Host/Origin/header/framing restrictions. This route never
passes through a generic command cache or the renderer. `_Request` excludes
body/authorization from repr. The server clears its outer generation body
before awaiting the service; the API removes the secret member before retaining
the nonsecret document. Completed control tasks are observed and removed, and
their secret variable is cleared. Releasing references does not promise physical
zeroization of Python/HTTP/SDK copies.

Route errors use the closed generation `{error_code}` envelope. HTTP parsing,
authentication or header rejection before route dispatch can use the existing
`{protocol_version:1,error_code}` desktop envelope. Main must accept both.
No error contains exception/body/path text. A 500/503/timeout does not establish
that confirmation was unreceived; query the original reference.

The channel uses the current original main/backend connection and Bearer
authentication. Startup HMAC is not per-request HMAC or OS peer attestation.
This controlled-local design does not claim protection from an attacker with
local process inspection or loopback interception privileges.

## Original Task And Exit Ownership

`AgentExecutionOwner.spawn_control` admits at most eight original-loop lifecycle
tasks and strongly retains them. Capture refuses pending controls. Shutdown
seals admission before its first inventory, joins controls without canceling
their workers, and inventories again to include a confirmation that committed
during exit. Original cancellation, memory cleanup, store and lease ordering
remain in force. Business conflicts preserve their original outcome without
becoming storage faults; actual source SQL/artifact errors broadcast immediately.

## Evidence

Tests use real SQLite stores, registered Windows BackendOwner, original intent,
credential, execution and shutdown services. The model cleanup case uses an
actual SDK with an offline HTTP transport. Socket tests use actual authenticated
loopback connections. Startup-refusal tests intentionally inject a refusal;
they are not positive installed generation acceptance.

The 25 new cases were verified in focused groups, without skips:

- 12 contract cases, then 2 socket cases plus those 12: 14 passed in 10.679s.
- Initial 5 service cases: 66.989s. Existing desktop/server plus those service
  cases: 24 passed in 56.063s after summary/confirmability changes.
- Four original control/shutdown cases: 26.961s; five related existing shutdown
  cases: 23.387s.
- Final persistent confirmation mismatch: 4.507s. Actual confirmation commit
  during shutdown with retained worker and no installation: 6.309s.
- Final six production/codec files passed normal-import, nonincremental strict
  mypy. Architecture: four cases, 0.611s.
- `python -m contracts.check --base-ref 8498d40`: 28 schemas, seven release
  baselines and 157 tests passed; test runtime 3.875s.

Initial test corrections are retained here: a contract fixture formerly allowed
nonnull Run on prepared/revoked state and was corrected to the tightened schema;
direct mutation of a consumed intent was rejected by the existing immutable SQL
trigger (4.522s). The final corruption test changes only the receive receipt and
its request hash, then verifies rejection against the untouched consumed intent
and shared storage fault. No production invariant was relaxed for these cases.

C's final static consumer review found no missing wire field. Its four handoff
requirements (attempt latch, historical receipt/started meaning, sequential
status observations and dual error envelopes) are specified above. This is
consumer review, not a native dialog or installed acceptance result.

Reusable fixtures: `tests.integration.test_generation.GenerationFixture`,
`tests.api.test_generation.GenerationHttpTests`, and
`tests.integration.test_generation_shutdown.GenerationShutdownTests`.
Commands use `.venv/Scripts/python.exe -m unittest <module> -v` from the repo root.
