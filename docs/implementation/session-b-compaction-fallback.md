# B144: Original-Input Compaction Fallback Proposal

Original B144 status: design handoff only. The B153 section below adds pure
candidate types/codec and signatures after A111; no compiler, live reader or
production capability is implemented by these rounds.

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
| Original final nonretryable fault | A must positively verify original settled outcome, response evidence when present, and retirement before considering fallback; see B170's independent-version proposal |
| unavailable, including MODEL_ATTEMPT_UNSETTLED / MODEL_RETIREMENT_UNVERIFIED | Refuse; this is not positive final-failure or stopped-writer evidence |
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

## B153: Explicit Fallback Values And Candidate Read Ports

Baseline0a8d188 includes stable A1117182f6d. Isolated checkout:
`C:/Users/24586/.codex/worktrees/b153-fallback-port/DevFlow`.

New `runtime/ports/compaction_fallback.py` reserves explicit
`devflow-run-graph-compaction-fallback-v1`/state12/`compaction-fallback.v1`.
It defines frozen CompactionFallback(result,original_input_ref,decision_ref)
and PreparedCompactionFallback(fallback,preparation). The latter requires a
PreparedLogicalModel for the original ordinary request, the exact ordinary
input/hash, unchanged limits and an ordinal strictly after the summary.
The complete summary result/preparation/retry remains present. A last-slot
fallback can be represented without pretending another prepared step exists.

The minimal runtime signatures are:

```python
async def load_compaction_continuation(
    identity: GraphIdentity, request: CompactionRequest,
) -> CompactionSuccessor | CompactionFallback: ...

async def prepare_fallback_step(
    identity: GraphIdentity, fallback: CompactionFallback,
) -> PreparedLogicalModel | ModelLoopLimit: ...
```

The exact return type is the route discriminant. No optional return, boolean,
exception or absent successor registration selects fallback. Root keeps its
original ordinary request; only the existing successor alternative allocates
the independently registered successor request. A retains evaluation/receipt,
source/config/control checks and bilateral registration exclusivity.

New read signatures extend the original successor/compactor reader protocol:

```python
async def verify_compaction_continuation(
    identity: GraphIdentity, request: CompactionRequest,
) -> GraphPosition: ...

async def verify_fallback_preparation(
    identity: GraphIdentity, fallback: CompactionFallback,
) -> GraphPosition: ...

async def verify_fallback_step(
    identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
    outcome: ModelOutcome | None = None,
) -> GraphPosition: ...
```

Planned actual task locations are root compaction_ready for route loading,
fallback/prepare_fallback_step for ordinary logical admission, and the same
fallback child's request_once/retry_gate for sending/resolving its original
step. Active proof must bind original dispatch, root/child namespaces, complete
registered result and original route writes, with owner/store checks before
and after reading. This protocol declaration is not that implementation.

The independent `agent/compaction_fallback_documents.py` codec accepts only
the two new complete values. It checks state12 exact identities, root result
and origin positions, accepted summary/request/input/preparation, optional
ready retry for the same original step, restricted original input, A111's
fixed decision ID shape, and ordinary preparation/count consistency. Both
directions reject unknown fields/types, duplicate JSON, nonfinite values,
cycles and bounded traversal/1MiB overflow. Errors retain no caller payload.
Decoded GraphPosition values are data, never evidence of a stopped writer or
current admission. Receipt shape alone proves no evaluation or permission.

No old codec whitelist was expanded. In particular, the existing successor
codec still refuses state12 until its explicit compiler integration is built
and tested. State9/10/11, GraphPort, frozen schemas and production profiles are
unchanged. A111's historical state11 records are not migrated by this codec.
Only the existing no_benefit/capacity_exceeded A facts are eligible; the future
candidate-invalid/final-fault classification is not implemented here.

### Verification

Initial11 pure cases:9 passed/two fixture-construction errors in3.150s.
The retry fixtures omitted the already required retry_ref and failed before
codec invocation; the fixture now supplies its original retry reference.
After that correction,11 new+12 original successor+4 architecture tests all
passed,27/8.441s/no skips. Strict nonincremental mypy passed both new modules.
An additional final-slot positive/refusal case verifies that pending data does
not promise an extra logical step. Final new suite:12/2.750s/no skips. Thus28
distinct cases passed across the two final invocations, not one combined run.

