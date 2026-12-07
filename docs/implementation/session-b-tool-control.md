# B85: Retain the Original Tool Group Across Approval Control

This is an explicitly selected internal graph candidate. Production profiles
and existing checkpoints still use their original compiler and behavior. A
has confirmed that its existing after_wait call is repeatable for the exact
original identity, request, entry and consumption after business confirmation;
each call checks current control again. It does not grant fresh tool authority.

## Confirmed Gap

A real nested RunGraph and tracked SQLite fixture consumed the first approval
of a two-call group, then returned paused from after_wait. The old ToolCycle
returned to input_sync with that group still incomplete. Continuing requested
a second actor before either original call executed. The initial regression
failed in 10.507s with planner/actor/actor instead of planner/actor.

## Candidate Interface

`compile_tool_control_run_graph(runtime, saver, max_tool_calls=...)` requires:

- Graph version `devflow-run-graph-tool-control-v1`.
- State schema version `4`.
- Persisted protocol marker `tool-control.v1`.

The constants are in the plain `runtime/ports/tool_control.py` module. The
adapter rejects candidate/legacy compiler and identity mismatches before graph
I/O. B79's retry-resolution compiler remains a separate candidate; this round
does not combine the two behaviors or provide a checkpoint migration.

The candidate ToolCycle always stops at a static recheck_after_wait node after
the original Human wrapper returns. The node checks the original group cursor,
call and request, and passes the exact original entry/consumption to after_wait.

- paused, stopping and recovery_required stay at this nested gate.
- proceed returns to inspect_call, which must recheck the current disposition.
- input_sync closes remaining calls and verifies the complete tool-message
  group before returning to the root input boundary.

There is no new resume, approval, model request or business receipt in this
node. A still owns actual pause/stop/recovery admission, source checks, tool
reservation/execution, cancellation disposition and formal termination. The
candidate does not turn an old approval or a control return into permission.

## Stopped Reader

The reader verifies the original Human child, its await consumption or
unentered settlement, wrapper return and each subsequent control transition.
It binds exact task/namespace/parent, immutable group, full writes, channel
versions and scheduling. The unentered path also checks the pinned graph
engine and rejects pending resume or error writes. Inspection never invokes
after_wait or writes a graph/business receipt.

These nested positions return not_control: no root control reason is being
asserted. A's current business pause and cancellation checks remain necessary
before any advance. An inherited root control_reason is not fresh evidence.

## Verification Status

The fixture uses a real RunGraph, tracked saver and a separate durable receipt
ledger with deterministic model responses and explicit test-only approval
authorization. It is not A's production approval policy, a tool-effect test,
installed desktop generation or G3 evidence. No credentials or paid calls are
used. B6 and the remaining production integration gates are unchanged.

Ten new tests cover original group pause/reopen/continue, separate approvals
and receipts, fresh denial/staleness, pending input for entered/unentered waits,
stopping/recovery, invalid routes, source SQL failure, retained cancellation,
engine/version separation, original resume/settlement and changed state/writes.
Independent static review found no remaining concrete blocker; its missing
engine-version concern on the new unentered path was fixed and tested.

The first candidate reproduction passed in 6.732s; the initial six cases passed
in 116.414s. Expanded four-case validation passed three but found a fixture
restore mistake in 163.280s: it cached forged writes after their injection.
Saving the original rows before mutation corrected the fixture. Adding a node
marker guard then exposed LangGraph's typed input projection: the old node
annotation omitted the new marker. The 17-case run recorded one failure and
ten subcase errors in 233.201s; its seven legacy approval/withdrawal cases passed.
The candidate node now explicitly accepts RetainedToolCycleState. No guard was
removed. The invalid-route/unentered pair then passed in 16.217s.

Final validation passed 25 tests in 195.467s without skips:

