# Agent graphs

`compile_run_graph(runtime, saver, max_tool_calls=...)` composes durable human
waits, one-attempt model calls, a serial tool cycle, Plan-and-Execute selection,
ReAct, evidence-gated evaluation and a resumable completion boundary. Use the
returned graph with `DurableGraphAdapter` and `open_checkpoint_store`; do not
invoke it directly from an HTTP or desktop handler.

The graph stores JSON-compatible identities, immutable references and cursors.
Business facts remain in A's ledger. The ordinary Python capability contracts
live in [ports.py](ports.py). Runtime consumes them without importing LangGraph.
Graph modules re-export the values for existing callers. `AgentRuntime`, `HumanRuntime`,
`ModelCallRuntime` and `ToolCycleRuntime` are candidate capability requirements,
not published A-owned implementations. Their methods must validate current
execution identity, perform transactional admission and provide stable-key
idempotency. No implementation here obtains a business database, SDK client or
tool executor.

## Graph compilation and recovery

Import compilers from [graphs/](graphs/). The original module paths remain
available for existing callers. [AgentExecutionOwner](../runtime/execution_owner.py)
selects the compiler using the owned Run's graph version. The
[graph adapter](graph_adapter.py) verifies the graph and state versions.

| Run variant | Compiler |
| --- | --- |
| Base or controlled | `graphs.run_graph.compile_run_graph` or `compile_controlled_run_graph` |
| Logical loop | `graphs.logical_run.compile_logical_run_graph` |
| Compaction with successor adoption and fallback | `graphs.fallback_run.compile_compaction_fallback_run_graph` |

The variant builders share `graphs.run_graph.compile_run_graph_variant`.
The compaction, successor and adopted-successor modules also expose their
individual builders. Keep their node names, state keys, routing and interrupt
positions stable when moving code. A stored checkpoint depends on them.

Resource operations use a separate opt-in graph. Its nodes and stopped-state
reader share the `decode_state`, `decode_decision`, `decode_operation` and
`decode_result` functions in [resource_graph.py](graphs/resource_graph.py).

## Node entry points

Use [nodes/](nodes/) for model calls and actions, human waits and return
verification, tool cycles and dispatch. The graph adapter scopes each advance
or resume with `nodes.dispatch.graph_dispatch`. Node and runtime code read the
verified position through `require_dispatch_position` with the same graph
identity. The old `agent.dispatch` path forwards both functions so callers
share one task-local position, including during nested dispatch.

Graph builders use `nodes.model_call.compile_model_call_graph` and
`nodes.tool_cycle.compile_tool_cycle_graph` for both default and controlled
variants. The tool cycle shares `wait_entry` and `wait_consumption` with
`nodes.human`. Checks of an existing question's return history live in
`nodes.human_control`.

## Persisted documents

Import codecs from [documents/](documents/). The legacy `*_documents.py`
modules re-export the same functions and exceptions. Keep the old import in
`runtime/agent_sources.py` until the next applicable
[native tool release](../../../../docs/implementation/native-release-boundary.md)
because that file contributes to the skill tool fingerprint.

| Module | Responsibility |
| --- | --- |
| `documents.agent` | Agent values under `contracts/schemas/agent-v1/agent.schema.json` |
| `documents.graph`, `documents.graph_recovery` | Graph facts under `graph-v1` and recovery proofs under `graph-recovery-v1` |
| `documents.compaction`, `documents.compaction_link` | Compaction requests, retries and successor links |
| `documents.compaction_fallback`, `documents.compaction_fault` | State 12 accepted summaries and state 13 accepted summaries or eligible model faults, respectively |

`decode_agent_document` checks any supplied role and basis on each call, even
when the structural validation result is cached. Pass the original
`plan_requirements` for goal, constraint and capability checks. Runtime still
verifies artifact ownership, source freshness, wait authorization and business
acceptance.

## Adopted Role Outputs

