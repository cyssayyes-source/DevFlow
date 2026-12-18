# Trusted Generation Boundary Review

Round 63, 2026-12-07. Read-only advice requested for A53. Baseline: C62
`31b10c5`, A52 `6b10e9b`, A51 `6d1d2c0`. This report publishes no schema,
capability, grant implementation or authorization to use real credentials.

The recommended minimum is one trusted confirmation for one immutable creation
intent, consumed into one backend-owned Run authorization. That Run can make
the model attempts allowed by its original budget and runtime gates. A one-use
creation confirmation must not mean either one arbitrary future Run or one SDK
request that cannot support the existing four-role workflow.

## Existing Evidence

| Current source | Verified boundary |
| --- | --- |
| [ProviderConnectionBroker](../src/main/providerConnection.ts) | A 60-second, one-use GET /models binding. Its generation counter invalidates asynchronous probe work; it is not generation authority. Probe protocols also differ from the fixed runtime provider/profile pairs. |
| [Native probe confirmation](../src/main/index.ts) | Main displays the probe destination and environment-variable name. The credentialed probe is confirmed before secret lookup; this does not confirm task generation. |
| [WorkspaceDirectoryBroker](../src/main/workspaceDirectory.ts) | The five-minute selectionId is consumed by workspace registration after path/device/inode rechecks. It cannot be reused as a Run grant. |
| [PersistentWorkbench](../src/renderer/features/workbench/PersistentWorkbench.tsx) and [WorkbenchIpc](../src/main/backend/workbenchIpc.ts) | Workspace/Session selection lives in renderer state. Main owns registration requests and their receipts, but has no trusted pending Run selection/confirmation. |
| [FrozenRunProfile](../../backend/src/devflow/application/runs/profiles.py) and [ProviderBinding](../../backend/src/devflow/application/common/credentials.py) | Immutable configuration fixes endpoint, credential reference, config version, model/profile, tools and execution settings. These values explicitly are not Run authorization. Public configuration_ref selects a config ID, not an exact config version. |
| [RunService.create_profiled](../../backend/src/devflow/runtime/runs.py) | Existing exact receipt lookup precedes current profile selection. Creation, configuration, original trigger/sources, events and receipt commit together. Current workspace/config/catalog facts are rechecked before a new Run is committed. |
| [PersistentCredentialResolver](../../backend/src/devflow/infrastructure/credentials/persistent.py) and [ModelGateway](../../backend/src/devflow/runtime/models.py) | Current full binding is checked around secret I/O; model admission and the send fence check current configuration/revocation. Neither currently supplies a separate user generation grant. |

The frozen createRun route already requires Idempotency-Key and returns a 201
queued Run. Unlike createWorkspace/createSession, its existing receipt semantics
can support exact original-request reconciliation. The renderer bridge currently
exposes no createRun method. The installed launcher uses a system-variable
allowlist and does not inherit arbitrary provider secrets from main.

## Minimum Confirmation Binding

The following are logical binding requirements, not proposed public field names.
A should supply one trusted preparation record which main retains unchanged.
Renderer values remain proposals until that preparation and native confirmation.

| Binding | Required source and constraint |
| --- | --- |
| Caller and backend | Original main window/frame/document lifetime, verified backend instance and transport, plus the durable store identity needed for later receipt resolution. Renderer cannot choose a host, token or endpoint for backend calls. |
| Workspace and Session | Exact persisted IDs and association, canonical root and native root identity from the backend's trusted observer; Session must remain eligible. Existing registration avoids another directory picker, but a renderer path or same-title match cannot establish identity. |
| Original input | Exact validated CreateRunRequest, including text and ordered source_message_ids, and a canonical request digest. Resolve selected source versions/hashes in trusted preparation; changing the input or selected source basis before consumption invalidates confirmation. |
| Provider and profile | Exact config ID/version, canonical provider base endpoint, credential reference, fixed provider/API-profile/model, FrozenRunProfile identity/hash and supported send settings. Never resolve an old confirmation against today's config head or use the probe's /models URL as a generation target. |
| Budget and execution | All seven exact BudgetLimits, execution mode, original tool/catalog/capability policy and relevant restrictions. No omitted-value default may increase authorization. Runtime accounting, per-attempt reservation and tool authorization remain independent. |
| Intent and lifetime | One unpredictable main-owned preparation handle, original idempotency key, confirmation expiry and revocation generation. A must define exact expiry/consumption semantics. Confirmed submission accepts only that handle, with no renderer body/endpoint/budget overrides. |