```text
python -m unittest tests.agent.test_tool_pause_continuation tests.agent.test_tool_interrupt_history tests.agent.test_workflows tests.agent.test_retry_resolution.RetryResolutionTests.test_compiler_versions_cannot_mix_and_old_graph_keeps_boolean_protocol tests.agent.test_run_graph.RunGraphTests.test_plan_react_evaluation_and_resumable_completion -v
```

All six changed production/port modules passed nonincremental strict mypy with
an isolated cache. Scoped whitespace checks passed. These results do not claim
that A has selected the candidate in a production profile or supplied the full
native approval/RunDriver integration. That remains a separate explicit step.

## B86: Actual Approval, Patch And Input Consumers

`tests/agent/test_tool_control_runtime.py` explicitly selects the candidate for
a new Run before creation, then uses the actual AgentRuntimeService, sources,
role registration, ToolCallVerifier, PatchJournal, HumanWaitService, ModelGateway,
GraphCoordinator and RunPauseService. ChatDeepSeek runs through the locked
LangChain adapter with offline HTTP. Only the planner and actor are requested.
The Windows workspace and patch write are real.

After the original approval resume is settled, the admitted post-wait node
requests an actual pause before calling the unchanged after_wait implementation.
The candidate retains the original group at recheck_after_wait. Pause confirmation
and repeated exact stopped inspection leave checkpoint/write tables unchanged;
advance is refused specifically with RUN_PAUSED. The original resume segment is
settled with validated driver/writer stop evidence and zero pending writes.

Continue uses the original approved mapping, request, intent and two accepted
attempts, produces one reservation/authorization and one physical patch write,
then registers the full group. Receipt and known-result replay add no write,
authorization or group result. A separate real guidance case first commits
InputService's input_superseded disposition and not_applied file journal. The
candidate preserves that disposition in the complete group before input_sync;
there is no reservation, patch authorization, file write or input application.

The first continuation case passed in 35.500s. The initial guidance case failed
in 28.539s because the test incorrectly expected a tool_group_closures row and
not_executed value. InputService had already cancelled the unreserved call in
its own transaction. The corrected assertions bind its actual input ID,
input_superseded result, file journal and complete original provider mapping.
The pair then passed in 86.347s. Independent static review found no blocker and
recommended tighter paused-error, resume-proof and cleanup checks. Those were
added; all original graph/model/tool owners now drain before saver context exit.

Final validation passed two tests in 76.507s, without skips:

```text
python -m unittest tests.agent.test_tool_control_runtime -v
```

No production code, fixed profile, public capability, dependency or schema
changed. This is a manually driven actual-runtime consumer with explicit
fixture configuration, not a FrozenRunProfile/retained RunDriver selection,
installed native generation, full role workflow or G3 acceptance. Both live
providers remain untouched; B6 and all remaining publication gates stay closed.

## B87: Cancellation At The Retained Approval Boundary

A third actual-runtime consumer cancels the same paused candidate after its
original approval has been consumed, while its patch is still unreserved.
RunCancellationService uses the original coordinator/model/tool owners. The
test forbids another advance, resume or physical write throughout settlement.

The original planned call is recorded not_started/cancelled and its file as
not_applied without a reservation or patch authorization. A real missing-table
SQLite failure is injected after inserting the formal result Message inside
the final transaction. The transaction rolls back: no result Message, result
pointer or run.finished event is committed, the claim remains, and health is
storage_fault. The original approval, settled intent, provider mapping, model
attempts, graph segments and checkpoint/write rows remain exact. A complete
tool-group result is not fabricated for terminal cancellation.

Retrying with the same service and command commits one cancelled result and
one run.finished event, keeps validation not_run and releases the claim. The
already recorded tool/file disposition is unchanged. Replaying the original
request and terminal receipt makes no additional database or artifact records,
and does not invoke cancel_planned again. All original owners still drain
before the saver closes.

Two initial assertion errors are retained: the first run (35.103s) read an
absent result_message_id from a projection that omits null optional fields;
the second (30.900s) expected validation_status in the business Run row, though
that field is projected and present in the terminal event. The final test reads
the result pointer from the actual row and verifies not_run in both projection
and the unique event. No production behavior changed to accommodate the test.

