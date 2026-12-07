# B89: Combined Retry And Approval Control Candidate

## Interface

`compile_controlled_run_graph(runtime, saver, retry_resolver=..., max_tool_calls=...)`
combines the existing B79 ModelCall retry resolver and B85 retained ToolCycle
approval gate. A1 confirmed this composition is needed for later production
consumption. It uses the original runtime ports; it adds no business ledger,
Gateway, model transport or tool executor.

The identity is explicit:

- graph version: `devflow-run-graph-controlled-v1`
- state version: `5`
- root marker: `controlled-run.v1`

Constants live in `runtime/ports/controlled_run.py`. The root state includes
both `model_retry_resolution` and `tool_control_protocol`, plus the new marker.
The original ModelCall and ToolCycle node implementations and boundaries are
reused unchanged. Tool history inspection recognizes this exact graph version
and retains the same original task, namespace, receipt, state and write checks.

The adapter checks compiler channels against the exact graph/state pair before
graph I/O. Every original root snapshot must contain the new marker. The old
production compiler, B79 retry-only compiler and B85 tool-control-only compiler
remain separate; their persisted identities and behavior are unchanged. There
is no automatic checkpoint migration or fallback to the legacy boolean retry.

## Verification

`tests/agent/test_controlled_run_graph.py` uses the real tracked SQLite saver
and a separate SQLite fixture receipt ledger. Five cases exercise:

1. Original retry wait, store reopen, explicit ready with the same prepared
   input, then two distinct original approvals. Each approval is consumed,
   parked, reopened and rechecked before its own serial call. Neither another
   model request nor another approval receipt replaces the original group.
2. Explicit supersession retaining the original retry evidence and attempt,
   returning through the parent to input synchronization without a plan or tool.
3. Unentered approval withdrawal after a model retry, store reopen and exact
   original-group closure with no tool execution.
4. A retry decision with a changed input hash rejected before dispatch.
5. The four compilers against all four identities, wrong state version,
   missing resolver and changed/missing root marker refused without fallback.

The first run passed supersession but two cases stopped in a new test helper:
an awaited generator was passed to `tuple` (17.643s). The helper now explicitly
collects both tables; no production check was weakened. The corrected version
and two-approval cases passed together in 58.984s. The later unentered and
wrong-input pair passed in 27.606s. All five new cases therefore passed in
targeted groups without skips. Four changed production/port modules passed
strict normal-import nonincremental mypy with an isolated cache. The temporary
TypedDict diamond inheritance was replaced by a single base with explicit new
fields before that strict run.

Five affected legacy regressions passed together in 76.218s without skips:
B79 compiler separation and original retry reopen, B85 compiler separation and
retained approval continuation, and the original root plan/ReAct/evaluation/
completion flow. No independent review is claimed for this round; A1 confirmed
the interface need but did not perform a code review during its control-API work.

Focused commands (existing project environment):

```text
python -m unittest tests.agent.test_controlled_run_graph -v
python -m mypy --strict --follow-imports=normal --no-incremental --cache-dir .local/mypy-b89 backend/src/devflow/runtime/ports/controlled_run.py backend/src/devflow/agent/run_graph.py backend/src/devflow/agent/graph_adapter.py backend/src/devflow/agent/tool_interrupt_history.py
```

The new tests were run in the groups above, not one final five-case command.
The final marker case deletes the stored channel (rather than assigning null)
and also replaces its value; its targeted rerun passed in 2.121s without skips.

## Consumption Limits

A still owns transactional retry decisions, immutable receipts, original
attempt retirement, final admission and explicit production profile selection.
The test ledger supplies deterministic decisions; it is not that authorization
implementation. This round does not select the candidate in AgentExecutionOwner,
desktop or a public profile, and does not establish a full runtime task matrix.

The observation/pause defect reported in B88 remains assigned to the dedicated
bug-fix chat. No observation/accounting node or A ledger changes are included
here. B66 completion continuation, old-history recovery, machine applicability,
G3 and B6 publication remain separate unfinished work. No paid calls, credential
file access, public schema changes or dependency changes occurred.

## B91 Process Death After Original Tool Result Commit

Two additional tests in `tests/agent/test_controlled_graph_crash.py` exercise a
real child-process kill, not only graceful saver reopening. The combined graph
first consumes an explicit ready retry resolution, adopts fixture planner and
actor outcomes, enters the first distinct approval, confirms its original
consumption and reaches the exact nested execute_one_tool boundary.

The parent closes the original saver and starts a child against the same two
databases and full original GraphPosition. The child records its fixture dispatch
and result, reports a marker only after that result commits, then blocks before
returning the observation to the graph. The test verifies the child remains
alive, kills it, waits for its actual nonzero exit and closes both pipes before
reopening the checkpoint store. No timeout is treated as proof of process exit.

In both cases the reopened root, child namespaces, tasks and checkpoint IDs
equal the original pre-dispatch position. Its read-only stopped-boundary proof
is unchanged. The only new fixture receipt is the original call result; original
model, retry, plan and approval receipts remain byte-identical.

- With a known result, the graph consumes that receipt without another fixture
  dispatch. The second call has neither an approval nor a result until its own
  separate wait is consumed. It then parks at recheck_after_wait, survives another
  store/runtime reconstruction and proceeds once under its own fixture decision.
  The fixture dispatch table contains each call once; no model or retry resolver
  is invoked during recovery.
- With an unknown result, the graph returns recovery_required without preparing
  the second approval or dispatching another call. All fixture receipts remain
  unchanged through that return and another store/runtime reconstruction. Unknown
  is not converted to known or reused as authorization.

The unknown case passed in 84.108s and the known case in 66.009s, separately with
no skips or prior failed runs. Test compilation and scoped whitespace checks
passed. No production code changed and no independent code review is claimed.
Reproduction: `python -m unittest tests.agent.test_controlled_graph_crash -v`.

The model/approval/tool business side is explicitly a durable fixture, including
the dispatch table. There is no physical tool execution, Gateway ownership,
production takeover, epoch migration, new authorization, paid request or G3
claim. A's eventual combined-profile and retry-ledger consumption remains a
separate required integration. This test does not touch the B88 observation
pause defect owned by the bug-fix chat.
