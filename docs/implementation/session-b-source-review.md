# B Consumer Review Of Context Sources

Review date: 2026-12-06. Target: A's uncommitted `runtime/sources.py`
following `b16ea8f`. These observations describe that working copy, not a
released contract. B did not edit A's implementation or migration.

## Verified Baseline

`python -m unittest tests.runtime.test_sources -q` passed 21 tests without
skips. Additional probes used the same real SQLite/artifact fixture, current
RunService, scheduler and ContextSourceService. No Provider was dispatched.
The test runner closed the fixture's database lease and temporary directory.

Acquisition verifies exact original UTF-8 content hashes, selected original
formal-result pointers and current versions. Registration checks publication,
Run/epoch/input basis, authorized catalog and source freshness transactionally.
These checks do not establish the additional semantic bindings below.

## Findings And Reproduction

### 1. Artifact Roles Need A Trusted Semantic Binding

At review time `_fact(kind="artifact")` accepted any same-Run registered
`restricted_raw` artifact. `_units` allowed it to supply either `system` or
`user` text. Artifact registration's semantic `kind` was not consulted.

Reproduction with `tests.runtime.test_sources.SourceTests`:

1. Publish ordinary tool observation bytes with `store.publish_raw`.
2. Register the record using `SqliteArtifactRegistry.register`, with
   `kind="tool_observation"`.
3. Acquire that source with `kind="artifact"`.
4. Build a normal context unit over its unchanged bytes and SourceVersion,
   changing the message role to `system`.
5. Call `prepare_context`, `register_context` and `source_check`.

Observed: both registration and freshness verification accepted this input.
Ordinary tool/repository content must not become system instructions. Runtime
must bind allowed message roles to a trusted semantic source category; exact
hash equality alone only proves which bytes were copied. This probe also
omitted the trigger from selected sources, so production composition still
needs to enforce the required source set rather than trusting caller-provided
`mandatory` flags as proof that all required information was supplied.

### 2. Historical Result Status Was Lost In Model Input

The formal-result acquisition path preserved the original terminal status in
its provenance. `_units` nevertheless required every message body's UTF-8 hash
to equal the original content hash, and admitted only a plain `user` message.
Thus the provenance facts were not represented in actual model input.

Reproduction with the same real fixture:

1. Finish the original Run as `cancelled`, create a final assistant Message
   with usage class `run_result`, and set the actual `result_message_id`.
2. Create a new Run in the same Session explicitly selecting that Message.
3. Acquire it as `formal_result` and register its unmodified content as a user
   unit. The body `Partial output; verification did not finish` is accepted,
   with no original Run identity or `cancelled` marker in model input.
4. Build the same result using `historical_result_unit`, alongside the new
   Run's mandatory trigger. Registration raises
   `CONTEXT_SOURCE_CONTENT_MISMATCH` because the explicitly historical wrapper
   correctly has different bytes from the original result.

Observed probe output:

```text
cancelled_history_registered_without_status= True
historical_result_unit_registration= AdmissionDenied CONTEXT_SOURCE_CONTENT_MISMATCH
```

Existing B construction points:

- `runtime/ports/context_v2.py:HistoricalRunResult` is the plain input DTO.
- `context/builder_v2.py:historical_result_unit` produces the complete,
  optional, explicitly historical user-data unit, including original status.
- `context/documents_v2.py:encode_context_document("HistoricalRunResult", dto)`
  validates the DTO and original content/hash relationship.

Runtime must construct the DTO from its rechecked original Run, selected
Message and SourceVersion. It must verify the rendered unit separately from
the original source hash. Both `message_sha256` and `source.sha256` keep
covering exact original content UTF-8 bytes. The wrapper's unit hash covers
the derived message. Never overwrite the source hash with the wrapper hash.
The helper does not establish authorization, select history, invent an
assistant continuation or grant the result current-input authority.

### 3. Meter Configuration Must Match The Dispatched Request

`source_check` compared the step's input reference, role, profile, input bound,
counter version and output cap. It did not bind the request's tool list to the
configuration used to calculate that measurement.

Reproduction: register an assembly measured for no tools, then call
`ModelGateway.register_step` with a `read_file` tool and the original input
bound/counter version. Registration succeeds if the supplied trusted
`tool_check` callback returns successfully. The default Gateway rejects
nonempty tools without a callback; this probe is an integration binding gap,
not evidence that the default production boundary admits arbitrary tools.

`FrozenV2RequestMeter` incorporates its fixed tool list, output limit and
streaming choice in `counter_version`, but a caller copying that opaque string
does not prove that a later request uses those same parameters. Production
composition needs to bind/recheck the same meter/Provider request configuration
and immutable schema projection, including transport options that affect the
wire body. Checking only input bytes cannot establish this property.

## Handoff

A acknowledged findings 1 and 2 and is fixing source-kind/role binding and
explicit formal history projection before committing the service. Finding 3
is under joint source/Gateway assembly review. B will run real source-ledger,
ContextBuilder, SDK transport and accepted-output integration after the stable
consumer boundary is available. Frozen context-v1/model-v1 schemas remain
unchanged; any public contract evolution retains its independent release gate.

