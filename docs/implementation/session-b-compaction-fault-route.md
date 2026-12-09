# B170: Explicit Final Summary Fault Route

Original B170 status: design only. B172 below delivers candidate plain ports and
an independent codec after stable A121/A122. No compiler, live reader, profile
or fallback permission is published by this document's recorded B rounds.

## Existing Facts

The current compactor wrapper preserves the ordinary request separately from
the complete summary request/preparation/outcome/retry channels. Accepted output
stops at compaction_ready, nonaccepted output at compaction_result, and logical
limits at compaction_limit. A retry_wait cannot finish that child. The stopped
compaction reader already distinguishes those exact gates and original child
transitions; this is checkpoint evidence, not proof of settled business failure.

State12 continuation and its fallback codec accept only accepted summary facts.
In particular, compaction_fallback_documents._result requires compaction_ready
and outcome.kind=accepted. Historical-route inspection likewise requires that
accepted gate. The new behavior cannot be obtained by allowing arbitrary
nonaccepted outcomes in these old validators.

ModelOutcome.unavailable may represent MODEL_ATTEMPT_UNSETTLED or
MODEL_RETIREMENT_UNVERIFIED. Neither is a final safe failure. A fault value is
also insufficient by itself: only A's positively verified original business
evidence and immutable decision may authorize the proposed route.

## Proposed Version And Topology

Reserve provisionally, subject to A121's final handoff:

- graph: devflow-run-graph-compaction-fault-v1;
- state:13;
- marker/document protocol: compaction-fault.v1;
- compiler: compile_compaction_fault_run_graph.

No current version13 or matching names were found in the inspected source and
implementation documents. These names are proposals, not implemented constants.
State9/10/11/12 checkpoints and their compilers retain their current behavior.
No identity rewriting, checkpoint migration or automatic profile upgrade.

The new graph preserves the accepted-summary successor/fallback flow and adds
one separate path:

1. The completed summary child stops at the original root compaction_result,
   retaining its exact nonretryable fault outcome. Nothing sends here.
2. While the original driver is stopped, A inspects that result, verifies its
   final attempt/retirement/current sources/control/original input capacity and
   records an explicit fallback decision. Failure or absence keeps the gate closed.
3. A admits the next original graph segment. The active compaction_result node
   calls the dedicated loader below. Only a complete registered decision permits
   the explicit failed_fallback branch. No None, boolean, missing successor,
   exception or error-code-only test selects the branch.
4. The failed_fallback child stops before prepare_failed_fallback_step. A rechecks
   the original decision and active proof and counts/reuses the ordinary task
   through its existing logical-step transaction.
5. A typed limit goes to a distinct failed_fallback_limit root boundary with no
   ordinary step, prepared model or send. Otherwise retain the complete prepared
   decision and stop before request_once. Retry stays on that same ordinary step.
6. The ordinary result returns to the existing role-dispatch path. Original
   summary channels remain unchanged; its fault is not promoted to accepted
   output, ready history or successor/adoption.

An earlier summary retry may have a valid ready receipt before the final fault.
Preserve that receipt and the final distinct attempt. Requiring no unresolved
current retry does not justify deleting history or requiring retry_resolution=None.

## Minimal Proposed Data And Hooks

Reuse the existing immutable data shapes without changing their old codec:

```python
CompactionFallback(result, original_input_ref, decision_ref)
PreparedCompactionFallback(fallback, preparation)
```

The new independent bounded document codec validates the explicit version13
identity/marker and the exact origin gate/outcome pairing. It can represent
accepted-path facts at compaction_ready or fault-path facts at compaction_result,
but the dedicated fault loader only returns the latter. Old state12 codecs keep
rejecting fault outcomes and new identities. Do not rewrite fields or versions
to reuse an old validator. A121 must fix the decision_ref format before this
codec is implemented; a syntactically valid reference is never authorization.

New plain runtime protocol, separate from the accepted-path protocol:

```python
async def load_failed_compaction_fallback(
    identity: GraphIdentity, request: CompactionRequest,
) -> CompactionFallback: ...

async def prepare_failed_fallback_step(
    identity: GraphIdentity, fallback: CompactionFallback,
) -> PreparedLogicalModel | ModelLoopLimit: ...
```