`role_output.prepare_role_output` consumes A's original attempt request, adopted
response bytes/reference, fixed role/schema, `DecisionSource` and refreshed
basis. The separate `agent-v1/role-output.schema.json` defines only model-proposed
content. A supplies plan identity/requirements, current criterion IDs, the
known-evidence set and stable question key. Source, permission, budget and
artifact reference fields cannot be supplied by model text.

The result contains immutable candidate bytes and their digest, with hashes of
the source, request and response. A publishes/registers those exact bytes in the
appropriate Run, rechecks source/adoption and then calls `bind_role_output` with
the registered reference. This creates an existing typed `RoleDecision`; it
does not accept a plan/step, publish a question, execute a tool or finalize a Run.

Native function calls select only the actor tool branch. Accompanying text stays
in the original response and is not interpreted as a second action. A assigns
and persists internal call/group IDs, proves their mapping to each original
provider call and supplies that `ToolGroup` when binding. The parser checks group
cardinality, not the business mapping or authorization. Text-only outputs cannot
invent calls. Non-actors cannot carry execution tool exposure. Question schemas
must admit a bounded valid answer; evaluator claims still need independently
verified acceptance facts. Compactor remains disabled.

## Coordinator obligations

1. Compile the graph with the tracked saver and fixed graph/state versions.
   Start with the original `identity`, a confirmed `input_cursor` and an immutable
   initial `trigger_ref`. Claim ownership and admit each advance in A's runtime.
2. At `input_sync`, use `apply_inputs` for a prepared, fixed batch. Confirm the
   resulting checkpoint in A before `require_confirmed_inputs` returns ready.
   Answers are only appended by this path, never by interrupt resume.
3. `prepare_wait` returns before entry recheck in a separate durable boundary.
   The runtime arbitrates withdrawal/expiry/entry using the original graph
   position. The adapter supplies its verified `GraphPosition` to the wait entry
   callbacks through task-local dispatch context, including root/child checkpoint,
   namespace and task. The coordinator must have verified the previous parked
   origin; the executing node cannot assert its own writer has stopped. Publish
   pending only after `inspect_wait` proves the interrupt. Final unentered
   withdrawal release still requires the subsequent coordinator drain check.
4. Resume only the exact position with A's unique persisted intent. A durable
   child receipt is visible through `inspect_wait` before `after_wait` runs.
   Confirm consumption in A, then perform the fresh control check. A withdrawn
   business status alone cannot justify bypassing an existing interrupt.
5. Model Gateway methods perform one actual attempt, or return the previously
   adopted response. Retry gates check retirement, timing and fresh admission;
   the graph never sleeps through backoff. Source validity is checked on result
   consumption and again before decision publication.
6. Tool Gateway methods perform or reconcile one original call and persist its
   observation. Unknown outcomes return `recovery_required`. Each call yields
   before dispatch and after its durable cursor; remaining stale calls are
   closed before any input synchronization. A completed message group must be
   proved by the runtime before it can become model context.
7. Loop events use original model-step or observation identities. Persist them
   through A's compare-and-swap transaction. Checkpoints and replanning cannot
   reset counts. Runtime observations supply normalized progress digests.
8. The root never ends on a success path. `completion_candidate` remains parked
   at `completion_gate`; only A may submit succeeded after final checks and
   writer drain. A new stable continuation returns the same Run to input sync.

All external operations require the admission checks in the injected runtime,
even when a graph boundary was admitted earlier. Static graph boundaries are
safe scheduling positions, not permission tokens. A control result such as
pause, stop, recovery or a loop limit is handed to the coordinator; it must not
blindly keep calling advance while the authoritative gate is closed.

Before preparing each role request, the graph rereads the persistent loop
snapshot. Step-round and no-progress limits apply to the selected step; global
event, replan and repeated-question limits remain cumulative across steps.
An evaluator may consume a no-progress boundary, but a reached hard round or
global limit prevents another model request, including after driver restart.