## Resolution And Consumer Evidence

A committed the revised source service in `34e453c`. `prepare_unit` binds
artifact semantics to the permitted representation, and formal history uses
the existing B helper with an independent original-content hash. The service
explicitly refuses legacy tool-bearing requests until their measurement
binding is persisted; this is a capability gate, not generic tool completion.

B's `tests.models.test_source_gateway_integration` passed all 22 cases against
the real source service, Provider meter, SDK serialization, SQLite ModelGateway
and nested model checkpoints. The original 14 Gateway integration cases also
passed after the fixture refactor. These are offline transport checks. A's
production Run factory, generic contexts, plan/evidence sources and complete
task acceptance remain separate work.

## Agent Source Composition Review

Date: 2026-12-06. This section reviews the in-progress AgentSourceService and
RoleCandidateService after B commit `6f919c9`. It is static consumer analysis,
not a passing production integration or a database reproduction. At review time
migration 0021 was held in backend/candidates pending its reserved predecessors;
B did not bypass migration initialization or edit A-owned files.

1. RunGraph calls `plan_snapshot` before `prepare_role_request`. AgentLedger's
   `_basis` calls AgentSourceService.current_basis, which requires a registered
   role assembly. A zero-assembly root therefore has no initial selection basis.
   After input application, the old assembly can also fail the source input
   check before the ledger reaches its old-plan invalidation path. Directly
   preparing a new planner is not sufficient while prepare_role_state first
   rechecks the old plan lineage. The production composition must establish an
   authoritative initial/current selection basis without fabricating an assembly.
2. Reading an exact registered role decision must remain possible after its own
   effect advances the plan head. Fresh eligibility belongs to a separate check.
   Fixing registered reads alone does not resolve a current_decision_basis adapter
   that calls AgentSourceService.basis_for and throws AGENT_PLAN_SUPERSEDED before
   RunGraph can compare bases and route to input_sync. The original planner commit
   window must cover both candidate reading and the current-basis adapter.
3. Original group reading must recover fixed call identities before fresh policy
   checks. ToolCycle can resume execute_tool_once directly from a checkpoint, so
   that method must query existing outcomes even when inspect_tool_call did not
   run again. Unknown effects remain unknown and cannot become new execution.
4. The current ToolGateway._basis checks artifact metadata, input/configuration
   and tool availability, but does not yet bind its invocation to the original
   RoleCandidateService mapping and source validity. A separate group_check before
   prepare/execute cannot close the revocation window before reservation. Runtime
   must bind original call, ToolRef, arguments and source in the reservation and
   applicable action guards before enabling this production composition.

Required follow-up evidence: zero-assembly root startup; real apply_inputs followed
by replanning; original registered planner reentry after its committed effect;
existing tool outcome reuse after source revocation; revocation between preflight
and reservation refusing a new execution. A received all four paths and owns the
business/runtime fixes. B's plain ToolCycleRuntime documentation now makes the
original-read and existing-outcome ordering explicit. No new DTO or frozen schema
is needed for this documentation clarification.

## Production Composition Consumer Evidence

RoleCandidateService in `086a05c` separates original registered fact reads from
fresh decision/group checks. ToolCycleService recovers existing results before
preparation and installs its exact original mapping/source verifier inside the
Gateway transactions. AgentSourceService supplies a real measured control
context before the first RunGraph segment and after confirmed input changes;
original lineage checks preserve the accepted plan's initial assembly.

B's `tests.agent.test_run_source_composition` runs the complete semantic-only
RunGraph through GraphCoordinator, actual source and role services, AgentLedger,
ModelGateway, SDK MockTransport and both SQLite stores. It reaches planner,
actor, evaluator and reporter with four distinct role assemblies, then stops at
the completion candidate. The initial control context creates no model attempt.
The original plan basis remains unchanged, exactly one step acceptance and one
completion candidate exist, all graph segments settle, and Run/claim stay live.
The assembly root and response text are explicit fixtures. This evidence does
not enable a production bootstrap, machine acceptance, or terminal Run success.

B's `tests.agent.test_mapped_tool_recovery` stops the actual nested ToolCycle at
its original execute checkpoint. Actual mapped read/approved patch results are
committed outside that stopped graph, then the saver, services and driver are
reopened to consume them. Recovery forbids prepare, Gateway execution and physical
operations while comparing the full original mapping and tool ledger records.
Success reuses the result. Unknown after a real first file write leaves the
second file unchanged and publishes no group evidence.

This composition exposed a further stale-routing gap: source invalidation between
inspect and execute raised a business exception instead of returning the stale
observation consumed by the graph. A corrected execute reentry and reservation
races with an explicit set of source/input/plan/evidence invalidation codes;
invalid mapping and unclassified failures are not relabeled stale. The consumer
test now closes the original unreserved call and returns needs_sync. Separate
cases invalidate only source validity during a reserved read, or after a result
was already adopted. They preserve the physical result and original adoption
record while returning needs_sync, without changing any input watermark or
redispatching the operation. The during-read case also persists the unadopted
tool observation, exercising settlement after a caught source-check denial.

