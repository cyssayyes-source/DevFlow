# Original Agent Service Composition

## Scope

A53 adds the internal `AgentExecutionOwner`. It constructs the production
Source/Role/Tool/Human/Input/Model/Graph/Activity service family, then strongly
retains each explicitly started `RunDriver`. It does not scan or start queued
Runs during construction, install or enable tools, read credentials early, or
register a public route. Bootstrap remains on its existing advertised abilities.

The caller supplies the original scheduler, RunService, artifact store and open
`TrackedSqliteSaver`. The scheduler must have an already registered BackendOwner
bound to that same saver, data-directory lease and database. Artifact registries,
catalog metadata, health, and the unique activity owner must match. Registration
precedes acquiring any Run claim. Store/probe/lease resources remain caller-owned.

The supported graph identity is `devflow-run-graph-v1`, state schema 3. This
explicit composition version includes the stable RunGraph question-comparison,
group-observation and stopped-boundary semantics. An arbitrary historical graph
label is not interpreted as this implementation. Only exact supplied native read
bindings and `workspace_read` profiles are supported in this round.

## API

`AgentExecutionOwner(scheduler, runs, store, saver, *, bindings, secret_reader,
projection_policy, http_transport_factory=None, poll_interval=.1,
drain_timeout=5.)`:

- `start(run_id)` checks the original immutable profile, current provider,
  supported graph and exact native bindings before claiming a queued Run. It
  returns the retained driver; repeated starts return the same original object.
  Startup failure after claiming retains the identity, claim and partial driver.
  Configuration retry reuses them and rechecks current configuration.
- `get(run_id)` returns only a locally retained driver; it does not adopt a
  persisted Run from another owner or reconstruct executed history.
- `stop_all()` seals new starts and signals the original graph/model/tool owners.
  It does not claim retirement or write a terminal result.
- `stop_and_drain(timeout=...)` retains and shields its original cleanup task.
  Timeout returns false; caller cancellation does not discard cleanup. It joins
  original turns and supervisors, including partial startup, then checks local
  service quiescence. Historical storage failures remain failures. A successful
  local drain does not release a business claim or imply cancelled.
- `release_terminal(run_id)` releases one of the bounded 64 retained slots only
  after a terminal Run and its original cleanup. Active or uncertain Runs remain
  strongly held. Stores are never closed by this method.

The model bridge uses `RunModelArtifacts` with same-Run raw registration in the
original UoW and `BoundModelCredentials` with `PersistentCredentialResolver`.
Provider configuration is rechecked around secret I/O. The default transport is
the existing actual SDK transport; tests inject offline HTTP at construction.
Scheduler and Gateway use the same UTC clock; one RunActiveTime owner supplies
the shared monotonic accounting used by all Run drivers.

AgentRuntimeService now accepts an optional exact InputService. This allows the
coordinator to exist before the Gateway, so the Gateway receives the actual
`verify_prepared_step` method at construction. Default facade callers keep their
existing behavior. A foreign scheduler/store/Human input service is refused.

RuntimeCapture explicitly recognizes the new owner and RunDriver, checks their
original activity/coordinator/saver bindings, and retains all prior quiescence
and whole-database history checks. A new owner is not a replacement for these
checks or for an absent original process.

## Validation

The real composition fixture uses a standard data directory, two SQLite stores,
WindowsBackendProcessProbe registration, an explicitly enabled native catalog,
a real Windows workspace, an original frozen profile and offline OpenAI SDK.
No fixture constructs Source/Role/Gateway/Activity services or replaces the
checkpoint callback after construction.

- Four initial owner tests passed in the five-case 119.397-second run: zero-I/O
  construction, wrong store/owner refusal, actual SDK cancellation with delayed
  transport close and unique formal result, and local drain with retained claim.
- That run's fifth case failed because its fixture attempted a second active Run
  in the same Session. A separate Session fixed the test; it then passed in
  5.943 seconds. The production Session rule was preserved.
- Interrupted configuration and successful model registration/adoption followed
  by confirmed pause and real checkpoint capture: two cases, 41.396 seconds.
- Existing facade configuration and architecture gates: five cases, 4.133 seconds.
- Explicit foreign InputService refusal, real source SQL failure during terminal
  release, and two existing whole-store capture cases: four cases, 40.428 seconds.
  The capture regressions include two original Runs and missing-local-owner
  unsettled history. The release fault preserves the handle and closes all
  original admission owners.
- The first four-case attempt stopped in profile construction because the new
  graph label contained a dot. The production constant now follows the existing
  frozen Id grammar. That 29.541-second failure was not an execution result.

There are eight distinct new owner cases. All successful cases above ran without
skips or paid requests. Nonincremental strict mypy passed all three changed
production modules with normal imports. B independently reviewed the same-object
construction/capture bindings and ran the original release-source-fault probe
in 15.567 seconds, finding no remaining blocker. Final actual SDK cancellation
and terminal-slot release passed again in 40.719 seconds against the final code.

## Remaining Boundaries

The user has selected native confirmation for every new Run, naming its model,
workspace and budgets. That future grant binds one exact Run and covers its
budgeted calls. Provider probes and FrozenRunProfile remain configuration, not
that grant. No generation authorization or public create/control is enabled here.

The read-only service family does not add patch/process/Git authorization,
machine validation, stale-retry/completion continuation, old executed-owner
recovery, or installed active shutdown. Bootstrap must replace its current
no-execution drain composition before it can publish execution capabilities.
This round is not G3/G4 or completion of A's full responsibilities.
