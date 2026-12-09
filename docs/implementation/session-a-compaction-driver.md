# A110: Retained Compaction Driver

Status: implemented and verified in `codex/a110-compaction-driver`, based on
`a1f5ea9`. This increment connects original state11 compaction publications to
the retained RunDriver. It does not enable a production profile or automatic
source-selection policy.

## Original Execution

`CompactionRunBoundary(coordinator, runtime)` retains the same services as the
driver. At `compaction_ready`, it registers the original validated exchange,
measures replacement using the original Provider, and registers a successor
only for a useful result. At the original `successor_adoption_gate`, it commits
conditional adoption before the graph can enter its active adoption check.
Preparation, logical-step counting, send and retry remain in their existing
graph operations and original Gateway transactions.

RunDriver requires this explicit binding for exactly
`devflow-run-graph-compaction-adopted-v1` / state11. Other graph versions cannot
receive the binding. State11 retry polling uses the existing original retry
decision service. Pause, cancellation, storage faults and terminal settlement
retain their existing priority over a new compaction publication or advance.

The original `compaction_limit` and `successor_limit` gates now use the existing
loop-failure service. The compactor limit is read through the original retained
compaction reader; the successor limit uses the existing B loop reader. Both
require the original logical receipt, exact root/task/checkpoint, latest
settled segment and original drain proof. Only state11 receives these extra
gates. A limit never invents a step, refunds a summary, or creates an adoption.

Non-useful replacement and final unavailable summary explicitly refuse at the
original stopped position. This is not the original-input fallback required by
design11 section6.5. That requires a separate durable decision and an explicit
new graph version; see B144 `session-b-compaction-fallback.md`.

## Verification Record

Three new `tests.runtime.test_compaction_loop_failure` cases passed in56.209s,
without skips. They cover the actual state11 compactor limit, cancellation of a
passive settlement waiter while the original owner and claim remain retained,
unique terminal settlement/replay, corrupt original receipt shared fault, and
state10 rejection. Three existing loop-failure compatibility cases passed
in96.256s: original position/reader required, missing logical receipt shared
fault, and cancellation priority over the original limit intent.

All three new actual pump cases passed in targeted runs. The successor-limit
case passed during the two-case391.754s run; the no-benefit case passed during
the two-case132.439s run. Final positive pause/continue, retained publication
under passive waiter cancellation, original successor send and cancellation
passed together with the existing logical-limit pause consumer in88.320s.
The positive case preserves one original pump and watcher, registers exactly
one ready/successor/adoption, sends one summary and one planner request,
closes both Providers once, produces one cancelled/not_run terminal event and
releases the original claim. The limit case has no successor send/adoption;
the no-benefit case retains ready and the original claim without repeating the
summary or advancing the checkpoint.

Four architecture cases passed in1.771s. Final strict nonincremental mypy
passed all four changed production modules. `git diff --check` passed.
The independent narrow static review found no definite blocker; scope and
source hashes are recorded in `a110-review-result.md`.

The pump tests start the original graph from an empty history, configure its
original activity ledger before execution, and use the actual original
RunDriver and watcher. Selection and offline response content are explicit
test setup at the original role boundary; the pump owns all graph advances.
Run creation remains the established SQL fixture. A test-only
`configure_from_run` callback checks the persisted four-role settings because
no state11 production FrozenRunProfile has been published.

Initial failed runs are retained:

- Three constructor failures in88.526s: the reused fixture's RunService lacked
  the original health binding. The fixture now constructs it with that binding.
- Three activity-enrollment failures in92.515s: the first fixture attempted to
  enroll after graph history existed. It now starts the original pump before
  any graph execution; production enrollment checks were not relaxed.
- One180s wait timed out in183.672s. A diagnostic repeat failed in30.154s at the
  fixed fixture retry clock with `MODEL_CONNECTION_ERROR`: the offline response
  setup had omitted `summary_text`. The fixture now reuses the original summary
  response setup without manually advancing the graph. No production timeout,
  retry or admission policy was changed.
- The following two-case run took391.754s: the original successor limit passed;
  the positive case failed after its test callback used pause generation1
  after continue had already advanced it to2. A diagnostic positive repeat
  in119.285s showed the coordinator had correctly settled the next checkpoint
  while that failing callback prevented the pump from receiving its return.
  The callback now uses generation2 and checks the resulting generation3.
  Polling also checks the pump phase before querying durable pause state.
- The132.439s run reached the complete positive cancellation path but its final
  assertion incorrectly expected a stop reason; ordinary cancellation keeps
  `stop_reason=None`. The following124.192s repeat exposed only an incorrect
  `runs.validation_status` test lookup; validation is read from the original
  terminal event. Both assertions are corrected in the final88.320s run.

Commands used the shared `.venv/Scripts/python.exe` from this isolated checkout
with `sys.path[:0]=["backend/src", "."]`. The new suites are
`tests.runtime.test_compaction_run_driver` and
`tests.runtime.test_compaction_loop_failure`. Existing compatibility came from
`tests.runtime.test_loop_failure.LoopFailureTests` and
`tests.runtime.test_loop_run_driver.LoopRunDriverTests`.
The strict invocation was `python -m mypy --strict --no-incremental
--follow-imports=normal` with compaction_driver, run_driver, dispatch and
failure. No unrelated Provider matrix was repeated. No public activation,
real credential access, paid requests, dependency changes, historical
checkpoint migration or distribution replacement is claimed.

## Remaining Integration

The original Owner, profile selection and normal CLI/bootstrap still need an
explicit compaction composition. Automatic selection and suppression of a
new summary over unchanged failed/non-useful sources remain unimplemented.
Original-input fallback, production shutdown/capture and installed desktop
acceptance remain separate gates. This round does not close A6/B6 or the full
A responsibility plan. A2 owns the concurrent tools/index/validation/telemetry
product integration; its files and all other writers' changes are preserved.