Commands use the locked shared Python with sys.path[:0]=['backend/src','.']:
`tests.agent.test_compaction_fallback_documents`,
`tests.agent.test_compaction_link_documents`,
`tests.integration.test_architecture`. Mypy explicitly targets the two new
modules. All test receipts and positions are synthetic. This round does not
claim real saver ancestry, A-ledger admission, Provider calls or B6 completion.

Next round implements the explicit compiler and live readers against these
ports, including useful successor routing, refused missing decision, original
input/limit, retry/reopen and altered-parent/pending-write counterexamples.
A then supplies its active loader/preparation/send/retry transactions. There
is no SDK matrix, paid request, credential read, dependency or public change.

## B154: Explicit Fallback Graph And Original Checkpoint Readers

Baseline23a0164, isolated checkout
`C:/Users/24586/.codex/worktrees/b154-fallback-graph/DevFlow`.
The new `agent/fallback_run.py::compile_compaction_fallback_run_graph` accepts
the original runtime/saver and explicit logical_runtime, retry_resolver,
compaction_runtime, successor_runtime, adoption_runtime, fallback_runtime and
max_tool_calls. It builds only the exact state12/version/marker from B153.
Existing state9/10/11 compilers, checkpoint identities and profiles are not
rewritten. The shared root compiler has an optional additive branch; omission
preserves its previous topology.

At root compaction_ready, load_compaction_continuation must return one complete
CompactionSuccessor or CompactionFallback. Three persisted route fields plus
the exact branch distinguish the two choices. None, a loader exception or a
missing successor never implies fallback. Historical verification checks all
original writes and the reconstructed accepted summary result, including its
preparation, original input/request, complete optional retry, origin and result
positions. The successor alternative retains its original adoption hook and
live execution proof; its codec explicitly accepts12 without changing identity.
This supersedes only B153's temporary state12 successor-codec refusal.

The fallback child stops before prepare_fallback_step. Its runtime returns
either the original ordinary PreparedLogicalModel or typed ModelLoopLimit.
Prepared values retain the exact ordinary request/input/hash, unchanged limits
and an ordinal strictly after the summary. The root ordinary request is never
replaced with the summary request. The complete original summary result stays
in its separate channels, and no successor/link/adoption is manufactured.

The prepared child uses the existing ModelCallActions at request_once,
validate_result and retry_gate. Original wait/ready/superseded resolutions keep
the complete original outcome, with no additional logical preparation or hidden
retry cap. Accepted ordinary output returns to dispatch_decision; a typed limit
returns to an inert root fallback_limit. StoppedModelLoopReader verifies that
limit through the exact completed child and original writes, including inert
replays. Preparing the next ordinary role resets all route/fallback fields.

DurableGraphAdapter implements the three B153 active reader signatures.
Each uses the actual active dispatch, original saver/store/driver and the exact
root/child task namespace/parent. Preparation proves its original empty child;
send/retry walks consecutive original checkpoints back to that preparation,
without a finite retry-history cap. Exact immutable fields, complete node
writes, branch/channel versions and before/after owner checks are retained.
The ordinary prepared-step verifier continues to reject the fallback wrapper.
Serialized values and these graph facts grant no current business permission.

### Verification Scope

`tests.agent.test_compaction_fallback_run` uses actual LangGraph/SQLite saver,
original stopped/reopened adapters and a deterministic SQLite fixture ledger.
It does not use A111's production receipt service or any Provider/HTTP client.
Coverage includes original-input return, explicit successor/adoption, missing
or throwing route, foreign input, last-slot typed limit, wait/ready/superseded
reopen, unselected ordinary path/new-role reset, cancelled proof ownership and
stopping preparation before count/send. Live mutation probes reject changed
full decision/input/receipt, historical summary output, route, child marker,
step/retry state, original parent and extra pending writes, then verify the
restored original state before its one fixture send.

Initial positive failed7.923s: the new root route inherited the old annotated
node input schema, filtering out its new protocol marker. State12 now supplies
FallbackRunState explicitly at that node; old nodes keep their original schema.
Initial eight-case run95.050s had seven passes and one test error: the missing
route raises RunGraphError, not ModelGraphError. Missing and throwing routes
now use separate original stores and exact expected error types. Expanded11
cases passed112.097s/no skips. An additional preparation-stop case and stopped
reader assertions were added for the final affected-suite run. A new assertion
initially used facts.retry instead of the existing facts.model_retry; only that
test assertion was corrected, with the initial failure retained in the record.
Strict mypy passed all10 changed production modules after replacing ambiguous
conditional node-schema inference with the explicit registration branches.

