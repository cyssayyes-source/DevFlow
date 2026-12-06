# A Unified Active Time

Implemented and verified, 2026-12-06. Owned paths are `runtime/active_time.py`,
`backend/migrations/0029_active_time.sql`, `tests/runtime/test_active_time.py`, and
this document. Root owns scheduler/model/tool/pause/failure/termination integration
and shared release metadata. This core does not install a timer or public API.

## Fixed Integration API

```python
RunActiveTime(scheduler, *, monotonic_ns=time.monotonic_ns)
configure(identity) -> None
managed(tx, identity) -> bool
begin(tx, identity) -> None
checkpoint(tx, identity) -> dict[str, Any]
close(tx, identity, *, reason: str, evidence: dict[str, Any]) -> dict[str, Any]
snapshot(tx, identity) -> dict[str, Any]
require_available(tx, identity) -> None
```

`configure` owns its short transaction and requires a current claimed identity,
zero execution history and zero existing consumption/reservation. Repeating it is
allowed only before any interval exists. The mode `monotonic.v1` and fixed limit
belong to the Run. Constructor alone does not enroll or start anything. A configured
zero-total Run with no interval can use its legitimately rebound current identity
after zero-history recovery; intervals bind their original epoch/worker/graph
identity and cannot cross into another epoch. Recovery must reject any interval.

All other calls use the caller's UoW. `begin` belongs in the first actual reservation
transaction and only after ordinary execution admission. Repeated begin while the
original interval remains open retains that interval. Idempotent operation receipt
replay must return before calling begin. `checkpoint` bills unpersisted elapsed
nanoseconds only; overlap/nesting does not add a second clock.

`close` accepts exactly `pause`, `human`, or `terminal`, plus a nonempty JSON object
up to 64 KiB. Root must provide its actual quiescence/terminal proof in the same UoW;
this core does not infer stopping from status or interpret arbitrary evidence as
proof. Exact repeated closure returns the original facts; changed reason/evidence
is rejected. Closing with no interval is a no-op. Root closes before claim release.

`snapshot` is a read-only durable snapshot, including original identity, worker,
mode, ledger version, exact `total_ns`/`limit_ns`, seconds projection and latest
interval including its original closure evidence. It does not read the clock or
charge new time. `require_available` includes live unpersisted elapsed when an
original interval is open, without writing anything; at the limit it raises
`RUN_ACTIVE_TIME_EXCEEDED`. Call `checkpoint` in the desired settlement transaction
to persist failure-intent facts. Neither method grants execution authority.

## Storage And Ownership

The open interval requires this exact service object's in-memory anchor and token.
A reconstructed object can read persisted open facts but cannot tick, close, resume,
or infer the missing duration: those operations raise `ACTIVE_TIME_OWNER_LOST`.
A closed interval can be read after reconstruction; its next interval may use a
new monotonic origin without resetting the cumulative total. No UTC subtraction
or monotonic origin reuse across reconstructed owners is performed.

Interval high water, cumulative total and `budget_accounts.active_seconds` projection
update in one SQLite transaction through triggers. Clock anchors never advance to
the last checkpoint, so rolled-back tick/close deltas are counted on the next
successful checkpoint. Failed begins create no persisted work; subsequent begins
use a new origin. In-memory anchors are bounded per Run: one original anchor for
the current UoW plus one candidate anchor. A new UoW reconciles these against its
persisted open interval. A close attempt never discards the original anchor, so
close followed by one or many begins in the same rolled-back UoW still preserves
the previously committed origin. Committed closed intervals remain in SQLite;
their anchors do not accumulate in memory. Exact int nanoseconds are bounded to SQLite's signed 64-bit range;
bool/float/negative/overflow and backward clock readings fail before writes.
Limits that cannot be represented exactly in nanoseconds are explicitly rejected.

Completed interval identity, origin, high water, reason and evidence are immutable
and retained. A database trigger rejects legacy `active_seconds` writes that differ
from the managed cumulative projection. Root must disable model elapsed/backoff
increments in managed mode before enabling its hooks. The global timer, restart
reconciliation of an open interval, and automatic safe budget failure are separate
integration work.

## Verification

