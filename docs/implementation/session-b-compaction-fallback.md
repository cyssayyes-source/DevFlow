# B144: Original-Input Compaction Fallback Proposal

Status: design handoff only. No new port, graph version, receipt, runtime
behavior or production capability is implemented by this round.

## Verified Current Boundary

Base `0aaba29` includes A109 `a1f5ea9`. Design 11 section 6.5 and the B
compaction contract require preserving original sources and continuing only
when their original representation remains valid and fits. Same-step retryable
transport failures must remain retries, without another logical summary step.

The current root `compactor_wrapper` preserves the complete summary request,
logical preparation and outcome separately from the ordinary `model_request`.
Accepted outcomes stop at `compaction_ready`; other completed outcomes stop at
`compaction_result`; logical limits stop at `compaction_limit`. A retry_wait
cannot be returned as a completed child result. State11's successor route
requires an accepted summary and an existing successor registration.

`CompactionReadyService` accepts only the original accepted exchange and maps
candidate validation failure to COMPACTION_CANDIDATE_INVALID. This error alone
does not prove whether the original stored exchange is intact. Replacement
evaluation separately distinguishes useful, no_benefit and capacity_exceeded.
Successor registration correctly refuses the latter two.

The inspected A110 draft in `a110-compaction-driver` only coordinates existing
ready/evaluation/successor/adoption services. Its non-useful/unavailable branches
refuse advancement. It does not implement fallback or claim to do so. This
proposal does not modify that worktree or duplicate replacement measurement.

## Decision Rules

| Original observation | Required behavior |
| --- | --- |
| Retryable physical failure / retry_wait | Original summary step and retry receipt; no fallback or new summary step |
| Accepted, validated, useful candidate | Existing explicit successor preparation/adoption path |
| Accepted complete output, but summary schema/factual validation fails | A may register fallback only after independently verifying original request/result/artifact/retirement integrity |
| Original final nonretryable unavailable, including terminal length/tools rejection | A must positively verify original settled outcome, response evidence when present, and retirement before considering fallback |
| Valid candidate with no_benefit or capacity_exceeded | A may bind the original evaluation and preserve all ready/evaluation evidence, without a successor |
| Stale source/input, pause, cancel, revoked authority, storage fault, unknown retirement | No continuation inferred from the error; existing control/source/recovery policy applies |
| Logical summary limit or no ordinary task slot remains | Existing typed limit; no replacement step or promised extra slot |

A rejected candidate never becomes a valid historical source. Optional damaged
source omission, if supported later, requires an explicit new selection and
context; it is not permission to send the old fixed context. Source corruption
must not be reclassified by catching a broad AdmissionDenied or ValueError.

## Minimal Proposed Port

The names below are proposals for one A/B confirmation, not published APIs.
Use a new explicit compiler/version/state/marker; allocate their values only
with implementation. Do not reinterpret state9/10/11 checkpoints.

Proposed frozen `CompactionFallback` fields:

- `result: StoppedCompactionResult`: complete original boundary, summary
  request, logical preparation, outcome and optional retry resolution.
- `original_input_ref: ArtifactRef`: A97's original ordinary task input, not
  `CompactionRequest.context_ref` (which is the summary input).
- `decision_ref: str`: A's immutable fallback receipt identity, not an artifact
  permission or caller-selected policy flag.

A's receipt binds the reason and supporting accepted/failed/evaluation facts,
original ordinary assembly/dispatch/meter/source/config, and absence of a
conflicting successor/link/adoption. The graph does not classify errors or
reconstruct that business evidence. The DTO should not copy those facts into
another mutable authority. Its original request is
`result.request.original_request`; no second ordinary request ID is allocated.

Proposed active hook:

```python
async def load_compaction_fallback(
    identity: GraphIdentity, result: StoppedCompactionResult,
) -> CompactionFallback: ...
```

Missing receipt refuses. Returning None, a bool or an exception must never
select an ordinary fallback. A separate routing decision must explicitly choose
the existing useful-successor path versus this registered fallback path; the
exact routing DTO should be agreed with A before coding, not inferred from a
missing successor or failed ready.register call.

At the fallback node, B supplies active original-dispatch/parent-chain proof
binding the full stopped result. The next static stop retains the complete
fallback receipt in a dedicated channel before ordinary model preparation.
That preparation uses the original ordinary request. A rechecks the receipt,
current sources/control, exact original input and normal logical admission.
The prepared step must match original_input_ref; a typed limit creates no
step. Original compactor fields remain intact for replay/audit.

Before request_once and retry_gate, the new reader must prove the original
fallback transition and retained full receipt in addition to the ordinary
step/outcome. Existing generic request proof alone is not evidence that a
fallback was authorized. A retains final send and retry transaction fences;
neither a stopped DTO nor a reader result independently permits sending.

## Persistence And Recovery

The summary request, all physical attempts and measured usage remain in their
original records. No count is refunded. The ordinary task counts once under its
own original request; replay uses the existing logical receipt. A fallback is
not summary adoption and creates no compaction successor or link.

A must suppress a fresh logical summary over the same unchanged selection,
source validity, coverage and policy after a terminal failed/no-benefit
decision. A per-ordinary-request receipt alone is insufficient if a later role
request can choose identical history again. The existing same-step retry
policy remains independent. The precise selection key is A-owned and must be
fixed before enabling this route.

Receipt committed before checkpoint: reload the exact original decision.
Fallback checkpoint saved before ordinary preparation: repeat only admission
and original preparation. Ordinary step committed before checkpoint: reuse
the original logical receipt/input. New guidance or source change after a
fallback receipt still prevents a stale send; historical receipt readability
does not grant current authority. Cross-epoch recovery remains unchanged.

## Next Acceptance

1. A confirms routing/receipt ownership and original-input/source suppression
   semantics; B then implements the independent plain codec/compiler/readers.
2. Real saver tests cover exact two boundary types, malformed/foreign receipt,
   changed parent/namespace/pending writes, cancellation ownership, and reopen.
3. Actual A-ledger consumers cover schema rejection, non-useful/capacity
   evaluation and terminal unavailable, preserving all original usage/rows.
4. Positive original-input continuation and typed limit both keep the summary
   count, avoid another summary request, and do not create successor/adoption.
5. Same-step retry, corrupted stored evidence, source/control changes and
   conflicting adopted successor explicitly cannot become fallback.

This round inspected code and the stated design/contract, with no execution
tests because no production/test code changed. No SDK request, dependency,
credential access, frozen schema, public capability or B6 activation. Semantic
task comparison and production Owner/pump acceptance remain outstanding.
