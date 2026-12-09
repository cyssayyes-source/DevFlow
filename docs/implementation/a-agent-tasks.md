# Temporary A subagent task assignments

## Next Independent Review For agent_runtime After Ownership Tests

After your dispatch tests finish, review root's new runtime/cancellation.py and
cancellation_dispositions.py read-only. Do not edit these files. Focus ownership
proof, cancellation/drain races, replay/idempotency, terminal/wait/input truth,
artifact failure and claim retention. Record concrete findings and minimal tests
in docs/implementation/cancellation-review.md. Existing cancellation integration
tests are root-owned. Do not claim A6 fully complete; first path is same-process
same-epoch and fails closed for unknown effects/historical ownership. Notify root.


## /root/agent_runtime NEXT A6 graph ownership

Your facade result received; freeze its five paths for root commit. Implement
narrow GraphCoordinator ownership in runtime/dispatch.py plus new
tests/integration/test_graph_retirement.py and graph-retirement-status.md only.
Do not edit models/tools/human/inputs/scheduler/facade/bootstrap/public ports.
Expose signal_stop(identity:GraphIdentity)->None permanent local gate, and async
drain_run(identity,timeout:float=5.0)->bool on the ACTUAL coordinator. Retain exact
factory-created drivers, active coordination operations and cleanup tasks per
Run/epoch before handing them active or passive graph work. Include wait recheck
factory paths. Keep original stop/drain proofs; no task.cancel as stopped proof,
no new driver/advance/resume/apply to make cancellation appear safe. Gate checked
before reserve; reserve-to-driver window stays captured. signal_stop closes new
dispatch locally even if intent DB failed, but lets existing operation settle and
confirm real facts. drain_run calls actual original drivers.stop_and_drain,
bounded joins original operations and retained cleanup under one deadline; retain
all incomplete work on timeout/repeated caller cancellation. Root's linked Gateway
owner work adds model/tool signals so passive graph stop can finish an active node.
Avoid unbounded retained history: completed/settled drained driver facts may be
captured compactly; do not drop originals until safely stopped. Do not certify a
fresh empty coordinator with historical segments/unknown/reserved work; no-record
no-segment case can be handled separately by cancellation service.
Need a DB-only retirement_check(tx,identity)->dict canonical facts: only after
this coordinator's actual closed-gate drain, no active/cleanup, exact current
worker/epoch and all owned segment identities/drains. It rejects unknown/reserved
segments or any newer/not-owned segment and newly constructed empty coordinator
with historical execution. Root calls in both terminal barriers, no user booleans.
Meaningful real dualSQLite tests: stopped boundary, paused/wait without resume,
in-flight checkpoint writer timeout/retry original object, two-Run isolation,
new operation gate zero reservation, fresh coordinator/stale epoch rejection and
post-drain no extra checkpoint writes. No public capability/paid calls/commit.

## /root/continuation_sources IMPLEMENT next A6 gateway ownership

Read-only A6 proposal accepted. Implement the narrow linked model/tool ownership
increment now. Own runtime/models.py, runtime/tools.py and new
tests/runtime/test_execution_retirement.py plus recovery-gateway-status.md only.
Do not edit scheduler/dispatch/human/inputs/facade/bootstrap/public ports/migrations.
Add synchronous signal_stop(identity:GraphIdentity) and async
drain_run(identity, timeout:float=5.0)->bool on the ACTUAL Gateway instances.
Keep current global drain/stop APIs compatible. Track exact original Run/epoch
for actual model runner/cancel event plus late cleanup tasks and tool task/stop
event before handing physical work to them. Local per-identity stop gate is
permanent for that identity; no new reserve/send after signal even when durable
intent failed. Existing settled result read/replay may remain allowed. Check gate
again after awaited checkpoint preflight before model reservation (no async gap
between sync reserve/event/task registration). Do not globally stop another Run.
Timeout retains original tasks/events and subsequent drains join same work.
Model drain requires actual request/provider close + local retirement; old/foreign
unretired persisted attempts fail closed, fresh empty object cannot prove them.
Tool drain joins actual owned execution threads/tasks; persisted started/unknown
or unproved reserved calls must not return safe solely because registry is empty.
Do not reclassify unknown as not_started, zero budget holds or manufacture results.
Bound all waits under one deadline; repeated cancellation must not orphan cleanup.
Meaningful tests cover in-flight model cancellation/close/fees/no adoption, per-Run
isolation, timeout/retry same owned task, signal during checkpoint preflight zero
reserve/HTTP and wrong identity/unknown/fresh Gateway refusal. Use current fixtures
and real SQLite; no paid HTTP and no weakening default source/checkpoint guards.
Root implements coordinator retained ownership/cancellation service separately
after this stable API. No commit by subagent; report exact tests/limitations.

## /root/tool_progress NEXT after final validation

Your progress repair results received. Freeze your production paths now while
root commits the coherent round. Do an independent read-only review of the
agent_runtime.py facade/migration0023 and its source/model/wait composition.
Own only docs/implementation/agent-runtime-review.md; no code/test edits/commits.
Focus original graph-origin request/assembly/model-step recovery before fresh
preparation, correct role+instruction+dispatch binding and selected history,
same-driver checkpoint gate requirement, question original content binding,
and initial/confirmed-input control refresh. You did not implement this facade.
Use existing tests/results; run only a targeted evidence check if a real risk
needs it. Do not claim independent review of your own progress internals.

agent_runtime final integration request: extend your existing actual native-read
RunGraph integration after its candidate/running assertions to call production
RunFinalizer with runtime.ledger, exact latest segment/candidate and stopped
driver.verify_completion_candidate. Assert atomic formal result/status/claim
release, no extra HTTP/tool, receipt replay identical, validation_status not_run.
Use trusted ApprovalRedactionPolicy and registered projection; no public activation.
This proves the facade+native read+replay semantic success path end-to-end in one
test, without claiming patch/machine validation/G3. Root does not edit your paths.

## /root/continuation_sources NEXT after question review

Question review received and accepted by root. Next perform read-only A6 design
and implementation gap analysis for safe active Run cancellation and recovery.
Own only docs/implementation/recovery-next-status.md. Read design02/07/08,
runtime desktop_runtime/scheduler/dispatch/human/inputs/models/processes and
finalization plus plain graph/execution stop evidence ports. Identify a concrete
minimum production cancellation path with exact stop/retirement/claim barriers,
and an implementation sequence fitting current services, not a parallel ledger.
Differentiate same-process known stopped from restart/old epoch unknown. Do not
edit production/tests, do not broaden public capability or fabricate a callback
as proof. Include proposed constructor/API and meaningful fault/race tests.
Root continues validated0023/24/25 and facade/tool-progress integration.

Status check root 2026-12-06:0025 historical_user4 base-source +1upgrade tests and
28 old sources (33 combined) passed38.186s. Root --no-incremental mypy54 passes.
Question6 and oldwait/input26 pass; real old nested wait/input integration running.
Need continuation_sources independent question review before gate commit, then
agent_runtime final frozen signatures before0023 commit. Root no active source edits.

agent_runtime tool_progress new hook handshake: child reports optional
tool_progress_prepare=cycle.progress_prepare context hook to preload bounded
immutable result bytes outside UoW; progress_check stays DB-only and rechecks
registered refs/hash in counting transaction. Inject both after stable signature.
No tuple/key-stripping normalization; native explicit structures only. Root awaits
actual repeated-read B regression and changed-file positive before committing.

agent_runtime current historical_user API now landed in sources.py +0025 (root
owns tests/verification). _acquired should join selected message role and choose
kind='historical_user' for user, 'formal_result' for assistant, preserving original
run_source_messages ordinal. _build mandatory excludes BOTH historical kinds.
prepare_unit produces fixed explicit history data, no current user provenance.
_fact rechecks exact creation input_snapshot entry/version/hash, original same
Session/workspace trigger or unattached user, and excludes input/model sources.
Please wire narrow facade changes and add actual selected user first-prepare
consumer. Root writes standalone history-source/migration tests, no test overlap.
B also requested provider_id/streaming optional fixture setup for later dual SDK
facade consumers; do only if it does not delay stable0023, else tell root.

## /root/continuation_sources NEXT

0022 committed55f6750. Continue now as independent read-only reviewer of root
question-source changes (you did NOT implement these). Read /root/question_review
below and write docs/implementation/question-source-review.md only, no code edits.
Root6 question tests+26 legacy wait/input all pass; mypy5 passes. Focus callback
construction, unchanged decision payload/current scope and semantic failure vs SQL
failure treatment. AgentRuntime child owns integration caller. Do not rerun replay.

## /root/question_review

Independent read-only review root's question-source gate in human.py/inputs.py,
RoleCandidateService.question_content/question_check, AgentSource._question_basis/
question_source_check plus during_wait flags, migration0024 and test_question_sources.
Do not edit production/tests or commit. Own only question-source-review.md.
Find concrete regressions: current role candidate+payload binding, source revoked
between publication/prepare/entry/confirmed interrupt/answer, paused answer allowed,
old committed answer receipt preserved, semantic rejection commits withdrawal while
SQL failure forbids commit. 6 actual SDK/dualSQLite cases now pass (initial6 failed
missing codec role, fixed). Existing26 input/human pass, 5module strict passes.
Do not demand model execution after pause or reauthorize withdrawn original waits.
Review exact proof vs current source, fallback no-source legacy fixtures are internal
only and production facade requires configured source hooks. Finalization optional
read-only secondary review if time, B already reviewed without finding; current
independent input-only race test is rerunning. Report findings with paths/repro.

agent_runtime latest: both role serialization issues are fixed. Root actual paused
answer and real unentered retirement tests pass; last4 source-boundary cases in
progress (3 passed so far). Ensure role constructor _question_sources equals
sources.question_source_check or stage will deny QUESTION_SOURCE_VERIFIER_REQUIRED.
progress signature delivered cycle.progress_check; inject it now, BUT loop progress
semantic digest follow-up still being fixed by tool_progress, wait before tool-loop
claim. Your next work after facade tests: historical_user source (root will implement
base source support+0025; keep facade helper ready to choose based selected role).

agent_runtime question constructor final detail: RoleCandidateService(...,
question_source_check=sources.question_source_check), then HumanWaitService(...,
question_source_check=roles.question_check). Existing signature defaults None so
unrelated legacy fixtures keep working but actual model question requires both.
question_content returns original immutable JSON and does not grant execution.
stage_question source serializes from actual registered role-specific document,
not encode without role (initial6 tests exposed that mistake, root fixed).

tool_progress NEW B consumer review: full group document hash and actor
source_validity_digest include new assembly/snapshot/group/call/provider IDs, so
repeating the identical read never increments no_progress. Keep exact mapping
and source validity verification, BUT progress digests must normalize semantic
action/preconditions/result content excluding only allocation IDs/timestamps.
Retain file identity/hash, actual result/state/error/truncation facts. B keeps
conservative same preconditions+evidence counts even if action label changes.
Please address before handoff, test two actual identical reads with new model
assemblies/calls count no_progress. No weaken authorization or blanket key drop.

agent_runtime update: RoleCandidateService now optional question_source_check=
sources.question_source_check. Facade must require this exact callback and human
question_source_check=roles.question_check to enable model questions. Root added
dedicated AgentSource wait-aware exact scope check; model/tool fresh source_check
still unchanged. Root current test fixture rebinds RoleCandidateService accordingly.

Root question follow-up: current source_check assumes status=running and therefore
cannot be reused for answering waiting_input. Root now adds a narrow explicit
AgentSource.question_source_check plus _effective_plan/_evidence optional waiting
mode; actual current watermarks/head/evidence remain exact, only lifecycle waiting
is allowed and full original lineage uses replay_source_check. continuation_sources
keep ownership of _lineage/replay_source_check; these edits do not overlap.

Immediate continuation_sources approval: YES, implement AgentSource.replay_source_check
and _lineage(historical=True) narrow extension now. Default historical=False keeps
ledger semantics; history calls super().replay_source_check then recursive original
plan/evidence parents, checks source versions not current head/input watermarks.
No other AgentSource edits besides your already authorized unit slicing.