The loader reads A's original full decision by the summary request, then proves
its live gate using the complete result, not just its request ID. The graph checks
that result against all retained original summary fields and ordinary request.
The input ref remains the original ordinary context, not the summary input.
The original summary step/count is retained. No new ordinary request ID, restored
slot, independent budget ledger or arbitrary replacement source is introduced.

New reader methods on an independent protocol; old GraphPort stays unchanged:

```python
async def verify_failed_compaction_continuation(
    identity: GraphIdentity, result: StoppedCompactionResult,
) -> GraphPosition: ...

async def verify_failed_fallback_preparation(
    identity: GraphIdentity, fallback: CompactionFallback,
) -> GraphPosition: ...

async def verify_failed_fallback_step(
    identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
    outcome: ModelOutcome | None = None,
) -> GraphPosition: ...
```

The first proves active root compaction_result with complete original fault
lineage under the reserved dispatch. It does not treat an active driver as
stopped merely because the value type is named StoppedCompactionResult. The
second proves failed_fallback/prepare_failed_fallback_step and its exact route.
The third proves request_once, or retry_gate with the original ordinary retry
outcome. A keeps the actual reader/worker alive through cancellation and compares
the proof with its reserved segment before and after business work.

Readers must verify the actual saver/version, original identity/dispatch,
root and child namespace/task/checkpoint/parent, complete node writes and branch,
and stable original owner before/after I/O. Only the expected completed route
writes may exist in historical inspection; error/interrupt/foreign pending work
is not tolerated. Final send and retry still require A's current business fences.

Use dedicated fault-route channels for the decision, preparation and result so
accepted-route channels cannot accidentally supply authority. Clear them at each
new ordinary role request. Update stopped boundary/loop-limit readers explicitly
for version13; no permissive version ranges or inferred branch from nonempty state.

## Required Verification Before Implementation Is Published

- Actual saver fault result -> original registered decision -> preparation stop;
  missing/foreign/changed decision must leave the original gate closed.
- Reject unavailable/stale/retry_wait/accepted on the fault path; preserve exact
  final attempt and prior ready retry receipt where present. A tests eligible
  error codes, retirement, original request/result artifacts and current policy.
- Reject old versions, forged parent/task/branch, changed summary or ordinary
  input, conflicting accepted/fault route values and pending error writes.
- Preserve original decision/count through preparation checkpoint loss and
  replay; typed limit has no ordinary step or request and does not refund summary.
- Prove ordinary request_once/retry gates under the new fault ancestry; same-step
  retry must not create another summary or logical task.
- Actual reader cancellation/stop must retain the original I/O owner. A covers
  transactional source/control races, send/cleanup and final termination.

Use focused saver/port tests and A's stable failure evidence fixture; do not
repeat an existing Provider matrix to establish this graph-only extension.
The stable producer handoff must supply the allowlist, request/result/retirement
binding, original decision lookup/format and replay/suppression behavior. Until
then the proposal creates no executable path or public B6 capability.

## B171: A121 Evidence And State12 Isolation

A121 eeeab16 now supplies StoppedCompactionFailure.inspect(expected), returning
InspectedCompactionFailure. Its policy retired-summary-response-invalid.v1 is
limited to MODEL_RESPONSE_INVALID with an original fault naming its final
attempt. The inspector checks the failed step/latest attempt, complete original
request/result, same-worker/epoch positive retirement, no unretired Run attempt,
no current/accepted/retry state, initial usage evidence, current source/control,
original material/input and any registered response bytes. A missing response
reference can be legitimate; it must not be replaced by invented response data.
An original ready retry may precede the final fault and remains bound to its
receipt. These checks agree with the proposal's distinction between failure
facts and continuation permission.

The new B consumer tests.agent.test_compaction_fault_isolation uses the actual
state12 saver/Gateway and offline ChatOpenAI to produce the retired failure,
then reads it through A121. The old state12 fallback codec rejects these facts
even with an otherwise hash-shaped decision reference. The old continuation
function rejects before calling its loader; the actual CompactionRunBoundary
refuses COMPACTION_RESULT_UNAVAILABLE. Reinspection is identical. Business
records, original checkpoints/writes, logical count1 and claim remain unchanged;
no ready/fallback/successor/adoption appears. Only one summary request and one
original transport close occur. Shared health remains healthy.