An adopted actor question or replan produces two stable events. The graph
preflights their updates and persists them through the existing per-event CAS
port. If the remaining allowance covers only the actor event, that event is
retained because the model call already happened; the question/replan effect
is not published, and the graph returns a loop-limit control result. A process
loss after the first CAS must preserve that event. Reentry uses the same IDs to
replay it without incrementing and then saves only the missing event before
the idempotent branch effect. The runtime must not clear this prefix or treat
the graph checkpoint as the counter authority.

### One Owner Per Scheduled Segment

`stop_and_drain` permanently stops that adapter's active methods. After each
bounded segment, A may stop/drain the adapter, persist and check the returned
evidence, then construct a new adapter using the same compiled graph, saver and
exact `GraphIdentity`. The new owner calls `inspect()` and compares the entire
position against A's persisted cursor before `advance`, `resume` or
`apply_inputs`. A must serialize ownership and recheck admission each time.

Checkpoint readers use [DurableGraphAdapter](graph_adapter.py) to keep
ownership and writer checks consistent across evidence types.

- During dispatch, `active_checkpoint` verifies the task-local origin against
  the live checkpoint. Use `read_active_checkpoint` for a proof spanning
  multiple reads. It rechecks the original owner and position on return.
- After stop and drain, `read_stopped_checkpoint` holds the original saver
  exclusively while a reader checks the evidence. The adapter checks the
  position, store binding and writer status before returning. Cancelling the
  caller leaves the underlying operation responsible for draining and releasing
  that saver.
- `position_from_snapshot` projects historical snapshots. Readers still verify
  parentage, receipts and protocol markers. Only the adapter verifies that a
  position is current.

Do not close the shared saver between segments. Its file lock spans the backend
lifetime. A returned position alone is not a writer-stop receipt; require
`driver_stopped`, `writers_stopped`, zero pending writes and no write failures,
bound to the original identity/checkpoint. A drain timeout or failure retains
the previous ownership obligation. A different epoch cannot silently replace
the persisted identity and requires the separate recovery protocol.

## Verified scope

The tests use real LangGraph and SQLite checkpoints with a small durable fixture
ledger. They cover prepared withdrawal, actual nested interrupts, reopen/resume,
consumption before confirmation, one-attempt retry boundaries, result reuse,
unknown tool outcomes, serial calls, source invalidation, plan dependencies,
independent acceptance evidence, persistent loop counts and completion continue.
The fixture ledger is not A's application database or production gateway.

A5a/A5b and A3/A4/A6 implementations, integrated publication and fresh source
acquisition remain prerequisites for production wiring and G2/G3 acceptance.
B6 compaction and B7 index orchestration are not enabled by this graph. No real
model calls, paid requests or actual workspace modifications are performed by
the fixture tests.

## Generic Role Candidates

`role_output_v2.prepare_generic_role_output` accepts only adopted model.v2
requests/outputs with their fixed catalog and exposure bindings. Its distinct
PreparedGenericRoleOutput must be passed to `bind_generic_role_output`; the
legacy functions keep rejecting generic documents. The expected role text schema
is still `role_output.role_output_schema(role)`, fixed by runtime before dispatch.

Role text shares the existing plan/question/evidence validation. A native tool
candidate instead uses `contracts/schemas/agent-v2/role-output.schema.json` and
contains the complete model.v2 output under model_output. The bounded
encode_tool_candidate/decode_tool_candidate codec preserves full ToolRefs,
Provider names/call IDs, catalog/exposure/profile and original continuation.
Accompanying text is evidence only and cannot select another action.

A registers those exact bytes, assigns internal call/group IDs and binds each
to the original provider call and immutable ToolRef. Binding checks cardinality
only and grants no execution authority. Source freshness, schema availability,
current policy and transactional admission remain A/C responsibilities.
The independent candidate schema requires A's reviewed release baseline before
production generic integration; the existing six-tool Gateway is unchanged.