Immediate agent_runtime handoff: question gate API landed as documented below.
roles.question_content(tx, identity, decision) returns exact original registered
candidate JSON; read immutable content then human.stage_question(..., source=decision).
human.question_source_check must equal roles.question_check; construct a separate
HumanWaitService with this hook for facade/input/coordinator if tool human lacks it,
or require caller to construct matching hook. Do not silently allow model question
without it. Root owns new tests/0024/human/inputs/roles until verified.
B confirmed selected prior user message presently fails facade _acquired because
all run_source_messages are treated formal_result; SourceKind has no message.
Please maintain explicit closed handling for now, root will handle proper historical
user-source semantics after question tests; do not invent a kind in facade alone.

Root active 2026-12-06: owns human.py/inputs.py/role_candidates.py narrow question
source gate, migration0024_question_sources.sql and new question-source tests.
HumanWaitService(..., question_source_check=roles.question_check) will preserve
the exact callable across internal QuestionWaitService construction. stage_question
adds optional source: QuestionProposal, required when the trusted hook is configured.
RoleCandidateService.question_check(tx, identity, decision, question_document) checks
original registered candidate + exact question payload + current source, without
pause admission or poisoning UoW on semantic rejection. Persist immutable source
binding with the question; recheck before prepare/entry/publication/answer. Facade
should configure this same hook, read original registered candidate JSON and pass
source=decision; root will notify final signature. No external I/O in callback.
B confirmed group_ref+':observation' counting and will own run_graph adjustment;
new graph version required before production use, no frozen schema change.
0022 B regression now confirmed in test_agent_replay_lineage.py: only planner's
exclusive source revoked; ledger_source_check rejects actor but replay._binding
does not. continuation_sources owns recursive immutable lineage fix, root does
not edit its files. Source revoke is not equivalent to historical head change.

## /root/tool_progress

Next narrow A production ToolCycle->RunGraph progress/count gap. Own narrow
runtime/agent_ledger.py and runtime/tool_cycle.py, new tests/runtime/test_tool_progress.py
and docs/implementation/tool-progress-status.md.0020/0021 committed, files released.
Add explicit optional DB-only tool_progress checker to AgentLedger (default closed),
implemented in ToolCycleService from real original mappings/agent ToolDecision/
tool_group_results and actual calls/closures. Return original model_step_id +
ObservationProgress with action digest exact invocation sequence, preconditions
original valid source digest, evidence canonical full registered group result.
observation_progress(identity,group_ref,evidence_ref) verifies exact group result
and current authority (unknown/unsettled/adoptedFalse source not current reject).
_loop_source supports RunGraph event group_ref+':observation' through same verifier;
event step and three digests must match, source returns original agent_decisions
model step for existing FK. Must preserve source/identity/step freshness in SAME
counter tx, duplicate replay first avoids repeating effects. Original result data
alone is not new tool execution permission. No new public schema, no table needed.
Service checker is pure DB; use existing _group_document and mapping checks, no I/O.
Test real SDK->mapping->read/group result -> actual observation count + duplicate,
source revoked/forged hash/missing group result/unknown rejected without count.
No paid calls. No commits. Do not edit agent_sources/sources_v2/facade which other
agents own. Report stable signature for AgentRuntimeService to inject.

Current stable handoff:0021 committed f9bfa5c. acceptance_scope is finished.
Replay review from B: _binding direct sources._current is insufficient for derived
Confirmed B regression tests/agent/test_agent_replay_lineage.py (uncommitted B)
now exists; expected AdmissionDenied currently fails after two actual SDK requests.
agent_context snapshots, because _fact only verifies own artifact. Revoke only
original planner-exclusive source after actor adoption; actor direct sources still
active must NOT authorize replay. Add real regression and recursive immutable
lineage validity hook, without full fresh plan/input check rejecting all historical
watermarks. AgentSource._lineage currently calls _assembly_facts with current
watermarks, so likely need narrowly separate source-lineage verification for replay.
Do not silently treat a source snapshot's own hash as validity of ancestor sources.
continuation_sources may now edit sources_v2/model_dispatch and only variable-unit
dispatch in AgentSource._units as authorized. Root owns finalization.py/tests.
agent_runtime may move0023 into migrations now that0022 exists; no candidate bypass.
B gates committed29b3d5c: verify_prepared_step uses the ACTIVE current driver;
verify_completion_candidate accepts stopped/drained driver, including reopen then
inspect/stop/verify. Do not create parallel active adapters for model checks.

## /root/agent_runtime

Implement production AgentRuntime facade/composition (not bootstrap activation).
Own NEW runtime/agent_runtime.py, migration0023_agent_runtime.sql initially under
backend/migration_candidates until0022 replay exists, tests/runtime/test_agent_runtime.py
and tests/integration/test_agent_runtime.py, docs/implementation/agent-runtime-status.md.
Do not edit B/C, sources_v2, agent_sources, agent_ledger, tool_cycle or bootstrap.
Use actual AgentSourceService/RoleCandidateService/AgentLedger/ToolCycleService/
InputService/HumanWait/ModelGateway generic, no permissive source/candidate callbacks.
Fixed B bf8221b role_instruction(role) content is trusted context_instruction raw
artifact, registered + acquired mandatory in real builder and exact dispatch meter.
Role settings (4 exact FrozenModelDispatchSpec and instruction refs/schema/version)
persist immutable per Run; configure trusted caller only. Each role request binds
original graph operation expected position from actual reserved graph_segment
(checkpoint position stable across retries), role/trigger/step/input/context.
Persist request BEFORE building; deterministic request_id based original identity
and operation origin. No mutable latest context can replace a reused request.
Model step registration resumes existing assembly/step after partial commit;
read original step first, no second assembly/input when retrying. New dispatch
still fresh source-check. Existing original decisions read before fresh effect.
Prepare uses original trigger, confirmed inputs, selected formal history,
mandatory agent state, trusted instruction. Only actor exposed approved catalog
tools; role specs and maxoutput/thinking/streaming persist exact. Start with no
replay support unless continuation_sources gives stable authorized API; explicitly
reject tool continuation-required path until integrated, never silently omit it.
Require configured initial/control context before plan_snapshot; after confirmed
inputs refresh real control context with stable input/source basis. Stable context
request identity must not include a just-created context snapshot recursively.
QuestionProposal must use actual registered candidate -> HumanWaitService question
proposal with fixed original basis/schema/key, not model-controlled authority.
Delegate plan/evidence/count/completion to actual Ledger; completion remains candidate.
Use explicit methods or narrow typed helpers, no catch-all __getattr__ routing.
Root asked B for DurableGraphAdapter.verify_prepared_step(identity,PreparedModelStep)
trusted callback; use injected checkpoint verifier in ModelGateway construction,
do not import LangGraph into runtime. Only bootstrap integration may use framework.
B confirmed exact async method above under implementation, active request_once
position/checkpoint/task only, historical model_step or other node rejected.
Update: B methods now implemented/tested6, final commit pending. Actual source
root consumer uses them. API verify_prepared_step(identity,step) active driver;
verify_completion_candidate(expected,candidate_ref) stopped driver. Root owns new
finalization.py for exact success barrier, no new migration. Facade no need finish.
Test full actual RunGraph four roles with real source/candidate/ledger and offline
SDK, context contains fixed instruction, restart/repeat preparation preserves
IDs/bytes, source/input rejection, and real question if feasible. Reuse actual
fixture hardware/credentials but no fake business callbacks. No paid calls or
public capabilities, no commit. Report exact API/migration needs early.0021 currently
acceptance_scope fixes multi-step acceptance; wait final interface before testing.

## /root/acceptance_scope

Fix confirmed0021 review in agent-source-review.md. Own narrow AgentLedger,
agent_sources.py, tests/runtime/test_agent_sources.py plus status/review append.
Root stops editing these until done. Evidence digest is global for dispatch
freshness but cannot invalidate accepted step merely because other step gained
semantic candidate. Add explicit optional DB-only acceptance_check capability to
AgentLedger; default retains current exact-digest conservative behavior for other
callers. When supplied, still check epoch/input/context/plan/dependencies and original
source lineage, then delegate precise evidence applicability rather than whole
digest equality. AgentSourceService.acceptance_check verifies original snapshot
evidence is present byte-exact in current actual valid evidence, rejects missing/
changed/revoked original sources, and rejects additional candidate for SAME accepted
step (other-step append is allowed). No machine/human extension now, fail closed.
Current basis must have valid original registered snapshot too; do not trust caller
digest. Existing dispatch source_check must remain exact/full fresh, unchanged.
Wire actual source test fixture with new capability. Add real two-step dependent
SDK workflow both accept + reporter completion, and original evidence source revoke
test proving invalidation retained (even when new valid control basis exists).
Keep original per-step effects idempotent. Run targeted source plus AgentLedger
tests and strict, no commits. Let root know API and any design issue early.


## /root/recovery_plan

Read-only A6 implementation preparation. Read design07/08/10 relevant stopping,
recovery, formal result, epoch takeover requirements, actual scheduler.py,
dispatch.py/desktop_runtime.py/inputs.py/human.py, process/patch/model ledgers and
bootstrap. Identify smallest coherent next production safe-terminal/reconcile
service with real local stop evidence, unknown retention, formal message+event
atomicity and user recovery. No production edits, no commit. Own only
docs/implementation/recovery-next-status.md with concrete APIs/dependencies,
confirmed gaps and proposed focused tests. Do not invent new public schema or
equate graph stopped with side effects safe. Current root assembles AgentRuntime;
continuation_sources owns replay sources. Original A0-A7 goal persists.

## /root/continuation_sources

Start with new replay_sources/tests only and read existing sources_v2/model_dispatch.
Root is committing0021 shortly; do not edit sources_v2 until root marks0021 committed
in this file. B now owns pure deterministic role instruction generator separately.
Update:0021 commit delayed by acceptance-scope fix owned /root/acceptance_scope;
keep agent_sources.py untouched. Its _units zip needs narrow multi-message unit
dispatch; root authorizes you to adjust it AFTER acceptance_scope has finished,
not concurrently. Continue new replay service/tests and propose exact hook first.

Next coherent A4 production adopted-model/tool history integration. Own NEW
runtime/replay_sources.py, migration0022 only if needed, tests/runtime/
test_replay_sources.py and tests/integration/test_model_tool_replay.py,
docs/implementation/replay-sources-status.md. May narrowly extend sources_v2.py
and model_dispatch.py for authorized preloaded continuation material, but don't
edit agent_sources.py/tool_cycle.py/processes.py/B ports/Provider code. Source0021
is stable tested8+2 and B full four-role graph passed;0020 root is final reviewing.
Read design11 sections4/6, actual model-v2/builder_v2/meter_v2/provider continuation
and0018 mapping0020 complete results. Scope genuine source-ledger authorized
atomic assistant+all original tool result groups (plus text-only adopted output)
with exact original response/attempt/provider calls/catalog/exposure. Full group
must be from accepted retired response and real terminal result/closure for every
mapped call, unknown/unsettled denied, never synthesize not_executed for unknown.
Denied actual ledger becomes model not_executed preserving reason; succeeded not
adopted remains truthful historical fact, cannot gain current execution permission.
Keep original source provenance, hashes/validity, same Run/identity; no arbitrary
artifact/user payload can supply assistant/tool. Build pure ContextUnit and recheck
same whole group in register UoW. Use existing frozen v2 DTO, no schema edits.
Provider opaque continuation + streaming raw_ref preloaded only from exact same-
Run authorized references, bounded immutable bytes map (512/32MiB), never I/O from
meter. Bind map to dispatch remeasurement/check/restart, default generic service
still rejects unregistered replay. Do not just artifacts={} -> arbitrary dict.
Model/tool visible content must use explicit bounded truthful projection, retain
truncation/coverage; no raw secrets beyond tool's allowed data. After original
source revocation/input changes decide supported historical replay semantics by
existing model.v2 and11 rules; fail closed if unclear, report precise limitation.
Tests actual SDK offline+Gateway/tool mapping/read result->next actual SDK request
for two providers; stream continuation/raw original, whole-group crop, forged/
missing/wrongRun/unknown/revoked source rejects, bytes meter parity. No paid/live
calls. No commit. Root assembles AgentRuntime after stable replay API, send early
status API. Preserve shared B/C work and record exact gaps, not full G3 claim.

## /root/tool_cycle_review

Read-only independent0020 review now. Own docs/implementation/tool-cycle-review.md
only. Read runtime/tool_cycle.py,0020 migration,0018 actual registered mapping,
tests/runtime/test_tool_cycle.py and tests/integration/test_mapped_tool_cycle.py.
Five mapped read/revoke/guidance/unknown/replay tests passed, two actual nested
SDK->Human->Patch approve/deny tests passed. Source/role criteria still fixture,
but mapping/adoption/approval/write ledger are real. Root connected process
release_unstarted outside UoW after these tests. Focus duplicate/reentry, closure
facts vs true execution, freshness, unknown never replay, transaction mapping,
approvals, multi-call mixed dispositions. Run meaningful targeted reproduction;
no production edits/commit. Process pre-plan leak already under process_cleanup.

