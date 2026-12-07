# B97: Logical Loop Graph Boundary

Date: 2026-12-07. Status: design only, pending A's limits helper and receipt
contract. This follows the user's logical-step counting decision relayed by A1:
one new model_step consumes one loop, failed attempts of that step do not,
and no old cumulative budget/deadline/retry cap remains in the new mode.
Per-operation timeout, protocol size/capacity and original ownership still apply.

This proposal changes no executable source, frozen DTO/schema, old profile or
saved graph. The preceding factual inventory and provider support matrix are
in [session-b-loop-provider-handoff.md](session-b-loop-provider-handoff.md).

## Minimal Ordinary Port

Add an independent framework-free port, provisionally
`runtime/ports/logical_model.py`. Do not change the old
`ModelCallRuntime.prepare_model_step -> PreparedModelStep` signature. A supplies
the new capability only to an explicitly selected loop-only compiler:

```python
async def prepare_logical_model_step(
    identity: GraphIdentity, request: ModelRoleRequest,
) -> PreparedLogicalModel | ModelLoopLimit:
    ...
```

Proposed frozen values, with final names aligned to A's helper before code:

| Value | Required fields and invariants |
| --- | --- |
| `PreparedLogicalModel` | Original identity and complete ModelRoleRequest; original PreparedModelStep; immutable A receipt reference and limits/profile reference; loop ordinal; max_loops. Original request_id/role must match the prepared step. Ordinal is an integer in 1..max_loops, never a bool. |
| `ModelLoopLimit` | Original identity and complete ModelRoleRequest; immutable A refusal receipt and limits/profile reference; consumed_loops and max_loops. Both are strict positive integers, consumed_loops == max_loops. It contains no new step, attempt or ModelOutcome. |

The limits reference identifies A's immutable mode/Run configuration, not a
caller-provided replacement. Prepared receipt ordinals are original facts and
must not be rewritten to the latest total during replay. Receipt references are
opaque business references, not automatic artifact-read or execution authority.
B checks the returned type, identity, full request and shape. A checks actual
registered profile, source, current controls and complete receipt contents,
including the original registered role-request fingerprint behind request_id.
A must not issue a limit receipt for an arbitrary caller-invented request.

A implements count/check/step insertion/receipt in the existing
[register_step transaction](../../backend/src/devflow/runtime/models.py).
Known immutable steps reuse their original prepared receipt, including when
the current count equals max_loops. A new request at the limit creates only a
stable limit receipt, not a model_steps row. SQL rollback leaves neither a count
nor a step/refusal receipt. The separate original role-request/context assembly
may already exist; it does not constitute another loop or permit HTTP.

Repeated preparation after graph checkpoint loss must return the same full
result. A must not derive the count from how often this async method runs.
The graph performs no SQL and receives no secret or mutable configuration.

## Graph Changes After The Helper Is Stable

Use an explicit new graph/state/marker, provisionally
`devflow-run-graph-loop-only-v1`, state 7, `logical-loops.v1`. These names are
reserved in this design only; they are not published or accepted by the current
adapter. Existing controlled graph/state5 and resource graph/state6 keep their
exact compiler checks. No existing checkpoint is silently reinterpreted.

The new model child stores the complete preparation result in its own channel.
Before the next request's preparation it clears old prepared/outcome/retry
channels in the new state schema; root copying must also clear old values.
This prevents a denied second request from exposing the previous accepted
response as its outcome. The two branches are explicit:

| Preparation/transition | Required behavior |
| --- | --- |
| PreparedLogicalModel | Persist original preparation, then park at request_once. Existing Gateway final-send checks remain. |
| ModelLoopLimit | Persist original refusal and end the child without request_once, load_role_decision, credential resolution or tools. |
| Same step retry_wait | Preserve preparation and original step; use the existing A retry resolver. wait/ready/superseded never increment loops. |
| Superseded retry | Return original retry evidence to input_sync. A subsequent fresh logical request requires a new preparation and loop. |
| Missing/mismatched/malformed result | Protocol refusal; never turn an exception code into an invented limit receipt. |