## Trusted Role Instructions

`role_instructions.role_instruction(role)` returns immutable `RoleInstruction`
with `version`, `expected_schema`, `schema_bytes`, `content` and `sha256`. It only
accepts planner, actor, evaluator and reporter. The text output schema is derived
from the same frozen contract used by `role_output_schema`, resolving references
offline with their original scope and preserving sibling constraints. Unknown
references, cycles, unsupported scope changes and excessive expansion fail closed.

A registers the exact UTF-8 `content` as `context_instruction`, acquires its
ordinary source version, and adds its mandatory system unit before measuring and
registering the model request. The digest covers the complete content, including
the instruction version and output schema. A still fixes the selected role and
expected schema independently; this value is not source authorization or a model
dispatch capability. Task text and observed data are separate sources, never
arguments to this generator. The module does not enable compaction or indexing.
Instruction version v2 makes the citation boundary explicit: evidence_ids may
contain only evidence_id values in the verified agent-state evidence array.
Other artifact references in tool history are observations, not eligible citation
IDs. An empty verified evidence array requires an empty citation array. Runtime's
known-evidence validation remains the enforcement boundary.

## Dispatch And Completion Evidence

`await adapter.verify_prepared_step(identity, step)` is a read-only callback for
ModelGateway inside that adapter's active graph segment. It requires the original
verified dispatch position to end at request_once, checks the actual nested
checkpoint chain and original model request/step, and refuses pending results,
errors, human control, changed positions or a stop during the final read. A
historical model_step in any other node does not qualify. A stopped adapter must
be replaced and advanced under A's normal coordination before a new request.

`await adapter.verify_completion_candidate(expected, candidate_ref)` requires an
already stopped adapter with no active or uncertain writers. It checks the exact
root completion_gate position, stored candidate reference and absence of pending
writes. It is not a terminal transaction or a business result verification. A
still checks the registered report, current acceptance, control, claims and every
external writer before committing a terminal Run. Both methods raise GraphConflict
on failure and leave the frozen GraphPort/GraphPosition unchanged.

`await adapter.inspect_stopped_boundary(expected)` implements the independent
plain `StoppedBoundaryReader` port. It returns the same exact position with an
optional root completion candidate or nested retry task/PreparedModelStep/
ModelOutcome. It never invokes readiness, resumes a wait, requests a model or
writes a checkpoint. The adapter must be stopped with drained writers; actual
pending writes, errors, unresolved children and changed store bindings reject.
HITL positions use the existing wait inspection instead. A completed child may
remain attached while its parent wrapper awaits resumption; its exact original
namespace, identity, checkpoint and lack of tasks/interrupts/pending writes must
be verified before this is treated as an ordinary boundary.
An uncalled nested graph instead has the SDK's exact empty StateSnapshot without
a checkpoint ID. It is accepted only with the original saver/thread/derived task
namespace, no parent writes, and no checkpoints or writes in that namespace or
any descendant. The read runs under the original driver and saver lock and joins
actual SQLite work on cancellation. This is not evidence that an unknown prior
execution never happened, nor permission to retire or restart it.

After an original resume, unfinished wrappers may still retain the propagated
interrupt while their Human child is stopped at post_wait_boundary. The reader
accepts that specific current chain only after checking every original wrapper
task/namespace/parent map and its single interrupt write, then the direct
await_human predecessor's exact resume target, interrupt, consumption and branch
writes. Complete channel state and the pinned channel scheduling transition must
match. Unknown writes, missing receipts, mismatched bindings and another child
position reject. Read cancellation preserves the original driver until actual
drain. These are graph consumption facts, not business confirmation or approval.
Later ToolCycle boundaries use a separate bounded backwards read of consecutive
original parents. Every supported intervening node must retain its complete
task writes, exact resulting state and channel scheduling. The original approval
must bind its completed Human child, post-wait return and await/resume receipt.
The fixed group and ancestor namespace/identity cannot change. A new approval's
prepared recheck_wait_entry child is independently bound to that call's request;
an old consumption cannot authorize the new call. A later unentered withdrawal
must retain its exact preparation, recheck or original-await withdrawal,
settlement, post-wait return and wrapper output. It carries no consumption or
resume, and its completed wrapper never anchors the old interrupt proof: the
reader continues back to the original consumed approval. The history bound is
2048 checkpoints. Other unproven child states remain rejected. Inspection never
calls runtime to approve, settle a business wait or execute a tool.