Final targeted validation passed in 25.421s, without skips:

```text
python -m unittest tests.agent.test_tool_control_runtime.ToolControlRuntimeTests.test_cancel_retains_consumed_approval_and_retries_terminal_commit_without_advancing -v
```

The earlier B86 pair was unchanged and was not rerun. This remains explicit
candidate/manual-coordinator consumption, not production candidate activation,
retained pump, installed generation or an existing-old-epoch recovery proof.

## B88: Persisted Candidate Profile And Retained RunDriver

`tests/agent/test_tool_control_driver.py` creates a new FrozenRunProfile with the
candidate graph/state, fixed LangChain model and original patch exposure before
Run creation. It starts the actual RunDriver, RunSupervisor, RunActivityService
and original coordinator/model/tool owners. The separate legacy Run remains
running and untouched. Model HTTP is offline; the Windows patch is physical.

The original approval is consumed before a real pause inside after_wait. The
actual pump confirms pause at recheck_after_wait. Repeated wakeups produce no
new checkpoint, graph segment or model request. Continue keeps the same loop
and watcher, rechecks the original approval and writes the original patch once.
Original approval/intent/mapping/model records remain unchanged; the group has
one authorization, reservation, adopted result and complete-message record.

A second pause is requested only after the original observation loop update
has committed. The pump reaches input_sync without another actor. Cancellation
then uses the actual pump service and original owners, preserving checkpoint
and physical results, releasing the claim and committing one cancelled/not_run
event. No fake terminal outcome or changed after_wait return is supplied.
The semantic-test monotonic clock is fixed; real time/budget behavior has its
own previously recorded consumers.

Final validation passed one test in 146.167s, without skips:

```text
python -m unittest tests.agent.test_tool_control_driver -v
```

Initial fixture errors are preserved: 3.012s failed a repeated availability CAS
while creating a second workspace. The fix reuses the already installed catalog
and creates only the separate workspace. An aliased response method containing
super() had an incompatible test inheritance chain; its run timed out waiting
for approval in 185.667s with cleanup completed. Planner response delegation is
now explicit, and tables without run_id use their actual parent joins.

### Open Observation Pause Window

Two later runs (71.351s and 139.326s) placed the second pause immediately after
the actual verify_tool_group returned. They reached the original candidate
gate, continued with after_wait=proceed, and then ended refused with
RUN_RECOVERY_REQUIRED. The final graph segment is unknown with
GRAPH_OPERATION_UNVERIFIED, and the original position remains nested at
verify_message_group. No reader check or unknown status was relaxed.

Static tracing identifies the same-segment path from tools completion through
record_observation to AgentLedger._basis, which re-enters scheduler admission
after pause was requested. A received the exact observed state and this path;
the captured graph error alone does not identify a narrower exception. This
is still an open control-window defect. Moving the positive consumer's second
pause to the committed observation event isolates its original-approval scope;
it does not fix or claim coverage of pause between group verification and
observation accounting. Reproduction: wrap runtime.verify_tool_group, await its
original result, then submit PauseCommand at the current generation before
returning that result, instead of the test's post-persist_loop_update hook.

This round selects the candidate only in a trusted internal test profile. A's
production AgentExecutionOwner/desktop preset still select the old graph. It
does not activate public write tools, native generation, checkpoint migration,
B79 retry decisions, B66 completion continuation or G3 acceptance.

### Repair Handoff

On 2026-12-07 the user assigned all bug fixes to the dedicated `bug修复` chat
(`01a25046-06f5-7410-9ea1-7eec45260b20`). The open observation/pause window above
has been handed off with both actual failure timings and the exact reproduction.
A1 has been notified to coordinate the affected runtime/graph files. B has not
changed the implementation or added another diagnostic run after this directive.
The window remains open pending the repair chat's verified commit; B88's positive
consumer and all stated limitations are unchanged.
