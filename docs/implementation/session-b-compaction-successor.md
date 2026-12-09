# B134: Compaction Successor Link Boundary

Status: B136 supplies plain ports/codec and B137 `6f9a085` implements the
state10 preparation compiler/readers, now consumed by A107 `911c318`.
B138 adds the independent state11 adoption-hook/send/retry candidate below.
State10 remains prepare-only. A105 `7ef8200` and A106 `efd1319` provide the
original pending registration and its current record verification. No public
schema or profile is published by B; B6 remains disabled. Earlier sections
retain their historical proposals; the later round sections state delivery.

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

## B136: Plain Link And Bounded Codec

The independent [compaction_link.py](../../backend/src/devflow/runtime/ports/compaction_link.py)
now defines the agreed candidate constants:

- `SUCCESSOR_GRAPH_VERSION = "devflow-run-graph-compaction-successor-v1"`
- `SUCCESSOR_STATE_VERSION = 10`
- `SUCCESSOR_PROTOCOL = "compaction-successor.v1"`

It defines frozen `PreparedCompactionLink(successor, preparation)` and
`StoppedCompactionLink(position, origin, link)` values. The first contains the
complete A105 `CompactionSuccessor` and `PreparedLogicalModel`. The second is
only a result type for the future actual reader; constructing it proves no
stopped writer or lineage. It is intentionally not accepted by the new codec.

`CompactionSuccessorRuntime` specifies these async methods:

```python
load_compaction_successor(identity, request: CompactionRequest) -> CompactionSuccessor
prepare_successor_step(identity, successor: CompactionSuccessor) -> PreparedLogicalModel | ModelLoopLimit
```

Loading has no `None` fallback. Runtime must refuse absent registration. A
typed limit contains no prepared link. Adoption's business return value is
not yet fixed; this round does not invent an adoption method or default grant.

`CompactionSuccessorCheckpointReader` inherits all four existing compactor
reader methods and specifies these additional async methods:

```python
verify_successor_route(identity, request: CompactionRequest) -> GraphPosition
verify_successor_preparation(identity, successor: CompactionSuccessor) -> GraphPosition
inspect_compaction_link(expected: GraphPosition) -> StoppedCompactionLink
verify_successor_step(identity, link: PreparedCompactionLink, *, outcome=None) -> GraphPosition
```

The planned route is exact active root `compaction_ready`; preparation is
`successor/prepare_successor_step`; stopped link inspection is at
`successor_adoption_gate`. Step verification selects exact `request_once`, or
`retry_gate` with the full original outcome. These are ordinary Protocols,
not implemented readers or additions to frozen GraphPort.

[compaction_link_documents.py](../../backend/src/devflow/agent/compaction_link_documents.py)
provides `encode_compaction_link_document(value)` and
`decode_compaction_link_document(content, *, expected_type=None)`. The only
supported types are `CompactionSuccessor` and `PreparedCompactionLink`. The
internal canonical JSON envelope has exact `schema_version=1`, protocol,
type and value fields. It is capped at 1 MiB and uses existing graph/agent/
context validators, duplicate-member rejection and bounded typed traversal.
Invalid input yields the fixed `COMPACTION_LINK_DOCUMENT_INVALID` error with
no echoed payload or chained exception.

Checks bind the distinct successor request to the original role/purpose,
retain all restricted refs and exact source/measurement values, verify the
guard's assembly and manifest, and require the original role-state snapshot
ID/hash in the source set. Conflicting metadata for one artifact ID is
rejected. Prepared identity/request and step input ID/hash must match the
successor exactly. Counts require exact integers; limits cannot masquerade as
prepared links. The context hash is not equated with the input file hash, and
provider request byte count is not equated with stored input size.

A state9 pending registration can round-trip as historical data. A prepared
link requires the exact state10 graph/version pair. Nothing rewrites the old
identity or migrates a checkpoint. A105's receipt prefix is checked against
its registration hash, but that hash covers A's larger original record and
cannot be recomputed from this DTO. Internally consistent changes to opaque
metadata can therefore decode; only comparison with the original runtime
record and artifact bytes can establish authenticity. The codec does not
claim useful replacement, current source validity, adoption or send authority.

### Verification

