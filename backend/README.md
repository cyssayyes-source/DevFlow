# Backend Foundations

The desktop bootstrap exposes authenticated lifecycle, projection, Run
observation and workspace/session creation and discovery routes. Internal Agent,
model/tool and backup use cases have separate integration evidence. The explicit
read-only Agent startup below adds configuration, per-Run generation and
same-Run controls; the default startup and existing installed desktop do not
select it automatically.
See [workbench integration](../docs/implementation/workbench-status.md)
and [A progress](../docs/implementation/session-a-progress.md) for current scope.

The bootstrap also publishes `artifacts.read` for the frozen, authenticated
Run artifact list. It returns registered display metadata only; bounded text
still uses `projection.read` with the original hash and Run identity. See the
[listing evidence](../docs/implementation/artifact-listing-status.md).

The internal [retained Run driver](../docs/implementation/run-driver-status.md)
uses an original persisted profile and the shared graph/model/tool owners. It
advances verified boundaries, waits outside the graph for retries and human
input, and delegates formal outcomes to the existing termination services.
Its passive wait and drain APIs retain original cleanup across cancellation.
This same-process entry point is not a public generation capability or a
replacement for recovery of an old executed owner.

An explicit `devflow-run-graph-controlled-v1` / state `5` profile uses the
[original retry decision ledger](../docs/implementation/model-retry-resolution-status.md).
Its graph gate records `wait`, `ready` or positively verified `superseded`
decisions against the original checkpoint, prepared input, attempt and local
retirement. Waiting does not repeatedly write receipts. A changed input returns
through the model child to input synchronization; the final Gateway still checks
every send. Legacy desktop registrations use the
[versioned read-only v2 policy](../docs/implementation/desktop-controlled-profile-status.md)
to select this graph. Existing v1 profiles keep their original graph selection;
an explicit configuration update creates a new profile version. Neither path
migrates checkpoints or enables additional tools.

The internal [execution owner](../docs/implementation/execution-owner-status.md)
now assembles that driver's actual shared services, original registered backend
and saver. It retains explicit starts and cleanup, with native read bindings and
the persisted profile. Its internal [shutdown bridge](../docs/implementation/execution-shutdown-status.md)
binds DesktopLifecycle to the original cancellation and cleanup services. The
desktop bootstrap can now select this composition through explicit trusted
Python options. The default command line keeps the metadata composition; the
explicit modes below select a packaged read-only policy with the same original
execution/shutdown owners. Logical mode binds each Run to the original main
send, without requiring a separate native confirmation dialog.

The internal [creation intent ledger](../docs/implementation/run-creation-intent-status.md)
pins a native confirmation's exact request, profile, root and message sources.
Confirmation consumes the intent atomically with one queued Run and its original
receipt. Expired intents can still resolve that receipt without creating again.
Its consumed authorization now gates original scheduling, model sending and
tool physical claims through [Run authorization](../docs/implementation/run-authorization-status.md).
Withdrawal commits the original cancellation and revocation together; completed
facts and fees remain until original cleanup. `start_confirmed` is internal;
the dedicated generation exchange invokes it only for the confirmed original
intent. The versioned logical exchange retains this identity and receipt
mechanism while treating the user's main send as the authorization action.

The internal [Run credential store](../docs/implementation/run-credentials-status.md)
attaches one in-memory secret to an exact consumed native intent. Its durable
receipt contains only non-secret binding identifiers; rebuilding the store
cannot reinstall or start the old Run. The original execution owner blocks
new reads before shutdown and drops its references after original cleanup.
This source is explicit and does not inherit Provider environment variables.

The [native generation exchange](../docs/implementation/generation-status.md)
now coordinates prepare, one confirmation, read-only resolution and revocation
on those original owners. Its dedicated authenticated HTTP adapter has a frozen
`desktop-generation.v1` contract. Lost replies retain the original worker and
secretless receipt; shutdown joins a confirmation that commits during exit.
The [opt-in desktop composition](../docs/implementation/desktop-execution-status.md)
advertises this capability only after validating already persisted trusted
profiles and exact native read bindings. Original confirmation, SDK cleanup,
stores and directory leases survive cancellation until verified shutdown.
The internal [desktop profile registry](../docs/implementation/desktop-profile-status.md)
now commits nonsecret model choices, fixed read-only profiles and original-key
receipts atomically. Fresh creation intents can load a verified current snapshot;
old confirmations keep their original profile. The new authenticated
[profile API and CLI mode](../docs/implementation/desktop-profile-api-status.md)
expose seven fixed POST routes under `desktop-profiles.v1`. No route accepts a
secret, arbitrary profile, graph or tool capability. History returns original
policy values; only new prepare loads the verified current preset.

