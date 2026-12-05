# A6 Graph Ownership

Implementation and validation complete; only `runtime/dispatch.py` and
its dedicated integration suite are owned by this task. No public capability
is activated. No commits were created by this task.

Stable caller API on the actual `GraphCoordinator`:

- `signal_stop(identity)` permanently closes that exact identity's local gate.
- `await drain_run(identity, timeout=5.0)` joins original coordination operations,
  original factory-created drivers, and retained cleanup under one deadline.
  It returns false for unknown/unsettled locally owned reservations or an empty
  coordinator. It never advances, resumes, applies inputs, or creates a driver.
  Before returning true it also checks the current DB identity and complete Run
  segment history; the terminal UoW repeats that same ownership check.
- `retirement_check(tx, identity)` returns canonical JSON-compatible facts only
  after a successful closed-gate drain and a DB-only exact ownership recheck.
  Failure raises `AdmissionDenied` (`GRAPH_RETIREMENT_UNVERIFIED` or
  `EXECUTION_EPOCH_CONFLICT`).

Returned facts are `{identity, worker_id, stopped_drivers, segments}`. Each
segment records `segment_id`, `operation`, `request_hash`, `position_sha256`,
and `drain_sha256`, in persisted segment order. Hashes cover the original
canonical graph documents actually settled by this coordinator. The UoW check
requires every persisted Run segment to match; historical segments owned by a
different coordinator are rejected. A closed, drained owner with no local work
may return an empty segment set only after the same DB identity check confirms
that the complete persistent segment history is also empty. It reports zero
stopped drivers and does not claim to have stopped a historical execution.

Each operation token retains the actual original caller task until coordination
finishes. Waiting on the token covers the coordination call and business
confirmations, rather than its caller's unrelated later work. Passive
wait-reconciliation drivers are retained too. Completed stopped drivers are
discarded only after their coordination call ends, with compact segment hashes
and a stopped-driver count retained. Incomplete originals survive timeouts and
caller cancellation; cancellation of a task is never accepted as stop evidence.

Validation:

- Final nine real dual-SQLite retirement tests plus three existing graph dispatch
  tests: 12 passed, 21.988 seconds, no skips.
- Existing human wait and input application integration suites: 14 passed,
  73.656 seconds, no skips.
- Strict nonincremental mypy on `runtime/dispatch.py`: passed.
- `git diff --check` for the owned paths: passed.
- Initial suite exposed a test that attempted to decrease execution epoch;
  the existing database monotonic-counter trigger correctly rejected it. The
  test now checks foreign ownership before increasing epoch and never rolls
  back that durable counter.
- The added actual-caller-cancellation test exposed an early return when a new
  drain joined an older short-timeout stop task. A new drain now retries that
  same original driver within its remaining deadline, at most once per driver
  per call; it does not spin on an invalid or failed proof. Both affected writer
  and unknown-operation tests passed before the final combined suite.

The new suite covers stopped boundaries, permanent pre-reservation gating,
reserve-to-factory stop, real pending checkpoint writers with timeout and two
cancelled drain callers, retry of the same retained driver, concurrent two-Run isolation,
foreign historical/newer ownership, stale epoch, actual nested human interrupt
while paused, passive wait reconciliation, and unchanged checkpoint/write counts
after successful drain. A cancelled original operation remains unknown and
unretired even after its actual driver and writers have stopped. Successful
retirement itself leaves Run state, claims, and human intents intact;
only the cancellation service may complete the separate business transaction.

Root integration additionally retains the exact WaitEvidence/AppliedInputs after
graph settlement until their business confirmations succeed. `confirm_retired`
first rechecks this owner's stopped facts, then retries only these original
confirmations. It never advances, resumes, applies inputs, or creates a driver.
The actual checkpoint-saved/business-confirmation-failed input regression passed;
B also verified the consumed-question confirmation window.

Integration boundary: root must use this actual coordinator instance, signal
linked model/tool owners too, and invoke `retirement_check` in both terminal
barriers. There is no restart/epoch-takeover recovery or independent review claim
in this increment. Original unknown drivers remain retained for that separate
recovery path. Historical stopped segment proofs are held as hashes of the
immutable persisted documents, while safely completed driver objects are freed.

## Terminal-Only Extension

The later extension in [failure-status.md](failure-status.md) adds
drain_for_termination/terminal_retirement_check and confirm_for_termination.
Original stopped writers can now support failed/cancelled finalization while their
unknown graph segment remains non-replayable. Strict retirement above is unchanged.
record_terminal_retirement stores the original proof in migration 0026 in the same
transaction as a formal failed/cancelled result. Only that immutable terminal
association releases global graph capacity or the desktop ledger shutdown barrier.