Root0020 update: B confirmed execute-node reentry on source revoke incorrectly
raised semantic AdmissionDenied into graph unknown. Root fixed explicit stale
codes only in inspect/result/execute/closure; mapping/corruption/control errors
propagate. execute checks results first, after prepare/execute race rechecks actual
row and only classifies unreserved stale. Added two source-only/prepare-race tests;
7 runtime+2 actual nested tests now running. Please review latest version.
Root fixed per-call invalidated approval lookup to original group-bound latest
approval lookup. That verifies a real invalidated group member before closing
all remaining unreserved mapped calls. Please write multi-call expiration repro
steps in tool-cycle-review.md; root adds stable regression. No production edits.
Root second review fix: ToolCallVerifier now rejects original persisted closures
before plan/reservation even if source remains fresh.0020 adds no-new-insert/no-
restart triggers. Multi-call expiry test now checks gateway.plan of closed sibling
fails TOOL_CALL_CLOSED. Root awaits your final targeted verification.

## /root/agent_source_review

Independent read-only review0021 agent_sources.py and narrow sources_v2 hooks,
AgentLedger interaction and tests/runtime/test_agent_sources.py. Own only
docs/implementation/agent-source-review.md. Eight actual SDK/source/role/ledger
tests and2 final cases pass; initial/root plan inspection and real apply_inputs
control refresh use actual builder/meter. Check immutable plan lineage/evidence,
fresh scopes vs original reads, first start/input refresh and replay, serial
current_basis design and current_decision_basis. Production scheduler/facade not
assembled yet, do not claim G3. Look for concrete service-level issues with
reproduction where possible. No edits to production/tests or commits.

## /root/process_cleanup

Fix verified independent review P2 in role-process-review.md. Own only narrow
changes runtime/processes.py/runtime/tools.py/tests/integration/test_process_gateway.py
and process-gateway-status.md. Root stops editing these until your completion.
Pre-plan SOURCE_REVOKED after ProcessJournal.prepare leaks prepared backend
workspace because no durable call exists and release_unstarted cannot release.
Also cover gateway.plan precommit denial, conflicting independently prepared same
call execute/plan. Need exact local preparation ownership cleanup after failure;
never dispose another committed/planned/started/unknown workspace during races.
Consider serializing local process plan adoption and failed cleanup using existing
RLock; once exact workspace is referenced by durable process_plans it belongs to
ledger and must be kept. SQL read uncertainty is not proof unregistered; do not
clear failure state. Existing same-document replay must preserve original owner.
Use real Windows backend regressions for no-call rejected prepare cleanup,
same-call two-preparation conflict cleans only loser, durable/unknown retained.
No commits, frozen schema or B/C file edits. Existing56 broad regressions passed,
do focused new failures then relevant tests and strict. Root commits0019 after
reviewer confirms this. All existing process Gateway APIs remain compatible.

## /root/review_delivery

Independent read-only review of uncommitted0018 role_candidates and0019 process
Gateway. Read their status docs and implementations, tests, migration constraints.
Root plans explicit commits once verified. Focus correctness: exact immutable
registered read vs fresh authority, transaction poisoning, duplicate/retry adopted
model mapping, process authorization/reservation/disposal, unknown no replay,
cancel/pause/input races. C typing fixes already committed b30c4e0. Run narrow
tests only as needed, do not edit production/tests or commit. Write findings
including file/line/evidence in docs/implementation/role-process-review.md.
If no concrete issues say so with verification limits. Then review new0020
tool_cycle.py read-only after root finishes patches; root currently owns edits.

Root update:0018 review accepted; root will commit only0018 paths. Root owns
fixing pre-plan process cleanup in tools.py/processes.py with race-safe exact
local preparation identity. Reviewer please proceed0020 now: 5 real mapped
read/race/reentry tests and2 nested SDK-to-Human-to-patch approve/deny passed.
Review closure projection/freshness/control/replay and multi-call behavior;
root just connected release_unstarted outside UoW. No production edits by reviewer.

## Current dispatch routing

Root resume update: C b30c4e0 fixes git/process strict typing. Root normal-import
strict mypy for tool_cycle/role_candidates/processes passed after that commit.
process_gateway: finish verification/status, and confirm unstarted process plan
resource disposal API for denied/stale ToolCycle closure. Current facade closes
planned ledger but must not leak prepared workspace. Please add DB-only lookup
plus outside-UoW disposal method if existing abandon_preparation needs full doc.
Do not edit tool_cycle.py, root owns it. role_readback: root saw original_group
non-poisoning fix and awaits final full dual-provider test evidence to commit0018.

Follow-up messages to old completed agents are arriving as empty history. NEW
agent /root/role_candidates owns the Round17 role candidate task immediately
below (formerly /root/source_review). The old source_review must remain idle.
Read this assignment file if your initial message is encrypted or empty.
Root now owns the plan basis correction in agent_ledger.py/tests after the old
patch_projection completed; do not edit it until reassigned for review.
NEW agent /root/process_gateway owns the Round17 foreground process Gateway
section below (formerly /root/patch_gateway). Old patch_gateway remains idle.
NEW agent /root/ledger_review reviews 0017 and agent_ledger.py read-only, including
the corrected original plan basis/fresh acceptance semantics. Report concrete
defects and tests in agent-ledger-review.md; do not edit code or commit.

Root follow-up for /root/role_candidates: _adoption compares actual attempt.step
to immutable model_steps.request literally. Valid retries change only
expected_step_version in _reserve. Normalize the original request version to
the actual reserved version, while independently verifying version/attempt
lineage; add a real retry then accepted role publication regression. Do not
reject legally accepted retry attempts. See model_dispatch/source_v2 parity.

Root is reading ToolCycle facade dependencies next (new runtime/tool_cycle.py,
potential migration0020). No tools.py edits by root while process agent owns
its hooks. Process agent: report any new planned-call restore/reuse API early;
facade will need reuse-before-prepare, original consumed approval, denied and
stale disposition, and atomic registered-role-mapping/source check at reservation.
Process agent required hook for next production facade: add optional trusted
call_check: Callable[[SqliteUnitOfWork, dict[str,Any]], None] to Gateway constructor
and call at _basis after existing config/source checks both planned/reserved,
and at successful adoption in _finish. Default None keeps component fixtures;
production ToolCycle construction will REQUIRE this verifier (not optional).
Root will provide verifier based on0018 original mapping + current authority.
No filesystem/await in this callback. A source failure on result must still settle
physical facts but mark adopted=False, without poisoning settlement UoW.
Hook signature clarification: call_check(tx, doc, reserved:bool), False for
pre-reservation/final adoption, True for already committed physical dispatch.
Existing policy lets reserved action finish after pause/guidance; avoid fresh
scheduler._admit in reserved=True. Root checks immutable mapping in that phase,
fresh source/input/basis for False. Report final signature in status.
Process agent: root added RunService process_tools exact allowlist and immutable
approved-process-v1 config, network unrestricted_local, environment minimal.v1,
sensitive_files=file_tools_denied_process_unisolated (honest process isolation
limit). Root updated PatchJournal policy set and native read v4/patch v2 because
tools.py changes implementation digests. Do not change those files. Your Gateway
read path also needs approved-process-v1 accepted. Tests can now use production
RunService process_tools, no fixture monkeypatch for capability. Default closed.

## /root/agent_sources (Round18 authoritative plan basis and role context)

Root has now created0020_tool_groups.sql. You may move0021 back into migrations
and remove candidate test manual migration bypass. Root owns0020/tool_cycle.py.

Implement production DB-only plan/evidence/role-context composition for generic
source service and AgentLedger/RoleCandidateService, not new callback fixtures.
Own NEW runtime/agent_sources.py, migration0021 if needed, tests/runtime/
test_agent_sources.py, agent-sources-status.md, and narrow sources_v2.py hooks.
Do not edit agent_ledger.py/role_candidates.py/tools.py/B modules; others own them.
Read actual0017 ledger, current0018 service, source_v2, B run_graph/roles/builder,
design05/10. Must keep immutable original planner basis and later role source
assemblies separate. Current generic _basis_facts rejects plan/step/evidence;
replace only through a mandatory concrete trusted plan/source check, no optional
default allow. Persist exact assembly to plan pointer/selected step/evidence
snapshot binding; at register/request/adoption verify original active plan and
authoritative evidence/source validity. Original plan source verification must
not recurse/cycle via its newly accepted head. Semantic role candidates can use
0018 records; machine/human evidence stays unavailable until actual ledger.
Expose methods usable by AgentLedger current_basis/source_check and
RoleCandidateService context; role/schema/criteria/requirements/question keys
must come from trusted runtime and stored original step, not model text. Need
actual GenericContextBuilder/source/ModelGateway+RoleCandidateService+AgentLedger
integration with different planner/actor/evaluator/reporter assemblies, original
source revoke, replan/input race and fresh evidence. Context output plans rendered
only as explicit data with actual source provenance, never arbitrary system text.
Don't silently authorize continuation/model/tool replay yet; root handles mapping
and ToolCycle first, then explicit continuation unit. Communicate minimal proposed
API in status early. Production public runtime remains unbound. No commit.

Role agent next consumption note: group_check currently calls _adoption admission
and current source before even reading persisted terminal tool results. ToolCycle
needs a DB-only immutable mapping verifier for recovery/denied/stale closure even
after new input/pause invalidates current execution. Keep fresh group_check for
reservation but expose separate original-group lookup that verifies exact adopted
facts/mapping/identity without granting current authority. Same concern stored
role decision replay after plan acceptance changed head. Coordinate via status;
do not loosen execution freshness checks. Proof ownership remains strict.
role_readback: original_group MUST be read-only and not wrap tx._operation; its
AdmissionDenied may be caught during late result settlement to mark not adopted
while retaining actual tool result. Same source verifiers follow that convention.

Agent sources required B consumer findings: RunGraph calls plan_snapshot BEFORE
first prepare_role_request. current_basis cannot require an assembly that does
not exist. After REAL apply_inputs, plan_snapshot must invalidate old plan and
reach planner despite stale old assemblies. No invented SourceGuard; use explicit
trusted setup path as needed. Test actual root graph order, not manual role first.
basis_for/current_decision_basis source errors occur before B try block; need
controlled handling/real comparable facts. See session-b-source-review.md latest.

## /root/role_readback (Round18 owner review fixes)

Previous role_candidates agent completed0018 and37 tests, but missed original
registered replay requirement. You now own runtime/role_candidates.py,
tests/runtime/test_role_candidates.py and role-candidates-status.md. No commit.
Existing _adoption always checks scheduler._admit/current input/source/context
before load_role_decision, prepare existing, load_tool_group. This blocks
registered decision read after its own plan acceptance changed head, and blocks
old group reading after input/source invalidation before ToolCycle can close.
Separate immutable original reads from fresh authorization. Validate original
adopted/retired exact request/response/source/mapping/same identity and reconstruct
original trusted context from stored bytes, not current callback, for ALREADY
REGISTERED replay only. New prepare/register and fresh decision_check/group_check
must still enforce current freshness. Keep signature of group_check fresh.
Add original_group(tx, identity, group) -> tuple[ToolCallMapping,...] DB-only exact
immutable lookup without authority; load_tool_group uses it. load_role_decision
uses existing registered row before fresh prepare/register; wrong outcome still
rejects. For identity enforce lease+same run/thread/epoch/graph versions/worker,
but no ready/current input prerequisite on immutable reads. No blanket skip of
artifact/mapping checks. Existing known candidate with stale sources readable,
new publication remains denied. Add real source revoke/input/pause/head-change
readbacks+forged attempt/group rejection, and repeated register unchanged effects.
Run focused real SDK tests and strict. Coordinate source agent through status
file: role_context used only fresh publication, immutable reads decode original.
Then independently review whole0018 for remaining concrete issues.

## /root/source_review (Round17 durable role candidates and native mapping)

