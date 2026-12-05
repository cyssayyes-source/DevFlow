# Original-Owner Pause Confirmation

Implemented on 2026-12-06 as an internal runtime capability. Public control,
production scheduling and old-owner recovery are still gated.

## Construction And Confirmation

`RunPauseService(scheduler, coordinator=..., models=..., tools=...)` requires the
same execution owners used by the Run. The existing `RunScheduler.set_pause`
persists the manual intent and closes further admission. Then
`await confirm_pause(identity, expected_pause_generation=..., timeout=5.0)` waits
for the current bounded work and checks its complete persisted facts.

Each owner provides passive `wait_quiescent(identity, timeout)` and transaction
`quiescence_check(tx, identity)`. These neither stop a request/process nor close the
owner's permanent execution gate. Timeout or cancellation of the waiting caller
does not cancel owned work. After continue, those same owners remain usable.

Graph proof requires the complete original settled history, stopped drivers and
writers, and no outstanding captured business confirmation. Model proof requires
the exact original attempts and retirement records. Tool proof permits an owned
planned call only when it has no reservation, result or finish fact; a prepared
process environment remains available for its original approval. Started/unknown
calls, unsettled file/process effects, outstanding budget holds and foreign owners
cannot confirm pause. A fresh empty owner cannot certify historical work.

The final transaction rechecks Run identity, claim, worker, execution epoch,
generation, active lifecycle and absence of cancellation/failure. It records the
0027 immutable evidence, `paused`, its timestamp and event together, without
incrementing the generation. Continue or a newer pause defeats the older pending
confirmation. A replay returns the original confirmation version. Answering an
already-entered question while paused does not resume the graph.

Storage failure rolls back confirmation, closes health and signals the actual
owners. The first failed passive wait triggers the fault immediately rather than
waiting for the other waits to time out. HealthGate weakly registers actual
execution owners and broadcasts emergency stop to all of them after closing the
health gate, including other Runs. One failing callback cannot skip later owners;
the failure remains visible. This stop is permanent for those owner objects even
if health is later reconciled. Normal pause never invokes the broadcast.

New pause/continue commands after cancellation or a failure stop intent
are rejected; an already accepted idempotent receipt remains readable.

Queued pause keeps its existing scheduler path, requiring no claim/checkpoint.
Recovery states retain the manual intent but cannot be declared paused by this
same-owner use case. Outstanding captured confirmations remain blocked until their
own receipt reconciliation succeeds; pause does not fabricate those facts.

## Verification

- Eight root/actual streaming SDK cases passed in 66.465 seconds, including the
  two inherited inflight pause/guidance regressions, timeout, cancelled waiter,
  continue/new-generation arbitration, question wait and transaction rollback.
- Actual Windows unreserved process preparation survived pause/continue without
  start or disposal: one case, 3.151 seconds.
- Unknown graph plus cancellation/manual-control arbitration: one case, 2.405
  seconds. Its initial test patched a nonexistent facade method; the corrected
  injection uses the actual `refresh_control` root-node call.
- Execution retirement, graph retirement, failure and architecture: 37 passed
  in 110.290 seconds. Scheduler and SQLite: 29 passed in 11.235 seconds.
- Root strict mypy passed all 61 configured entry files.
- B independent review found delayed fault handling and current-Run-only emergency
  stop. Both were fixed as described above; B's follow-up review reported no
  remaining concrete finding. Eight health/admission checks plus the real SDK
  first-fault case passed together in 9.135 seconds.
- The expanded pause/retirement/cancellation/failure run passed 51 of 52 cases in
  251.506 seconds. One old cancellation race test still tried to accept a new pause
  during cancellation. It now asserts RUN_STOPPING and uses a valid second cancel
  command to change the version and exercise the original second terminal barrier.
- That corrected race and all 11 pause cases passed together in 91.867 seconds.
  Final root strict mypy again passed 61 entry files. B's separate two-Run actual
  OpenAI/DeepSeek SDK consumers passed both directions in 9.047 seconds: shared
  SQLite/health, immediate broadcast, delayed original cleanup, retained fees and
  claims, and old-owner refusal after health recovery. Their source/checkpoint
  callbacks are explicit fixtures rather than the production root graph.

This does not implement active-time accounting, old-epoch takeover, managed
active-Run shutdown, or completion of A6/G3.