The final affected suite ran72 cases in320.327s:71 passed, with only the
already-loaded facts.retry test typo failing. The corrected original retry
case passed1/18.834s/no skips. Thus all72 distinct cases passed across final
invocations, not in a single all-green run. No production correction followed
the11-case pass or the strict10-module check. The bounded codec import cleanup
and test assertion correction do not alter graph behavior.
Isolated source commit047a1d8 was then applied without conflict to committed
main baseline34017c3 in b154-fallback-integration. That baseline includes the
separately owned logical-preparation/replan repair b158353. Only run_graph.py
differs among the tested B production files, retaining that repair. All12 new
actual-saver cases passed157.702s/no skips on this integrated baseline; strict
all10 changed production modules passed again. Final test-only unused import
cleanup has no execution effect. Other chats' dirty main files were not copied
into either verification tree.
Commands use locked shared Python and sys.path[:0]=['backend/src','.']; suites
are test_compaction_fallback_run, test_compaction_run,
test_compaction_successor_run, test_compaction_adopted_run,
test_compaction_fallback_documents, test_compaction_link_documents and
tests.integration.test_architecture. No SDK matrix is repeated.

### Remaining Gates

A must consume the active loader/preparation/send/retry proofs against its
original eligible evaluation/receipt, current sources/control and unique
logical count. Current tests do not enable A111 on state12, production Owner,
pump, profile, CLI or installed B6. Candidate-invalid/unavailable/final-fault
fallback classifications remain closed. Retained nested tool approval history
for this new version is not accepted by this round's fixture matrix; it needs
an explicit version-specific consumer before production composition. No paid
requests, credential reads, dependency changes or frozen-schema changes.

## B155: Retained Tool Approvals After Original-Input Fallback