Your generic source/dispatch is committed3adeca1. Next implement actual adopted
role-output publication and immutable provider-call to internal call/group mapping.
Own NEW migration0018_role_candidates.sql, runtime/role_candidates.py,
tests/runtime/test_role_candidates.py and role-candidates-status.md. No commits;
do not edit sources/models/tools/agent_ledger or B files. Read B role_output_v2,
role_output, actual ModelGateway.decision_source + accepted attempt rows, plain
ToolGroup and AgentLedger.decision_check requirement. Provide a narrow service
with prepare outside UoW/conditional register in UoW plus load_role_decision and
decision_check for AgentLedger. Focus generic model.v2 only, explicit reject old.
Trusted constructor current_basis/known_evidence/plan_requirements/criteria/plan
pointer/question key resolver provides actual facts; no model-claimed role/IDs/
sources. Independently query accepted completed retired exact model step/attempt/
response/role/schema and use exact original request+response bytes in pure B
prepare_generic_role_output; HMAC publication proof; on register recheck source
and current basis plus accepted row. Must reject in-flight source revoke/new
input/adoption mismatch. Persist canonical candidate+DecisionSource+RoleDecision,
one per original model step; reentry returns original without generating new IDs.
For tool_calls inspect real v2 output, assign stable internal IDs/group server-side,
persist exact provider_call_id/provider_name/full ToolRef/arguments/catalog/
exposure/ordinal/source relation; no tool execution or fake tool_calls table yet.
ToolGroup group_ref is a registered immutable Run artifact containing full mapping,
each row uniquely scoped provider call in original attempt. Repeated group uses
same IDs. Expose DB-only group/mapping verifier for future ToolCycle facade. B
bind checks cardinality only: your code must verify full mapping to original
output. decision_check rejects forged/ref-only objects and checks exact persisted
decision/source including candidate bytes digest registration. Never infer
machine evidence. Unknown plan/evidence provenance remains explicit until source
integration. Tests realSQLite/realSDK fixture accepted outputs; unit trusted facts
callbacks clearly marked, no alternative attempts/budget/business ledger. Update
status interface early for root and plan agent. Do not commit.

## /root/patch_gateway (Round17 foreground process Gateway)

After completed approval independent review, implement C ForegroundProcessTool
production execution behind existing tool_calls ledger. Own NEW migration0019
process ledger as needed, runtime/processes.py, native_process_catalog.py,
tests/runtime/test_processes.py and tests/integration/test_process_gateway.py,
process-gateway-status.md. You may edit tools.py for narrow process extension
hooks; root owns other public fields/catalog release, source/plan agents separate.
Read design04/06/07/13, C execution ports/Windows supervisor/process tool and
current PatchJournal exact consumed approval pattern. No copying alternate
gateway/attempt ledger; C prepare must not execute user code. Persist exact
ExecutionSpec/reservation before start; bind actual config/root/ToolRef/argv/
cwd/timeout/env/output/epoch. Inject trusted supervisor/execution backend instance;
unknown cannot restart. Default catalog disabled, exact trusted native handler,
no arbitrary shell/dynamic import. Frontground only; background explicitly denied.
Controlled_local external effects require original real consumed approval, with
complete trusted review (new ApprovalDisplayService available). Mandatory exact
execution authorization, supervisor tree stop/drain evidence; root exit not safe.
Use shared LocalArtifactStore for raw stdout/stderr/evidence with bounded outputs;
no claim success merely from exit0 or model text. Persist verifiable process facts
and failure/timeout/cancel/unknown, slot conservative until actual disposal.
If real validation ledger requires command purpose, add immutable explicit trusted
validation binding and evidence; do not let generic command claim passed criteria.
Do not edit RunService yet: state exact capabilities/policy hooks needed in status
and root will wire trusted allowlist. Tests actualWindows bounded child/tree,
cancel/timeout/output limit/storage failure/restart no replay, original approval.
No paid requests or production public capability activation. No commit. Reserve
migration0019 only;0017 plan and0018 role belong other agents.

## /root/patch_gateway (next: independent display review)

After your generic Gateway tests and status are complete, independently review
root's new runtime/approval_display.py, contracts/approval_display_v1.py,
contracts/schemas/approval-display-v1/display.schema.json and their tests. Own
only docs/implementation/approval-display-review.md for this review; no production
edits or commit. Focus secret leakage through keys/pointers, complete tree and
typed marker invariants, publication/register proof, strict numeric limits and
actual sameRun source binding. The intended service accepts registered canonical
tool_arguments, injected trusted policy; reference approval remains closed in C
until separate consumption. Root ran6 unit/codec+1 realWindows nested wait/write
tests and2 module strict mypy. Do not flag lack of arbitrary secret detector as
a bug: policy supplies known secrets and classified paths, standard sensitive
names redact automatically. Reproduce actual defects and report paths/lines;
scope includes whole-array/subtree redaction and inline omission risks.

## /root/source_review (required dispatch binding follow-up)

Your previous15 tests and limitations are received, but the meter defect is not
closed by documenting an external future factory. Implement trusted immutable
dispatch specification and paired meter/provider construction NOW in your owned
sources_v2.py or NEW runtime/model_dispatch.py (own this file too), migration0016
and tests. Persist exact ModelBinding/profile/provider config, output maximum,
thinking/streaming, byte-estimate policy, catalog/exposure and their scope. Recompute
measurement using the actual B projector/meter outside UoW during prepare; compare
full actual measurement to prepared assembly. check_request must reject measured9
then dispatch100 despite capacity100, and transport/thinking substitution. Expose
a concrete paired factory/check capability for patch_gateway; no permissive lambda
or mere opaque counter equality as production evidence. Read actual B provider
constructors and coordinate final signature with patch_gateway using status files.
Use mandatory explicit trusted configuration, not model payload. Preserve source
checks, old ledger, tests. Do not commit. Report exact interface early in status.
Latest B consumer reproduction: streaming/max_output mismatch reaches actual SDK.
Add equal-digit max_output4096 to4095 regression too; byte length alone cannot
prove configuration. Persist exact InputMeasurement/ByteEstimatePolicy/CapacityPolicy.
On restart rebuild paired factory from persistent spec and reject wrong provider,
factory or attempt, not just equivalent object attributes.
Latest B read-only review: GenericModelDispatch.factory allocates http transport
before result.check can fail; Gateway receives no provider if factory raises, so
async transport cannot close. Do all pure validation/remeasure/adapter construction
that can fail before allocating external HTTP transport, or provide an explicit
owned async cleanup path. Add a test closed-count on failure. measure_dispatch
artifacts={} deliberately rejects adopted replay until next provenance unit;
retain this limitation and do not claim continuation closure this round.
B now fixed SDK/Provider aclose in its owned files (uncommitted until B verifies):
transport ownership+one cleanup task+repeated cancellation join. Source factory
still must transfer ownership only after successful object creation; don't edit
B files. Use their unchanged aclose interface and test failure before return.
URGENT B integration note: your new postcheck assignment to _http_transport
bypasses OpenAISDKTransport cleanup owner established by its constructor.
After pure check, construct OpenAISDKTransport(http_transport=owned_transport,
streaming=spec) through official constructor and update provider+wrapper expected
transport identity together, or use a lazy owned HTTP wrapper at construction.
Do not inject _http_transport directly. Tell root when final B cleanup is consumed.

## /root/human_input_review (Round 15 approval display)

Root is implementing this unit now while the three active agent slots handle
sources, generic Gateway and plan ledger. Do not edit approval display files
unless root explicitly reassigns review; current assignment below is reference.

After completed patch review, implement trusted approval display producer for
existing HumanWaitService/PatchJournal. Own NEW runtime/approval_display.py,
tests/runtime/test_approval_display.py, docs/implementation/approval-display-status.md
only. No commit, no changes patches.py/human.py/schema/C files. Need exact
canonical original arguments→complete typed JSON Pointer leaf fields (existing
ReviewValue and ArgumentReview). Inline when every field fits existing128/4096
limits; otherwise complete UTF8 managed projection reference, never truncated.
Explicit immutable redaction policy supplied trusted construction: known secret
strings and classified JSON pointers (credential/project_secret/sensitive_content);
no model supplied policy. Full matched secret scalar replaced typed redacted
marker including occurrences inside code patch, no substring leak. Standard
sensitive field names in nested JSON require redaction, path guard remains
PatchJournal. Source arguments remain restricted_raw/hash unchanged. Entire
projection uses a fixed canonical JSON envelope with version/arguments_hash/
policy id/complete flag/typed leaf fields, publish+register proper sameRun source
projection. Reuse artifact store, no raw copy presented as redacted. Complete
fields enumerate every scalar including null/empty arrays/objects carefully:
arguments frozen six schemas don't need containers as ReviewValue, but reference
envelope should retain structure via pointer/container metadata if required.
Do not invent public schema without coordination: use existing API review mode
and content ref, communicate exact proposed canonical reference representation
in status BEFORE publishing schema. Root/C will formalize separate domain if
needed. Need tests real ArtifactStore/source binding/read API, secret values
hidden, whole patch preserved absent redaction, hash mismatch/oversize reject,
no executable args from display. Producer builds only arguments_display and
redaction_policy_version, trusted patch caller still builds paths/policy review.
Do not unlock C reference approval yet. Read if message empty/encrypted.

## /root/patch_projection (Round 15 plan and loop ledger)

Required root review follow-up: _active currently returns replace(plan,basis=current)
and plan_snapshot returns the current callback assembly. This contradicts B's
explicit original Plan assembly provenance requirement noted below. Keep original
PlanDocument immutable; plan_snapshot.current_basis should be the original plan
basis after DB current/source checks, not rewritten. Active plan applicability
and step acceptance use separately verified current decision basis. Add a test
with different valid planner/actor assemblies that asserts returned PlanDocument
bytes and sources equal original proposal, selection still validates, old source
revocation invalidates. Do not weaken B pure helper or fake source equivalence.
After correction please leave test/status final evidence. Root will review0017
before commit; do not move to further scope yet.
B has corroborated additional dependent sites: _complete validate_plan must use
reverified ORIGINAL plan.basis, whereas _accepted must compare acceptance basis
to explicit fresh current.evidence_digest (not original plan evidence). Pass fresh
current to _accepted from _evidence and other callers. Add distinct source assembly
and changed evidence regression so a valid evaluator acceptance is not immediately
invalidated. Existing11 tests don't cover these combinations.

Latest B consumer note: PlanSnapshot.current_basis must validate the ORIGINAL
PlanDocument.basis (including its original source assembly) after rechecking its
current validity. Do not substitute next actor/evaluator assembly basis merely
because input/context/plan pointer are current. current_decision_basis(identity,
PreparedModelStep) separately verifies that exact step guard. Preserve the two
semantics; inspect B validate_plan and run_graph original basis comparisons.

After completed projection work, implement A-owned persistent plan/loop/evidence
unit needed by B AgentRuntime. Own NEW migration0017_agent_ledger.sql,
runtime/agent_ledger.py, tests/runtime/test_agent_ledger.py,
docs/implementation/agent-ledger-status.md only. No commit/B files edits. Source
agent owns0016, generic ModelGateway agent owns models.py. Reuse B decisions
validate_plan/apply_loop_event/require_current_basis and agent_documents codecs,
read design02/10/11 and runtime/ports/agent.py. Need constructor scheduler/store
plus mandatory trusted current_basis(tx,identity) and decision/source verifier
callbacks (no default allow); actual DB model_steps accepted attempt/ref check
for any adopted model decision. Frozen PlanRequirements and LoopPolicy registered
from trusted setup, immutable perRun; stable plan accept/replan CAS, accepted
step/evidence applicability tied plan version/input/context/source. No model text
declares machine success. Machine evidence requires real validation ledger absent
so reject until narrow trusted writer is installed; semantic evidence may bind
actual adopted evaluator response. Do not fabricate validation/human approval.
loop_snapshot/persist_loop_update implement B port, recompute expected transition
using actual stored state and exact event id, repeat same id returns original,
different content conflicts, concurrent updates CAS, no caller-selected counters.
If observation evidence cannot independently bind tool ledger, reject unknown.
Completion readiness requires all required goal/criteria/steps and current facts;
stage candidate only, no terminal release. Changes in input/replan invalidate
acceptances without deleting history. Artifact bytes prepared outside transaction.
Do not create whole AgentRuntime facade; root composes later. Provide pure typed
methods with realSQLite/restart/race tests. Request boundary clarification in status
early; keep it minimal but production quality. Read this task if message missing.

## /root/patch_gateway (Round 14 generic ModelGateway)