The new synthetic fixture suite covers deterministic complete round-trip,
opaque-data preservation, state9/state10 distinction, missing/extra fields at
every object, request/input/scope mismatch, typed limit rejection, source and
snapshot binding, immutable artifact conflicts, exact counts, malformed and
duplicate JSON, bounded/cyclic DTOs and unsupported subclasses. It performs
no model, artifact or database I/O. Initial 12 cases passed in 2.340s; final
results after adding the empty original summary-input ref case are recorded
in the B progress document.

Both new production modules passed strict nonincremental mypy. Four existing
architecture checks passed in 0.766s. An independent narrow review found no
blocking issue and separately exercised round-trip/binding rejection; it did
not verify actual saver lineage or execution. Shared run_graph/ledger repairs,
A106 business files, dependencies and frozen schemas remain outside this
commit. Next work is the explicit compiler and retained actual readers, then
A's adoption and final-send handshake. B6 remains closed.

Final focused result: 12 cases passed in 5.554s, no skips; both production
modules again passed strict nonincremental mypy. Commands:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_link_documents",verbosity=2)'
& .venv/Scripts/python.exe -m mypy --strict --no-incremental backend/src/devflow/runtime/ports/compaction_link.py backend/src/devflow/agent/compaction_link_documents.py
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.integration.test_architecture",verbosity=2)'
```

## B137: Actual State10 Preparation And Stopped Link

The explicit factory is
`devflow.agent.successor_run.compile_compaction_successor_run_graph(runtime,
saver, *, logical_runtime, retry_resolver, compaction_runtime,
successor_runtime, max_tool_calls)`. It requires B136's exact graph/state10
identity and marker. Shared RunGraph receives only an optional successor
branch; no old compiler, profile or frozen schema is changed to select it.

After A registers a successor at the original stopped `compaction_ready`, a
later admitted advance calls `load_compaction_successor(identity, request)`.
Missing registration refuses without fallback. The root saves the complete
bounded document and enters `successor/prepare_successor_step`. The child calls
`prepare_successor_step(identity, successor)`, checks its complete logical
receipt/input, saves the entire `PreparedCompactionLink`, and stops before
`successor_adoption_gate`. The root ordinary task request, role, purpose,
input cursor and accepted summary remain distinct and unchanged.

Executing the adoption gate explicitly raises `ModelGraphError`, and
`verify_successor_step` explicitly refuses. A108's adopted hook, actual
request_once/retry and completed task continuation are not implemented here.
Successful preparation cannot send or imply an adoption record. The four
original compactor readers now explicitly support state9 and state10 with
their exact marker/reset checks; state9 acquires no successor capability.

`DurableGraphAdapter` implements the following actual reader methods:

```python
verify_successor_route(identity, request) -> GraphPosition
verify_successor_preparation(identity, successor) -> GraphPosition
inspect_compaction_link(expected) -> StoppedCompactionLink
```

Active readers require the original driver/dispatch/store, clean pending
state and a final same-position check. They verify the accepted compactor's
entire original child result, exact route output and branch, unchanged root
state, child namespace/parent and initially empty preparation. Runtime must
still verify its current business source, original receipt and authorization.

Stopped inspection requires the original driver and writers to be drained.
It proves that ancestry plus the complete preparation output/channel-version
transition to the static adoption gate. `origin` reconstructs the original
root/child preparation position from those loaded records; the test compares
it with the actual earlier active proof. Reopening at the same identity can
reread without invoking nodes or writing rows. Cancelling a read waiter keeps
the actual read task and saver owner until drain. Serialized values cannot
substitute for these live facts.

If the summary used the last slot, the child retains the typed limit without
a link and returns to inert root `successor_limit`.
`StoppedModelLoopReader.inspect_model_loop_limit` delegates that exact state10
boundary to a reader proving the original child refusal and wrapper outputs.
Repeated inert advances add no preparation or request. Ordinary loop-limit
inspection remains separately supported.

The common compactor result proof is extracted for exact historical snapshots.
Only explicit `historical_route=True` permits state10's two complete original
successor-route writes; the caller also verifies their exact transition to the
current root. Normal stopped inspection still rejects pending root writes.
Nothing strips writes from or injects facts into checkpoint snapshots.

### Verification And Scope

`tests.agent.test_compaction_successor_run.SuccessorRunTests` and its
`SuccessorFixture` use the real compiler/tracked saver and a separate SQLite
deterministic receipt fixture. They do not implement A's actual source ledger,
adoption, Owner, Gateway or Provider. A107 should use its registered source
fixture with this factory and the exact callbacks, not treat these fixture
receipts as authorization.

Eight distinct new cases cover complete link/save/reopen and zero-write reads,
closed adoption/send, last-slot limit/inert replay, version and missing-record
refusal, changed complete route/preparation bindings, wrong prepared input,
stop during active proof before count, link/summary/parent/write mutation,
and cancellation retaining the original read. First run failed in 7.101s:
the new wrapper's base input schema dropped the successor field. Explicit
`SuccessorRunState` node input fixes it; the same case passed in 12.955s.
Six initial cases passed in 50.150s. Two additions plus the expanded parent
mutation case passed in 18.950s. State9/codec/architecture: 32 passed in 99.286s.
No skips. Seven production modules passed strict nonincremental mypy.

Commands used the main virtualenv from isolated worktree base b61cba6, with
`sys.path[:0]=["backend/src", "."]` for unittest imports. New suite module:
`tests.agent.test_compaction_successor_run`. Compatibility modules:
`tests.agent.test_compaction_run`, `tests.agent.test_compaction_link_documents`,
`tests.integration.test_architecture`. Strict targets: successor_run,
successor_boundary, graph_adapter, run_graph, model_loop_limit,
compaction_boundary and role_preparation.

Concurrent shared graph/ledger repairs were excluded. The implementation
subtask's two-module type check and three state9 tests (16.917s) are not an
independent review of the successor reader. There is no source withdrawal
matrix, actual adoption/send/retry, crash/takeover migration, full successor
task completion, credentials, paid call, dependency or public capability
change. B6 and the overall B goal remain open.

## B138: Explicit Adopted Successor Execution

Factory `agent.adopted_successor_run.compile_compaction_adopted_run_graph`
takes the B137 arguments plus the explicit `adoption_runtime` capability.
Its exact identity is `devflow-run-graph-compaction-adopted-v1`, state11,
with root/child marker `compaction-adopted.v1`. State10's compiler, stored
positions and closed adoption gate are unchanged; mixing either version's
compiler and identity is rejected. The full link uses the same bounded codec
and complete DTO, now explicitly accepting state11 without relabeling data.

After the original summary and complete successor preparation, the child
still stops at `successor_adoption_gate`. A's plain hook is:

```python
async def require_successor_adopted(identity, link: PreparedCompactionLink) -> None
```

Only normal `None` completion permits writing the original prepared model
fields and advancing to a separate static `request_once`. Preparation is
not repeated, and no attempt happens in that gate. This completed hook is
not a substitute for A's original adoption record, fresh source/control
checks or final transactional send permission. A must explicitly select the
new graph; an adoption row cannot change a state10 checkpoint's meaning.

`DurableGraphAdapter.verify_successor_step(identity, link, outcome=None)`
now supports only state11. `outcome=None` requires active `request_once`;
the full original retry outcome requires active `retry_gate`. The reader
proves the accepted-summary ancestry, complete successor registration,
original child parent/namespace, preparation and adoption transition. It
checks every intervening request/retry write, branch and channel version;
wait cannot authorize a request and ready binds the entire preceding outcome.
The same original step, ordinal, logical receipt and link survive all retries.
Ordinary prepared-step verification continues to reject successors.

The execution-history walk retains only its current and predecessor records.
Each verified predecessor strictly decrements the real checkpoint step until
the original adoption gate; it has no fixed retry/history-count cutoff.
Missing, cyclic or nonconsecutive lineage refuses. Long histories cost linear
reads and remain within the original retained driver operation; cancellation
cannot discard that work or release its saver ownership early.

Request, retry and result-validation actions are shared with the existing
ModelCall graph. No SDK adapter, retry algorithm or role validator is copied.
The completed child returns its actual model result and full link to ordinary
decision dispatch while preserving the original root role request. A typed
limit produces neither adoption fields nor a link/attempt and still returns
to the independently verified inert `successor_limit` gate.

### B138 Verification

`tests.agent.test_compaction_adopted_run.AdoptedSuccessorTests` uses the real
state11 compiler and tracked SQLite saver with deterministic separate-SQLite
receipts. `AdoptedFixture` is a graph consumer, not A's adoption authority.
No Provider/network/credential call is made. It covers the two separate stops,
same-identity reopen, accepted decision return with unchanged root request,
refused adoption, wait/ready/superseded, full-link/history/parent/write changes,
cancelled active reads, last-slot refusal, version mismatch and the ordinary
unselected branch.

Initial verification found an omitted state11 compactor-version branch:
three tests ran in 6.584s, two failed before any successor request. Adding
state11 explicitly to the existing compactor verifier closed this branch;
refusal/last-slot then passed in 16.587s. Normal send/retry ran in 75.548s:
retry passed; the send case's final assertion expected `prepare_role` although
the existing planner dispatch correctly returns `input_sync`. Only that
test assertion changed. It and two added history/cancellation cases passed
in 80.293s. Independent narrow static review identified the initial 2048
history cap; the strictly decreasing traversal above replaces it.

Final regression after the traversal change: retry plus unselected ordinary
branch, all eight state10 cases and 12 codec cases passed together (22 cases,
130.529s). All 16 state9 cases and four architecture cases passed (20 cases,
191.219s). The shared ModelCall action extraction separately passed eight
existing model/retry tests in 39.125s. Together with the eight distinct new
state11 cases, 56 distinct cases passed in these groups, without skips.
Strict nonincremental mypy passed all 13 changed/new production modules;
the final traversal module separately passed again after its change.

Verification used the main virtualenv from the isolated B138 worktree at
`6f9a085`, prepending `backend/src` and `.` for unittest. The new suite is
`tests.agent.test_compaction_adopted_run`; compatibility suites are
`tests.agent.test_compaction_successor_run`, `test_compaction_run`,
`test_compaction_link_documents`, and `tests.integration.test_architecture`.
The model-action subtask ran the four model cases in WorkflowTests and four
RetryResolutionTests. The shared uncommitted replan repair is not part of this
tested snapshot or B138's commit. A107 `911c318` has since delivered actual
state10 preparation/count; A108 adoption was still undergoing its separate
acceptance at this handoff.

Actual A adoption+send integration, authoritative source withdrawal, killed-process
recovery, Owner/profile publication and the full task matrix remain separate.
State11 alone does not enable B6.

## B139: Process Death Before Successor Checkpoint

`tests.agent.test_compaction_successor_crash.SuccessorCrashTests` adds actual
child-process death to the state11 candidate. The separate SQLite fixture
commits a receipt, reports the exact active dispatch position, and blocks
before returning from the graph node. The parent validates that position,
kills and joins the child, and only then opens the original checkpoint store
at the same identity. This explicit parent-owned fixture is not A's production
old-owner recovery or epoch takeover authorization.

The five cases cover successor preparation, adoption-hook receipt, accepted
result, retry-resolution receipt, and current adoption refusal after death.
The fixture reconstructs the complete original selection/successor/link from
its persisted documents instead of relying on surviving Python objects.
Preparation remains ordinal 2 with exactly the summary and successor logical
receipts. Accepted-result replay leaves the original dispatch receipt intact
and performs no new simulated request. Retry replay keys the full original
GraphPosition and keeps the committed superseded decision even when the new
fixture would now return ready. Its original attempt, step and link survive.
An existing adoption receipt does not override the current fixture refusal.

The ordinary `inspect_stopped_boundary` is exercised at actual returned stops
and after process death, alongside the dedicated live successor readers.
Reopened inspection preserves both checkpoints/writes and fixture receipts;
the nested retry fact contains the exact original prepared step and outcome.
The eventual root decision boundary still retains the original ordinary role
request. No tools, ordinary task request or summary are reexecuted during the
tested recovery portion.

Verification used isolated worktree base `0d8e666`, with the main virtualenv
and `sys.path[:0]=["backend/src", "."]`. Initial preparation test passed in
19.562s. The complete five-case suite then passed in 82.465s without skips or
test failures. A separate read-only review found no concrete blocker; it did
not run tests. `git diff --check` passed. No production code changed, so the
B138 production strict/type and compatibility evidence was not rerun.

This round uses real graph/saver/processes but synthetic immutable business
receipts and simulated model outcomes. It adds no A adoption/source withdrawal
authority, Provider/SDK/network request, paid call, Owner/profile selection,
schema, dependency or public capability. Actual state11 A adoption/send and
the full task acceptance remain separate. B6 and the overall B goal stay open.

## B140: Active Original Adoption Gate Proof

`DurableGraphAdapter.verify_successor_adoption(identity, link) -> GraphPosition`
is the new plain `CompactionSuccessorCheckpointReader` capability. It accepts
only `devflow-run-graph-compaction-adopted-v1` / state11, while the original
driver is executing `successor/successor_adoption_gate`. A109 can call it from
`require_successor_adopted`; the stopped link reader remains stopped-only.

The reader validates the caller's complete identity/link with the existing
strict codecs, then reuses the original active dispatch, accepted-summary
route, successor parent/namespace and preparation-transition verification.
The saved complete link must match. Original position, saver binding, driver
ownership and absence of pending/failed writes are checked before and after
the history read. This supplies checkpoint facts only. A still verifies its
persisted adoption, current sources/control and final send transaction.
State10 cannot acquire this proof, and neither request_once nor retry_gate
can stand in for the adoption gate. Graph/schema/profile selection is unchanged.

`tests.agent.test_successor_adoption_proof.SuccessorAdoptionProofTests` uses
the B138 `AdoptedFixture`, actual state11/state10 compilers and SQLite saver.
Its five cases cover same-identity reopen, read-only repeated verification,
separate send stop, foreign full link/identity/dispatch, modified original
preparation/summary/parent/writes, stopped owner after history reads, and
passive cancellation while the original SQLite read remains owned. Fixture
adoption is deliberately distinct from A's business ledger or sending rights.

Initial five-case run: four passed and one test-data construction failed in
47.118s, because the codec rejected a changed receipt ID before it reached the
reader. Changing the persisted-history probe to a valid foreign ready reference
made all five pass in 45.040s. Independent narrow static review then found
that dataclass equality alone could accept equal-valued illegal field types.
An actual active-gate probe reproduced this in 8.603s using a copied link with
an epoch changed from integer 1 to boolean true. The new method now validates
both incoming identity and full link through existing codecs before comparison.
The permanent test rejects that mutated link and an equally invalid caller
identity. No shared helper or old reader was relaxed.

Final new suite: five passed in 46.586s. Six compatibility/architecture cases
passed in 22.664s: original state11 send/history proof, original state10 stopped
link/refusal, and all four architecture checks. No skips. Strict nonincremental
mypy passed `successor_boundary.py`, `graph_adapter.py`, and the plain
`compaction_link.py` port after the correction. `git diff --check` passed.
Tests used isolated base `949df2f`, the shared virtualenv, and explicit local
`sys.path[:0]=["backend/src", "."]`; no SDK matrix or network was invoked.

Only this ordinary reader/adapter/port, its test, and B evidence change. A109's
separate worktree and main's unrelated repair/telemetry changes are not included.
No dependency, frozen contract, credential, paid call or public capability
changes. Actual A109 send integration and complete B6 acceptance stay pending.

## B143: Equal-Valued Caller Identity At Send And Retry

A109 a1f5ea9 now supplies original state11 business adoption/send/retry and
role-result integration over the actual dual-store offline fixture. Its
production Owner/pump/profile selection remains separate. The corresponding
B reader was independently checked for the equal-valued numeric-type issue
previously found at the new B140 adoption gate.

No new production defect was reproduced. GraphIdentity construction already
rejects invalid epochs. Even after deliberate test-only mutation of a copied
identity, verify_successor_step rejects boolean true/float1.0 as epoch1 and
float11.0 as state version11 at both actual request_once and retry_gate.
Although dataclass equality alone equates those values, the reader's existing
complete fixed-state comparison uses canonical JSON spelling and distinguishes
them. The exact valid identity still returns the original dispatch position.
Checkpoint/writes and synthetic fixture receipts are unchanged by the reads.

The initial probe used dataclasses.replace and failed at the identity's own
constructor before calling the reader (11.143s). The corrected probe uses an
explicitly corrupted copy to reach the intended defensive boundary. The send
case passed in15.234s, then both permanent cases passed together in32.527s,
without skips. No source fix, schema relaxation or bug intake is warranted.

Verification: isolated a1f5ea9 in b143-successor-identity, local imports and
the existing virtualenv:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_successor_execution_identity",verbosity=2)'
```

