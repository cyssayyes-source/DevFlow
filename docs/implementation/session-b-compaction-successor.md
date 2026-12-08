# B134: Compaction Successor Link Boundary

Status: source-based design, with the new request identity agreed by A and B.
No successor DTO, codec, compiler, reader or schema is implemented by this
round. A105 must first fix the complete successor input/manifest/source
binding. B6 remains disabled.

## Stable Baseline

- B129 `b2f2295` provides the explicit state9 compactor branch and its exact
  active/stopped readers. Its accepted result stops at an inert
  `compaction_ready`; that node name grants no business ready or adoption.
- A102 `d884d96` provides the original accepted exchange; B132 `958b8c3`
  validates and renders its complete candidate. B133 `e2dc099` consumes that
  exchange with original failed/cancelled facts preserved as historical data.
- A103 `bfe4e39` registers ready facts and immutable candidate/history/evidence
  artifacts. A104 `9673e45` measures the exact whole-unit replacement and
  registers input/evaluation audit artifacts. Neither registers a sendable
  successor or proves adoption.

The implementation evidence for A104 is maintained in
[session-a-compaction-replacement.md](session-a-compaction-replacement.md).
This round reads its interface and source; it does not repeat or claim A's
Provider/runtime tests. The publication order remains the one in
[design 11, section 6.4](../design/11-memory-context-compaction.md).

## Identity Decision

The successor gets a new `ModelRoleRequest.request_id`, allocated by A from
an immutable successor registration. Its role and purpose_ref must equal
`CompactionRequest.original_request` exactly. It cannot use the summary
request's compactor role or selection purpose. The original root request,
original agent_role_requests row and original context remain unchanged.

This distinction is required by existing implementation, not merely naming:

| Existing binding | Consequence for the successor |
| --- | --- |
| `AgentRuntimeService._build` uses the role request ID as assembly_id | Replacing input under that same ID would conflict with its original immutable assembly. |
| `AgentRuntimeService._read_step` requires the original request/step ID and role | A derived task needs an explicit preparation path; it cannot silently enter ordinary preparation with a different input. |
| `LogicalModelSteps._request` requires the original agent_role_requests row | A must add an explicit successor registration lookup and preserve its original role-row binding. |
| `agent_context_bindings.source_ref` is unique | A must bind the original role-state snapshot, preserving its mandatory bytes, rather than clone or relabel that snapshot as a new role request. |
| Frozen context.v2 requires model_compaction_enabled=false | A successor needs an independent versioned manifest/association. A104's audit input is not an old-context registration. |

A confirmed this identity direction and owns the new record's relation to the
original role row, plan step, basis, source versions and configuration. The
successor must not create a second planner/actor event or new purpose merely
because its input representation changes. Its actual accepted response still
follows the original role's decision validation and task routing.

A105's agreed direction uses a separate compaction_successors registration and
`devflow.compaction-successor-manifest.v1`. The complete model.v2 input reuses
A104's exact replacement bytes. All original sources remain dependencies;
introducing a summary source must not erase their validity requirements. This
pending registration writes no generic context, model step or adopted record.
These are interface decisions, not a claim that A105 is already delivered.

## Proposed Plain Values

Names below describe proposed internal values, not callable APIs or finalized
Python fields. Their serialized shape and complete input binding wait for
A105; this document does not allocate a graph version, state number or schema.

| Value | Required relationship |
| --- | --- |
| CompactionSuccessorRequest | Complete original CompactionRequest; new ordinary request; exact original ready and useful evaluation; new input/manifest/source registration with immutable binding. |
| PreparedCompactionLink | The complete registered successor plus its exact PreparedLogicalModel. Its step input ID/hash must equal the registered successor input. |
| StoppedCompactionLink | Exact stopped position, original link-producing task/parent lineage, complete link, and the original accepted compactor relation. |
| AdoptedCompaction | A's immutable confirmation of that exact link and original stopped proof. A receipt or digest alone is not fresh send authority. |

The link cannot be represented by only ready_ref, candidate hash, a step ID,
or a caller-supplied input hash. A105 will supply the complete ready/evaluation,
input/manifest and preparation binding once. B will validate that value as a
whole; it will not manufacture metadata absent from A's registration.

The new successor request preserves its original role/purpose, but a proposed
link validator must also compare the entire CompactionRequest and complete
PreparedLogicalModel. Changing the epoch, graph identity, original task,
summary request, limits_ref, logical ordinal or any immutable artifact
metadata must fail. Shape validation proves no current source validity or
business adoption.

## Execution Order

1. Stop and drain the original compactor result. A registers ready and evaluates
   replacement through its original reader and retained worker. `no_benefit`
   or `capacity_exceeded` is not promoted to a useful replacement or an
   adoption. Storage and source failures retain their existing classifications.
