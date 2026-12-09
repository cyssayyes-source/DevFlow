# A6 Next Increment: Owned Run Cancellation

Status: read-only implementation proposal, 2026-12-06. No runtime change, public
capability activation, or recovery acceptance is implied by this document. Line
references describe the current shared worktree and can move during A integration.

## Smallest Coherent Scope

Implement safe cancellation for a Run whose actual execution objects have remained
owned by the current process, worker and execution epoch. Include paused Runs,
human waits, received inputs, and bounded in-flight model/tool work whose existing
result and graph-segment protocols finish with verifiable facts. Retain the current
never-started queued cancellation path. Do not require another graph step, resume,
input application, successful plan, or model-generated report to cancel.

Initially reject terminal settlement if a graph segment remains reserved/unknown,
any model lacks local retirement, a tool/file effect remains started/unknown, or
process stopping/disposal cannot be verified. A later recovery increment may safely
terminate explicitly accepted unknown effects once their execution is proven
stopped; this first increment must not infer that disposition.

The required distinction is between durable stop intent, local execution retirement,
replayable results, and permission to release the Workspace claim. None substitutes
for another. Design owners: [02:128](../design/02-runtime-state.md#termination-barrier),
[07:18](../design/07-reliability-lifecycle.md), and
[08:130](../design/08-human-in-the-loop.md#input-protocol).

## Existing Facts And Missing Connections

| Concern | Existing production fact/API | Required connection |
| --- | --- | --- |
| Restart | `DesktopLifecycle.reconcile`, `runtime/desktop_runtime.py:46`, preserves control/epoch and moves started Runs to `recovery_required`; it does not prove old execution stopped. | Keep this refusal until a separate old-owner verifier exists. |
| Intent | `_cancel_intents`, `desktop_runtime.py:98`, completes only genuinely never-started queued Runs; other Runs become `cancelling`. | Add per-Run version/idempotency acceptance and reuse it for managed shutdown. |
| Storage fault | `_shutdown`, `desktop_runtime.py:142`, attempts memory stop even if intent persistence fails. | Preserve this ordering of obligations: failure to save cannot prevent stop, and cannot produce a durable acceptance response. |
| Graph reservation | `RunScheduler.reserve:134`, `settle:179`, `mark_unknown:208`, `completed:232`. Settlement compares actual identity/position/drain, current worker/epoch, stopped driver/writers and zero pending/failing writes. | Retain actual in-flight drivers and cleanup tasks per Run; block new segments after stop. `settle` already permits cleanup after cancel without normal admission. |
| Graph ownership | `GraphCoordinator._execute`, `runtime/dispatch.py:130`, keeps its driver only in a local variable. Failure drains then records `GRAPH_OPERATION_UNVERIFIED`; `drain_cleanup:70` is global and has no deadline. | Add a registry covering factory creation, active execution and retained cleanup, including passive wait inspection. Cancellation must drain these original objects. |
| Graph stop | `DurableGraphAdapter.stop_and_drain`, `agent/graph_adapter.py:476`, permanently stops new active operations and waits the real internal task; it does not cancel that task. `GraphPort`/`DrainEvidence`: `runtime/ports/graph.py:106/124`. | Signal model/tool stop first, then passively join the original graph task/writers. Cancelling `ainvoke` or inspecting a new empty adapter is not proof. |
| Models | `ModelGateway.request_once`, `runtime/models.py:309`, creates a local cancel event; `_execute:441` joins request/provider close; `_settle:554` records retirement and fees without late adoption. `drain:133` joins global tasks and checks this worker's unretired attempts. | Retain cancel events and owned/late-cleanup tasks by exact Run/epoch. Add bounded per-Run signal/join. A completed status without retirement is insufficient. |
| Tools | `ReadOnlyToolGateway.execute`, `runtime/tools.py:311`, owns actual tasks and stop events; `stop_all:353` signals all calls; `drain:357` is global/unbounded. `_finish:681` retains real results when adoption is disallowed. | Add exact per-Run ownership and bounded joins; do not use global stop for ordinary single-Run cancellation. Retain unfinished tasks after timeout. |
| Process startup | `ProcessJournal.verify_reservation`, `runtime/processes.py:283`, checks actual local control, committed reservation/spec and current stop facts. `execute:319` stops/collects/disposes and `finish:371` persists results. | Preserve this pre-PID arbitration. Missing PID or `stop_reservation` returning no observation is not proof of no start. |
| Process proof | `ExecutionBackend`, `runtime/ports/execution.py:97`, supplies `stop_reservation/stop/collect/dispose`; `ProcessIdentity:56` includes creation time and job; `ProcessObservation:70` includes tree/writer facts. `0019_process_ledger.sql:319/329` enforces bound result/disposal. | Final settlement requires exact committed facts, not `backend.close()` returning, a PID alone, or root-process exit. |
| Planned patch | `retire_patch_plan`, `runtime/patches.py:68`, joins a genuine cancelled/denied not-started result into the existing file journal. | Cancel unreserved plans through trusted original-call disposition. Preserve applied/partial files; never invent an input invalidation or rollback. |
| Waits | `HumanWaitService.reconcile_control:383`, `confirm_wait:394`, `_release:487`, in `runtime/human.py`. `settled=1` means verified original consumption/unentered receipt. | Invalidate/withdraw truthfully, confirm already-saved facts if available, and record terminal abandonment separately from consumption. No extra resume is needed to cancel. |
| Inputs | `InputService.confirm_application`, `runtime/inputs.py:248`, can confirm the exact already-saved batch while nonterminal/cancelling; it rejects terminal/abandoned batches and mismatched epoch/range/position. | Complete provable confirmations before terminal commit; otherwise preserve `application_unconfirmed`. Do not advance the graph just to clear received inputs. |
| Final result | `RunFinalizer.complete`, `runtime/finalization.py:110`, performs receipt lookup, first barrier, external evidence/projection, second identical barrier, then atomic result/status/events/claim release. | Reuse this transaction pattern in a separate cancellation use case. `_barrier:46` is successful-plan admission and deliberately rejects cancel/pause/pending input. |

`bootstrap.py:171-180` currently supplies an observation-only `stop_local` that
closes supervisor/saver and returns all drain booleans true. Its comment explicitly
states that no execution driver is installed. It must not become the active-Run
proof merely by installing an AgentRuntime facade. `AgentRuntimeService` provides
business node ports, not ownership of all actual scheduling and cleanup tasks.

## Proposed Internal API

Names below are implementation suggestions, not a new wire contract:

```python
RunCancellationService(
    scheduler, store,
    coordinator=actual_coordinator,
    models=actual_model_gateway,
    tools=actual_tool_gateway,
    human=actual_human_service,
    inputs=actual_input_service,
    projection_policy=trusted_policy,
)

service.request_cancel(
    run_id,
    expected_run_version=version,
    idempotency_key=key,
)  # durable command receipt, not stopped evidence

await service.settle_cancel(
    identity,
    cancellation_command_id=command_id,
    timeout=timeout,
)  # cancelled receipt, or a bounded explicit recovery/storage failure
```

Construction must verify that these are the same scheduler/database and real
instances used by execution. The coordinator owns actual graph drivers; gateways
own their original cancellation events and runner/cleanup tasks. Keep this inside
existing services instead of adding another scheduler or business execution table.

Register ownership before handing work to a task/thread/provider/backend, and keep
it through cleanup completion. A stop gate and registry update must serialize
locally with new operation registration, including the reserve-to-driver and
reserve-to-physical-start windows. Persisted cancellation still arbitrates new
reservations transactionally. An existing reservation always remains in the captured
set even when its physical task has not started. A new service with empty registries
cannot attest to an older service's work or an earlier process epoch.

Prefer narrow `signal_stop(identity)` and bounded `drain_run(identity, deadline)`
methods on the existing coordinator/gateways. Their internal result must reference
the actual captured operations, original segment/attempt/call IDs and concrete
drain/retirement facts. Do not accept caller-provided `True` flags or a serialized
claim of ownership as the authority. Keep existing global emergency stop for a
storage fault or application-wide shutdown.

## Ordered Implementation

1. **Accept the intent.** Look up the original command receipt before checking its
   now-stale expected version. Otherwise compare current version and terminal state,
   persist `cancel_requested_at`, `cancelling`, event and receipt atomically. Block
   all subsequent model/tool/graph reservations through existing admission. A
   terminal Run remains unchanged. A DB failure closes health and triggers owned
   memory stop, but returns storage unavailable rather than accepted cancellation.
2. **Stop the owned work.** Close this Run's local start gate, signal its actual
   model/tool events, and wait its original graph driver plus all runner/cleanup
   tasks under one overall deadline. Preserve handles/tasks after timeout. A
   passive graph drain cannot itself stop a hung provider or process. Never cancel
   only the coordinator coroutine and treat its return as safe completion.
3. **Complete existing facts.** Let already-started Gateway work record output,
   journal, usage and retirement without adoption/retry. Settle the original graph
   segment using its real position/drain. Confirm already-saved input applications
   and wait consumption through current APIs while the Run is still nonterminal.
   A failed operation that leaves a segment unknown stays blocked in this increment;
   do not manufacture a successful position to satisfy `RunScheduler.settle`.
4. **Dispose never-started plans.** Add a narrow Gateway helper that loads the
   immutable original call, rechecks exact identity, `planned`, null reservation
   and absence from captured active work, and persists a genuine not-started
   cancellation result/evidence without prepare/execute/adapter dispatch. Reuse
   `retire_patch_plan`; use `ProcessJournal.release_unstarted:390` for owned prepared
   workspace cleanup. Its cleanup failure blocks a safe disposition. Existing
   denied/cancelled/succeeded/failed results remain immutable and replay is forbidden.
5. **Capture the final basis.** Under the lease, snapshot exact worker/epoch/claim,
   Run version, ledger rows and owner cutoff. Require all graph segments settled,
   every attempt's matching retirement, no active/unknown tool/file row, verified
   bound process result/disposal, and no live captured owner task. Check any budget
   holds against those ledgers; do not simply zero them. Pause and pending input do
   not reject this barrier. The stop gate remains closed through commit.
6. **Prepare evidence outside the transaction.** Publish a bounded safe cancellation
   summary and raw terminal evidence containing original operations, positions,
   drains, retirements, physical outcomes, partial changes, input/wait dispositions
   and projection policy. Use the trusted projection policy. Cancellation does not
   require the successful reporter candidate or imply machine validation passed.
7. **Commit terminal state once.** Repeat the complete basis check, compare the exact
   version/epoch/claim/evidence snapshot, register the artifacts, dispose remaining
   input/wait state truthfully, create the formal final assistant `run_result`, set
   `cancelled` and immutable result pointer, append status/finished/input/wait events,
   delete exactly this Workspace claim, and store the terminal receipt in one UoW.
   Idempotent retry returns that receipt without another result or physical action.
8. **Retain uncertainty.** Timeout or missing evidence preserves the cancellation
   intent and claim; record a precise `recovery_required` reason when storage is
   writable. Retrying joins the same owned work and rereads the same original
   results. It does not launch another graph segment, attempt or tool call.

Managed shutdown can then request cancellation for each active Run using its fixed
shutdown intent, await these same services, and invoke lifecycle flush/close only
after terminal settlement. `DesktopLifecycle._record_shutdown:158` already rejects
unsettled execution and any active Run; keep that check. Do not use global saver or
backend close to cancel one Run while another workspace is executing.

## Truthful Input And Wait Cleanup

Preserve `applied` inputs and confirmed batch receipts. Remaining received entries
become `not_applied` with a bounded reason. A prepared batch whose actual writers
have stopped but whose application cannot be proven becomes `abandoned` with
`application_unconfirmed` evidence; this is not proof the graph never observed it.
Late confirmations must keep the existing terminal/abandoned refusal and cannot
advance watermarks. Answered/skipped question content and approval decisions remain
historical facts, even when their input was not applied or their tool never ran.

Invalidate preparing/pending/approved approvals and withdraw only unanswered
questions. Clear blocking IDs only in the terminal transaction and record why the
Run will never consume the remaining wait. Preserve original entry/interrupt,
intent ID/value and dispatch evidence. Do not call `_release` or write `settled=1`
without the existing graph consumption/unentered proof.

Schema detail: `human_resume_intents` (`0012_human_wait.sql:76`) and
`question_resume_intents` (`0013_human_inputs.sql:75`) currently allow only
pending/dispatched/settled, although design08:144 permits terminal supersession.
The minimum can preserve the historical status and record an explicit terminal
abandonment list in the registered terminal evidence referenced by the receipt;
all future live-wait selection must exclude terminal Runs. If the implementation
needs a queryable `superseded` state, add a narrow migration with immutable
disposition reason/evidence and preserve the original dispatch fields. Neither
option permits relabelling a dispatched-but-unverified intent as consumed.

## Explicit Recovery Limits

- Existing stopped evidence is current-process evidence. A new epoch, an expired
  lease, an empty registry, startup success, the owner pipe closing, or a backend
  root exit cannot certify old child/remote execution or checkpoint writers.
- First implementation leaves unknown tool/process/file effects blocked. Design07:38
  allows a later terminal-only disposition with proven stopped execution and
  explicit acceptance of uncertainty. This does not allow graph replay or success.
- `ProcessIdentity` verification must include creation time/job/reservation; missing
  process output cannot be reconstructed from a user explanation. A disconnected
  remote operation needs remote stop proof and cannot use local provider close.
- `0013_human_inputs.sql:186` forbids changing `input_applications.execution_epoch`.
  Future prepared-batch takeover needs an explicit migration/protocol matching
  design08:122, with old writers stopped and old-epoch confirmations handled first.
- Continuing after restart additionally needs exact checkpoint/wait/result lineage
  and compatible graph/state versions. Safe cancellation need not load an old graph
  only once old execution/writers are independently proven stopped; that verifier
  is not supplied by today's startup reconcile.
- Budget/deadline failure can share the stop/evidence machinery later, but must use
  its actual `stop_reason` and failed outcome, not invent user cancellation.
- Frozen recovery request judgments are `not_started/completed/stopped/unknown` in
  `contracts/schemas/api.schema.json:84`; the older wording in design07:34 is not
  the wire enum. Neither recovery nor `run.control` should be exposed until their
  actual server composition is tested. `cancelRun` is defined at
  `contracts/openapi.v2.json:710` with version/idempotency, 202 intent and 200 existing
  terminal responses.

## Focused Acceptance Tests

1. Real dual-SQLite graph plus current services: cancel at a stopped boundary,
   paused approval, unanswered question, and answered-but-unconsumed question. No
   advance/resume/apply occurs; decisions and input receipts remain truthful; one
   formal cancelled result and one claim release commit atomically.
2. Cancel versus graph/model/tool reservation on both sides of commit, including
   pre-PID process start. Cancel-first produces no new reservation/HTTP/process;
   reservation-first is captured and verified before terminal release.
3. Real SDK streaming MockTransport: signal the actual model event during a response,
   join request and provider cleanup, preserve usage/conservative fees, no adoption
   or retry. A provider that ignores cancel or fails close retains claim and exact
   attempt. No paid/live request is required.
4. Real Windows process tree: exact identity/reservation, stop during pre-start and
   running windows, collected stdout/stderr, drained writers and workspace disposal.
   Missing identity, mismatched creation time, unknown collect or failed disposal
   must fail closed. A partial patch preserves applied files and journal evidence.
5. Kill/inject failure after input checkpoint save but before business confirmation:
   current-epoch recovery confirms the same batch before terminal commit. For
   missing proof after writers stop, retain `application_unconfirmed`; late callback
   after abandonment/terminal cannot change watermarks.
6. SQL/artifact/checkpoint failures during intent, evidence publication and terminal
   transaction: owned stop still signals; no false durable acceptance or partial
   message/status/event/claim release. Retry returns the original receipts and
   does not repeat a physical operation.
7. Graph operation failure/cleanup timeout and unknown tool result preserve claim,
   slot, cancel intent and original mapping. Repeated settle cannot replay them or
   turn an unverified segment into an invented settled boundary.
8. Two concurrent workspace Runs: cancelling one signals/joins only its owned work;
   the other continues. Application-wide storage fault signals both. Overall
   deadlines remain bounded under repeated caller cancellation; cleanup stays owned.
9. Negative ownership cases: freshly constructed coordinator/Gateway, old worker,
   stale epoch, lease expiry alone and old delayed callbacks all fail terminal
   settlement. Restart keeps existing pause/input/cancel facts and requires the
   later old-owner reconciliation protocol.

This analysis did not run a new test suite or alter production/test code. Existing
tests are evidence for their current components; the above combinations still need
implementation and execution before active cancellation can be claimed.
