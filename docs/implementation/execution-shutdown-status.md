# Original Execution Shutdown

## Scope

A58 connects the existing DesktopLifecycle to an explicitly supplied original
AgentExecutionOwner. It does not enable public generation, change capabilities,
rebuild a desktop distribution, or adopt execution from another backend.

The bootstrap still uses its metadata-only lifecycle. Its future active
composition must retain the store/probe/data-directory lease when shutdown is
false or uncertain, including the bootstrap's final cleanup path. This internal
bridge is not evidence that installed active shutdown is already available.

## API And Ownership

`ExecutionShutdown(original_owner)` requires the original event loop and binds
the existing scheduler, database, lease, graph, model, tool, artifact and policy
objects. It registers with the lifecycle gate; RuntimeCapture checks that its
original owner, activity and saver are also present. Registration does not
invent a graph-store binding before a real driver has established one.

`DesktopLifecycle(..., execution=bridge)` rejects a different database, health
gate or lease. Without this argument the existing metadata-only behavior stays
unchanged.

`await bridge.stop(request_id, timeout=5)` accepts one bounded request identity.
It holds desktop maintenance, retains the actual task, and returns false on a
passive timeout without cancelling that task. Repeated calls reuse the original
request, command receipt and cleanup. Success is cached so a completed shutdown
can be queried after the checkpoint store has closed.

`await bridge.finish(request_id)` follows the original pending tasks across
bounded drain attempts. DesktopLifecycle uses it after its single shutdown
request: the client can keep polling status while actual cleanup or terminal
publication is still pending. Once no local work remains, it rechecks once to
avoid racing the completion of a timed-out drain. Unresolved history stays
unsafe; this does not start a process, reissue a model request or retry an
unknown physical effect.

The transaction first persists exact cancellation commands for retained Runs.
Keys are derived from the desktop request plus the full GraphIdentity. Replay
checks the original response shape, identity and version, then verifies the
original request hash through the cancellation service. Never-started queued
Runs use the existing atomic queued cancellation. Started Runs lacking the
original handle receive a stop intent but retain their claims and block close.

All original admission owners then stop. The bridge joins original turns,
supervisors and retained settlement tasks, including completed source errors.
Historical business/idempotency refusals remain available from the original
task without being reclassified as source storage faults. Owned unreserved
planned calls are disposed by the cancellation service before final retirement.
The original cancellation service performs its existing two barriers, saves
the formal result and terminal event, and releases the claim atomically.

Before the final close callback, the bridge requires the complete original
owner drain and checks the entire business database for active Runs, claims,
unretired graph/model execution, planned/started/unknown calls, unresolved
process/file effects, reserved budgets and open active-time intervals. An empty
local registry alone is insufficient.

DesktopLifecycle retains one final close-and-evidence task. Repeated cancellation
of the outer shutdown task joins this original worker. It cannot start another
close callback or record a second shutdown evidence while the first is running.
The caller's final close callback must report actual store flush/close facts;
the bridge itself does not release the data-directory lease.

## Verification

The tests use the actual A53 Windows BackendOwner, business/checkpoint stores,
AgentExecutionOwner and original services. HTTP is offline. The final callback
actually closes the saver only after the original owner drain. It is still an
internal composition fixture, not an installed Electron process.

Permanent cases cover queued and partial startup, requested pause, unowned
started history, delayed SDK close, cancelled passive wait, planned/unreserved
call disposal, delayed terminal publication after the first passive timeout,
intent transaction rollback, corrupt original receipt, repeated cancellation
during final close and evidence threads, historical business conflict, original
capture binding and actual question wait cancellation.

The planned-call test registers a fixed trusted plan and suppresses only the
model proposal verifier in its fixture. It verifies cancellation ordering and
zero physical execution, not a complete model/approval tool chain. The human
case uses an actual one-request planner question, original nested checkpoint,
confirmed pause and original capture; shutdown must withdraw without resuming
the graph or changing checkpoint/write rows.

Candidate results: four planned/publication/rollback/receipt cases passed in
49.219 seconds. Original active-close and requested-pause cases passed in
73.537 seconds. Two final-worker cancellation cases and the business-conflict
case passed in a four-case 23.384-second run. The fourth case incorrectly expected
capture to work before any driver binding existed; production correctly refused
CAPTURE_GRAPH_STORE_MISMATCH, and the test now checks that refusal. Positive
capture is covered at the real human boundary instead.

The first human run reached formal cancellation with unchanged original graph,
but its final test query wrongly assumed question_resume_intents had a run_id
column. That 83.822-second test failure is retained; the query now uses the exact
question_id. An earlier requested-pause test tried to schedule an already paused
queued Run and was correctly refused; it now pauses immediately after start.
Initial strict errors were task-set inference only and were fixed with explicit
task result typing.

Final combined command:

```powershell
.venv/Scripts/python.exe -m unittest tests.integration.test_execution_shutdown tests.runtime.test_desktop_runtime tests.api.test_desktop -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/execution_shutdown.py backend/src/devflow/runtime/desktop_runtime.py backend/src/devflow/runtime/capture.py
```

All 28 tests passed in 176.072 seconds without skips: 15 new shutdown consumers,
five existing desktop-runtime cases and eight desktop-protocol cases. This final
run includes the real question, confirmed pause, original capture and unchanged
checkpoint/write rows. Strict mypy passed all three production modules with
normal imports. B's narrow review confirmed the historical-conflict correction;
no paid requests, public capability changes or distribution rebuild were used.

## Review Findings

Independent reviews identified four candidate defects, all addressed with
permanent tests: requiring full retirement before planned-call disposition;
returning after the first passive timeout with no automatic status completion;
losing the final close/evidence worker on outer task cancellation; and treating
a completed business conflict as a storage failure. Actual source failures still
close shared health and keep stores/claims when safety cannot be established.

This round does not complete A6/A7 or G2-G4. Native dialog/public creation and
control, active bootstrap ownership, machine validation applicability, executed
old-owner recovery, stale-source continuation, restore/upgrade and telemetry
composition retain their separate implementation and acceptance gates.