New task after completed patch delivery: extend same runtime/models.py attempt/
budget/retirement ledger with explicit model.v2 protocol support. Own models.py,
NEW runtime/models_v2.py only if useful, tests/runtime/test_models_v2.py, and
docs/implementation/model-v2-gateway-status.md. No commits; do not edit patches,
sources or B files. Root source_review owns generic context registration now;
coordinate through source-v2-status.md/agent messages. Reuse full existing
reservation/send/retire/late accounting/retry/claim logic, no copied parallel
ModelGateway or alternate attempt tables. Add explicit protocol selection object
or class to internal validation boundaries (conservative choice). Old gateway
must reject generic rows and vice versa on restart/read_step/_current/decision;
persisted request contract_version identifies new version. Use B documents_v2
validator for step/attempt/result/output/input; preserve role/tool_catalog/
exposure_ref+digest/profile scope and strict mixed-version rejection. Generic
Provider uses same ModelProvider port with distinct schema dicts. Supply exact
step tool guard (catalog/availability/exposure ownership) via runtime source
service; never default authorize tools merely because refs are present. Source
check callback remains mandatory. Graph PreparedModelStep remains plain stable
port. No schema rewrite. Use real DB/offlineProvider tests for success/replay,
revocation, no usage, mixed input/output, catalog/exposure substitution and old
regression; actual dualProvider SDK consumption delegated to B after stable APIs.
Inspect model-v2 fields for top-level contract_version on attempt/results/fallback.
All source I/O outside UoW. Root owns pyproject/commits. Need minimal tested patch,
status API/limitations. Read this section if message encrypted/empty.

## /root/source_review (Round 14 generic context)

Extend authoritative ContextSourceService for B model-v2/context-v2 without
weakening the committed legacy path. Own sources.py, NEW runtime/sources_v2.py
if separate API materially simplifies, NEW migration0016 only if needed,
tests/runtime/test_sources_v2.py, docs/implementation/source-v2-status.md. No
commits; no B files/old schemas. Read real context/builder_v2/documents_v2 and
runtime/ports/context_v2, model-v2 schema and GenericPreparedContext. Preserve
current acquire/prepare_unit semantics and offline old fixtures. Need distinct
versioned prepare/register/check entrypoints for actual generic artifact/input/
manifest/exposure/capacity. Every request must bind exact measured catalog/exposure
and original tool refs, no empty-tools measure followed by added tools. Trust
source kind/role and explicit historical data exactly as current fix, expose a
generic unit helper only if required by B DTO. Candidate plans/evidence/model
continuations remain rejected until actual provenance ledger. Root will build
generic ModelGateway later, so deliver exact check interface accepting typed
prepared request/current basis and using tx only. Do not claim generic Gateway
enabled. Prefer shared existing source ledger and parallel assembly table rather
than modifying frozen existing assembly semantics if necessary. Migration0016
reserved to you; patch agent0015 stable. Ask B directly (authorized) for protocol
clarification if needed. Write minimal API/gaps/status. Read this assignment when
message empty/encrypted. This supersedes your completed source review work.

Root note: stable source commit34e453c and B realSDK consumer87cb494 exist.
B confirmed next dependency generic source/context; source APIs may become
methods on GenericContextSourceService subclass sharing authoritative facts,
with its own assembly table/version. New generic Gateway can use the same
attempt/accounting ledger via explicit protocol selection; root will implement.
Root assigned generic ModelGateway to /root/patch_gateway (completed previous
unit); coordinate exact callbacks. B notes GenericRequestMeter fully fixes
profile/role/catalog/exposure ref+digest/output/thinking/streaming/ModelBinding/
preloaded schemas. Trusted preparation should recompute measure outside UoW
with injected real meter and compare full manifest measurement; fix same request
policy binding for registration/use. Never infer meter validity from its string.
B reviewed in-progress sources_v2: max_output measured9/capacity1000 then
request1000 cannot pass; max_output/thinking/streaming must be immutable actual
meter/provider spec, not implied by opaque counter. Persist trusted canonical
spec plus measurement and remeasure outside UoW in preparation, require exact
spec at request check. Generic model profile lacks transport; don't pretend it
binds streaming/thinking. Coordinate provider factory proof/construction with
Gateway agent; no default fallback and no weakening check for tests.
B actual reproduction now636 vs638 SDK request bytes for output9 vs100 with
capacity100 using legitimate fixture; test this regression. Suggested A-owned
FrozenModelDispatchSpec dataclass (api/profile/provider config/model binding,
max_output,thinking,streaming,capacity policy); prepare requires real meter
constructed from same spec, recompute actual measurement; publish durable spec
record; provider factory requires exact stored spec on each attempt. Set precise
API with Gateway agent, user approval not needed for this routine binding fix.

## /root/human_input_review (Round 13 patch review)

Read-only review of new migration0015, runtime/patches.py and root tools.py /
runs.py / inputs.py patch hooks. Own docs/implementation/patch-review.md only.
No production/test edits or commit. Actual Windows per-file writes, exact
consumed approval, call reservation, scope/hash/root stale checks, input/pause/
cancel boundaries, exceptions before/after mutation, storage failure, immutable
journal, populated upgrade preservation. Agent patch_gateway owns those code
files and finishes20 tests. Review also new native_patch_catalog.py constraints.
Report concrete actionable bugs with reproducer and source line. Full baseline/
Git/undo/process/production approval redactor are declared absent, not regressions.
Root needs independent review before0015 commit. Run focused reproducers only.
Read this section when message payload missing/encrypted.

## /root/patch_projection (Round 12)

Implement actual bounded change set/file projections from the new0015 ledger
in runtime/queries.py and tests/api/test_queries.py (inspect actual existing
query test filename first); own only those and patch-projection-status.md.
No commit and no bootstrap activation. PatchJournal agent owns0015/patches/tests
and can still refine schema; read current file. Use existing frozen v2
RunSnapshot/ChangeSet/FileChange schemas, proper hash-bound projection refs only,
no raw ids masquerading as display refs, no made-up succeeded states. If frozen
projection requires missing facts return exact needed producer work in status;
root integrates narrow PatchJournal facts after coordination. Support bounded
changes_cursor tied same Run/version/seq/kind/ordinal with existing tools cursor
pattern, preserve unchanged tool semantics. Genuine multi-page change sets cannot
be silently dropped: inspect schema nested limits and design. Validate response
size and avoid leaking raw before/after/evidence in renderer. Tests actual DB
facts/cursor mismatch/stale/same snapshot/pagination. Validation ledger still
unimplemented remains empty. This is read API, never execution authority.
No B/C/schema edits. Read this section if message payload empty/encrypted.

## /root/source_review (Round 12)

Root follow-up: implement source review fixes in sources.py and test_sources.py,
and update source-review.md/source-ledger-status.md; no commit. B independently
reproduced artifact semantic escalation: arbitrary kind=tool_observation raw
artifact can be passed as system. Bind trusted artifact semantic kinds to allowed
context roles, fail closed for unsupported kinds; test system escalation and
ordinary tool data as bounded marked user data, never current user instructions.
Formal history must retain original Run id/status/message provenance visibly,
source hash remains original UTF8 body. Coordinate B convention using existing
context history helpers but do not mutate B files. Add failed/cancelled cases.
Also investigate B report: empty-tools measured assembly accepts added tools when
trusted tool_check exists; bind measured exact tool projection or reject mismatched
request at registration, do not claim callback alone fixes actual capacity meter.
Keep sources current strict validations/settlement behavior. Root owns pyproject.
This supersedes read-only scope below. Document concrete API for trusted source
preparation and unsupported scope. Root needs verified result before0014 commit.

Read-only review of runtime/sources.py, migration0014 and tests/runtime/test_sources.py.
Own only docs/implementation/source-review.md. No commits/code/test edits. Check
real authority, same Run/Session/Workspace, current source versions/expiry, exact
body vs bundle hashes, artifact I/O outside transaction and rechecks, candidate
source tampering, published HMAC/registry/rollback, ModelGateway callback/adoption
and accounting behavior. Actual B ContextBuilder assembly must be consumed. Known
scope: only artifact/trigger/applied input/explicit formal result; plan/evidence
and actual model/tool message provenance still rejected. No claim of full A4.
Run focused tests or isolated unittest reproducers. Report concrete findings with
reproducer and file/line references, distinguish staged missing functionality.
Current root integrates input/query, patch agent owns0015, do not touch theirs.

## /root/patch_gateway (Round 12)

Root resumed and implementing hooks now, exact patch_tools=(tool,) accepted.
Root hooks NOW implemented in tools.py/runs.py/inputs.py. Run real tests and
fix owned code; raise root issues in status. types-unidiff installed exact pin.
Will call retire_patch_plan in InputService._receive same UoW and _finish for
not_started. C asked to fix execution_v2 Any; root adds pinned types-unidiff.
Your populated migration tests should include current input_superseded terminal
facts. Continue your tests once root hook file changes appear; do not edit them.

Root agreement: proceed with your narrow common hooks; root implements them
after current input cancellation round. New tools.py InputSupersededResult is
explicit business cancellation with input_id, not C output; projection_ref may
be None, actual C completion remains projected. Migration0015 must preserve
these result rows/invalidation. Root will permit explicit reviewed patch ToolRef
mapping in RunService and compatible approved-patch-v1. Your status signatures
accepted: prepare/register_plan/require_approval/execute, expose plan(prepared).
Keep read operation behavior separate but share the central reservation ledger.

Implement the dependent A3b approved patch/write journal unit. Own only NEW
backend/migrations/0015_patch_journal.sql, runtime/patches.py,
tests/runtime/test_patches.py, tests/integration/test_patch_gateway.py,
docs/implementation/patch-gateway-status.md. Root owns tools.py/native_catalog.py
and will perform narrow common Gateway hooks after you report needed signatures.
Do not modify B/C/other A files, committed migrations, pyproject or commit.
Read design02/04/06/08/13, tools.py ledger, HumanWaitService/approvals/consumption,
C PatchPreflight/WindowsWorkspace/FileWritePlan/WriteEvidenceGuard. Scope is real
single/multi-file approved patch integration on the same tool_calls authority,
not an independent execute endpoint. Need patch preflight exact identity/before
bytes, immutable stored images/after/patch refs, preparation/approval binding,
one whole-call reservation after original wait consumed and all current gates,
per-file durable intent, C guarded write with post-read evidence, settle before
next file. Pause/guidance during reserved call do not interrupt between files;
cancel/deadline/health/conflict stops remaining work; unknown retains reservation.
Never fake human consumption, C FileWriteResult or readonly result. Actual tests
must include real Windows file changes + actual B persistent Human graph/SQLite
for approved first write, reject stale approval/input/policy/root, cancellation
after first file, partial/unknown and DB failure before/after file, restart never
replay. No automatic rollback. Protect secrets/control dirs with existing guard.
First report narrow required tools.py hooks/catalog binding changes into status,
before coding around existing readonly-only operation CHECK. Migration0015 may
extend central tool_calls operation constraints via correct tested SQLite rebuild;
keep all existing rows/triggers/FKs and immutable migration checksums. If table
rebuild risk cannot be contained, report concrete design to root, don't create
parallel call authority. Native catalog install versioning is root-owned; use
exact registered patch definition fixture pending root install. Preserve artifact
classification and ensure redacted projection never substitutes original bytes.
Keep public frozen six-tool/ToolRef schemas; do not invent new HTTP endpoints.
Status doc contains API, progress, tests and unresolved integration. Read this
assignment when spawn message payload is empty/encrypted.

## /root/human_input_review (Round 11)

Root FOLLOWUP: implement findings2 and3 now. Own only human.py decide receipt,
inputs.py answer and require_confirmed_inputs sections, tests/runtime/test_inputs.py,
tests/runtime/test_human.py, tests/integration/test_input_application.py for these
receipt/batch cases, and your review doc. No edits to InputService._receive or
guidance: root owns finding1 there. Stable ownership validation must prevent
cross-Run/wait receipt leaks while replay permits original committed identity
after worker/epoch/claim changes. Same key different body still conflicts.
Exact latest confirmed batch must bind current watermarks AND epoch. Review
scope is now fixes2/3 with tests, no commits; write status when complete.

