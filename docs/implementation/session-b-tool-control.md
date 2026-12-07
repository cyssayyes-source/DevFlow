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
