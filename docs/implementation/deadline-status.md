# A6 Same-Owner Deadline Failure

Implemented and verified on 2026-12-06. This is an internal failure use case;
there is no public API, timer loop, new capability, queued-Run policy, or execution
epoch takeover in this increment.

## Entry Points

`RunFailureService.request_deadline_failure(identity)` reads only the immutable
`run_configurations.deadline_at` and the trusted `RunScheduler.clock`. It accepts
an aware server time at or after the deadline. A not-yet-due call raises
`RUN_DEADLINE_NOT_DUE` without saving an intent or closing the execution gates;
a naive clock is rejected. The supplied identity must match the current Run,
worker and graph/state versions under the held data-directory lease.

The first successful intent stores `error_code=RUN_DEADLINE_EXCEEDED`, the original
deadline string and canonical UTC `observed_at` in the existing immutable failure
receipt. It sets the Run's stop reason and enters `recovering` when necessary.
The scope/key remains `failure:<run_id>` / `<run_id>`, so an existing capacity
cause cannot be silently replaced. Exact replay uses the saved origin, even if
the clock subsequently advances or moves backward. The deadline is never reset,
and the failure path never writes `cancel_requested_at`.

`await service.settle_failure(identity, timeout=...)` remains the common failure
settlement entry point. Capacity failure still requires the original coordinator's
observed capacity error. Deadline failure instead rechecks the saved observation
against the immutable deadline; both require the actual original graph, model and
tool owners for retirement. Creating a fresh coordinator does not certify old
work, even under an identical worker/epoch identity.

## Settlement And Faults

Intent persistence success and storage failure both signal the original owners.
Settlement joins those owners, confirms already-captured graph receipts, disposes
unreserved plans, and uses the existing two-barrier terminal transaction. No new
graph advance/resume or model request is required. The raw terminal evidence now
includes the original failure origin; its projection names the actual cause.

The final transaction preserves recorded usage/work, disposes pending inputs and
waits truthfully, creates exactly one formal failed result, emits
`validation_status=not_run`, records any necessary graph terminal retirement, and
releases the exact Workspace claim. Pending questions are withdrawn; submitted
answers and original unconsumed resume intents remain historical facts. Pause
does not block settlement, and its state remains recorded.

An unverified drain retains the claim and moves the Run to `recovery_required`.
A storage failure rolls back the attempted business transition and closes health;
the retained original owners can retry after storage recovers. A later user cancel
invalidates failure settlement at either terminal barrier and uses the cancellation
service's original protocol. No failed result is fabricated in that race.

## Verification

- `python -m unittest tests.integration.test_run_deadline.RunDeadlineTests -v`:
  12 passed in 64.062 s, no skips. Covers UTC-offset equivalence, not-due and naive
  clocks, original timestamp replay, epoch refusal, fresh-owner refusal, intent and
  terminal SQL rollback, claim/input preservation, paused pending/submitted real
  questions, late cancellation, stable checkpoint counts and unique receipts.
- `python -m unittest tests.integration.test_run_deadline.StreamingDeadlineTests -v`:
  1 passed in 12.734 s, no skips. Actual SDK/MockTransport streaming request is in
  flight when the deadline expires; the original transport closes, usage remains
  charged, output is not adopted, and terminal commit waits for actual retirement.
- `python -m unittest tests.integration.test_run_failure -v`: existing 10 failure
  regressions passed in 36.905 s, no skips.
- `python -m mypy --no-incremental backend/src/devflow/runtime/failure.py`:
  passed with no issues.

The paused-question tests consume the same-round `RunPauseService` and migration
0027 to prove an actually confirmed pause. Tests use real business/checkpoint
SQLite stores and the production runtime facade, with offline model HTTP only.
They do not prove old-process retirement, recovery after process loss, remote
provider computation termination, an automatic deadline scheduler, or product API
assembly. Existing `termination.py` required no change.

Independent review reproduced a handoff defect: a late answer or wait
reconciliation could already save RUN_DEADLINE_EXCEEDED, after which the initial
failure-intent path rejected the same stop reason. The path now accepts only the
same deadline reason (or no reason), still rechecks the actual fixed deadline and
trusted time, and rejects cancellation or a different reason. Both real question
cases passed together in 26.062 seconds; neither added an input, model request or
checkpoint write. The original 13 new and 10 existing cases had passed before
this correction; final normal-import nonincremental strict mypy also passed.