These tests use actual saver/graph boundaries with synthetic business receipts,
not A109's SDK/ledger matrix or production deployment. Only the new test and B
evidence change. No SDK call, credential, dependency, frozen contract, profile
or public capability change. Full B6 remains open.

## B145: Actual Adoption Commit Survives Original Process Death

tests.agent.test_compaction_adoption_durability fills a different recovery
boundary from B139's synthetic receipts. Its child uses the actual state11
compiler, source/context/preparation/count, offline ChatOpenAI accepted summary,
ready/replacement/successor services and CompactionAdoptionService. SQL Run
creation and a local fake secret remain explicit fixture boundaries, not
production Owner/profile/desktop creation.

The child blocks after the actual adoption transaction commits and before its
retained worker returns. The parent observes that exact signal, kills and joins
the original child, then acquires the released data-directory/checkpoint leases.
No fabricated adoption rows or receipt-writing fixture are used. There is one
summary HTTP exchange and one closed transport; the successor remains prepared
with no attempt.

All business tables are fingerprinted before and after adoption. Exactly one
adoption row and one command receipt are added; other table content is unchanged.
After death load_adoption_record reconstructs the original proof/binding from
the reopened database. A new read-only adapter reads the same GraphPosition and
full saved link. Every checkpoint/write table and artifact file hash/size stays
equal to the pre-death observation. Original claim and logical ordinal2 remain.

