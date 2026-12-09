# A113 Active Compaction Continuation

2026-12-09. Based on main `80d4211`, in the existing A112 worktree reused as
`codex/a113-compaction-continuation`. A112 was already integrated as `09c35d1`;
it is not cherry-picked again. No new worktree was created.

## Boundary

`ActiveCompactionContinuation(coordinator, runtime).load_compaction_continuation(identity, request)`
implements only B154's state12 continuation route. It selects exactly one
already registered original-input fallback or successor. Missing/conflicting
decisions refuse; errors do not imply fallback. A registered successor is
selected before preparation/adoption, matching the actual graph topology.

`GraphCoordinator.at_compaction_continuation` requires the explicit
`devflow-run-graph-compaction-fallback-v1`/state12 and the original active
driver. B's live `verify_compaction_continuation` runs before and after the
retained synchronous worker. The worker checks the original reserved
compaction_ready segment, complete request/position, current source/control,
and absence of an already prepared ordinary task.

The independent `FallbackContextVerifier` revalidates existing immutable
selection/material receipts, original formal source bytes and metadata,
summary attempt/result/retirement, ordinary context and capacity. Candidate
rejection is reproduced by the exact original bounded parser; damaged source
bytes or receipt corruption are storage faults. Non-useful replacement is
reconstructed and remeasured using the same Provider object, then compared to
the original ready/evaluation artifacts and receipts. No publication, new
selection, receipt, logical step, attempt, refund or send occurs here.

Existing material, ready-evidence and measurement routines gained narrow
deterministic helpers shared with this verifier. Their stopped registration
paths retain all prior eligibility checks. Active verification never calls
selection._scope, prepare_material, ready._current or replacement._current.
The existing SuccessorContextVerifier validates the successor branch.

## Verification

Eight new actual state12 graph/tracked-saver/SQLite consumers passed, using one
offline ChatOpenAI summary request per fixture. They cover no-write route
reentry, rejected candidate evidence, missing decision, pause during read,
corrupt decision receipt, corrupt material receipt during read, cancelled
dispatch with retained worker, and a registered successor before adoption.
The fixtures retain SQL Run/source setup and an explicit 30-second summary
attempt timeout, consistent with A108. This is not a latency repair.

- Positive no-write route/reentry: 1 passed in 48.686s.
- Initial six-case batch: five passed; cancellation test used a nonexistent
  coordinator.drain API (242.093s). Production verification did not fail.
- Revised cancellation plus material corruption: material corruption passed;
  cancellation incorrectly expected a cancelled dispatch to become quiescent
  (131.115s). The original graph correctly retained its unknown segment.
- Final cancellation case: 1 passed in 49.553s. The original worker/read remain
  retained while blocked; termination-only drain succeeds after release,
  strict drain stays false, and the original segment remains unknown.
- Eleven existing material, stopped-boundary, candidate-rejection and
  architecture checks passed in 94.118s, without skips.
- Strict nonincremental mypy passed all seven changed production modules.

The first implementation attempted to reuse stopped registration from the
active route and failed COMPACTION_UNSETTLED_HISTORY in 49.124s. That reuse was
removed; the stopped gate was not weakened. Independent narrow static review
also identified a stored material request_hash race being misclassified as
IdempotencyConflict. The verifier now converts that fixed original-receipt
conflict to StorageError; the permanent actual SQLite regression passed.
The final narrow static review found no remaining definite blocker.

Commands used this reused worktree's `.venv/Scripts/python.exe` and
`sys.path[:0]=['backend/src','.']`. The main `.venv` was externally emptied
during the round, so two initial commands failed before execution; no shared
environment was recreated. Focused tests are in
`tests.runtime.test_compaction_continuation`; existing checks use
`tests.runtime.test_compaction_preparation`, the rejection replay in
`tests.runtime.test_compaction_fallback`, and `tests.integration.test_architecture`.
All command sessions and fixture resources have ended.

## Remaining Work

This does not implement state12 fallback preparation/counting, model dispatch,
retry, successor adoption/send, role-result adoption, RunDriver or production
Owner/profile/CLI/desktop activation. Only COMPACTION_GRAPHS gains state12;
SUCCESSOR_GRAPHS and state11 execution gates stay unchanged. Final failed
summary classification still requires the separate evidence described in
`a112-failure-evidence.md`. An unavailable/stale/retry_wait/unknown result never
qualifies here. No old Run/checkpoint is migrated, and A6/B6 remain incomplete.

No paid call, real credential, migration, dependency, public schema/capability,
distribution replacement or push. Concurrent A2 catalog/desktop work and main
model/telemetry dirty files were not edited or staged.