The root's model wrapper distinguishes the two results before parsing any
ModelOutcome. A prepared branch follows normal decision dispatch. A limit
branch stores the exact refusal, writes an explicit loop-limit route and parks
at a new root `loop_limit_gate`. It must not pass through completion_candidate
or synthesize a final report. Use a static boundary and an effect-free self-loop
so an erroneous manual advance cannot send a model/tool or reset the limit.
The production pump must recognize the gate instead of repeatedly advancing it.

In the new compiler only, remove calls to old loop_snapshot,
loop_limits_reached and persist_loop_update as admission/counting gates.
Old max_events/no-progress/replan/question/refresh/report caps must not silently
block this mode. Observation facts, original result registration, source checks,
Plan DAG/acceptance and approval/HITL semantics remain. Diagnostics can consume
existing facts separately; adding a second graph counter is unnecessary.
The per-response max_tool_calls is still a fixed capability, not a Run loop cap.

The final admitted logical step may retry, finish its original approved group,
consume an answer and settle usage. None requires a fresh loop. Any subsequent
planner/actor/evaluator/reporter response does. A complete final report on the
last loop can reach the existing Finalizer; a tool result on the last loop does
not imply permission to generate an extra evaluator/report. Cleanup and safe
cancellation remain available at the limit.

## Exact Stopped Limit Proof

Add a separate plain reader capability rather than changing frozen GraphPort
or StoppedBoundaryFacts:

```python
async def inspect_model_loop_limit(
    expected: GraphPosition,
) -> StoppedModelLoopLimit:
    ...
```

The proposed result contains the exact position, gate TaskPosition and complete
ModelLoopLimit. It is read-only checkpoint evidence, not a terminal decision.
The implementation must require the actual stopped adapter, original saver
binding, no active/pending/failed writers, exact graph/state/marker and root gate.
It checks the root preparation against the original model wrapper's completed
child, original namespace/task/request and direct parent transition writes.
Old raw control_reason or a refusal found at an arbitrary historical checkpoint
is insufficient. Pending errors/resumes/foreign writes or stale old-result
fields reject. Return detached values under the existing owned read scope;
cancelled readers retain the original task/hold until completion.

A's original coordinator forwards that reader from the exact retained driver.
RunDriver reads it after settled/drained execution, then compares the full
refusal to A's original receipt and immutable limits. A chooses and commits the
formal limit outcome only after current controls and original model/tool/graph
cleanup barriers; a checkpoint value alone cannot release a claim. Cancel and
storage-fault precedence stay with A. A stale or corrupt receipt is a refusal,
not automatic success/failure or permission to try a new request.

Existing prepared-request and retry verifiers must explicitly support the new
graph/state/marker once implemented. Widening just the compiler would fail their
current exact controlled-version check. The original step/outcome comparison,
active ownership, pending-write checks and final Gateway admission remain;
adding a version must not turn arbitrary historical data into an active proof.

## Focused Acceptance Before Publication

1. Actual saver: first preparation, checkpoint replay and child reentry reuse
   one original receipt and do not increment or duplicate request_once.
2. Real business transaction: new step count/receipt/step row roll back together;
   a known step still resolves when total == max_loops; concurrent fresh requests
   cannot both claim the final ordinal.
3. Actual retry child: multiple failed attempts of one step reuse its ordinal,
   retain usage/cleanup and existing retry receipts, and remain cancellable.
4. Nth-step outcomes: a final report can finalize; original tool/HITL work can
   finish; a required N+1 model response takes the typed limit route with zero
   additional credentials/HTTP/tool dispatch and no unknown graph segment.
5. Historical-field counterexample: successful step followed by limit must not
   reuse old model_outcome/completion or create an unearned final result.
6. Reader/reopen/tampering: exact root/child/refusal proof survives reopening;
   mismatched request/profile/count/receipt, wrong graph/state and pending writes
   reject. Passive cancellation joins original read ownership.
7. Runtime pump: verified limit reaches A's formal result/claim barrier once;
   duplicate inspection/settlement is read-only; cancellation and source/storage
   faults retain precedence. No blind gate-advance loop is permitted.
8. Compatibility: old budgeted profiles keep existing limits/readers/results;
   new mode contains no fabricated huge cumulative values or hidden retry cap.

These are planned checks, not passing evidence. No new test matrix was run in
this design round. A's exact helper/receipt publication is the implementation
dependency; A2's tool-mode consumption is separate. B will implement only its
new ordinary types, graph branches, exact reader and corresponding focused tests.