Read-only review of uncommitted A migration0013, runtime/inputs.py, human.py,
dispatch.py, scheduler.py and real integration/test_input_application.py against
committed B graph-recovery e6a86a6. Own only docs/implementation/human-input-review.md.
Do not edit production/tests or commit. Check atomic question/answer/guidance,
original source, replay/confirmation, stopped unentered retirement, pause/cancel,
input invalidation and exact batch apply. Run focused tests. Identify actionable
production defects with evidence; no claiming A6 crash re-admission is implemented.
Current root handles desktop queued-input cancellation separately. Source agent
owns migration0014/sources.py. Final result and evidence in owned doc, even if
tool message payload appears empty. Keep doc concise.

## CURRENT ROUND 10 ASSIGNMENTS (supersede prior sections with same name)

### /root/source_ledger (NEW AGENT, Round 11)

Root immediate 2026-12-06: migration0014 line24 currently contains literal
`,0)+    OR`, making every fresh-database test fail near OR. Please fix that
owned SQL typo first and keep complete_statement syntax valid while developing.
Root's combined64 input/lifecycle tests all failed solely during initialize.

Implement A4 authoritative current source/ContextBuilder registration, one dependent
unit. Own backend/migrations/0014_context_sources.sql, runtime/sources.py,
tests/runtime/test_sources.py, docs/implementation/source-ledger-status.md only.
Do not edit messages/models/inputs/bootstrap/B files. No commit. Start with design
11 source validity and B context ports/builder/codec, existing A models.py source_check.
Need real SourceVersion/SourceGuard acquisition and verification in database UoW,
not arbitrary caller supplied hashes/default success. Sources initially actual
same-Run registered raw artifacts and eligible messages of same Session/Workspace:
initial trigger; applied guidance/answer; formal terminal result pointer when
explicitly selected. Formal history body hash is exact UTF8 content per B agreement,
separate from snapshot/bundle hash. Preserve scopes, status/validity_version/expiry
and immutable version history plus explicit CAS invalidation with durable provenance.
RunService.input_snapshot is initial snapshot and may contain old messages; verify
current actual source and reject changed/superseded/deleted/nonapplied data.
Unknown source kind rejects until its real ledger exists, not unchecked generic JSON.
Source acquisition outside DB can read artifact bytes through existing registered
reader, recheck metadata/current source versions in transaction after I/O.
Persist actual PreparedContext input/manifest/assembly/exposure bytes via shared
ArtifactStore outside UoW, then validate B codecs/digests/selected SourceGuard and
same Run/epoch/current watermarks and register immutable assembly plus refs in one
UoW. Do not derive current facts solely from B-returned guard. Expose a concrete
source_check(tx, DecisionBasis, server_now) compatible with ModelGateway, including
assembly/context/manifest/source-validity digests, exact source tuples, expiry,
current business facts. Plan/evidence_digest source remains future A orchestration;
reject unsupported plan basis instead of asserting authoritativeness. Emit status
with API before integration. Real SQLite/ArtifactStore+actual B ContextBuilder tests:
crossRun/Workspace rejection, stale message/input, expiry/CAS, tampered candidate,
registration race, restart exact reuse and transaction rollback. No public HTTP or
model dispatch, no paid requests, no fake SourceVersion factory in production.

### /root/round10_review (NEW AGENT)

Read-only production review of root queries/observation and owner-watch changes.
Own only docs/implementation/round10-review-status.md, no code/test edits/commit.
Inspect runtime/queries.py, budgets.py, api/observation.py/server.py plus new
tests/runtime/test_queries.py, tests/api/test_observation.py and actual Gateway
tests/integration/test_run_observation.py. Check snapshot consistency, cursor
binding, raw reference boundaries, SSE framing/auth/capacity/shutdown/cancellation.
Also inspect api/owner.py and desktop-v2/bootstrap for owner-loss/drain/validation
failures. Owner agent reports53 tests and strict mypy6 passed. Root is integrating
this round, not claiming run.observe/run.control bootstrap yet. Report concrete
findings and reproducer, distinguish existing scoped limitations. May run targeted
read-only tests. Public v1/v2 schemas/baselines unchanged; don't alter B/C paths.

### /root/human_inputs (NEW AGENT) or /root/human_wait Round 10

Priority consumer review from B: recheck_wait_entry persisted enter and graph
checkpointed it, but crash before await_human enters. On restart/revoke actual
parked position differs from entry_origin and wait_position is null. Current
inspect_wait_entry raises WAIT_ORIGINAL_POSITION_REQUIRED, while no unentered
record allows release. B is supplying a real checkpoint fault test in B paths.
Before broad A5b, implement explicit verified dispatched-but-unentered recovery
per design08 section6; absence of interrupt alone is not sufficient. Need actual
durable entry node+stopped checkpoint evidence, no in-flight resume/uncertain
writer, then safe withdrawal at current original dispatch lineage. Own your human
files, coordinate any B GraphPort gap via status, root relays. Migration0013 can
extend immutable entry retirement evidence rather than modifying0012 triggers.
Root/B agreement: B adding independent graph-recovery-v1 and plain
UnenteredWaitProof fixed kind+original WaitEntry+original/current GraphPosition+
awaiting TaskPosition+parent_checkpoint_id, marker human-wait.v2. Driver verifies
only after stop against real saver/pending writes; old graph missing marker rejects.
A must verify original stored entry/settled segment/no dispatched resume and append
immutable retirement evidence. B will deliver actual interface, avoid inventing it.
2026-12-06 resumed: B has fixed runtime/ports/graph_recovery.py signature:
UnenteredWaitProof(kind='unentered_wait', marker='human-wait.v2', entry:WaitEntry,
origin:GraphPosition, position:GraphPosition, awaiting_task:TaskPosition,
parent_checkpoint_id:str). UnenteredWaitInspector.inspect_unentered_wait(origin,
entry) -> proof, available on stopped DurableGraphAdapter. Still pending B tests.
Read the landed port now; consume only after their actual proof verification.
Root input hooks now available: GraphCoordinator(...,inputs=InputService) and
await apply_inputs(expected, segment_id, batch) -> GraphPosition. Input ledger
needs check_advance(tx,identity,expected) to reject any unconfirmed prepared batch
before subsequent ordinary/resume dispatch. Initial preparation before apply must
not be blocked by human.check_advance. On completed replay, root reconstructs
AppliedInputs(batch,stored_position) from exact stored request and verified initial
adapter result; confirm_application must compare durable graph request batch and
be idempotent, no fake watermark evidence. Root validates real AppliedInputs.batch
and checkpoint_saved, drains+settles then confirms. Please use production methods.

A5b questions, answers/guidance and durable input application as one dependent
unit. Own migration0013_human_inputs.sql, runtime/inputs.py, runtime/human.py,
conversations/messages.py (only real input provenance guard), tests/runtime/test_inputs.py,
tests/integration/test_input_application.py, tests/storage/test_messages.py if
needed and human_wait-status.md. Do not edit committed migrations. Implement
question staging/prepare/entry/confirm/answer/expiry using existing human ledger
patterns and B HumanRuntime; do not reduce approval checks. Strict frozen question
schema publishability/answer limits, one Run wait slot, stable CAS receipt, answer
creates immutable real input/message at received watermark, consumed wait precedes
input apply. Guidance queues even while paused/waiting (normal allowed states),
invalidates stale approval/question as design08 says, never auto-continues pause.
Atomic input/message/events/receipt, unique immutable batch, payload/hash and exact
original input IDs/range. Input application after actual graph apply_inputs and
stopped evidence confirms watermark/context exactly once; no external I/O in UoW.
Root owns scheduler/dispatch changes: report required hook/API analogous to
HumanWaitLedger. Extend human for question without replacing approval behavior.
Message input provenance must reference real input row, deferrable FK if circular,
no fake sources; model provenance root will integrate separately. Current run_inputs
in0007 stores initial Run creation text with seq0 (read exact schema), preserve it.
Real dual SQLite/B graph tests for new input before/after model/wait, stale answer,
paused receipt, apply crash windows and same batch no duplicate application.
Do not implement write authorization/terminal claim release. No commit. Read
design03/08 and existing frozen API/ports first. Root needs status before coding hooks.

### /root/native_catalog (NEW AGENT) or /root/readonly_gateway Round 10

Implement production immutable native catalog for 3 readonly operations and fixed
output envelope agreed with C. Own runtime/native_catalog.py, runtime/tools.py,
tests/runtime/test_native_catalog.py, tests/runtime/test_tools.py,
tests/integration/test_readonly_gateway.py, readonly_gateway-status.md. No migration
or C/B/schema/pyproject edits. C confirms their bounded nullable SchemaCatalog
supports closed {data: bounded-success-shape|null,error_code: bounded-string|null};
A trusted handler guarantees succeeded => data present/error null, failed/cancelled
=> data null/error_code, validated by actual executor. NativeObservation unchanged.
Use immutable exact tools-v2 ToolDefinition/ToolRef, CatalogArtifactManagement,
SqliteToolMetadata and real shared ArtifactStore. Register official read-only
schemas/definitions/canonical catalog with initial disabled (no user grant implied).
Return trusted exact NativeReadBindings and catalog record; optional explicit
management method to enable only after runtime caller supplies proper trusted
intent, never auto-enable by catalog presence. Need deterministic handler key/
implementation digest pinned to actual trusted code/declared version, not dynamic
imports or arbitrary source paths. Preserve old ToolRef versions/digests: new
initial definitions not yet deployed; fixture changes allowed with version bump
where immutable registered definition reused. Registry output schema bounds actual
list/read/search DTOs, all cursor pages; verify input contract and max output limits.
Missing file/cooperative cancellation now should settle genuine failed/cancelled
adapter facts with envelope, not permanent unknown. Unexpected/corrupt output still
unknown. Real Windows/SQLite/catalog idempotency/restart tests and source/projection
references. No commit, root integrates; do not claim execution API or write tools.

### /root/owner_watch (NEW AGENT) or /root/lifecycle_review Round 10

Previous fixes committed1916add (full DDL whitelist now also rejects CHECK and
conflict policies). Implement independent owner-watch desktop-v2 protocol and
composition. Own api/owner.py, api/desktop.py (preserve v1 behavior), bootstrap.py,
api/pipe.py (root explicitly extends ownership; retain protocol_version=1 default),
__main__.py, contracts/desktop_v2.py, schemas/desktop-v2/desktop.schema.json,
contracts/tests/test_desktop_v2.py, tests/api/test_owner.py,
tests/integration/test_owner_bootstrap.py and lifecycle-review-status.md.
No old frozen schemas/manifest/freeze/server.py edits. C actual Node24/Electron45
prototype proves stdio[3] maps CRT fd3, msvcrt.get_osfhandle(3), GetFileType PIPE=3;
parent writer destroy yields EOF. Parent hard crash may trigger libuv Job kill,
no time for evidence, must rely next startup reconcile. CLI fixed --owner-fd 3,
requires desktop mode, reject any other fd, no token/path/handle argv. Validate
inherited pipe not stdio reuse, ensure noninheritable after adoption, bounded no
payload protocol, own actual watcher cleanup (do not leave blocking thread after
safe shutdown). EOF/errors close health admission and trigger lifecycle local
stop+durable cancellation attempt; never fake successful terminal for started Run.
Current composition may exit after local stopped on owner death with durable
recovery records or conservative startup recovery, but cannot hang forever with
no parent. Provide explicit evidence and held lease lifetime. Desktop-v2 reuse v1
DTO definitions where safe but Startup/Listening protocol_version=2 plus explicit
verified owner-watch capability; HMAC domain must distinguish v2; incompatible
v1 remains rejected by v2 binding not silent downgrade. Existing --desktop without
owner stays v1 component mode for tests, production main uses v2 only. Read C
desktop/tests/owner-watch.integration.mjs and session-c transport docs. Coordinate
specific new codec fields via status early; root sends to C. Do not message B/C
without root in this assignment; no commit. Actual owned Python pipe tests and
negative regular file/stdin/wrong fd/EOF/extra payload plus v1 compatibility.

## Prior Assignments / Background

All work remains within A ownership, production standards, minimum coherent changes.
Do not commit or change another owner's files. Shared main has B/C active work.
Read this file when a collaboration payload is missing. Run targeted tests.
Recovery on 2026-12-06: each new subagent should take the section matching its
name below. This file is the complete assignment if tool-delivered text is empty.
Write progress and final result to docs/implementation/<agent-name>-status.md.
Do not wait for chat payload repair or modify the Codex application configuration.
The parent is actively working on instance.py and Run lifecycle foundations.
If more than one section could match, use your exact new task name.

## /root/artifact_registry or /root/tool_metadata_v2