```powershell
& .venv/Scripts/python.exe -m unittest -v tests.agent.test_compaction_fault_isolation
```

First run one test30.177s/no skips passed. The SQL-created Run/source and offline
response are explicit fixtures; actual graph/source/attempt/retirement services
are consumed. The ordinary input ref is real, but the test's hash-shaped decision
ref is deliberately unregistered and never authorizes an operation. No producer
matrix was repeated and no production implementation changed. Shared unrelated
storage/model cleanup edits remain outside B's commit; no immutable-build or
installed claim. All command sessions ended, with no paid call or new worktree.

A121 does not persist a fallback decision or suppression record and does not
prove original ordinary-input capacity. Its evidence digest/retirement ref is
not a decision_ref. Those business interfaces must still be fixed before the
proposed state13 codec/route can be implemented and consumed. State12 remains
accepted-summary-only; no profile or graph selection changed in B171.

## B172: Candidate Ports And Independent Codec

A122 f817ebf now fixes the actual persisted failure decision and ordinary input
capacity check. Its RegisteredCompactionFallback has disposition summary_failed,
evidence_code MODEL_RESPONSE_INVALID and decision_ref compaction_fallback_ plus
the complete binding SHA256. The failure evidence/decision/suppression receipt
is atomically registered, but loading it alone is not active route authority.
No A122 service tests were repeated in this round.

Implemented candidate modules:

- runtime/ports/compaction_fault.py fixes FAULT_GRAPH_VERSION to
  devflow-run-graph-compaction-fault-v1, FAULT_STATE_VERSION=13 and
  FAULT_PROTOCOL=compaction-fault.v1; CompactionFaultRuntime and
  CompactionFaultCheckpointReader use the two runtime/three reader signatures
  proposed above. No concrete runtime or reader is supplied by these protocols.
- agent/compaction_fault_documents.py provides encode_compaction_fault_document
  and decode_compaction_fault_document(content, expected_type=...). It uses the
  unchanged CompactionFallback/PreparedCompactionFallback shapes and reuses
  existing bounded structural helpers. It never changes an identity or invokes
  the old accepted-summary decoder to validate a rewritten version.

The new envelope accepts only exact state13 identity bindings. Accepted outcomes
require compaction_ready; faults require compaction_result, an original attempt
ID and exactly MODEL_RESPONSE_INVALID. It preserves prior ready retry facts,
requires different prior/final attempt IDs, rejects unavailable/stale/retry_wait,
and retains original request/summary input and independent ordinary input.
Prepared ordinary values require the same limits and a later ordinal, preserving
the summary count. Last-slot pending decisions remain representable without a
prepared ordinary step; ModelLoopLimit cannot masquerade as preparation.

The prefix/hash check matches A122's data format but authenticates nothing.
Positive retirement, artifact existence, receipt binding, current capacity and
source/control remain A checks. A missing remote response is not fabricated.
Old state12 codec and behavior are unchanged and reject new envelopes/identities;
the new codec rejects old ones. The future fault loader must additionally select
only fault data; an accepted value belongs to the separate accepted route.

Validation on the existing environment:

```powershell
& .venv/Scripts/python.exe -m unittest -v tests.agent.test_compaction_fault_documents tests.agent.test_compaction_fallback_documents
& .venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/ports/compaction_fault.py backend/src/devflow/agent/compaction_fault_documents.py
& .venv/Scripts/python.exe -m unittest -v tests.integration.test_architecture
```

First run22 tests8.138s/no skips (10 new/12 existing); architecture4 tests1.282s
passed; strict2 modules passed. Synthetic bindings cover exact fields, parser
bounds/duplicate members/types, full origin/tasks, cross-version refusal,
unregistered opaque references, retry history, input substitution and slot limits.
They prove data validation, not live ancestry or real model execution. No test
failure, production profile/compiler change, SDK call, dependency, new worktree
or public schema release. Commands ended. Actual state13 compiler, live readers,
A active route/preparation/send and Owner selection remain future work.