The reopened stopped adapter refuses verify_successor_adoption and
verify_successor_step. Runtime stubs reject any operation, and none are invoked.
Historical readability is not takeover, new admission, resumed execution or
evidence that a new empty adapter drained the original writer. Actual child
kill/join supplies this test's writer-death fact; production recovery authority
and later advancement remain unproved.

First import failed because GraphConflict was imported from the plain port
instead of graph_adapter. The first actual run reached saved preparation but
failed on the test's old role.sqlite3 filename (87.427s); it now uses actual
saver.store_path. The next run completed assertions but failed cleanup
(37.189s): SQLite's context manager ended the transaction without closing the
test query connection. Explicit contextlib.closing fixed this test resource
leak. No production fix was made.

Final verification: one case passed45.191s/no skips on isolated8fdee5c:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_adoption_durability",verbosity=2)'
```

The child pre-imports installed ChatOpenAI and keeps A109 fixture's30-second
request timeout. No repeated Provider matrix, paid call, real credential access,
dependency, frozen schema, profile or public capability changes. Automatic
policy rejected recursive cleanup of the failed test's temporary directory
`C:/Users/24586/AppData/Local/Temp/tmpu1u4d8gi`, which remains in place; the final
successful test cleaned its own directory. Full B6 recovery, fallback, semantic
task comparison and production Owner/pump acceptance remain open.

## B146: Actual Accepted Successor Before Graph Checkpoint

tests.agent.test_successor_result_durability uses A109's actual state11
runtime fixture and the B145 owned child-process/fingerprint helpers. After
the summary, ready, measured replacement, successor preparation and conditional
adoption, it advances to the original successor request_once. A test-only
barrier calls the real runtime.request_model_once first, then blocks its return
after Gateway acceptance and original transport cleanup. No attempt, response,
retirement or business receipt is synthesized by the barrier.

The parent receives the exact original dispatch position, confirms the child
is alive, kills and joins it, then reopens the same business/checkpoint stores
under released leases. The actual adoption history loader retains its original
binding. The successor is completed with one accepted attempt and registered
response, measured20tokens and an original retirement. Together with the summary
there are two attempts,40tokens,zero reserved tokens and two logical steps.
Both original HTTP transports closed once before the kill.

The stored request/result pass model-attempt.v1 validation with the result
bound to its original request. The response is read through the real artifact
registry/store and checked against its immutable size/hash. No successor role
candidate has been registered, because the node never returned. The original
claim remains and the active graph segment is still reserved with no drain.

The new read-only adapter sees precisely the pre-request checkpoint, with
request_once still next. It refuses active successor verification. No runtime
operation is invoked, no graph advancement/replay is attempted, and all business
tables/checkpoint rows/artifact contents remain equal to the child's committed
observations. Stopping this new inspection adapter does not settle the original
segment or substitute for old-owner recovery. Thus model settlement and graph
settlement are explicitly separate even when the response was accepted.

The single new case passed on its first execution in138.841s/no skips, using
isolated e177245 and the existing virtualenv:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_successor_result_durability",verbosity=2)'
```

Installed ChatOpenAI is pre-imported in the child; A109's30-second request
timeout is unchanged. Child and temporary directory cleanup completed. Only
the new test and B evidence change. SQL-created Run, offline HTTP and fake
credential remain declared fixture boundaries. No paid request, dependency,
frozen contract, production profile, new recovery authority or public capability
change. Same-step resumed execution, production pump, fallback and semantic task
quality remain separate acceptance work; the B goal is still active.