Recovery: the three owned files already exist uncommitted. Review and finish
them, including their real tests. Do not replace them without reading. Migrations
currently lack 0005; messages_v2 is implementing it. A temporary migration folder
for isolated tests is acceptable; do not introduce a placeholder migration.

Implement tool definition/availability durable metadata for A1/K11.
Own backend/migrations/0006_tool_metadata.sql,
backend/src/devflow/infrastructure/sqlite/tool_metadata.py,
tests/storage/test_tool_metadata.py only.
Read docs/design/13-tool-harness.md registry section and C tools/registry.py,
tools/validation.py, runtime/ports/tools.py, tools/harness.schema.json.
Use C ToolRef and ToolAvailability shapes; do not invent replacements or edit C.
API stages register and CAS availability in caller UoW, committed read callback
can be injected into C ToolRegistry. Definitions stay immutable and initial
availability is disabled. Registration requires prior successful C registry
validation; choose a narrow explicit trusted validation boundary. Same identity
and digest is idempotent; different digest conflicts. Availability CAS increments
revision, writes audit atomically, exact ref binding checked, revoke is terminal.
Registered artifact/evidence refs must be verified committed metadata and their
hash/classification/size must match; do not put filesystem I/O in transactions.
Trusted tool definitions may need application-owned artifacts instead of fake Run
IDs: inspect and implement a coherent minimal owner-bound catalog artifact support
only if needed, report the gap first in your status file; do not create fake Runs.
Tests real SQLite, schema rejection, rollback on caught failure, concurrent CAS,
restart, old immutable references; no claims of Gateway reservation integration.
Migration 0005 reserved for messages. Root will integrate/check type configuration.

## /root/messages or /root/messages_v2

Implement messages persistence for A1 within caller UoW.
Own backend/migrations/0005_messages.sql,
backend/src/devflow/conversations/messages.py,
tests/storage/test_messages.py only.
Read docs/design/03-data-api-contracts.md 2.3 and contracts/schemas/v2/api.schema.json
Message, common MessageProvenance and events schemas. Reuse validate() and UoW.
Persist source IDs/watermarks immutable, Session/Run composite ownership, inline
content Unicode code-point offsets, version CAS, draft append/final/partial,
usage process/superseded/run_result semantics. Registered content_ref must point
to same-Run redacted projection with matching hash. Prevent caught validation
errors from permitting partial commit. Operations stage corresponding frozen v2
message.delta/finalized/usage_changed events atomically for Run messages.
Message creation should not expose arbitrary new public HTTP API. Formally sourced
model/input messages require actual ownership checks; do not create fake source
rows or unchecked arbitrary IDs. If source tables need later A4/A5 implementation,
provide explicit rejection until valid records exist and document this, while
fully implementing initial user/unsourced runtime messages. Do not weaken safety.
Expose get/list in bounded stable pagination suitable for existing frozen API.
Tests actual DB: Unicode offsets/CAS, rollback/events, source immutable and foreign
Run rejection, content projection rejection, restart. Root owns other migrations.

## /root/provider_config

Your previous provider persistence is committed in e8c51fc and documentation in
556f69f. Do not re-edit it. Complete your turn reporting existing result if still
active; no more work assigned currently.

## /root/desktop_protocol

Implement A-owned K7 bounded desktop handshake/auth/ready/shutdown protocol and
K6 authenticated projection content service and explicit contracts. Own:
backend/src/devflow/api/desktop.py, backend/src/devflow/api/content.py,
contracts/schemas/desktop-v1/desktop.schema.json, contracts/desktop_v1.py,
contracts/tests/test_desktop_v1.py, tests/api/test_desktop.py,
tests/api/test_content.py, docs/implementation/session-a-desktop-protocol.md.
Read desktop/docs/session-c-g0.md K7 proposal, desktop/docs/session-c-transport.md,
docs/design/03-data-api-contracts.md and 07 lifecycle, existing ArtifactStore,
runtime/health.py and runtime ports. Need concrete ordinary typed DTO/protocol,
bounded length-prefixed JSON private-pipe handshake with launch association,
main-only random secret, constant-time auth, literal loopback binding; never
token in argv/env/renderer/logs. Separate listening from ready. Ready must check
reconcile/health; managed stop reports actual controller drain status and keeps
paused/waiting Runs in shutdown selection. Do not fabricate completed runtime or
start fake HTTP server. Expose injected narrow callbacks until actual A2/A6
composition. K6 only registered same-Run redacted projection content, never raw
or arbitrary path; bounded UTF-8 text paging with explicit offsets/hash/limit.
Use new independent schema id under https://schemas.devflow.invalid/desktop/v1/.
Add positive/negative offline tests, real ArtifactStore integration for content,
bounded pipe/auth/replay/ready tests. Do not modify frozen contracts, shared
manifest/baseline/check or root dependencies; report schema for root to publish.
No C edits. Report limitations truthfully. Do not commit; root integrates.

## /root/catalog_store

Complete application catalog ownership in the existing shared ArtifactStore.
Own runtime/ports/artifacts.py, infrastructure/artifacts/store.py,
infrastructure/artifacts/catalog.py, tests/storage/test_catalog_artifacts.py,
infrastructure/artifacts/README.md. Preserve all existing Run artifact APIs and
ACLs. Do not fake Runs or introduce another byte store. Add a minimal explicit
CatalogArtifactRecord + registry/writer/read capabilities and reuse existing
atomic file publication/integrity reads. The trusted catalog writer may publish
raw definition/schema bytes before registration; those bytes must remain unreadable
to C until owner-bound catalog_artifacts metadata commits. Bridge to current
SqliteToolMetadata prepare_artifact/register_artifact through trusted precommit
verification of exact immutable published record, then committed reads. Keep no
filesystem I/O in UoW. Reject Run/catalog collisions, cross owner, changed metadata,
uncommitted reads, hardlink/symlink, hash/size tamper. Can add narrow methods to
SqliteToolMetadata only after notifying root via this status file; no migrations
needed unless justified. Do not edit schema 0006 already committed. Root works
runtime/runs and scheduler; your code must not depend on them. Tests actual store
and SQLite including C Registry registration. No commit; root integrates.

## /root/domain_review

Read-only consumer review of B new graph-v1/model-v1/context-v1/agent-v1 and C
tools-v2/execution schemas, codecs, fixtures vs public runtime ports and design.
Own only docs/implementation/session-a-domain-review.md. Identify concrete schema
or codec bugs, mixed-version mistakes, ownership/authorization/drain binding gaps,
or missing roundtrip fields that would make freeze unsafe. Run domain tests as
needed, don't weaken checks or edit B/C files. Root controls publication. Also
review A desktop-v1 protocol + api/desktop.py/content.py and report fixable risks.
Write findings with paths and examples; absence of runtime integration is known,
do not list that as a schema bug. No commit; root reads status/doc.

Current HEAD includes B four-domain dc9e8cf and A desktop c787679. New B
role-output.schema.json is in progress; review committed four domains first and
do not freeze any file. Parent scheduler/dispatch imports graph_documents (which
is framework-free); no imports of graph_adapter in A production runtime.

## /root/run_creation

Implement A2 durable Run creation/config snapshots with real current SQLite and
MessageRepository. Own backend/migrations/0007_run_configuration.sql,
backend/src/devflow/runtime/runs.py, tests/runtime/test_runs.py only. Root owns
scheduler.py and later 0008 migration. Read design02 lifecycle, 03 run_inputs,
06 permissions and frozen api v2 CreateRunRequest/Run, events RunCreated. No public
new API yet; support frozen CreateRunRequest with trusted default ask only. Reject
isolated_container and unsupported permission presets/capabilities before creating
facts. Trusted server supplies ProviderBinding, graph version/state version, actual
observed WorkspaceRoot and exact registered enabled ToolRefs/catalog snapshot;
client provides no trusted digest. Snapshot canonical JSON stored immutable with
hash and FK binding version/current provider head within creation UoW. Save exact
root identity, policy/catalog, model/profile/config, budget/absolute deadline and
initial user message/run_inputs together with run.created and command receipt.
Same key same body returns original response before rechecking mutable config;
changed body conflicts, same Session concurrent calls have one nonterminal Run.
Selected source_message_ids must have same Session/complete/current eligibility;
freeze their immutable IDs/content/hash/version, don't accept unsourced arbitrary
content or mutable lookup during recovery. Do not create fake catalogs/artifacts.
Design a narrow trusted prevalidated configuration proof outside transaction then
recheck real provider/tool rows inside. Read-only catalogs are allowed with ask,
do not enable write tools before A3b exists. Return existing frozen v2 Run projection.
Use separate run_configurations/run_inputs rows, preserve A0 bare rows migration;
missing config on historical A0 rows means not schedulable, never invent defaults.
Expose get(run_id), configuration(run_id) read methods. No scheduler/claim/epoch
mutations in your file. Shared helpers can be exported after evidence documented.
Tests real DB creation rollback/CAS/current config revoked/change/root mismatch,
message provenance/input snapshot, restart, no external callbacks while UoW held.
Do not commit; write docs/implementation/run_creation-status.md details.

Parent scheduler contract: 0008 adds worker_id, lease_expires_at,
pause_requested_at, paused_at, stop_reason, blocking_approval_id,
blocking_question_id to runs plus durable graph_segments. schedule only reads
graph_version/state_schema_version/deadline_at from run_configurations. Historical
rows without config remain excluded. Please keep those configuration columns.
Root will not edit your files until complete; tell status if schema changes.

2026-12-06 parent: 0008_graph_dispatch.sql and scheduler.py now exist. They only
use your documented graph_version/state_schema_version/deadline_at columns.

Parent review: frozen v2 RuntimeSnapshot graph_version uses common Id (no dots,
max128), but prepare accepts arbitrary <=256. Validate common v2 Id during
prepare and add rejection test; otherwise creation succeeds but dispatch rejects.

## /root/desktop_http

Implement the real bounded loopback HTTP transport for A's DesktopSession and
ProjectionContentService. Own backend/src/devflow/api/server.py,
backend/src/devflow/api/pipe.py, tests/api/test_server.py, tests/api/test_pipe.py,
contracts/schemas/desktop-v1/desktop.schema.json, contracts/desktop_v1.py,
contracts/tests/test_desktop_v1.py, docs/implementation/session-a-desktop-protocol.md.
Read existing api/desktop.py/content.py and C lifecycleClient.ts/Handshake.ts.
No fake runtime, no real CLI/bootstrap yet: root supplies real lifecycle runtime.
Use stdlib asyncio start_server with bounded connections/header/body/timeouts or
justify existing proven installed dependency; no unconstrained http.server use.
Support exactly desktop-v1 readiness, shutdown GET/POST and projection read. Bind
127.0.0.1 port 0 only; fixed Host, reject Origin/CORS, duplicate/framing headers,
transfer encoding, request smuggling, oversized body/query, unknown methods/routes.
Authenticate before protected lookup. No redirect/log token or body. Return HTTP
200 application/json Cache-Control:no-store on all valid protocol responses.
Define stable structured Error document and explicit HTTP status mapping in
x-devflow-http; preserve exact existing successful DTO shape. Sanitize errors.
Ensure response is drained before safe-exit callback is invoked. No arbitrary URL,
file or renderer proxy. Extend transport later via injected explicit route handlers.
pipe.py reads exactly one length-prefixed stdin frame + EOF within a deadline,
writes one Listening frame then closes stdout while process lives; use trusted
inherited handles. Host code may call helpers from __main__; do not own __main__.
Test actual sockets, framing/auth/errors, response flush, bounded slow clients,
and owned subprocess pipe EOF. Do not alter root dependencies, shared catalog or
baselines. Do not commit. Write desktop_http-status.md with interfaces/evidence.

Consumer review 2026-12-06: desktop validator accepts offset=0.0/limit=1.0,
which content service then slices and throws TypeError. Include exact Python int
rejection consistently (all integer fields, not just two) and JSON decode tests.
See session-a-domain-review.md. Root mypy observed server.py:54 float assignment
while you are still writing; resolve during your checks.
Parent full check ran while your files were in progress: 3 api failures: owned
child stdout EOF timeout, test_server run graph_thread_id='thread' violates
actual schema identity, close-waits test expected empty bytes but response had
already flushed. Please resolve and report tests after final edits; root excludes
in-progress API from current earlier-round evidence.

## /root/model_gateway