Baseline72ca133, isolated checkout
`C:/Users/24586/.codex/worktrees/b155-fallback-approvals/DevFlow`.
An actual state12 graph runs ordinary planner, accepted compactor and original
fallback actor, then reaches its first consumed approval. The original reader
refused the resulting recheck_after_wait with GraphConflict("Tool history
changed its original branch"). Initial reproduction:1 failed22.272s. The graph
had already compiled the retained-control topology, but tool_interrupt_history
classified only versions through state9 as retained.

The production change adds only the three explicit successor/adopted/fallback
graph versions to that existing retained-graph set. State10/11/12 already use
the same original ToolCycle gate; no compiler, node, checkpoint identity, graph
version, runtime receipt or execution authority changes. The reader now proves
the branch the original graph actually wrote. Existing exact marker, immutable
group/call, Human binding/consumption, namespace/parent, writes and consecutive
history checks remain intact. Unsupported graph versions do not gain a generic
marker-based bypass. This is a local compatibility fix under the user's simple
bug policy; no bug-chat report or complex-bug handoff was needed.

`tests.agent.test_fallback_tool_approvals` uses the real state12 compiler,
original SQLite saver and deterministic receipt/approval-policy fixtures.
The main positive preserves summary ordinal2 and fallback-actor ordinal3,
executes two fixture calls only after their distinct original approvals, pauses
and reopens each original gate without execution, and reaches the ordinary
typed N+1 limit without another model attempt. Read-only boundary inspection
does not alter either database. This is three logical fixture model steps,
not three real SDK requests, and there is no production tool I/O.

Two later-approval cases withdraw call-two at the original entry check or just
before interrupt. They retain call-one's consumed history through the current
static gate, keep call-two's original unentered receipt, and never create its
consumed/approved receipt. Paused reopen preserves all rows; explicit input_sync
closes only the original unexecuted remainder. Altered control markers and
extra resume writes are rejected before restoring the original facts.

Separate state10 and state11 tests use their original unselected-compaction
paths, original ordinary planner/actor and retained approval. They pause,
reopen and close the original group without successor/fallback preparation,
adoption or call execution. Thus the version-set extension is not evidence of
migrating an existing Run or enabling an old graph's new fallback route.

Initial post-fix three actual graph cases passed86.493s/no skips. Strict mypy
passed the sole changed production module. Final affected checks include all
five new cases, the original logical final-tool-round case, controlled retry
plus approvals and original unentered-control cases, the existing withdrawn
approval suite, and architecture. Final16 cases passed294.037s/no skips.
No unrelated SDK/Provider matrix was repeated. The sole production file kept
the exact same change after its successful strict check and first three tests.

B154's retained-approval reader gap is addressed by this round's exact saver
consumers. Production A111 fallback/current-source/count/send/retry composition,
Owner/pump/profile integration, task quality and B6 enablement remain pending.
No paid requests, new dependencies, credential reads, schema or public changes.

## B156: Consecutive Role Fallback And Completion

Baseline40c1e59. Reused the existing b155-fallback-approvals directory on
codex/b156-fallback-roles; no worktree was created. The new
tests.agent.test_fallback_role_completion uses actual state12 LangGraph and
SQLite checkpoints plus deterministic receipt/model/tool fixtures. No production
module changed and no Provider, network or native tool execution was involved.

One case selects all five ordinary requests (planner, actor, actor, evaluator,
reporter) for explicit original-input fallback, preserving five distinct summary
steps and five original task steps. Another selects only both actor requests,
then returns to ordinary evaluator/reporter dispatch. Every new role checks all
compaction/successor/fallback transient fields are reset, with retry_ready=False;
each dispatch retains its original request, step and decision source. Summary
responses cannot substitute for ordinary decisions. Ordinals are exactly1..10
or1..7, with unique model step IDs and the reporter occupying the last slot.
Both fixture tools execute once, acceptance and completion stage once, with no
successor adoption. Original completed position and both database contents are
unchanged after saver close/reopen and stopped completion inspection. A foreign
completion reference rejects before the original candidate is reverified.

Initial test-only failures are retained here:2 failures2.766s assumed the
retry-ready reset was None instead of False;2 errors10.858s attempted to replace
an immutable fixture receipt after assigning a per-request summary step ID;
2 errors26.358s used a fallback decision ID without the required prefix. The
fixture now creates the unique summary receipt once and uses the existing exact
ID format. No production validation was relaxed. Final2 tests93.902s/no skips
passed using the shared locked interpreter and this reused checkout:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_fallback_role_completion",verbosity=2)'
```

This proves graph-level role composition through a completion candidate, not
RunFinalizer success, A111 active business fallback admission, installed/public
B6, task quality or machine validation. The fixture acceptance evidence is not
a machine test result. A's active fallback/count/send/retry integration remains
required. No repeated Provider matrix, dependency change or paid call.

## B160: Prepared Receipt Before Checkpoint, Actual Process Death

Shared main baseline3eb1850, no new checkout. The new
tests.agent.test_fallback_preparation_durability starts an actual Python child
with state12 LangGraph, tracked SQLite saver and deterministic receipt runtime.
The child reaches fallback/prepare_fallback_step, verifies the original active
reader, commits its fixture logical receipt, then blocks before returning the
node result. It confirms checkpoint/writes rows have not changed and reports
the exact position/preparation to its parent. The parent verifies the child is
live, kills and joins that original process, then opens the same two databases
with a fresh runtime/driver.

The original summary and ordinary logical receipts remain exactly two, with
ordinary ordinal2 and the complete preparation unchanged. The original graph
position still points to prepare_fallback_step; no prepared_fallback/model_step
was checkpointed in its child. A stopped reader cannot supply active preparation
authority. Original stopped drain succeeds; read-only inspection leaves both
checkpoint and writes tables and all receipt rows unchanged, with zero ordinary
model sends. This is persisted fixture state, not A's business preparation/count
transaction, old-epoch adoption or permission to resume an unknown production
segment. No actual Provider/SDK request or tool execution occurs.

Final one test6.376s/no skips passed on its first run:

```powershell
& desktop/.backend-runtime/python/python.exe -c "import sys,unittest; sys.path[:0]=['backend/src','.','desktop/.backend-runtime/application']; unittest.main(module='tests.agent.test_fallback_preparation_durability',verbosity=2)"
```

The child explicitly receives the same import paths because embedded Python
does not use PYTHONPATH. Current main source precedes the existing desktop
dependencies. No installed runtime, dependency, production file, public profile
or worktree changed. Other chats' dirty files were excluded from the commit.
B6 remains incomplete pending production fallback preparation/send/retry and
Owner/profile integration; the process-death check is graph-side evidence only.

## B162: Actual Business Commit Before Graph Output

Added tests.agent.test_fallback_preparation_commit_window, reusing the original
A113 continuation fixture and A114 ActiveFallbackPreparation. Unlike B160's
deterministic receipt fixture, this consumer uses the real ModelGateway logical
step transaction, original source/registration/measurement checks, actual
state12 graph and both SQLite stores. The existing fixture performs one offline
ChatOpenAI summary request; it does not send the ordinary fallback request.

The injected failure occurs after ActiveFallbackPreparation returns its committed
PreparedLogicalModel, before the graph node returns any output. The ordinary
request retains its original input reference/hash and ordinal2. Both real logical
steps and the exact preparation receipt remain; summary attempts, retirement,
artifacts, fallback registration and adoption tables are unchanged. The original
child still points to prepare_fallback_step at the same checkpoint, with its
error and without prepared_fallback/model_step output. The graph segment remains
unknown and its workspace claim remains held.

Stopped active-proof and business preparation calls refuse. The explicit closed
fallback dispatch gate refuses the ordinary send. Repeated terminal-only drain
succeeds, strict drain refuses, and neither operation rewrites the original
receipt or checkpoint/writes tables. This is a real business-commit/graph-output
failure window, not process-death recovery, epoch takeover, graph replay
authorization, successful fallback generation or production B6 activation.

Initial execution on shared main b54a6f2 with A114 files still in progress:
one error/58.187s after reaching the intended assertions, because this new test
called nonexistent coordinator.drain. The test was corrected to the actual
drain_run(identity) method; no production code or condition changed. The second
run passed one/56.752s/no skips. These two runs are candidate-workspace evidence,
not a clean dependency-commit acceptance.

```powershell
& .venv/Scripts/python.exe -m unittest tests.agent.test_fallback_preparation_commit_window -v
```

After A114 committed as e685c73, the same consumer passed one/77.768s/no skips.
The command above used Python3.13.9, langgraph1.2.25,
langgraph-checkpoint-sqlite3.1.3, langchain-openai1.8.7,
langchain-deepseek1.2.1 and aiosqlite0.22.1; devflow resolved to this checkout's
backend/src. Ten relevant source hashes (fallback steps/records/context,
logical_steps, dispatch, agent_runtime, models, model_dispatch and both B
fallback graph/reader modules) were identical before and after that run.

Shared models.py and model_dispatch.py still contain other chats' uncommitted
cleanup work. Their exact SHA-256 values during this run were respectively
B12FE5BCF5A29F910F1234D253E2DB3FBDC318CF5ADBFFA19E6647824F8B3BC5 and
12D04AA74016F75CA6FB35BC23F468FE130A0EB6044595FDF5A5331F65984D76.
Thus this is stable A114 fallback integration in a documented shared workspace,
not a clean-build claim. Those files were neither edited nor staged by B.
No additional worktree, B dependency installation or paid request was needed.
The one necessary post-commit handoff supplies this consumer's exact scope;
no Provider matrix or ordinary fallback send was repeated.

## B165: Accepted Result Before Graph Output

Consumed stable A115 4a7597f through the original
tests.runtime.test_fallback_execution.FallbackExecutionFixture. The new
tests.agent.test_fallback_result_commit_window injects a node exception after
the actual ordinary request returns accepted and its attempt is completed and
locally retired, before LangGraph receives the node output. Summary and planner
make exactly two offline HTTP requests, with one close per original transport.
The original ordinary input, preparation receipt, ordinal2, logical count2,
measured20-token charge and hash-verified response artifact remain intact.

The child remains at its original request_once checkpoint without model_outcome;
its task error is retained. The business segment is unknown, the Run is recovering,
the workspace claim remains held and no role candidate is registered. Two direct
Gateway calls reuse the original attempt ID without allocating a Provider or
sending again, but return stale/MODEL_CONTEXT_SUPERSEDED with no response_ref.
The historical accepted model_step remains completed. Active graph proofs refuse,
and advance refuses RUN_NOT_READY before constructing another driver. Repeated
terminal-only drain succeeds; strict drain refuses. Original business receipts,
accounting, artifacts, graph rows, checkpoint/writes and claim are unchanged.

```powershell
& .venv/Scripts/python.exe -m unittest tests.agent.test_fallback_result_commit_window -v
```

Initial one failure68.222s expected a currently accepted response from a recovering
Run. Second one failure68.676s expected GRAPH_SEGMENT_UNSETTLED instead of the earlier
RUN_NOT_READY admission refusal. Both were test expectation errors; assertions now
distinguish historical accepted facts from current authority. No production gate
was changed. Final one test66.695s/no skips passed; no test process remained.

Seven relevant source/fixture hashes matched before and after verification.
Shared models.py and model_dispatch.py contain other chats' cleanup edits, with
SHA-256 values respectively
9E44EE441CEE024563FC9C3381B51ED2F530CA80E325799B960ACD30D0A69BFB and
289FDB4254A237B57FBEF5B905EAD2AB30B1AA2FA91F2C670D64D4BD5F8E00ED.
They were not edited or staged by B. This is documented shared-tree evidence,
not a clean-build claim, process-death recovery, epoch takeover or permission to
resume the unknown segment. Owner/pump/profile integration and B6 activation
remain open. No new worktree, dependency installation or paid request.

## B168: Pause After Original Fallback Publication

Consumed A117 ecd808c with its original state12 retained pump fixture. The new
tests.agent.test_fallback_publication_pause wraps the actual fallback register
call only to issue pause after its transaction returns, before graph continuation.
The stopped root stays at compaction_ready and every checkpoint/write row equals
the snapshot taken after publication. One original fallback record, one summary
step and logical count1 remain; no ordinary request has been sent and the claim
is still held.

Continue reuses the same pump task. The second publication call returns the exact
original registered decision, with unchanged fallback rows. The planner uses the
original request ID and input artifact; no successor or adoption is registered.
Exactly two offline requests (summary/planner), two original transport closes
and logical count2 are observed. A second pause is followed by the original
cancel service, one cancelled/not_run finished event and claim release. Repeated
pump.wait leaves the business rows unchanged. This covers a different window
from A117's pre-publication pause and retry/close consumers.

```powershell
& .venv/Scripts/python.exe -m unittest -v tests.agent.test_fallback_publication_pause
```

First run passed one test in96.753s/no skips. No production change, additional
Provider matrix, paid request, dependency install or worktree. The inherited
SQL-created Run/source/configuration/selection and constant-clock fixtures remain
explicit; this is not production Owner/profile/automatic-selection or B6 activation.
Source review covered the committed A117 diff and test boundaries, not an
independent rerun of its fourteen cases. Shared models.py/model_dispatch.py
cleanup edits were preserved; their observed hashes remain the B165 hashes above.
No before/after full-source snapshot was taken for this run, so this is shared
checkout evidence, not an immutable-build claim. All test command sessions ended.

## B169: Profiled Owner And Automatic Selection Review

Read A118 5f8916c's committed profile/Owner/runtime diff, compaction_policy,
compaction_automatic, compaction_owner, compaction_driver and its three new test
modules. No definite blocker was found in this scoped static review. No tests
were rerun, no production files changed, and the producer's reported32 distinct
passes are not new independent B execution evidence.

FrozenRunProfile v3 pairs state12 with langchain_attempt_v1 and a fixed policy
and compactor instruction fingerprint. Existing v1/v2 documents remain separate;
historical fingerprints can be read but do not authorize new execution. The
original Owner supplies actual saver-bound role/limit readers and the specific
summary/successor/fallback preparation/send/retry ports. The model router uses
durable original request/step classification, rejects conflicting modes, and
does not use an exception to choose another transport or dispatch path.

Automatic selection runs at the original stopped compaction_route. It first
registers the ordinary context without counting a logical step, then considers
selected optional formal-result units only. The bounded contiguous prefix keeps
whole source units and recent eligible groups. Existing original selections are
reused; only the verified suppression error is handled. Source/control/storage
errors do not authorize fallback. The effective trigger excludes reserved output
and margin from usable input capacity; default policy is80% with four recent
groups retained, distinct from the test's1%/zero-retention settings.

A118's actual Owner evidence covers real active Run creation, automatic useful
summary and invalid-candidate fallback through typed-limit terminal settlement.
Historical formal-result rows and offline responses remain fixtures. The three
Owner runs preceded the final additive compactor-instruction fingerprint; final
profile tests and strict checks cover that addition. No immutable final-build or
installed/CLI acceptance is inferred from those grouped results.

This moves the open dependency beyond Owner composition and automatic selection.
Normal CLI/desktop publication, installed acceptance and full recovery remain
open. Automatic preparation still needs an ordinary context that can be built;
summary-context capacity errors and final nonretryable/nonaccepted outcomes are
refusals. Repeated automatic suppression and failure coverage must be evaluated
at that integration level before B6 is considered complete. No SDK matrix,
dependency installation, paid request, new worktree or inter-chat broadcast.

## B170: Final Fault Is Separate From Unavailable

A121's new failure-evidence work is consumed as design input only. Corrected the
old B144 proposal's unavailable wording above: no unavailable outcome authorizes
fallback. The independent state13 proposal and exact plain hooks are recorded in
session-b-compaction-fault-route.md. Old state12 accepted-summary codec, runtime
protocol, graph and readers are unchanged. A must first deliver its strict final
fault allowlist, positive retirement/current/capacity evidence and durable receipt.
No new implementation, model call or test pass is claimed for this design round.