2. A fixes the complete new successor input/manifest/source registration and
   ordinary request. Its preparation must be conditional on the original
   task, ready/evaluation and current controls. Registration alone sends
   nothing and does not prove a checkpoint link.
3. A newly admitted graph node obtains that exact successor and commits its
   logical step through A's explicit preparation capability. The graph checks
   the typed result, then saves the complete link on its original checkpoint
   chain. It performs no model or tool I/O in this segment.
4. The graph stops before an adoption/send gate. The original driver is
   stopped and drained. B reads the exact saved link and its producer lineage;
   A conditionally confirms adoption outside the graph under its current
   owner/control/source barriers.
5. A later admitted segment requires the original adopted binding, then uses
   the already prepared successor step. The actual request_once and retry_gate
   each require a dedicated active link proof and A's final current checks.
   Neither graph preparation nor a previous adoption check replaces the final
   model-send gate.

The existing ordinary ModelCall starts by preparing a step. A linked successor
must not call that path again, overwrite the root ordinary request, or let an
old verifier accept it by matching role alone. Reuse of request_once,
validate_result and existing retry logic is desirable, but the entry and
verifier must explicitly consume the saved successor preparation.

The new compiler/profile must opt into its own graph/state/marker. Old state9
retains its inert result gates; no saved checkpoint or existing Run changes
interpretation. A missing ready/evaluation/registration remains an explicit
stopped or refused disposition. It must not accidentally route to a send.
The exact no-benefit fallback is a separate A decision, not an exception
catch-all in this link path.

## Evidence And Counting

The stopped reader must prove the actual original link producer, parent
checkpoint, task ID, namespace, complete writes and channel versions. It must
reject foreign or changed data, unresolved errors/interrupts, pending writers,
or an arbitrary historical checkpoint containing similar fields. Reads and
cancellation retain the existing saver lease and actual task until joined.
Reentry may reuse a proven inert boundary, but cannot invent a missing producer.

The active successor reader must verify the original retained driver and
reserved segment at request_once or retry_gate, the complete saved link and
child preparation, and the original retry outcome where applicable. It returns
the exact GraphPosition for A's transaction comparison. It does not establish
that A has adopted the link or that current source/control checks still pass.

The compactor has already consumed one logical step. The successor consumes
one additional logical step only when A commits its actual preparation.
Replays and physical attempt retries reuse that same step/receipt. The
original task whose context was inspected before compaction must not also be
counted as a separate prepared model step.

If the compactor used the last slot, A returns ModelLoopLimit for the new
successor request with the exact original limits/count. A registration/audit
may exist, but there is no successor step, PreparedCompactionLink or adopted
record. The graph stores a typed limit at a distinct proven boundary for A's
normal limit handling. It does not claim the original task succeeded, send a
request, refund the summary count or add an implicit retry cap.

## Recovery Obligations

| Durable window | Required handling |
| --- | --- |
| Successor registration exists, no step | Reuse the original new request and bytes; source/control checks still apply. |
| Step/count committed, graph link not saved | Reuse the exact step/ordinal/receipt where recovery is admitted; send remains closed. An unknown graph segment stays unknown. |
| Link saved, adoption not committed | Inspect the original stopped link and conditionally confirm; do not prepare or summarize again. |
| Adoption committed, next graph write absent | Read the original adoption against the same link; do not create another context or step. |
| Pause, cancellation, pending guidance or source withdrawal before send | Preserve original artifacts/counts; current control/source gates prevent a stale send or new adoption. |
| Successor request retries | Keep the entire original link, prepared step and retry outcome; do not fall back to the ordinary source verifier or recount. |
| Corrupt/missing receipt, original source or checkpoint | Preserve the fault/recovery distinction; neither fallback input nor a new adapter proves the old writer stopped. |
| Previous epoch with execution history | Existing recovery restrictions remain; this feature provides no checkpoint migration or new-epoch authority. |

## Next Implementation Boundary

A105 first supplies the final independent manifest/registration binding and
its pure DTO shape. A owns registration, logical counting, current source
checks, adoption and send/retry admission. B then owns its strict loaded-value
codec, explicit compiler and stopped/active proof readers. The existing
GraphPort and frozen context/agent schemas are not broadened in place.

Focused future verification should cover whole-binding mutation, old-version
refusal, last-slot typed limit, exact read-only link replay, commit/save and
adopt/save windows, controls/source races, and cancellation of retained reads.
Same-step retry must retain its link. Only after those boundaries are implemented
should a short real Gateway/Provider consumer join the stages; there is no
reason to repeat the existing transport matrix for this design round.

Verification for B134 is source inspection of the referenced graph, model-call,
context and logical-step paths plus A's identity confirmation. This is a
documentation-only handoff: no tests, type checks, independent review, live
requests, schema publication or behavior changes are claimed. Shared
run_graph/ledger repair edits were left to their existing owner.
