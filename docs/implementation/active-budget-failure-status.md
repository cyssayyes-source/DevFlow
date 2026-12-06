# Active Budget Failure And Supervision

Internal runtime increment on top of f5e078f's original monotonic owner. No HTTP,
renderer capability, model request, or bootstrap graph scheduling is enabled.

## Cause And Terminal Commit

`RunFailureService.request_active_failure(identity)` checkpoints the exact bound
RunActivityService in the intent transaction. The method accepts no elapsed time
or caller proof. It requires a persisted interval and measured cumulative time at
least the Run's fixed limit, and records the original interval/owner/high-water,
total/limit, ledger version and observation timestamp in the failure receipt.
Before due, the attempted tick and events roll back and actual owners stay open.

The committed cause is rechecked against immutable interval identity and its
monotonic durable history; subsequent cleanup may increase time but cannot replace
the first observation. Cause/terminal receipt replay needs no new clock reading.
Lost original timer ownership refuses new measurement. Cancel intent retains
priority. Storage failure closes the actual execution gates and preserves claim.

`settle_failure` uses the existing actual coordinator/model/tool drain and two
business barriers. Cleanup tail is measured before closing the interval. Failed
terminal publication can be retried with that closed total and original cause;
it never runs a graph to empty a wait, alters an unknown segment or declares a
machine validation passed. The terminal result retains validation=not_run.

## Retained Background Owner

```python
supervisor = RunSupervisor(activity, failure, identity,
    flush_interval=0.25, drain_timeout=5.0)
supervisor.start()
await supervisor.wait()
```

Composition supplies the exact same activity and execution objects, configures
managed time before execution, and retains the supervisor. Only one watcher may
bind a Run identity; at most 64 watchers attach to an activity owner. No task is
started by construction. `start` requires a running event loop. New reservations
and verified idle transitions wake the original loop, including tool callbacks
from executor threads. Actual transaction serialization remains unchanged.

The owned task checkpoints periodically (0.01..1 second), shortens its wait for
remaining active time/fixed deadline, and records a due cause through the trusted
failure method. Fixed deadlines remain active during verified paused/human idle.
Settlement uses a separately retained task, so waiting for SDK/process cleanup
does not block periodic elapsed-time persistence. A drain timeout preserves the
original objects and retries their settlement; it never replays execution.

Cancelling `wait()` cancels only that passive wait. Unexpected timer/identity
errors stop this Run's originals and remain visible through `wait`; storage faults
use the existing shared HealthGate broadcast. No failure path releases a claim
without terminal evidence. There is no time approximation from a new clock or UTC
after process death.

`stop_and_drain(timeout=...)` is explicit teardown of this local supervisory
capability. It signals the originals and passively joins their existing cleanup.
Timeout/caller cancellation retains the task and permits retry. Its boolean is
local drain information, not a terminal receipt or recovery permission. It does
not close the ledger as paused or release claim. The application must still retain
the original owners and perform a verified terminal or recovery disposition.

## Evidence

The first seven-case failure run had six passes and one test invocation error:
the cancellation test omitted the existing required command_id. The corrected
case passed and the combined suite then passed all 13 tests in 50.085 seconds.
These use actual RunGraph, two SQLite stores, facade services and offline SDK
streams. Checks include exact due/no early stop, immutable cause and clock-free
replay, pause idle, missing original clock, intent/terminal SQL rollback, cancel
priority, background flush without graph progress, duplicate watcher, cancelled
passive waits, storage fault, paused deadline, and automatic in-flight exhaustion
with delayed original close and continuing cleanup-time accounting.

B independently reviewed the cause and exercised a real root/dual-store case:
limit-1ns refusal, 600s original cause, 608s terminal accounting, clock-free replay,
tampered binding rejection, unique formal result and zero model I/O passed.
The additional pre-dispatch watcher and cancelled teardown waiter tests passed
in 12.663 seconds. All 25 existing failure/deadline regressions passed in 123.193
seconds; root nonincremental strict mypy passed all 70 configured entries.
B's final lifecycle review reproduced a P1 in explicit teardown: an owner drain
storage exception was reduced to False while shared health stayed healthy after
the supervisory loop stopped. Teardown now observes FIRST_EXCEPTION, broadcasts
the first storage fault before reclaiming passive waits, and retains actual
execution/cleanup ownership. The actual root/delayed SDK/second coordinator/SQL
failure regression passed in 9.458 seconds and B independently passed it in
12.432 seconds. All nine supervisor tests passed in 46.164 seconds after this
fix; normal-import nonincremental strict passed the three production modules.
B's narrow follow-up review found no remaining concrete defect. B's independent
normal teardown cancellation/timeout consumer also passed in 8.766 seconds.
B's two actual SDK/root exhaustion consumers passed in 18.066 seconds, including
delayed close, cancelled passive settlement, six seconds of cleanup accounting,
conservative charges once, unique failed result and clock-free receipt replay.

Production graph scheduling, public control, desktop active shutdown, existing
checkpoint epoch migration and old-process execution retirement remain separate
integration work. This internal actual supervisor is not their acceptance claim.
