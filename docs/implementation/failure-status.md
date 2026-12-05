# Determinate Failure And Terminal Graph Retirement

Implemented on 2026-12-06. This is an internal same-owner capability. Public Run
control, production scheduling, cross-process takeover and validation remain gated.

## Construction And Cause

`RunFailureService(scheduler, store, coordinator=..., models=..., tools=...,
projection_policy=...)` requires the original shared execution objects.
`request_failure(identity)` accepts only CONTEXT_LIMIT_EXCEEDED captured by that
coordinator from its original graph operation and bound to its unknown segment.
It does not accept an external error-code string or infer failure from a message.
It durably sets stop_reason and an idempotent intent, then stops local owners.
Storage failure still closes those gates and health. cancel_requested_at is untouched.

`await settle_failure(identity, timeout=5.0)` drains the original objects,
confirms previously captured settled receipts, disposes original unreserved calls,
and checks the complete model/tool/file/process/budget/claim evidence. The final
failed result, input/wait disposition, events, graph retirement, claim release and
terminal receipt commit atomically. Receipt replay does not create new execution.
Shared barrier/result code is in runtime/termination.py; cancellation retains its
own intent, result and precedence. A cancellation committed before the final failure
barrier prevents failed and can subsequently complete cancelled.

## Unknown Graph Segments

GraphCoordinator.drain_for_termination and terminal_retirement_check prove actual
original drivers and writers stopped even when no successful graph position exists.
Strict drain_run/retirement_check still reject unknown. When the complete history
is settled, terminal drain also independently verifies the strict proof, preserving
existing callers including a genuinely empty first-dispatch history.

confirm_for_termination confirms only captured receipts from settled operations.
A saved input whose graph operation never returned a verifiable receipt remains
APPLICATION_UNCONFIRMED; no additional apply_inputs/resume/advance is performed.
Factory construction errors cannot claim never-dispatched evidence. A stop observed
after reservation but before factory invocation can provide that narrower proof.

Migration 0026 appends immutable graph_terminal_retirements referencing original
segment/epoch/worker/request, registered raw terminal evidence and formal failed or
cancelled result. It preserves unknown and forbids turning a retired segment into
settled replay data. SQL constraints reject missing/foreign/non-stopped proof. The
global capacity and desktop shutdown ledger checks exclude only these exact terminal
records. Other unknown/reserved segments still occupy capacity and block shutdown.

This does not authorize terminating unknown tool/file/process effects or replacing
old-owner proof with an empty new coordinator. Deadline, budget, arbitrary model
errors and user-attested uncertainty are not accepted by this first failure service.
Finished validation remains not_run.

## Verification

- Seven real dual-SQLite graph terminal tests passed, including node error, actual
  capacity refusal, cancelled caller, retained writer timeout/retry, factory gap,
  factory failure and foreign/stale owner refusal.
- Expanded graph/failure/cancellation/SDK/lifecycle run: 37 of 39 passed; two existing
  empty-history strict-retirement consumers exposed the compatibility issue described
  above. Both were fixed without changing B assertions; the two consumers plus seven
  terminal graph cases passed together in 13.721 seconds.
- Eight failure cases, 23 SQLite cases and two architecture checks passed together
  in 30.727 seconds. Two additional persistent regressions passed in 5.852 seconds:
  late cancellation after evidence registration and saved input without a returned
  graph receipt. Forward migration from 25 retains prior unknown history unchanged.
- Root strict mypy: 60 configured production entries passed.
- Independent review reproduced a storage fault in the uncertain-stop compensation
  transaction bypassing HealthGate. The nested fault handler and real-SQL regression
  now close health, retain the claim and permit only verified cleanup retry. Review
  recheck passed; no remaining concrete finding was reported.

Initial test failures also included an incorrect expected exception type for SQLite
immutability triggers and an incorrect architecture test module name. Assertions and
command were corrected; production constraints were retained. No live requests were
made. These results are not an A6/G3 or active-desktop-shutdown completion claim.