Implement A4 transactional ModelGateway and ledger as a coherent unit. Own
backend/migrations/0009_model_ledger.sql, backend/src/devflow/runtime/models.py,
tests/runtime/test_models.py. No other migration or shared ports edits. Read design
05-model-context.md (find actual name), runtime/ports/agent.py ModelCallRuntime,
ports/model.py, B providers/artifact bridges, frozen modules v2 and independent
model-v1 codecs, existing RunScheduler/runs/provider config/artifact registry.
Root owns graph dispatcher and later tool ledger. Scope: production attempt state,
stable immutable model step input/current source binding, CAS attempt reservation,
actual one request only outside UoW, unique accepted result reuse, usage accounting
including duplicate and late usage, unknown conservative holds, legal retry only
after local disposal + fresh admission + stored backoff, no SDK retry. Use injected
ModelProvider and existing real artifact registry; validate adopted refs belong to
same Run and digest. Tie role/expected output schema/DecisionSource to A-held trusted
preparation, never model payload. Do not fake ContextBuilder/role parsing: expose
narrow prepared-step registration, return ModelOutcome; root wires B context/roles.
Reserve max tokens/cost/attempt limits from actual frozen Run configuration and
exact provider version/current credential revocation. Observe health/lease/claim,
epoch/input/context and source validity transactionally before request; on result,
settle bill even if stale but reject stale adoption. Prepared request remains
immutable; validate outside transaction, recheck mutable facts in transaction.
Crash/unknown never automatic repeat. Cancellation preserves actual partial usage
from ProviderCancelled and local disposal facts. No network tests or paid API calls.
Message provenance table guard may be integrated later by root; do not invent source
records. Real SQLite concurrency/restart/rollback tests, async provider test verifies
no external await under UoW. Keep schema migration append-only and ensure budget
projection remains consistent with runs. Do not commit. Write model_gateway-status.md
including API, evidence and exact integration gaps. Use task file as assignment if
tool message is empty. Ask root via status file for material ambiguity.

Root consumer review FOLLOW-UP, model_gateway: register_step currently compares
basis.sources.context_sha256 == request.input_hash. B context.builder.py:103 and
agent.role_output.py:146 define context_sha256 as canonical request.context hash,
NOT whole ModelInputBundle bytes hash. Your tests guard fixture copies input hash
and masks mismatch, making real B ContextBuilder/role parser unusable. Fix guard
comparison to SHA256 canonical context, fixture accordingly, add negative input
hash substitution and actual prepare_role_output over decision_source integration
test. Root owns no edits to models.py until this review resolved. Also ensure
expected_output_schema equals B role_output_schema(role), not arbitrary actor-v1
string; trusted role/schema should be enforceable. Test this mismatch rejection.
Continue existing child with followup; no commit. Status update after verify.

## /root/readonly_gateway

Root follow-up review 2026-12-06: preserve root's added actual two-page cursor
integration test and nullable fixture. Review/fix result adoption and pre-start
settlement conditions in tools.py. _finish currently adopts when no cancellation,
claim/epoch/input/catalog match, but does not recheck health/deadline or wait slot.
Use original design to decide which must gate adoption, keep completed evidence
even when rejected. Verify that manual pause/new input after reservation does not
silently lose a durable planned call or contradict current-operation completion.
Before-start errors after planned persist need an explicit safe state rather than
permanent undrainable planned state where no external work ran. Unknown execution
must retain the conservative slot. Add meaningful regressions. Provide precise
success/failure output examples for C schema subset; do not relax output validation
or invent oneOf. Own existing readonly files and status only, no commits.

Implement A3a minimal real read-only ToolGateway, C native components, durable
stable call and reservation/result/event facts. Own backend/migrations/0010_tool_ledger.sql,
backend/src/devflow/runtime/tools.py, tests/runtime/test_tools.py and
tests/integration/test_readonly_gateway.py. Read design 04 tools/06 security,
tools/readonly.py/registry.py/executor.py/hooks.py/native_types.py and public ports,
RunService snapshots/CatalogArtifactManagement/RunScheduler. Root handles bootstrap,
model_gateway agent owns0009 only. Do not edit their modules or frozen contracts.
Use existing generic ToolRef/tools-v2 with exact snapshot and enabled revision
recheck, one call ID immutable arguments/digest/epoch/source, no arbitrary dynamic
handler or caller-supplied policy. Preparation executes real C Registry schema
validation before transaction; reserve in UoW after health/lease/claim/current basis,
provider-call mapping may be provided only trusted coordinator. Before hooks may
veto only, after hooks cannot replay execution; keep trusted structured hook audit.
ReadOnlyTools execution needs root/path guards/control and artifact writer; wire
real Windows workspace adapter and shared artifact store in integration test (no
fake file reads). All bytes outside UoW, artifact registration + result/observation
metadata + terminal call event in one transaction. A owns artifacts mapping.
Only existing read-only list/read/literal-search permitted; reject write/process/git
when requiring side effects until A3b. Native internal dispatcher cannot be public
HTTP direct tool command. Stable completed calls reused, unknown never automatically
rerun, revoke-vs-reserve and late cancel/epoch/source results tested. Immutable
preparation proof prevents caller tamper. Persist start reservation before C runs,
single active tool per Run, no write UoW across external callbacks. Cancellation
must not lose threads/tasks or authorize replay. C readonly synchronous I/O should
be dispatched without blocking event loop and drained before terminal result.
No commit; write readonly_gateway-status.md APIs/tests/gaps. If broad tool event
doesn't fit frozen enum do not silently reshape; preserve generic domain ledger
and ask root for next-version public event contract with concrete example.

Parent 2026-12-06: nullable Run projection fixed; rerun after 0011 migration.
C confirmed implementing SchemaCatalog bounded nullable one non-null type + null,
both orders, existing bounds retained. No public schema change. If error DTO needs
variant, write exact success/failure output examples and required distinction into
readonly_gateway-status.md; don't bypass validation or invent broad oneOf policy.

## /root/human_wait

Implement A5a genuine business wait + B persistent interrupt/resume handshake.
Own backend/migrations/0012_human_wait.sql, backend/src/devflow/runtime/human.py,
tests/runtime/test_human.py, tests/integration/test_human_wait.py. No other file
edits without root coordination. Read design08-human-in-the-loop.md, frozen
approval/request API, runtime/ports/agent.py HumanRuntime and graph.py WaitBinding,
agent/human.py and graph_adapter.py methods, GraphCoordinator/scheduler ledger.
Root owns scheduler/dispatch modifications: write needed APIs in human_wait-status.md
as soon as identified. Need actual preparing wait, unique Run slot, original
checkpoint/task/namespace binding, entry dispatch vs unentered coordination,
confirm only graph-inspected interrupt then pending approval publication, CAS
decision+receipt+unique resume intent, original resume + consumed receipt then
confirm transaction; pause/cancel/input invalidation and business vs graph crash
windows. Implement questions only if same ledger cleanly covers without reducing
approval rigor; A5b can follow. Never fake stopped evidence inside graph node.
Approvals refer to real prepared proposal artifact + call from A3a when possible;
A3b writes not enabled. Runtime asks for approval as evidence, no arbitrary user
payload authorizes tool. Production methods implement B plain HumanRuntime port;
external graph I/O outside UoW, coordinator verifies durable original GraphPosition.
Use real SQLite + B LangGraph HumanInteractionGraph in integration tests and actual
checkpoint store. Can use deterministic fixed legitimate proposal in test but no
fake interrupt/consumption evidence for integration. Read B examples/tests first.
Own no ports/B modules. No commit; status doc with precise construction/use cases,
root integration needs and tests. Preserve all shared work. Migration0012 follows
root lifecycle0011 and independently prepared model0009/tool0010.

Root integration agreement: root implements GraphCoordinator optional human port
with confirm_wait/pending_intent/reserve_resume hooks as in your status. Add
pending_bindings(identity) -> tuple[WaitBinding, ...] to return active preparing/
pending/decided/unconsumed bindings; coordinator must inspect these after a
segment, including unentered bindings absent from returned GraphPosition.waits.
Root scheduler.reserve accepts internal reservation_check callback executed in
same UoW; resume requires this callback and validates last settled expected
position. No direct resume public bypass. Agent integration test may instantiate
GraphCoordinator(..., human=service) and use await coordinator.resume(expected,
segment_id, intent). Root coding scheduler/dispatch now; tests wait for methods.
Root update: these APIs are now implemented in dispatch.py/scheduler.py and
existing 9 scheduler/real dual-db dispatch regressions pass. HumanWaitLedger
Protocol is in dispatch.py. Confirmation runs outside operation exception block,
so failed business confirm retains settled graph state (not marked unknown).
Repeated completed segment inspects real position/wait evidence with a fresh
same-epoch driver, drains it, and retries confirmation without executing nodes.
Please add required pending_bindings implementation and use coordinator in actual
integration. Any shape mismatch write status immediately. Root owns no human edits.
Root clarification: pending_bindings should include only dispatches that have
entry_dispatch_id and need graph inspection/confirmation, not the initial
prepare_wait parked boundary before entry arbitration. Otherwise inspect_wait
returns unverified and confirm_wait rejects a legitimate prepare boundary. For
the unentered case, include only once node recorded unentered. Add tests for
confirm crash after settled and retry original segment no duplicated nodes.
Root followup 2: prevent next segment after failed business confirmation. Please
implement check_advance(tx, identity, expected) on HumanWaitService, invoked by
coordinator reservation callback for ordinary advance (when human installed).
If a prior wait entry or consumption exists at latest settled position requiring
business confirmation, reject until confirm_wait succeeded. Legitimate prepared
boundary before first entry remains allowed. Root adds this Protocol/hook now.
Production coordinator APIs are ready, replace your temporary test composition
with GraphCoordinator(...,human=service) for at least real happy path+confirm crash.

## /root/lifecycle_review

Read-only production review of uncommitted bootstrap.py, __main__.py,
api/server.py, api/pipe.py, runtime/desktop_runtime.py and migration0011.
Own only docs/implementation/lifecycle-review-status.md. Identify concrete bugs
in actual launch/readiness/reconcile/managed shutdown composition, including
private pipe EOF/auth/frame, lifecycle cancellation and durable evidence. This
composition explicitly only enables desktop.lifecycle/projection.read, no Run
execution; do not call deliberately unavailable APIs bugs. Read C consumer
test desktop/tests/backend-bootstrap.integration.mjs and existing tests. May run
focused tests, do not edit production/tests or commit. Report severity/path and
reproducer or reason. Root needs review before commit. Other A agents own model,
tools, human. Do not touch theirs. Follow section if message payload missing.

Follow-up 2026-12-06: root fixed both findings in bootstrap.py and
runtime/desktop_runtime.py; new tests in existing owned files pass (7 lifecycle/
bootstrap). Please re-review the fixes read-only and update your status. Check
exact PK/default/not-null/BINARY index signature, rejection before WAL, same-ID
serialized retry of failed intent/stop/evidence with success idempotency. Root
also added missing run.finished event for never-started queued cancellation.
Do not delete paths automatically. Once review complete no more root edits needed.
# Current Root Cancellation Integration (2026-12-06)

Root owns new `runtime/cancellation.py`, cancellation integration tests and any
terminal evidence migration. Gateway and coordinator files remain assigned below.

Root now owns new `runtime/cancellation_dispositions.py` and
`tests/runtime/test_cancellation_dispositions.py` only. Implement transaction-only
input/wait disposition helpers used after actual execution retirement is verified:
`snapshot_dispositions(tx, identity) -> dict[str, Any]` and
`apply_dispositions(tx, identity, expected, evidence_ref, now) -> None`.
Validate exact run epoch and immutable terminal evidence artifact ownership.
Snapshot complete unresolved approval/question/input/application/resume facts;
apply must compare snapshot, invalidate preparing/pending/approved approvals,
withdraw only preparing/pending questions, preserve answered/skipped and original
resume intents/entry/decision fields, never set settled=1 without real graph proof.
Mark received inputs not_applied; prepared dispatched batches use explicit
APPLICATION_UNCONFIRMED reason, un-dispatched batches RUN_CANCELLED. Mark prepared
applications abandoned with terminal evidence reference (do not invent checkpoint
confirmation), retain already applied/confirmed facts. Emit existing validated
approval/question/input event shapes and clear run blocking IDs only in root final
transaction. Helper must require cancelling, current worker via root barrier;
it cannot itself prove graph retirement. Keep tests meaningful, no commits.
Read existing SQL triggers/production helpers first and report exact API/status in
`docs/implementation/cancellation-dispositions-status.md`.