With the `agent` dependency group installed, a trusted desktop main can select
the logical-loop mode:

```text
python -m devflow --desktop --data-dir <absolute-owned-directory> --owner-fd 3 --desktop-logical-agent
```

This mode declares `desktop-profiles.v2`, `desktop-generation.v2`,
`logical-observation.v1` and `run.control`. A registered profile pins
`langchain_attempt_v1` and the logical graph/state7. The request contains only
the cumulative `max_loops` limit; retries of the same logical step do not consume
another loop. Per-call/context technical limits remain. Generation preserves
one original main send, one credential upload and its durable receipt. Unknown
delivery is resolved without automatically resending credentials or creating
another Run. Logical snapshots/events expose actual accounting, without a
synthetic budget. See
[logical execution evidence](../docs/implementation/loop-only-execution-status.md#a91-normal-logical-desktop-cli-and-bootstrap).

The separate legacy budget mode remains explicit:

```text
python -m devflow --desktop --data-dir <absolute-owned-directory> --owner-fd 3 --desktop-readonly-agent
```

This is an owned-child command, not an interactive shell startup: main must
provide the private v2 startup frame and the original fd3 liveness pipe.
Both modes install the exact packaged read@14 definitions and enable only their
pristine initial entries. Later operator disable/revoke decisions are preserved.
The legacy mode mounts `desktop-profiles.v1`, `desktop-generation.v1` and
`run.control`, retaining its original budget and confirmation contracts. The
flags are mutually exclusive; neither rewrites existing Runs, profiles or
checkpoints. Empty configuration starts without a model request; registration
does not grant execution. Metadata-only startup remains the default.

The logical mode has actual source CLI/fd3/restart and authenticated socket/SDK
cleanup evidence. Installed Electron selection, trusted credential mapping and
full desktop execution require their own integration evidence. Writing/process
tools and machine validation conclusions are not enabled by either flag.

The explicit `--desktop-logical-tools-agent` flag, or trusted Python option
`run_desktop(..., logical_tools_agent=True)`, composes the packaged combined
catalog with the original dynamic
profile registry, journals and execution owner. It advertises the independent
`desktop-profiles.v3` domain and keeps `desktop-generation.v2`, logical
observation and same-Run controls. Initial combined tool activation never
overwrites later operator disable/revoke; effectful calls still require their
original per-call approvals. Old profile receipts/history remain unchanged;
changing policy requires a new explicit CAS registration.

Combined initialization has separate source and installed evidence in
[A2 product integration](../docs/implementation/session-a2-product-integration.md).
The original owned-child 20-second startup gate remains unchanged;
[A-BUG-012](../docs/implementation/bug-list-a1-a2.md) records startup failures and
profiling. Neither registration nor this contract adds machine-validation
success, new providers, secret discovery or recovery authorization.

Automatic formal-history compaction has a separate explicit startup mode:

```text
python -m devflow --desktop --data-dir <absolute-owned-directory> --owner-fd 3 --desktop-compaction-agent
```

Its trusted Python equivalent is `run_desktop(..., compaction_agent=True)`.
It uses the same packaged combined catalog and declares `desktop-profiles.v4`
alongside `desktop-generation.v2`, logical observation and same-Run controls.
Registration fixes `desktop-agent-compaction-v1`, profile3, the state12 fallback
graph, the attempt adapter and the compactor instruction fingerprint. The
default policy triggers at 80% input capacity and retains four recent groups;
only complete selected optional formal results are eligible. The request still
supplies the logical-loop limit, and a summary consumes a logical step.

The new domain exposes the seven existing nonsecret registration/query shapes
under `/desktop-profiles/v4/`. Clients cannot submit a policy, graph or profile.
Historical budget/logical/combined records preserve their original fields;
new compaction records additionally expose their frozen policy and instruction
fingerprint. Changing an existing configuration requires explicit CAS
registration; replaying an old key never upgrades it. This mode is mutually
exclusive with the other Agent flags and does not change the metadata default.
Source CLI and HTTP evidence, shared-checkout limitations and the remaining
summary-failure/installed-desktop work are recorded in
[A120 publication](../docs/implementation/session-a-compaction-profile-publication.md).

The [same-Run controls](../docs/implementation/desktop-controls-status.md) use
six frozen v2 POSTs for pause, continue, guidance, answer, cancel and approval.
They require the original authorized execution owner and preserve full
historical receipts. HTTP acceptance does not prove graph resume or cleanup;
the original driver and cancellation owners perform that work. Lost replies
retain the original key/body. Requests are capped at 16 KiB, responses at 4 MiB.
`run.recover` and new-Run retry remain unavailable through this capability.

The internal [model dispatch](../docs/implementation/langchain-dispatch-status.md)
selects ChatOpenAI/ChatDeepSeek only for the fixed `langchain_models_v1` adapter
profile. Preparation and sending use the same verified request projector and
original transport ownership. Existing profiles retain their SDK adapter; the
optional `agent` dependency group pins both integrations and CI runs their shared
contracts. This selection does not provide generation authorization.

The internal [compaction source selection](../docs/implementation/session-a-compaction-selection.md)
records exact optional formal-result units from an original registered role
context, preserving its source scope, status, bytes and immutable receipt.
It does not enable summarization, context replacement or adopted-memory use;
those require the separate graph, source and conditional-publication gates.
The internal [preparation stage](../docs/implementation/session-a-compaction-preparation.md)
can register that original task context before counting its model step, and bind
complete formal-result material to its original terminal metadata. Migration40
adds compactor preparation storage only; current runtime/profile entry points
still refuse model execution for that role. History replacement remains closed.
The independent [compaction context producer](../docs/implementation/session-a-compaction-context.md)
registers fixed instructions and whole material as two mandatory messages, with
original Provider measurement, empty tools and immutable source binding.
Migration41 adds its separate binding. Its dispatch version2 is preparation-only
and explicitly rejected by sending and ordinary role-registration entry points.
The [stopped preparation integration](../docs/implementation/session-a-stopped-compaction.md)
holds the original coordinator across B127 proof reads and real source workers,
binding the exact settled segment, role request and current input cursor. It
returns the original context/compaction registration or typed logical limit;
production profile selection and compactor sending remain separate gates.
The [compactor request registrar](../docs/implementation/session-a-compaction-requests.md)
adds a separate immutable request bound to that original stopped position and
measured context. Migration42 leaves ordinary role/configuration and model
ledgers unchanged. The request is not a prepared step or send permission;
its plain graph protocol still awaits the active runtime implementation.

From the repository root, with [uv](https://docs.astral.sh/uv/) installed:

```powershell
uv sync --locked --extra dev
uv run --no-sync python -m devflow.check
uv run --no-sync python -m devflow.check --quick
uv run --no-sync mypy
uv run --no-sync python -m contracts.check
uv build
```

`devflow.check` defaults to the architecture and HTTP smoke tests and runs them
with two isolated pytest workers. Use `--core` for runtime/storage/integration/API
regression (also run in CI). Checks default to two workers. Set `--workers 1`
for serial execution or choose another positive count. Explicit component suites
use `--suite adapter_contracts` or `--all`. For B's validated graph/SDK
dependencies, run `uv sync --locked --extra dev --extra agent` first. Missing dependencies are errors, not silently
skipped capability checks. The default CI checks Windows/Linux with Python
3.12/3.13; configured jobs are not evidence they have already run remotely.
Use `--quick` during local architecture edits. It runs only the fast layering
guard and cannot be combined with `--suite` or `--all`.

The root `pyproject.toml` owns Python requirements and `uv.lock` fixes transitive
versions. The optional `agent` group pins B's tested SDK/checkpointer combination
from its handoff; it does not authorize or configure real model requests. The
HTTP transport uses the standard library. Standard-library SQLite is
required to support STRICT tables (SQLite >= 3.37). Business migrations are
packaged with the wheel; frozen contract JSON is included unchanged.

Data paths must be trusted application-owned directories outside target
workspaces. The desktop bootstrap owns an OS data-directory lease and reconciles
persisted runs before readiness. Readiness promises only advertised capabilities;
it is not a per-Run grant or proof that a particular profile is dispatchable.
Each business UoW owns one connection, commits explicitly, and must not span an
external operation or `await`. Artifact I/O and secret readers are synchronous
and must be offloaded from the control event loop. Artifact metadata registration
still belongs to the runtime transaction; bytes alone are not a readable record.

See [A0 handoff](../docs/implementation/session-a-g0.md) for ownership, verified
scope, candidate compatibility and remaining gates. Full A1-A7 delivery, G0
publication and G1-G4 integration are not claimed by these foundation checks.
