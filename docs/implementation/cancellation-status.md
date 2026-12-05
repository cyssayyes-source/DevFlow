# Owned Run Cancellation

This is an internal same-process, same-worker, same-epoch cancellation use case.
It does not activate public run.control, replace restart reconciliation, or accept
unknown side effects. The original execution objects must remain owned.

## Construction And Commands

`runtime/cancellation.py` provides `RunCancellationService(scheduler, store,
coordinator=actual_coordinator, models=actual_model_gateway,
tools=actual_tool_gateway, projection_policy=trusted_policy)`.
It verifies shared scheduler/store composition. The application must retain this
service and the original execution owners on their existing asyncio loop.

`request_cancel(identity, expected_run_version=..., idempotency_key=...)` saves
the original versioned command receipt and cancellation intent, then closes local
execution gates. Storage failure still signals the original owners and closes
health, without returning accepted intent. Receipt replay precedes stale-version
comparison. Identity and worker conflicts never authorize stopping another owner.

`await settle_cancel(identity, command_id=..., timeout=5.0)` joins an existing
settlement task or creates one, boundedly drains actual graph/model/tool objects,
and disposes original unreserved tool plans. Cancelling the caller cannot cancel
this retained settlement or its underlying cleanup. A retry joins original work.

Before finalization, `coordinator.confirm_for_termination` completes exact captured
WaitEvidence/AppliedInputs business confirmations whose checkpoint/segment already
succeeded. No advance, resume, apply_inputs, new driver, or provider is used.

## Evidence And Atomicity

The business barrier checks the exact owner, full graph/attempt/call retirement,
Workspace claim, model budget holds, process disposal and per-file outcome. Unknown
tool/file/process effects and incomplete execution refuse terminal settlement.
An unknown graph operation can now use original stopped-driver/writer proof via
the terminal-only extension described in [failure-status.md](failure-status.md).
Its unknown status remains retained and cannot authorize replay. Local stop gates remain closed.

Raw evidence is published and registered before creating its projection, as required
by ArtifactStore. This registration is not a terminal receipt. An interrupted attempt
may retain evidence bytes/registration without a formal result; future GC must respect
registered Run ownership. Projection bytes contain only the fixed cancellation summary.

The final transaction repeats the complete basis comparison and atomically writes
input/wait dispositions, one formal assistant result, cancelled status, events, claim
release and a replayable terminal receipt. Recovery-required state transitions through
cancelling according to the frozen event transition rules. No accepted command or
registered artifact alone is permission to release the claim.

Answered/skipped questions and approval decisions remain historical facts. Pending
questions withdraw and applicable approvals invalidate. Unconsumed resume intents,
entry positions and settled flags are preserved. Unconfirmed dispatched input batches
remain explicitly APPLICATION_UNCONFIRMED; never-dispatched batches use RUN_CANCELLED.
Already confirmed/applied input is retained. No fake consumption receipt is generated.

## Verification And Limits

Tests use the actual RunGraph, two SQLite stores, production facade and offline SDK,
plus actual Windows process preparation/disposal. Covered cases include paused and
human-wait boundaries, answered-but-unconsumed questions, in-flight streaming model
retirement with fees and no adoption, unstarted process cancellation/disposal retry,
input confirmation recovery, rollback, two-barrier races and exact receipt replay.
B independently verified both saved-input and consumed-question confirmation windows.

Initial tests exposed projection-source registration order and recovery-required
event transition errors; both were fixed and the affected cases rerun. No paid
requests were issued by this implementation.

Final complete cancellation/architecture run: 16 passed in 69.396 seconds, no skips.
Root strict mypy: 57 configured production entries passed. B's two actual receipt
consumers passed in 15.802 seconds; read-only review found no further concrete issue.

Scheduled-before-first-segment cancellation is accepted only when the exact
closed owner has no active driver/operation and the complete persistent graph
history is empty; no driver is constructed to manufacture evidence. Old-owner/
epoch recovery, unknown side-effect disposition,
deadline finalization, managed-shutdown composition and public control remain
separate work. Existing never-started queued desktop shutdown remains its own verified
path. No validation producer is installed; finished validation status is not_run.

Determinate capacity failure is now a separate internal RunFailureService, sharing
the terminal commit helper without inventing user cancellation. Cancellation can win
at the final failure barrier and use the same exact graph retirement records.
