# B97: Logical Loop Graph Boundary

Date: 2026-12-07. B97 was design only. B98 now implements the independent
candidate described below, following A67's stable limits helper; A's actual
step/receipt producer and final settlement remain pending. This follows the
user's logical-step counting decision relayed by A1:
one new model_step consumes one loop, failed attempts of that step do not,
and no old cumulative budget/deadline/retry cap remains in the new mode.
Per-operation timeout, protocol size/capacity and original ownership still apply.

The B97 proposal changed no executable source. B98 adds explicit candidate
source without changing frozen DTO/schema, old profiles or saved graphs.
The preceding factual inventory and provider support matrix are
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

## B98 Implemented Candidate

The signatures above are now implemented in
`runtime/ports/logical_model.py`, with `limits_ref` fixed to the original
64-lowercase-hex Run configuration hash and `decision_ref` an opaque business
receipt. Counts are exact positive integers bounded by the existing safe-integer
representation; a boolean/float is not a count. The independent compiler is
`agent.logical_run.compile_logical_run_graph(runtime, saver, *, logical_runtime,
retry_resolver, max_tool_calls)`. It requires explicit
`devflow-run-graph-loop-only-v1`, state 7, marker `logical-loops.v1`.
Old compiler/version checks remain exact. The resource candidate is not combined
with this graph in this round.

`StoppedModelLoopReader(original_adapter).inspect_model_loop_limit(expected)`
implements the separate stopped capability. Its result is
`StoppedModelLoopLimit(position, task, limit)`. It holds the actual saver through
the existing retained read task, checks the original root/model/preparation
chain, complete node writes/channel versions, root/child request and null old
result fields. Reopening is read-only. Inert limit-gate self-transitions may be
traversed up to 2048 checkpoints; this is a read-size safety bound, not an
execution retry or reasoning-loop cap. The existing per-operation graph recursion
bound is likewise unchanged and does not count total Run steps.

The active prepared/retry proofs accept the new version explicitly and require
its original typed preparation, exact model child namespace, root request and
selected role. They still reject stopped/history-only proofs and pending writes.
The new compiler skips old LoopPolicy reads/persistence and repeated-question
comparison admission. It retains actual observation verification, plan/evidence
validation, source/control checks and original Human/ToolCycle work. The last
logical step's approved tools and question can still execute/enter wait; no
extra reporter call is granted after exhaustion.

The graph tests use actual SQLite saver and durable fixture receipt rows. They
do not implement or certify A's transaction concurrency/CAS, actual Provider
accounting, formal limit termination or public bootstrap. A must add the live
reader to its original coordinator/pump and verify the business receipt before
settlement. The generic stopped reader's `not_control` at this new gate is not a
license to advance; the new loop-limit capability is required.

### B98 Verification Record

Initial four graph cases passed in 50.552s and the eight affected production
modules passed strict mypy. Three added reader/approval cases initially had one
test helper error (`tuple` over an async generator); the cancellation and two
original approvals passed. The corrected reader plus two port tests passed in
12.705s. Two additional crash/question cases first failed because the test chose
an already-prepared root position and inherited an approval binding for a
question. After correcting those fixtures, the question passed; the crash test
then correctly observed a newer persisted prepare child and required that exact
position instead of the prior root. Final crash plus active retry proof cases
passed together in 23.181s. No production refusal was bypassed.

An exploratory checkpoint-shape script observed exact original transitions but
misused IsolatedAsyncioTestCase cleanup outside its runner and printed a temporary
receipt-file cleanup error at process exit. That script is not test evidence;
the permanent subprocess test kills/joins the exact child and the normal test
runner owns both stores. All permanent tests retain their original cleanup.

The port-only secondary check passed two cases in 3.056s and its single-module
strict check, with no definite port blocker found. This is not an independent
graph/reader review. Final joint regression results are recorded in B progress.
No paid request, credential read, dependency change, public schema/profile
activation or A/C production file modification occurred.

## B100 Actual Runtime Preparation Consumer

Stable A70 ba8e8e6 is now consumed by
tests/agent/test_logical_runtime_composition.py. The two tests compose its
explicit schema-2 Run fixture and production AgentRuntimeService, ContextBuilder,
sources, ModelGateway preparation and receipt ledger. A real GraphCoordinator
reserves/settles each segment and B's actual root/subgraph writes SQLite saver
checkpoints. Every role request's stored origin must equal one exact settled
advance request whose complete GraphPosition is prepare_role; no fabricated
role_request origin is inserted by these consumers.

The first test stops before request_once, compares the original checkpoint
preparation to the business receipt, closes/reopens the saver and reconstructs
the facade. Reading the original step preserves the receipt, input, ordinal,
artifact/assembly counts and all checkpoint/write rows, without context rebuild
or dispatch. The second test consumes two preparations and proves that N+1
returns the exact ModelLoopLimit receipt at the root loop_limit_gate. The limit
call adds only its receipt, not a step/attempt/context/artifact. The stopped
reader equals the business receipt before and after reopening, with no writes.

request_once is an explicit controlled unsent-stale fixture after checking the
actual active prepared-step proof. It creates no attempt, result or usage and
exists only to return the graph to the next logical preparation while A's new
attempt envelope/accounting is unfinished. Consequently this is original-source,
preparation and checkpoint consumption evidence, not real model dispatch,
failure classification, retry, pump or terminal-limit acceptance. Both tests
assert zero credential/transport/tool calls, no unknown graph segments, and
the original nonterminal running Run/claim. No default profile is selected or
old state migrated.

Initial test-origin comparisons failed twice (8.016s and 7.792s): the test first
compared the stored GraphPosition envelope with a raw dataclass mapping, then
fed its tuples to the tools' strict JSON encoder. It now compares the complete
stored envelopes after normal decoding. Production code was unchanged. The
corrected preparation case passed in 9.199s and the limit case in 20.964s.
After adding explicit zero-material and unchanged-checkpoint assertions, the
final two-test command passed in 30.882s without skips. A's transaction matrix
and B98's larger saver matrix were not duplicated.