`control_status` is `verified`, `not_control` or `unverified`. Only `verified`
carries `control_reason` and the original `control_task`. Verification follows
two exact root parent checkpoints, consecutive loop metadata, the original
control-boundary task's transition write, and the preceding task's explicit
reason/route writes. An inherited nonempty root field is insufficient. In
particular the current human wrapper writes wait_route rather than a fresh
control_reason, so its control return is explicitly unverified. A missing or
unsupported lineage cannot authorize a guessed cause. Runtime remains
responsible for retry timing, receipts, admission and every business terminal
decision; these local facts are neither a published wire DTO nor a new epoch
recovery proof. Stopping before control_boundary runs is not_control; the empty
node must first produce its original input_sync boundary before a current
control reason can be verified.
An ordinary human return directly to input_sync is not_control only when its
exact completed child and original wrapper's wait_route, consumption and branch
writes match the new root state. A stale inherited control_reason cannot change
that classification, and missing or changed return evidence is unverified.

`await adapter.inspect_completion_continuation(origin, candidate_ref=...,
continuation_id=...)` implements the separate plain
`CompletionContinuationInspector`. The stopped original adapter reads either
the exact saved continuation update (`prepared`) or its single following
completion_gate checkpoint at input_sync (`applied`). The proof carries original,
prepared and current GraphPosition values, candidate and continuation IDs. It
does not update state, execute the gate, grant a continuation, or retire an
unknown graph operation. A must bind its original business reservation and
confirm the actual result independently.

Inspection verifies the pinned engine/saver versions, root identity, consecutive
parent checkpoints, original task writes, complete channel values and the exact
channel-version/scheduling changes. Only the three continuation update fields
and the following gate's trigger/branch transition may change. Pending writes
without their successor checkpoint, changed sources/cursors, errors, missing
receipts, incompatible versions and positions beyond that two-checkpoint window
reject. The same live store and exclusive driver ownership protect the read;
cancelled waiters leave the actual read owned until drain. This is a same-epoch
local proof, not authorization to migrate an old owner or edit SQLite directly.
The existing advance operation is unchanged; A51 does not yet consume this proof.

Observation counters use the immutable tool group reference followed by
`:observation`. Runtime verifies the original group/result and current sources
again in the counter transaction. Reentering the same group cannot create a
second event by changing its evidence reference; conflicting progress digests
are rejected. Composition must use a distinct graph version when upgrading from
the earlier evidence-reference event algorithm. Existing frozen DTOs are unchanged.

## Question Comparison

`role_output.question_comparison_digest(proposal)` validates the complete
registered question proposal, including publishability, then hashes its prompt,
response schema and allow-skip flag under `devflow.question-comparison.v1`.
Assigned question keys and source context are excluded from comparison. Wording,
schema constraints and array order remain exact; only object key order is
canonicalized. The original proposal and its source binding remain authoritative.

RunGraph requires `await runtime.question_comparison_digest(identity, decision)`
and checks that it returns a canonical SHA-256 digest before counting or preparing
a wait. Runtime reads the registered content and rechecks it in the ledger
transaction. The event identity remains `model_step_id + ':question'`; neither
missing capability nor malformed digest falls back to a question key. Composition
must fix a new graph version before using this comparison algorithm. Earlier
graphs and counters cannot silently adopt its different meaning.