The first run exposed an obsolete test-only `tool_name` column; the replacement
uses the production ToolGateway plan. Direct TestCase imports initially caused
unrelated unittest discovery; fixtures now use module references and explicit
reused setup methods. A nested test fixture also caused an unclosed test lease
warning in that initial run; the explicit setup reuse removes that nested owner.

Final validation:

- `python -m unittest tests.runtime.test_active_time -v`: 20 passed in 21.534 s,
  no skips or resource warnings. Real SQLite tests cover idle enrollment, overlapping
  begins, exact nanosecond ticks, duplicate checkpoint, tick/begin/close rollback,
  injected SQL projection failure, cumulative resume, reconstruction, prior
  graph/model/tool history, legacy budget rejection, ownership and claim mismatch,
  configure-only epoch rebinding, old interval epoch refusal, close evidence,
  immutable history, fixed limit, signed-counter overflow and invalid clocks.
- `python -m mypy --no-incremental backend/src/devflow/runtime/active_time.py`:
  passed with normal imports and no issues.
- `git diff --check` for the four owned paths: passed.

## Independent Review Correction

B's P2 anchor-retention finding was reproduced with real SQLite: 100 begin
transactions rolled back left zero persisted intervals but 100 retained UUID
anchors. The old code failed the new bounded-anchor assertion (`100 != 1`).
The correction stores one fixed-size original/current anchor record per Run and
assigns a candidate only after its interval INSERT succeeds. No interface,
migration or terminal-state semantics changed in this correction.

`python -m unittest tests.runtime.test_active_time -v` now passes all 24 tests in
36.349 s, with no skips: the original 20 and four new cases covering 100 begin
rollbacks, begin after close rollback, 100 close/begin pairs in one rolled-back
transaction, and 100 committed intervals without retained old anchors. The tests
also verify original interval identity and exact cumulative time after rollback.
Normal-import strict mypy for `active_time.py` and the changed-path diff check pass.

The epoch-rebinding test changes only the test fixture's current Run ownership to
exercise this core's configured/no-interval rule. It does not assert that the
core grants epoch takeover; production `UnstartedRunRecovery` and its process/
checkpoint proof remain root-owned. No root integration or API activation is
claimed by these focused tests. No commit was made by this subagent.

## Actual Runtime Integration

`RunActivityService(scheduler, ledger, coordinator=..., models=..., tools=...)`
binds the unique original timer and actual shared execution owners. Enrollment
without this owner refuses dispatch. The first graph/model/tool reservation opens
the interval in its transaction. Normal bounded segment drain only checkpoints;
retry boundaries keep counting actual elapsed wait, without precharging future
Retry-After seconds. Managed model settlement still records exact usage and
releases reservations, but does not add a second elapsed charge.

The latest actual human checkpoint, blocking wait and all three owners' joint
quiescence are checked before excluding human idle. Confirmed pause closes in
the pause transaction; requested cleanup time remains charged. An answer or
continue command alone does not reopen time. The next actual reservation does.
Cancellation/failure close after original drain; successful completion closes
inside its terminal transaction. Budget projection changes publish the existing
budget.updated event. Zero-history recovery rejects any interval history.

B independently reproduced an expired reservation reaching the tool handler.
The final physical claim and process-start checks now recheck the active budget.
Not-started disposition retains the original reservation. Completed work still
persists its physical result after exhaustion, but cannot be adopted; receipt
replay never executes it again. Two actual Windows regressions passed in 17.173 s.
B's independent two-tool/four-anchor replay passed six cases in 31.775 s, with no
remaining concrete review finding.

Six actual graph/SDK/wait/cancel integration tests passed in 45.750 s after event
publication was added. They include SDK 10 seconds plus outer work 2 seconds
charged exactly once as 12, actual retry wait, requested pause tail, confirmed
idle, paused answer/resume, terminal closure and missing owner/exact-limit refusal.
The prior scheduler/model/pause/cancel/recovery regression ran 88 tests in
262.576 s without skips. Root nonincremental strict mypy passed 69 entries.
Final original read Gateway plus all new boundary cases passed 15 tests in
114.305 s, with no skips.

This round exposes explicit internal checkpoints, not a periodic supervisor.
Automatic in-flight exhaustion, dedicated active-budget failure and production
scheduling remain the next integration round. Legacy Runs retain their original
accounting mode; there is no silent migration of earlier prepaid retry time.
