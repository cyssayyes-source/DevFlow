# A Unstarted Owner Recovery

Internal recovery increment, 2026-12-06. Dependencies: C `74ca5dd` for backend
root observations and B `327bf0c` for the actual held checkpoint absence proof.
No public control, bootstrap Agent scheduling, checkpoint epoch migration or
general execution recovery is enabled.

## Binding And Takeover

Migration 0028 retains immutable backend worker/instance identities and their
per-Run epoch bindings. Trusted composition constructs `BackendOwner` with the
actual business database, data-directory lease, checkpoint store and process
probe, then calls `register(now=...)` before passing it to `RunScheduler`.
Registration uses only `capture_current`; it cannot backfill a worker after that
worker has acquired a Run. Legacy schedulers remain usable but ineligible for
this recovery path. Claim acquisition and the original owner binding commit in
the same transaction.

Storage identity includes resolved fixed store paths and actual file/directory
identities. File identifiers are decimal strings, avoiding JSON integer precision
loss. A new worker must reopen the same original data directory, lock file,
business database and checkpoint file. Copied or replaced stores are not an
automatic continuation path. Restoration/upgrade requires its later protocol.

`UnstartedRunRecovery(scheduler).recover(identity, expected_run_version=...,
recovery_id=...)` checks the original registered worker/root identity and C's
`exited` observation. A scheduling lease timeout or new OS lock alone cannot
establish death. Root exit proves neither child-process trees nor output pipes.
For that reason any graph/model/tool/wait/input-application/agent execution
history blocks this increment. Nonzero consumption or holds also block it.

The service holds B's `hold_absent_thread` across its final business transaction,
checking all namespaces and orphan writes against the actual leased store. No
await separates the held inspection from the CAS. Before updating it rechecks
original owner, exact Run version/epoch, health, claim, controls and all history.
The resulting transaction preserves Run/thread/claim/configuration/input/budget,
increments epoch once, and stores the new owner binding and recovery receipt.
Status events follow the existing recovering transition. Old callbacks retain
their old epoch and cannot reserve new work.

Receipt replay returns the original result and cannot itself authorize execution;
normal graph/model/tool admission rechecks the current owner and epoch. Pause,
cancel, stop reasons and expired deadlines block new continuation rather than
being cleared. Storage failure closes health and broadcasts actual owner stops;
the failed transaction does not publish an owner change or recovery receipt.

## Verification

The real Windows test helper captures its own process identity, registers it,
acquires the claim and only then emits readiness. The parent kills and joins that
exact child, reacquires both actual leases, probes the original identity and
invokes the production recovery service. The returned identity starts an actual
LangGraph/SQLite graph through `GraphCoordinator`; the original identity is fenced.
This is a test composition, not the public desktop launcher.

- Initial complete matrix: 19 tests passed in 53.350 s, no skips. First run had
  three fixture errors (guidance omitted `kind`, and retries omitted health
  reconciliation after an injected storage fault). Fixed fixtures preserved all
  production gates.
- Root independently reran real takeover/first dispatch, concurrent guidance CAS,
  and commit rollback/retry: 3 passed in 8.041 s.
- SQLite and actual instance lease regressions: 27 passed in 9.870 s. An initial
  command referenced nonexistent `tests.storage.test_database`; it was corrected
  to the actual `test_sqlite` module before running these checks.
- Existing scheduler regressions: 6 passed in 3.724 s.
- Root strict nonincremental mypy: 63 configured entries passed.
- Independent read-only review found no concrete defect; it requested actual
  post-recovery graph start (covered) and repeated zero-dispatch owner death
  (follow-up verification recorded below).

The follow-up helper now performs a real recovery to epoch 2 in a second process;
that process is killed before dispatch and the parent recovers to epoch 3. Three
owner bindings, two unchanged receipts and all claim/input/budget facts are
verified. This case plus first dispatch and rollback passed in 10.277 s without
skips. Its isolated helper mypy invocation initially lacked the project module
search context; checking alongside production entries passed. Root additionally
uses the frozen graph codec before any recovery read/write, rejecting boolean or
float epoch/schema-version aliases and overflow at the new epoch boundary.
The strict-identity case passed in 2.458 s. Its combined command initially named
a nonexistent architecture module; the corrected `tests.integration.test_architecture`
ran both checks successfully in 0.360 s. All three production modules passed
normal-import nonincremental mypy again after the strict identity change.

Tests also reject live owners after both leases are released and the scheduling
lease expires, missing/late registration, wrong stores, scope/identity uncertainty,
actual root/nested checkpoints, orphan writes, committed reservations, nonzero
budgets, pause/cancel/deadline and version races. Existing history is never deleted
or relabelled by recovery.