Native confirmation should display the authoritative Workspace/Session, full
canonical receiving endpoint, provider/profile/model and config version, the
credential reference's safe label, execution scope and seven limits. It must
state that this Run can make multiple generation attempts within those limits.
The frozen budget has no currency amount or pricing rule: token/attempt limits
must not be presented as a hard monetary cap. Secret values are never displayed.

Preparation and confirmation do not read the secret or perform a probe. After
confirmation, main rechecks the original caller/backend/selection generation;
the backend atomically rechecks and consumes the authorization together with
Run creation. A cached historical receipt may be returned without new spending,
but still requires current authority to read that original operation.

The trusted configuration/secret source is an A-owned prerequisite. Use the
existing credential reference/resolver boundary and an explicitly provisioned
reader. An environment-variable name supplied by renderer, a GET /models result,
or inheritance of main's environment cannot provision generation authority.
Endpoint/protocol/reference changes require a new immutable config version and
confirmation; do not put secrets in Run bodies, CLI arguments, localStorage,
checkpoints, artifacts, logs or the confirmation record.

## Run Scope And Revocation

After atomic creation, authorization belongs to that exact Run and original
profile/budget. Every future model admission and the last local send fence must
check its current authorization/revocation alongside the existing runtime gates.
The grant does not itself reserve tokens, approve tools or open a paused Run.

- Before consumption: cancel, expiry, navigation/document replacement, changed
  preparation inputs or backend replacement invalidates the unused confirmation.
  A late native dialog result cannot recreate it.
- After sending but before receiving a receipt: aborting HTTP proves neither
  non-creation nor cancellation. Retain the original intent as unresolved and
  revoke further creation authority without deleting its receipt identity.
- After creation: ordinary UI navigation/reload does not silently cancel the
  original Run or recreate its budget. Explicit Run cancellation/revocation,
  config revocation, terminal state and the original deadline close future
  dispatch through A's owner. Main disappearance still follows the actual
  owner-watch/managed shutdown protocol, which must be assembled before release.
- Revocation wins against work that has not crossed the send fence. An already
  dispatched remote request may have usage or uncertain outcome; retain and drain
  the original attempt and settle its facts. Do not report a refunded request,
  confirmed remote stop or release of a live writer solely from local abort.
- Pause/continue preserves remaining limits and all other blockers. Human answers
  and approvals are not new generation authority. A retry creating another Run
  requires a new confirmation/grant; recovery of the same Run must recheck its
  original authorization and current config, with no automatic renewal.

## Unknown Creation Receipt

Keep one original key/body/preparation association for a pending or unknown
creation. Repeated IPC must join or resolve that original operation, and a new
key for an unresolved intended Run must not silently create an alternative.

| Observed result | Required consumer behavior |
| --- | --- |
| Rejected before send | No Run was requested; allow a newly confirmed corrected intent. Do not turn a stale preparation into a different request under the old key. |
| Authenticated, validated 201 | Check exact Session/Workspace/model ownership and the original intent association. Bind the returned Run ID, then observe current server facts; the cached queued receipt does not claim the Run is still queued or running. |
| Receipt lost, malformed or delivery interrupted | Preserve unknown and the original key/body. Offer explicit resolution of that original operation; do not choose a same-title Session or current_run as proof, generate a replacement key, or infer success from a list refresh. |
| Explicit exact-key replay while authorized | Existing receipt returns the same Run without another mutation or grant consumption. If no receipt exists, creation still needs the original unexpired, unrevoked authorization; the replay cannot mint or renew it. |
| Grant expired/revoked or main/backend restarted | Reconcile the original receipt through a currently authorized read path. An absent receipt must not become permission to create. Never replay an unused confirmation into another backend instance. |

Full restart reconciliation requires durable access to the original key/body or
an exact trusted operation handle with a receipt lookup. The current main command
history is memory-only and the frozen API has no standalone receipt lookup. A
must define that lifecycle contract before C can claim full restart-safe creation.
Without it, the UI must keep the outcome unresolved and prohibit automatic
recreation. Backend idempotency is valuable but does not by itself give the UI
exactly-once confirmation or authorize another physical model request.