The seven mapped cases and single-step root consumer passed together in161.462s
after A's `3f0c9f3` group-expiry/closed-call transaction protections. Against
`f9bfa5c`, the final one-step and dependent two-step root consumers passed in
151.090s without skips using `29b3d5c` active-model/stopped-completion gates.
The two-step run retains both acceptances and the original plan basis as evidence
grows, with six role attempts, seven measured assemblies, two actor count events
and no acceptance invalidation. These are same-epoch consumption checks, not
process-kill recovery admission or A6 takeover. Native model/tool continuation
source registration, production role instruction binding, machine evidence and
full task acceptance remain distinct integration work.

## Derived Replay Lineage Revocation

The current candidate ReplaySourceService was exercised after a real planner
acceptance and an adopted actor candidate, using two offline SDK requests. Only
the planner's unique agent_context_bindings source was invalidated. The actor's
direct SourceGuard does not include it. AgentSourceService.ledger_source_check
correctly rejects the actor's derived basis; replay's original binding check
still accepts it because it checks only direct source snapshots.

A owns the fix and received the precise reproduction in
`tests/agent/test_agent_replay_lineage.py`. Original replay lineage must be
validated recursively without replacing it with current plan/input watermarks.
This failing regression is kept separate from the passing root consumer round;
the candidate replay service was not counted as production acceptance evidence.

The working implementation now checks original plan/evidence ancestry through
the historical source path. B's two consumer cases passed in 67.956s: all eight
revocation checks reject across existing/rebuilt services, while real confirmed
guidance advances the input watermarks and still permits exact original history
reads. Fresh source authorization rejects that old basis. The original replay
ledger stays unchanged on denial. Stable A dependency: `55f6750`. This verifies
authorized historical material, not the full production Actor continuation loop.

## Stopped Completion Consumer Review

Read-only review of the candidate RunFinalizer found no concrete defect at the
B checkpoint-verifier boundary. It requires the latest settled graph segment,
exact identity/position and drain facts, then verifies the original completion
candidate with an already stopped adapter. The committing transaction rechecks
the same position, Run version, current source/plan/acceptance facts and unsettled
operations before atomically publishing the formal result, terminal evidence
and claim release. Exact receipt replay precedes new graph access. AgentLedger
explicitly refuses nonsemantic acceptance requirements in this initial path.

A initially reported three passing integration cases. The combined pause/input
test left the pause active when adding guidance, so the review requested an
independent input race. A added and verified that input-only case and committed
the finalizer as `6df41b6`. Cancel and a concurrently reserved new segment remain
part of the wider fault matrix. This review does not establish production
activation, machine acceptance or A6 takeover.

## Comparable Tool Progress

B's actual three-read consumer reproduces a local-loop gap in the candidate
ToolCycle progress checker: all independent actor requests read unchanged file
bytes with equal arguments and equal native data, but each new source snapshot
and group/call identity changes the progress digests. The third observation
therefore routes to actor with no limit instead of evaluator at max_no_progress.
Complete original identity/source/result verification must remain separate from
the comparable content/precondition digests. A owns this fix; the failing B
regression is `tests/agent/test_tool_progress_composition.py`.

Stable A dependency `da25580` fixes this boundary with bounded progress_prepare
outside the transaction and DB-only progress_check inside it. The two B consumers
passed in 137.270s without skips. Three distinct adopted actor attempts and native
Windows reads of unchanged bytes now produce identical progress values, exactly
three original-group events and the evaluator route at max_no_progress=2. Changing
the file before the third read changes progress and keeps the next actor eligible.
The original plan, call mappings, adoption and result records are still verified.
These tests exercise the actual record_observation node, not A6 admission or a
complete task through the public API.

## Facade Checkpoint Reconstruction

Against A `b324a73`, the same reconstruction contract passes OpenAI/DeepSeek and
streaming/nonstreaming configurations (four cases, 414.550s). It closes the original
saver at an unsent request_once, reconstructs the facade and Gateway, and verifies
the exact original position and immutable request/input/assembly/instruction.
Each new dispatch passes the active driver's checkpoint gate. Four role requests
and four attempts reach one candidate with all graph segments settled and claim
retained. Only SDK replies and composition setup are fixtures. This adds no A6
takeover or machine-verification claim.

## Registered Question Comparison

Against A f8bd490, three actual root/facade consumers passed in 80.577s. They use
real registered questions, original interrupt/resume, confirmed answers, fresh
source snapshots and counter transactions. Two equal questions with distinct keys
reach the content limit across input evolution; rebuilding preserves the limit
and blocks another HTTP request. Changed prompt/schema permits the next prepared
request. Replacing the facade's returned digest with another valid 64-hex value
cannot fool the ledger's original-content recheck or publish a question.
These checks preserve source/wait identity separately from content comparison.