Grant consumption and the Run/receipt transaction must be one durable decision.
If a revoked pending intent could already have created a Run, reconciliation
must find that exact Run and invoke its original stop path as required; deleting
the main handle alone cannot establish that execution stopped.

## Handoff And Verification

A owns trusted preparation/config provisioning, grant storage/atomic consumption,
per-attempt enforcement, exact receipt resolution and the published startup/API
capability. C will consume the stable contract in main, add native confirmation
and fixed typed IPC, preserve drafts/unknown intents, and bind actual observation
and lifecycle. There is no request here to change the frozen CreateRunRequest or
put arbitrary grants/credentials into existing renderer requests.

Before enabling the path, the joint evidence must include changed config/root/
source/selection during confirmation, duplicate submission, commit-with-lost-
reply, revoke-before-send and revoke-after-send, restart reconciliation, one
original Run across exact replays, and unchanged seven-limit accounting through
pause/continue. Config/probe authorization must never satisfy those grant checks;
retry into a new Run must require its own authority. Use offline credential/SDK
fixtures until actual model/profile and spending authorization are provided.

This review inspected current source and the frozen schemas/OpenAPI; no runtime
tests, network probes, production edits or schema changes were needed. C62's
installed artifacts and earlier history/control evidence remain unchanged.
This closes the requested review only. Generation provisioning, public creation/
control, active installed shutdown and the full remaining C/G3/G4/G5 goal are
still incomplete.

## Round 67: Refuse New-Run Retry Through Ordinary Controls

2026-12-07. The earlier C59 composition let a run.control binding invoke frozen
retryRun. This operation creates a different Run, so it did not enforce the
subsequently confirmed requirement for native confirmation of every new Run.
A confirmed the correction while defining its internal A54 creation intents.

RunControlBroker now rejects retryRun with GENERATION_CONFIRMATION_REQUIRED
after validating its shape and before readiness, command retention or HTTP.
RunActionsModel disables that new-Run command, allocates no key and cannot replay
it through retryUnknown. Existing same-Run unknown-command retries keep their
original immutable key/body. This is a refusal on the old control path, not a
generation-grant implementation. No frozen route/schema or capability changes.

The authenticated ApplicationBackend/HMAC/HTTP/IPC consumer reproduced the old
path: an initial readiness call was followed by command readiness and a POST to
the retry route. Its server returned a frozen-valid 201 new-Run receipt. The
new regression requires zero additional requests. An initial test attempt used
the existing pause fallback and failed codec validation; the explicit retry
fixture then reproduced the actual authorization defect (3 requests versus 1).
The final source snapshot is also validated as a terminal Run.

Validation:

- npm run build:desktop passed TypeScript, Vite and all generated contract checks.
- 104 selected command/IPC/action/recovery/HITL/real-HTTP cases passed in 6.835s,
  no skips. After validating the terminal fixture, all five HTTP/IPC binding
  cases passed again in 5.330s.
- Both the complete Run-actions and persistent-workbench Edge browser consumers
  passed, including disabled new-Run retry, unchanged original-command replay,
  actual page reload, desktop/narrow layout and dark mode. The inspected mobile
  screenshots have no horizontal overflow or text overlap.
- The first Vite test server stopped
  responding (a direct 10-second request received zero bytes); its test process
  and the old C64 preview were closed. The isolated-cache retry reached browser
  navigation but timed out loading dependencies and then closed normally.
  The subsequent cached run passed, but an additional preview screenshot again
  timed out loading the dev page. The action fixture now follows the existing
  workbench consumer's build/preview pattern, using a private temporary output
  and checked cleanup. Its complete final Edge run passed in 4.110s, including
  a terminal disabled-retry mobile screenshot. No browser navigation or
  production startup timeout was increased. All earlier unsuccessful attempts
  are preserved as failures, not counted as passing UI runs.

Built main broker SHA256:
464d639ac03919d20a1ec50c24523117cb39a988363491654fac267f3df383ba.
Built renderer index-gvruarvE.js SHA256:
3287a7d00aea360566656e74e2a23df30a0e203a7eb3fab29a696b397c6c46ce.

A53 3efa45d is stable internal assembly. A54 intents are still in progress and
will not by themselves publish execution revocation, the send fence or desktop
generation. Installed verification remains C62 31b10c5; no package is rebuilt
from shared in-progress sources. Full C/G3/G4/G5 scope remains unfinished.
