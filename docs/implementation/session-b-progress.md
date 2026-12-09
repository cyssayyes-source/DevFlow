# Session B Implementation Progress

Started: 2026-12-05. Goal: complete B's responsibilities in
`three-session-plan.md`, with one scoped commit per verified round.
This log supersedes the current-status portions of the initial B handoffs.
Component evidence, live protocol evidence and integrated acceptance remain
separate. Shared A/C files and in-progress changes belong to their owners.

## Round 1: Provider Streaming And Runtime Bridges

Implemented and verified:

- Both profiles support explicit bounded streaming, terminal evidence, partial
  results, usage-only chunks and raw continuation replay verification.
- HTTP error bodies remain bounded in streaming mode. Repeated cancellation
  joins stream/client cleanup before local completion evidence is returned.
- Artifact publication/registration/read-back and trusted credential binding
  use A's narrow capabilities. Cancellation joins actual ongoing work.
- A shared pure request projection matches SDK request bytes for both providers
  and both transport modes. Context measurement can consume it without I/O.
- The opt-in live protocol probe reopens disk evidence and creates a fresh
  adapter before the second request. Its registry/tool are explicit fixtures;
  it does not claim production Gateway, budget or approval integration.

Verification: 44 model/shared-provider tests passed; frozen public contract
checks passed 125 tests, 11 schemas and both existing release baselines.

### Live DeepSeek Evidence

Date: 2026-12-05, 23:23-23:24 Asia/Shanghai. Model: `deepseek-flash`.
Endpoint: official `https://api.deepseek.com`; profile:
`deepseek.chat-completions.v1`. Transport: streaming. SDK retries: disabled.

| Mode | Requests | Input tokens | Output tokens | Outcome |
| --- | ---: | ---: | ---: | --- |
| thinking disabled | 2 | 804 | 105 | tool call, exact file read, persisted continuation, correct final marker |
| thinking enabled | 2 | 847 | 101 | same assertions, private reasoning continuation preserved |

Total: 4 actual generation requests, 1,857 native input/output tokens. Cached
input is already included in input totals. Monetary cost remains unknown;
no price estimate is presented as a bill.

Raw evidence remains outside the repository in app-local temporary directories:

- `devflow-b-provider-probe-t341g8v2/report.json`
- `devflow-b-provider-probe-auocco_v/report.json`

The user-provided root `APIKEY.txt` is excluded through `.git/info/exclude`.
No secret is copied into source, reports or Git. Official OpenAI model discovery
returned HTTP 401; the user then explicitly deferred live OpenAI testing.
OpenAI offline protocol coverage remains enabled.

## Round 2: Exact Request Bytes And Conservative Capacity Estimates

`FrozenV2RequestMeter` consumes preloaded authorized artifacts and the same
Provider request projection used by dispatch. It measures the exact serialized
HTTP JSON body including tool schemas, raw continuation and stream options.
Its token estimate uses an explicit profile-bound byte/framing policy, is always
marked estimated, and is not presented as an exact tokenizer or vendor guarantee.
No source reads, credential resolution or network I/O occur during measurement.

Non-actor tools, changed profiles, missing/corrupt continuation and incompatible
generic exposure are rejected. Optional whole units are dropped deterministically;
mandatory overflow stops before request dispatch. A must fix the same schema
resolver, profile and parameters between measurement and request reservation.

Verification: all 34 context tests passed, including exact SDK body parity for
both profiles and transport modes. Meter strict type checks and compilation
passed. Real-model estimate calibration and model capacity configuration remain
required before a production limit guarantee.

## Round 3: Durable Agent Composition And Wait Evidence

`compile_run_graph` composes Plan-and-Execute/ReAct, one-attempt model calls,
serial tool groups, persistent approval/question waits, acceptance verification,
input confirmation and a resumable completion gate. Stable action identities
deduplicate persisted loop counters; unknown tool outcomes stop progression.
Machine acceptance requires independent, current, passed evidence. The root
does not submit Run success or erase counters on continuation.

Candidate B-owned capability DTOs/Protocols now live in
`runtime/ports/agent.py`. They import no graph framework or provider SDK. A's
consumer feedback in `session-a-interface-review.md` is reflected in explicit
`GraphPosition` arguments for wait entry/reinspection. Those values come from
the driver's verified original advance/resume cursor. A real entered interrupt
cannot be reclassified as unentered; withdrawal still consumes the original
intent. The coordinator must confirm consumption after its durable child receipt
and perform final writer drain before releasing an unentered wait.

`agent/graph_documents.py` adds a bounded offline graph document schema/codec,
round trips typed positions, input batches and drain/wait evidence, and rejects
mixed versions, extra fields, integral floats, stale execution identity and
contradictory evidence. It is a candidate contract, not a newly frozen public
release or independent proof of authorization.

Verification: all 131 B component tests passed (61 agent, 34 context, 32 model,
4 checkpoint), without skips. The 12 shared Provider cases passed in round 1.
Seven new agent/port modules pass isolated strict mypy with imports skipped and
missing third-party stub diagnostics disabled; this is not a full-backend type
coverage claim. The two repository architecture checks also passed.

The graph tests use actual LangGraph/SQLite and a durable test ledger. They
cover restart, original cursor/epoch, cancellation/drain, one-attempt retry,
known-result reuse, actual human interrupt/consumption, source invalidation,
plan dependencies, input confirmation, loop limits and completion continuation.
The test ledger is not A's production Gateway. G2/G3 remain unaccepted.

Coordination uses A `01a246b4-09f9-79d3-a4e5-11a45c91e53c` and current C
`01a246c6-161b-75d0-95b2-9d6607bfff4e`, as corrected by the user. The user
approved keeping B6/B7 disabled until the first loop and their required
contracts/transactional ports are verified.

## Remaining Work

| Package | Current state / next acceptance |
| --- | --- |
| B0/B1 | Durable driver, exact stopped-boundary reads, original store binding, absence and bounded backup holds verified; graph-recovery-v1 frozen in 2.2.0; A51/A53 retained internal composition and A61 explicitly selected desktop composition are stable; recovery with existing old-epoch history remains |
| B2 | Both SDKs pass offline Gateway/facade reconstruction and A53 production-owner native-read/formal-result consumers; ChatOpenAI/ChatDeepSeek integrate through A57 with partial/retry/cleanup consumers; B101/A73/B103 add explicit large-attempt Provider/registered dispatch, B104 pure role preparation and A76/B108 actual new-envelope Gateway accounting/retry/late-cleanup consumption; A77/A78/B109 verify new-envelope role/replay and second actual send; A79/B111 verify the actual logical root's last-slot report, same-epoch reopen and atomic semantic finalization with OpenAI offline; A85/A86 supply real creation/owner and B118 adds DeepSeek streaming four-role formal success with unchanged terminal replay. A90/B119 add logical read/continuation; A92-A94 supply OpenAI offline patch/process/combined-catalog consumers. Complete task/live and both-provider tool matrices remain |
| B3 | Deterministic builder/meter, persisted dispatch, authoritative plan/evidence and replay sources integrated; complete native-read continuation passed with both SDKs through A53's retained production owner; A90/B119 add actual logical Owner read8 to original DeepSeek streaming continuation and formal success. B151 extends actual combined DeepSeek Owner through exact three-tool reasoning/result continuation, evaluation and formal success, five attempts/100tokens; capacity calibration, B-BUG-004 responsiveness and broader task coverage remain |
| B4a | Real approval/question ledgers, nested consumption, approved patch and same-owner pause/cancel/deadline/active-budget boundaries passed; B85/B89 controlled graph has actual-runtime approval/patch/guidance/cancellation consumers and explicit new-profile selection in A66; B88 pause window closed by A2 34fce81; B114 adapts optional Run deadlines and B115 verifies real creation/Owner last-slot question, paused original answer consumption and typed limit with both offline ChatModels. A92-A94 verify logical Owner approved patch/process and a combined group; public/installed question and write-tool flow, complete fault coverage and prior-history recovery remain |
| B4b/B5 | Facade reconstruction, original mappings, logical-step/attempt retry accounting, actual supervisor and capture/export consumers passed; B123 adds explicit source HTTP-to-formal-result success. B157 independently accepts committed B-BUG-005 original trigger replay and the narrow B-BUG-004 preparation repair. Zero-dispatch old-owner recovery is separate from checkpoint migration. Broader responsiveness, machine acceptance, full old-history recovery and full fault matrix remain |
| B6 | Disabled in production. State9 accepted summary/ready/replacement and state10 pending successor are verified; state11 proofs are consumed by A108/A109 for adoption/send/retry. A110 supplies a SQL-fixture retained pump, A111 registers non-useful fallback/suppression. B153-B156 provide explicit state12 types/codec/compiler/live readers, retained approval and full-role completion-candidate fixture consumers. B139/B141/B142 cover selected death/replay/capacity boundaries. Production Owner/profile/contracts, A active fallback/count/send/retry integration, failure classification, semantic quality and full real-ledger crash/replay acceptance remain |
| B7 | Index engines transferred to T by the user's clarification (tool-local-index-handoff.md); B consumes fixed ToolRefs/exposure/results, with no duplicate engine or executor. B147/B148 cover parser reopen/full continuation/source revocation; B149 covers real local-model/LanceDB build/search/reopen/stale-hit exclusion. B152 covers normal desktop HTTP/profile/Owner parser task through original continuation, formal success and shutdown. B158 verifies enabled local-index build/search through the original desktop Owner, ToolRefs, continuation, formal result and replay. Installed UI, retrieval quality and fault/recovery acceptance remain |
| G3/T23 | Not accepted; selected production Gateway/desktop task consumers exist, but the complete same-build acceptance matrix has not run; live OpenAI is deferred by user |

The overall B objective is unfinished; component tests do not mark it complete.

## Round 4: Independent Contracts And Projection Verification

Commit: `dc9e8cf`. Date: 2026-12-06. The independent `graph-v1`, `model-v1`, `context-v1` and
`agent-v1` schema files use corresponding `/graph/v1/`, `/model/v1/`,
`/context/v1/` and `/agent/v1/` identifiers. Codecs consume these authoritative
files; graph no longer keeps an embedded hand-maintained schema. Frozen v1/v2
wire definitions and releases are unchanged. A owns publication and package data.

Graph fixtures cover all ten DTOs and original checkpoint/epoch/wait bindings.
Agent fixtures cover 33 DTOs with explicit role decisions, plan DAG/requirements,
source guards and deterministic loop-update verification. Decoding establishes
consistency only; authoritative source freshness and transactional adoption still
belong to A. Plan decoding needs original `plan_requirements` to verify goal,
constraint and capability coverage.

Context schemas cover source guards, capacity, measurement, manifests, assembly
and C's tool exposure. The builder consumes the same codec and verifies all
prepared bytes/digests, selected sources and indivisible replay units. Canonical
definition/catalog digests are no longer incorrectly equated with raw artifact
byte hashes; C verifies each according to its defined meaning.

Model domain facts explicitly reference existing v2 attempt/input/output and
continuation definitions. `ModelBinding` validation is shared with Provider
construction. `FixedToolProjection(profile, schemas)` supplies `project` and
`verify_projection` for C's `ToolRegistry.provider_exposures`. It uses C's bounded
offline SchemaCatalog and preserves input constraints in the existing Responses
or ChatCompletions wrapper. All references are rejected by SchemaCatalog, so
removing root `$id`/`$schema` cannot change reference resolution. Optional tool
descriptions are not included in this projection; source description documents
remain separately bound. Context callers must supply preloaded schema bytes.
This verifier does not enable generic tools in the frozen six-tool Provider.

A deterministic barrier also reproduced cancellation interrupting checkpoint
connection closure before lease release. Concurrent close calls now join one
cleanup task through repeated cancellation. New writes/drivers are refused while
closing, and the file lease releases only after actual connection closure.
Failure is retained and is not reported as successful closure or retried blindly.

Verification: 169 B tests passed without skips (73 agent, 47 context, 41 models,
8 checkpoints). Both architecture checks and 15 C exposure/contract tests passed;
the exposure suite requires discovery from `tests/tools` because its existing
fixture import is local. Six domain/model modules passed isolated strict mypy;
checkpoint retains its seven pre-existing third-party typing diagnostics.
`contracts.check` correctly blocks unbaselined new public contracts pending A's
review and release freeze. No test gate was relaxed and no new live request was
made. OpenAI live testing and B6/B7 remain deferred under the user's decisions.

## Round 5: Adopted Role Output Preparation And Scheduled Segments

`agent/role_output.py` consumes the runtime-fixed role/schema, original attempt
request, adopted immutable response and independently refreshed `DecisionBasis`.
It verifies response artifact identity/bytes, complete output, context/profile,
source and current evidence IDs. Model text cannot assign source, permissions,
budget, artifact references, plan identity or question keys. Plans retain the
original goal/criterion/constraint/capability requirements. Question schemas must
admit a bounded valid answer. Acceptance claims do not establish acceptance facts.

`prepare_role_output` returns immutable candidate bytes and digests without I/O.
A registers exact bytes after its checks, then `bind_role_output` constructs the
existing typed decision using that reference. Native tool calls only select the
actor branch; accompanying text remains in the original response and cannot
become another action. A must assign and persist internal call IDs, bind each to
the original provider invocation and supply its `ToolGroup`. B only checks group
cardinality; it does not claim mapping, authorization or registration evidence.
Non-actors reject execution tools. The standalone `role-output.schema.json`
does not change the already submitted agent schema. Compactor remains rejected.

A confirmed the original source/expected-schema/publication responsibilities.
A also exercised real business/checkpoint SQLite with its new GraphCoordinator.
B added an explicit real LangGraph/SQLite test for stopping each bounded segment,
then re-creating a same-epoch adapter on the same saver, verifying the original
position and continuing through operations, human resume, completion continuation
and input-batch replay. Old stopped adapters reject active work. A still owns
serialized ownership and fresh admission; epoch takeover is not implied.

Consumer strict checking exposed three Optional-narrowing diagnostics in the
graph codec. Explicit null branches fix them without ignores or schema changes.
Verification: all 86 Agent tests passed without skips, including 12 role-output
cases and both actual Provider adapters feeding synthetic text/tool responses
into preparation/binding. The 12 shared Provider contract tests also passed.
The root configured strict mypy passed 26 files at the consumer check; the new
role-output module also passed strict mypy with normal import following, beyond
its isolated check. No paid model request was made. A's release freeze and
production ModelGateway/HITL/candidate registration remain pending.

## Round 6: Generic Tool Requests, Exact Replay And Capacity

The independent `model.v2` candidate explicitly binds role, catalog, exposure
artifact/digest and the original Provider call name/ID with a full ToolRef.
Its seven document kinds round-trip through a bounded codec and reject frozen
six-tool documents in both directions. Historical assistant messages require
their original continuation; complete ordered tool groups cannot be partially
replayed. Runtime remains responsible for original step ownership, source
freshness, registration, admission and internal call-ID assignment.

Both generic Provider classes use C's actual Registry/SchemaCatalog and B's
FixedToolProjection over a copied authorized byte map. They dispatch the verified
wrappers unchanged, validate arguments against the exact original definition,
and retain the existing six-call limit. A fresh adapter replays the original
exposure even when a current exposure maps the same name to another tool.
Missing historical bytes and self-consistent artifact rewrites that alter the
stored mapping fail before credential resolution. No availability lookup can
change an old response's identity or authorize its execution.

GenericRequestMeter uses that same projector and binds profile, thinking,
transport mode, role, catalog, exposure and output capacity. Tests compare exact
bytes with actual SDK HTTP bodies for both Providers and both transport modes,
including restarted tool continuation. Measurement has no credential, artifact
capability or network reads. Token counts remain conservative configured
estimates, not tokenizer-calibrated model capacity guarantees.

Review found that a replacement transport could return a complete-looking
StreamResponse without terminal/raw evidence and obtain completed output.
Both adapter families now require terminal flags, no truncation, DeepSeek DONE,
and a matching reduction of the original stream before publishing executable
output. Failed evidence is retained. Existing protocol and cancellation cases
continue to pass. A's new production imports also exposed type narrowing and
coroutine typing gaps in agent/context/checkpoints; explicit checks, a typed
coroutine wrapper and an async-iterator return annotation fix them without
ignores or changes to public wire schemas.

Verification: 212 B component tests passed without skips (86 agent, 56 context,
62 models, 8 checkpoints), plus 12 shared Provider assertions and two architecture
checks. Six changed/new production modules passed strict mypy with normal
import following in A's `.venv`. One isolated streaming cancellation run initially
hit its existing three-second startup deadline during cold SDK import; rerunning
that case and the complete model suite passed without modifying its deadline.
No paid request was made; OpenAI live calls remain deferred.

At A's request, the new schema is temporarily in
`contracts/candidates/model-v2/model.schema.json`, with only a codec-local offline
registry, so unfinished model-v2 cannot enter the concurrent 2.1.0 freeze. It must
move to the independent public domain after A's freeze signal and undergo its
own release review. Global require_all is unchanged. Generic context assembly,
A4 adoption, full HITL integration, B6/B7 and G3 acceptance remain unfinished.

## Round 7: Actual Provider / ModelGateway Composition

After A froze release 2.1.0 at `84b13cb`, the model-v2 schema moved to
`contracts/schemas/model-v2/model.schema.json`. The codec now consumes the shared
offline registry. The complete release check correctly reports that the new
public domain needs a baseline; no old release or require_all rule was changed.

`tests/models/test_gateway_integration.py` runs one common assertion mixin against
OpenAIProvider and DeepSeekProvider with actual SDK MockTransport, ModelGateway,
business SQLite, checkpoint SQLite, ModelCallGraph, DurableGraphAdapter,
SqliteArtifactRegistry, LocalArtifactStore, PersistentCredentialResolver and B's
artifact/credential bridges. The checkpoint callback inspects the real persisted
child state, and source checks compare the authoritative Run context through
SourceGuard. Synthetic HTTP and a test root/publication adapter remain explicit.
This is subsystem integration, not production bootstrap, tool execution or G3.

All 14 integration cases passed: accepted output survives same-epoch driver and
Gateway reconstruction without another request; missing durable preparation and
revoked credentials prevent dispatch; unknown usage consumes the conservative
reservation; a rate limit retains persisted backoff and requires a new attempt;
cancellation joins SDK/artifact cleanup before retirement; input change keeps
fees but prevents adoption; pause lets the in-flight attempt settle and blocks
new preparation. The input-change case injects the race directly in the test DB
and does not claim the production input API is implemented. The role parser
consumes A's accepted source and fixed schema, and candidate registration uses
the real artifact registry. These runs make no paid network requests.

The SDK transport now has precise stream/client/response/cleanup types and usage
checks explicitly narrow integer counts. Root strict mypy with import following
and `--no-incremental` passed all 33 configured files. The 32 targeted SDK/stream/
generic-meter tests and 13 relocated model-v2 codec tests passed. A stale test
reference to the removed candidate-only validator was corrected and its complete
13-case codec suite rerun. B6/B7 and the full real task matrix remain disabled or
unaccepted under their existing prerequisites.

## Round 8: Generic Context Assembly And Historical Result Facts

`GenericContextBuilder` reuses the existing deterministic selection and atomic
tool-group rules with independent context.v2/model.v2 documents. The manifest
now binds the exact catalog, exposure artifact identity and digest used by the
meter and Provider. Its bounded codec, fixtures and prepared-context validation
reject mixed old/new documents, altered source/unit hashes and substituted
artifact identities. The frozen context-v1 output remains unchanged.

`HistoricalRunResult` is a framework-free input DTO for cross-Run formal results.
It requires original terminal status, formal-result/message identity, version,
Session/Workspace and SourceVersion. Both message_sha256 and source.sha256 cover
the exact original content UTF-8 bytes, not the containing snapshot. A confirmed
this matches RunService's source hashes. The runtime must independently verify
terminal status, the formal-result pointer, authorization and current sources.
`historical_result_unit` emits explicitly marked optional history data without
inventing an assistant continuation or current input entry. Failed/cancelled
results retain their status; no successful-task claim is inferred from text.

The actual SDK composition test builds the first request, preserves a complete
tool group in the second request, drops an optional unit under a fixed message
limit, reconstructs the Provider and compares measured bytes with both actual
SDK HTTP bodies. Both profiles and streaming modes pass. Assembly makes no
artifact, credential or network capability calls. Source invalidation at the
same context revision is still rejected. A continuation envelope also now uses
canonical JSON equality so a forged true/1.0 version cannot alias integer 1.

Verification: 74 context tests and 16 generic Provider/runtime-bridge tests
passed without skips. Root strict mypy passed 34 configured files; the seven
changed production modules passed an additional normal-import strict check.
No paid requests were made. `contracts.check` still correctly blocks the new
model-v2/context-v2 domains pending A's next reviewed release baseline.

A5a consumer review ran the 17 actual human-ledger/nested-checkpoint tests.
The registered-dispatch-before-interrupt crash window remains an identified
recovery gap: it blocks safely but cannot yet retire a withdrawn unentered
dispatch. B is preparing real checkpoint evidence and A owns its recovery
transaction. This round does not claim that recovery window, G2/G3, B6 or B7.

## Round 9: Stopped Unentered Wait Evidence

The actual subprocess regression reproduces the crash after a durable entry
checkpoint and before await_human runs. The new graph-recovery.v1 proof binds
the original dispatch/entry, exact ancestor task chain, same child namespace,
direct predecessor checkpoint, pending writes and the human-wait.v2 marker.
`inspect_unentered_wait` requires an already stopped adapter and no outstanding
writer or failed write. Entered interrupts, resume/consumption records, altered
task lineage and unmarked old graphs are rejected. Historical receipts for
different waits do not falsely describe consumption of the current wait.

The public independent schema/codec and framework-free port are now available.
Frozen graph-v1 and inspect_wait semantics remain unchanged. A consumes the
proof with its original settled segment and business dispatch, independently
checks no resume was dispatched and persists append-only retirement. A then
controls continuation, settlement and wait-slot release. The proof alone grants
none of those operations. New graph/state configuration must be explicit before
enabling recovery of the marked graphs.

Verification: 6 recovery codec/process tests, 20 graph-driver/codec regression
tests and 7 HumanGraph tests passed without skips, including real process kill,
16 schema rejection fixtures and loaded-checkpoint corruption counterexamples.
Four production modules passed strict mypy. A's new retirement/input integration
is being developed concurrently and is not claimed as accepted by this package.
See session-b-graph-recovery.md for the consumption order and exact API names.

## Round 10: Generic Adopted Role Output

`agent/role_output_v2.py` adds distinct prepare/bind entry points and a distinct
PreparedGenericRoleOutput type. They validate the adopted model.v2 request and
response against A's fixed role, expected text schema, DecisionSource and current
basis. The old and new public entry points reject each other's protocol/types.
Role text keeps the published agent-v1 schemas and shares the existing trusted
plan/question/evidence checks through one internal pure helper.

Native tool candidates have an independent agent.v2 envelope containing the
complete adopted model.v2 output. This retains the exact ToolRef, catalog,
exposure, profile, original provider call mapping and continuation. Tool calls
select the actor branch; accompanying text is retained but never parsed as a
second action. A registers exact candidate bytes and independently assigns and
persists internal call/group mappings. B checks group cardinality, not execution
permission or the business mapping. No artifact/model/business operation occurs
inside preparation or binding.

Verification: all 20 legacy/generic role-output tests passed without skips,
including actual offline Provider outputs for both profiles, all role branches,
unknown evidence/authority rejection, protocol separation and schema fixtures.
Both production role modules passed strict mypy. The 14 actual Provider/SQLite
ModelGateway integration cases also passed after extracting the shared text
helper. An independent read-only review found no correctness or binding issue.
The public agent-v2 schema awaits A's consumer review and release baseline;
production ModelGateway still uses its old six-tool protocol until explicitly
integrated. No paid request was made; B6/B7 and G3 are not accepted by this round.

## Round 11: Actual Context Source And Provider Composition

The source consumer review in `session-b-source-review.md` reproduced promotion
of ordinary artifact text to system instructions and loss of historical Run
status. A revised source representations to bind trusted artifact semantics and
uses B's HistoricalRunResult helper for explicit history. Context-v1 now rejects
tool-bearing requests while a persistent request/measurement binding is absent.
This does not claim generic ToolRef integration or complete Run orchestration.

The new `tests/models/test_source_gateway_integration.py` composes real source
acquisition and prepare_unit, deterministic ContextBuilder, the actual Provider
request meter, source publication/registration, SQLite ModelGateway, SDK HTTP
serialization, nested model checkpoints and adopted role-output parsing. HTTP
responses remain controlled fixtures. Both profiles check exact measured wire
bytes and durable response reuse, source revocation before dispatch, revocation
during HTTP, and real InputService.guidance during HTTP. Stale responses retain
actual usage but cannot become decisions; pre-dispatch revocation resolves no
credential and starts no attempt. Existing retry, unknown-usage, pause, cancel
and checkpoint-reentry checks also run against this real source service.

This composition exposed Gateway's use of the entity-ID validator for the
meter's bounded counter-version string. A corrected that consumer to context-v1
validation. The first joint run passed the original 14 cases but the 22 new cases
failed preparation at that boundary. After A's fix, two new assertions needed
the documented guidance state `received` instead of `pending`; the final source
suite passed all 22 tests without skips. Original Gateway fixture assertions now
derive conservative usage from the actual input reservation rather than a fixed
test-only count. No paid requests were made. A published the source service and
counter-version correction in `34e453c`, which is the prerequisite for these
consumer tests.

## Round 12: Persistent Loop Boundaries

RunGraph now checks the authoritative loop snapshot before preparing another
role request. A stopped/recreated driver cannot request another actor response
after a reached hard limit. Local step-round and no-progress limits are checked
for the selected step; old steps retain their counts without blocking unrelated
new steps. Global event/replan/question limits remain cumulative. All evaluator
branches verify the selected step before counters or branch effects.

An adopted actor question/replan first preflights its stable counter events. If
the remaining event allowance only covers the already-dispatched actor, the
graph persists that valid prefix and returns a control result without publishing
the question/replan. If execution is interrupted between two valid per-event
CAS writes, reentry recognizes the committed event and records only the missing
one. A real subprocess is killed after the first durable write for both branch
types; reopened runtime/checkpoint state resumes without another model request
or duplicate branch effect. The counter/action ledger in these tests remains a
durable fixture, not A's future production AgentRuntime implementation.

Verification: 49 decision/RunGraph/workflow tests passed, including the process
termination regressions; 20 agent/graph codec regressions also passed. Both
changed production modules passed strict mypy. Independent read review found
no remaining issue in this change and ran three key regressions separately.
No port or frozen schema changed. A's next integration work is context-v2 with
strict measurement binding, followed by production plan/evidence/counter and
provider-call mapping; B continues to consume those ordinary runtime ports.
G2/G3, B6 and B7 remain unaccepted under their existing prerequisites.

## Round 13: Process Loss After Model Adoption

`tests/models/test_model_adoption_recovery.py` uses the actual source service,
model Gateway, business SQLite, immutable artifact store, SDK and nested graph
checkpoint store. A subprocess executes one offline Provider request and signals
a barrier only after independently reading the committed accepted attempt,
response bytes, usage evidence and local retirement. The parent terminates the
process while ModelCall.request_once still awaits its return, before the graph
can save model_outcome.

Reopening the same Run/thread/epoch proves that the graph remains at the exact
original position with no saved outcome. Gateway and graph reentry reuse the
original attempt and response, and role parsing completes with the same source.
The restored harness forbids Provider construction, HTTP and credential reads.
Attempts, retirement, usage, budget, sources, assemblies and events remain
unchanged; consumed tokens remain 27 and reserved tokens zero. Artifact hashes
are rechecked from real registered bytes.

Both OpenAI and DeepSeek offline cases passed. Independent review and execution
also passed. Only HTTP responses and the runtime/root composition are fixtures;
the test makes no paid requests and does not claim production Run orchestration
or A6 epoch takeover/recovery admission. No application code or A/C path changed.

## Round 14: Live Generic Native Tool Protocol

`tests/models/live_generic_probe.py` is an explicit opt-in model.v2 probe using
the installed NativeReadCatalog read_file definition, FixedToolProjection,
GenericRequestMeter, streaming SDK, immutable disk artifacts and the actual
Windows ReadOnlyTools implementation. Each adapter is reconstructed before the
next request and reloads both its original continuation and captured stream.
The HTTP gate checks full canonical JSON equality and exact measured byte size.
The file guard permits only read access to the synthetic probe.txt. Run/attempt
allocation, artifact registration and model tool dispatch remain explicit probe
orchestration, not ModelGateway/ToolGateway authorization or production AgentRuntime.

Live runs used official DeepSeek `deepseek-flash`, profile
`deepseek.chat-completions.v1`, on 2026-12-06 at 03:43-03:47 Asia/Shanghai.
Only synthetic probe content and the native schema were sent. SDK retries were
disabled. The original argument assertions remained strict throughout.

| Run | Physical Requests | Input Tokens | Output Tokens | Result |
| --- | ---: | ---: | ---: | --- |
| Initial local wire guard | 0 | unknown | unknown | Field-order-sensitive guard rejected before HTTP; corrected to canonical content plus exact byte size |
| Thinking disabled | 2 | 999 | 95 | Exact native read, reopened continuation, correct final marker |
| Thinking enabled, original prompt | 1 | 430 | 380 | Model invented an optional all-zero expected hash; rejected with no tool read |
| Thinking enabled, explicit omit-unknown-hash prompt | 2 | 1174 | 183 | Exact native read, reopened continuation, correct final marker |

Total: 5 physical generation requests, 3261 native input/output tokens including
the failed tool proposal. Cached input is included in input totals. Monetary cost
is unknown. The failed report is preserved; it is not counted as a successful run.
Evidence remains outside Git in app-local temporary directories:
`devflow-b-generic-probe-ynvjczwa`, `devflow-b-generic-probe-oa9yz8p3`,
`devflow-b-generic-probe-m8gt3hjt`, and `devflow-b-generic-probe-2b1jvmt1`.

Offline preflight passes both profiles and both DeepSeek thinking modes with
actual SDK SSE handling and Windows reads. An unexposed tool never executes or
continues. Independent review found that a preparation failure left the probe's
custom HTTP transport open; the probe now explicitly closes it idempotently,
including constructor/measurement failures, with a no-dispatch regression.
APIKEY.txt remains locally ignored; no credential was printed or
committed. OpenAI live testing stays deferred. This is protocol evidence only;
G2/G3, production generic source/dispatch integration, B6 and B7 remain incomplete.

## Round 15: ToolCycle With Actual Approval And Patch Gateway

`tests/agent/test_tool_gateway_composition.py` composes the bounded ToolCycle
and nested HumanInteractionGraph with actual GraphCoordinator, HumanWaitService,
ReadOnlyToolGateway, PatchJournal, immutable artifacts, dual SQLite stores and
Windows file handles. The installed native patch catalog is used. The singleton
group, source mapping and workflow wrapper are explicit fixture orchestration;
production adopted-model-to-call mapping remains A's next integration boundary.

Before each actual write the test checks the original resume intent is settled,
the graph segment is settled with stopped driver/writers and no failed/pending
checkpoint writes, and the exact patch authorization/journal entry exists.
The successful path writes both files exactly once and verifies the real result.

Two reopened-driver cases let the real Gateway complete while the graph remains
at its original execute boundary without an observation. On same-epoch reentry,
success is reused without target preparation or another execution. A lost
observation after the first actual write produces unknown; reentry returns
recovery_required without replay or claiming a complete group. Original tool,
observation, authorization and file-change rows remain unchanged. A real in-flight
unsettled call also blocks graph dispatch with TOOL_CALL_UNSETTLED and preserves
A's recovering state and unknown segment until runtime recovery can reconcile it.

Verification: all 4 new cases and 9 existing workflow regressions passed on real
Windows without skips. Independent read review and a separate 4-case run passed;
the parent reran the combined 13 cases successfully. These are actual service
composition and stopped/rebuilt-driver checks, not process-kill or A6 epoch
takeover evidence. No production code or A/C-owned file changed.

## Round 16: Model Transport Cleanup Ownership

The probe review exposed the same pre-send resource gap in the production SDK
adapter: OpenAISDKTransport.aclose previously did nothing, so a caller-supplied
HTTP transport stayed open when request validation or preparation failed before
send. The SDK transport now owns its injected HTTP resource after construction;
client cleanup and explicit close join one persistent close task. Default HTTP
transports remain allocated only when sending. Closing rejects later sends.

Both frozen and generic Providers now retain their close task. Concurrent callers
wait for the same cleanup, repeated caller cancellation cannot detach it, and a
failed cleanup is not reported as success by a subsequent call. Constructor
failure before an adapter is returned leaves the supplied resources with the
caller, as documented. This does not replace A's local-retirement transaction.

Verification: 37 SDK, streaming and generic Provider tests passed; 25 actual
source/Gateway and offline native-probe regressions passed. The three changed
production modules passed nonincremental strict mypy. New cases cover unused
transport cleanup, preflight rejection for both profiles/protocols, exactly one
cleanup after success, concurrent close with repeated cancellation, and retained
close failure. No paid request was made for this change. A is replacing its
in-progress post-construction private transport assignment with constructor
injection so the dispatch wrapper preserves the same ownership contract.

## Round 17: Persisted Generic Dispatch And Actual SDK Adoption

`tests/models/test_generic_source_sdk.py` now consumes A's immutable
FrozenModelDispatchSpec and paired GenericModelDispatch factory/check through
ModelGateway.GENERIC_V2. The actual source ledger, native catalog, exposure
artifacts, deterministic builder/meter and model checkpoints precede reservation.
Gateway allocates the real step/attempt, settles usage and adopts the response;
its DecisionSource then drives B's pure generic role-candidate preparation.
No attempt identity or adoption is fabricated by this test.

Both SDKs send the exact measured native read_file schema via MockTransport in
both streaming and non-streaming modes. Streaming retains verified terminal and
raw evidence, including DeepSeek's required DONE marker.
The full ToolRef, original provider name/call ID, catalog, exposure and opaque
continuation remain bound in the adopted candidate. The test reconstructs source
service, dispatch capability, Gateway and driver before the first send, then
again after adoption: the original checkpoint and accepted response are reused
without another HTTP request, credential read, attempt or charge. The charged
fixture usage is 20 tokens for each provider. Tool execution is forbidden.

Same-digit output replacement (100 to 101), timeout replacement and mismatched
streaming/thinking dispatch settings are rejected before an attempt or HTTP
transport is allocated. Non-actor native exposure is rejected. The initial
integration run exposed A's private post-construction HTTP field assignment,
which failed against the new SDK cleanup owner with zero sends; A replaced it
with constructor injection before the passing rerun.

Verification: all 8 initial consumer cases passed; the successful paths were
extended with pre-send reconstruction and passed again. Two additional streaming
paths also passed. The final 10-case suite passed without skips in 79.652 seconds
using A's stable dependency `3adeca1`.
No paid call was made. This
tests the adopted tool candidate boundary; A's production group/call publication,
adopted model/tool continuation source registration, and complete Run loop remain
unfinished. The graph wrapper is a test composition, not a production factory.

## Round 18: Original Plan Assembly Across Role Reentry

The model port documentation now states that the composition root selects either
the frozen modules-v2 protocol or the independent model.v2 protocol explicitly;
the port never infers or translates between them. The agent port documents that
`PlanSnapshot.current_basis` is a fresh check of the immutable plan's original
assembly. Each role still obtains its own current decision basis.

Two durable RunGraph cases use distinct planner, actor, evaluator and reporter
assemblies. They verify that the original PlanDocument bytes and source basis
remain unchanged through tool/evaluator progress and checkpoint restart, while
the reporter resumes only after the original plan is rechecked. A failed original
plan recheck prevents another role request and leaves loop counters, acceptance
and completion unchanged.

Verification: the full `tests.agent.test_run_graph` suite passed 19 tests in
91.676 seconds with no skips. The new cases use the real SQLite checkpoint store
and restart boundary. A's in-progress AgentLedger still needs to separate
original-plan structural validation from current-role evidence validation in
`_active`/`_accepted`/`_complete`; this round changes no A-owned ledger file.

## Round 19: AgentLedger Consumption And Planner Commit Recovery

`tests/agent/test_agent_ledger_composition.py` consumes actual ModelGateway
adoption, role parsing, immutable artifacts and AgentLedger transactions from
the RunGraph decision node. Planner, actor, evaluator and reporter use different
assemblies; evaluator evidence also differs from the original plan's evidence.
The original PlanDocument remains unchanged, while accepted-step selection and
completion use the freshly checked acceptance facts.

Reconstructing the ledger preserves the original acceptance and completion
receipts. Replaying those decisions creates no extra acceptance or completion
candidate, and the Run remains running with its workspace claim. A fault after
the actor count commits but before the replan count causes reentry to append
only the missing count and original replan; two adopted model attempts remain.

The first two consumer tests passed in 5.952 seconds with no skips. Independent
review confirmed the original-plan/current-evidence separation. A's subsequent
review identified a second window: plan acceptance committed before the graph
saved its result. The proposal loader needs an exact accepted-plan replay path;
RunGraph must derive the plan-revision counter from the original decision basis,
not from the plan head observed on retry. Both sides now use those boundaries.

Two additional cases stop the actual graph at planner dispatch, start a child
using the original business and checkpoint stores, commit the plan, and kill the
child before the node returns. Reopening the original checkpoint preserves one
plan and one model attempt with zero first-plan revision events. Both original
decision-basis replay and refreshed-head input synchronization pass. Initial
exception injection correctly left a failed graph task and was refused by the
adapter; no failure/recovery guard was relaxed. A fifth case verifies that an
actual second plan still records exactly one replan event across ledger restart.

The first two cases invoke production nodes directly; the planner cases use the
real graph driver and subprocess termination. The offline Provider, source and
candidate callbacks remain explicit fixtures, and same-epoch fixture ownership
does not prove A6 recovery admission. Production model.v2 role registration and
complete Run orchestration remain separate work. Runtime dependency: `24dec59`.
Final verification: all 24 RunGraph and ledger-composition tests passed in
163.800 seconds without skips. Nonincremental strict mypy with normal imports
passed for the changed RunGraph module.

A's `313f97a` froze the four B additions in release 2.2.0 after all 32 B domain
consumer tests passed: model-v2, context-v2, agent-v2 and graph-recovery-v1.
No frozen schema changed in rounds 18 or 19.

## Round 20: Original Tool Facts And Source Composition Handoff

ToolCycleRuntime now explicitly documents that loading the immutable original
group does not grant new execution permission. Both inspection and direct execute
node reentry must recover existing outcomes before preparing new work; unknown
effects cannot become a fresh execute disposition.

The in-progress source/role composition review is recorded in
`session-b-source-review.md`: initial and post-input selection basis, registered
planner reentry, original group recovery, and same-transaction mapping/source
checks before tool reservation. Independent static review confirmed the initial
basis and planner reentry call paths. No application behavior or frozen schema
changed; diff whitespace checks passed. This documentation-only round adds no
runtime test or production acceptance claim. A's 0018 and AgentSourceService
remain dependencies for the next integrated B round.

## Round 21: Trusted Role Instructions From Frozen Output Contracts

`agent/role_instructions.py` supplies a pure `role_instruction(role)` factory.
Its immutable result fixes the instruction version, exact expected role schema,
resolved schema bytes, complete UTF-8 content and content hash. It accepts no
task text, model proposal or artifact input. Planner, actor, evaluator and reporter
instructions preserve the existing role boundaries; actor tool calls use only the
actually exposed native interface. Model text never supplies runtime authority.

The model-visible schema is derived from the frozen role output schema using
the existing offline scoped resolver. It includes only reachable definitions,
preserves reference siblings, and refuses unresolved/cyclic references, new scope
semantics or excessive expansion. No frozen schema or SDK request option changes.
All four instruction bodies fit the existing complete-message bound (1,437 to
5,545 bytes). A will register the exact content as the existing trusted
`context_instruction` artifact and mandatory unit before actual measurement.
Production binding and real-model behavior remain integration work.

Verification: 25 instruction and legacy/generic role-output tests passed in
7.449 seconds without skips. The new schema projection was compared with the
original validator on every role fixture, foreign-role bodies, missing fields,
forged authority fields and nested question/plan constraints. Unknown roles and
compactor remain rejected; immutable bytes/digests, unchanged registry and failed
reference/scope resolution are covered. Nonincremental strict mypy with normal
imports passed for the new production module. No paid model call was made.

## Round 22: Original Mapped Tool Results At Reopened Execute Checkpoints

`tests/agent/test_mapped_tool_recovery.py` consumes A's `086a05c` role mapping,
`8988396` Gateway and `3f0c9f3` ToolCycle. It stops the actual nested tool graph
at execute_one_tool, commits a physical result through the real services, closes
the saver, reconstructs the services/driver, and consumes the original checkpoint.
The original call/group/provider mapping, attempt and physical tool records stay
unchanged. Recovery forbids preparation, Gateway dispatch and native operations.

Both read and approved patch success reuse their results. Unknown after an actual
first patch write leaves the second file untouched and creates no group evidence.
A source revoked at the parked execution node closes without reservation and
returns needs_sync. Source-only invalidation during a reserved read persists its
successful physical result and unadopted observation, with input watermarks all
unchanged. Invalidation after adoption retains the original adopted record while
preventing its use as current evidence. No branch repeats physical work.

The first six tests passed in143.976s and the after-adoption test in30.136s.
After A added whole-group expiry and closed-mapping transaction protections, all
seven cases passed again within an eight-case combined run in161.462s, no skips.
The additional case was a separately reported semantic RunGraph consumer whose
source dependency is still under A's review. Independent review found no issue
in the six original recovery cases. These tests use actual SDK MockTransport,
source validity, original mapping, approvals, two SQLite stores and Windows I/O;
role criteria and the workflow root remain explicit fixtures. Same-epoch stopped
checkpoint consumption is not process-kill recovery or A6 takeover. No live model
call, G2/G3 acceptance or production Run termination is claimed.

## Round 23: Active Model And Stopped Completion Checkpoint Gates

DurableGraphAdapter now supplies two explicit read-only consumer checks without
changing frozen GraphPort or GraphPosition. `verify_prepared_step(identity, step)`
only succeeds inside the adapter's active dispatch at the original request_once
leaf. It verifies the complete current task/checkpoint chain, exact identity and
request/step fields, persisted channel values, and absence of unconsumed writes.
An empty ancestor static-child interrupt is the only permitted pending marker.
The final stop/health check happens after the final awaited snapshot read, so a
concurrent stop cannot authorize a later model request.

`verify_completion_candidate(expected, candidate_ref)` only accepts a stopped,
drained adapter at its actual root completion_gate with the original position,
exact stored completion reference and no pending writes. A must still perform
all business and external-writer terminal checks; the graph method never commits
Run success or releases its claim.

Verification: 22 gate, graph-adapter and graph-recovery-document tests passed in
40.425s without skips. Cases cover actual first request and eligible retry,
stopped/reopened dispatch, wrong identity/step/hash/role, historical step values
in retry/validation nodes, unconsumed request results, and a stop injected during
the final checkpoint read. Completion cases cover stop requirements, exact
candidate/position, reopen and pending gate writes. Nonincremental strict mypy
with normal imports passed. The actual source/Gateway RunGraph consumer also
passed both one-step and dependent two-step flows using these checks before the
last additional pending-write/stop hardening. Its separate dependency review is
still pending; this round does not claim terminal Run or A6 acceptance.

## Round 24: Authoritative Sources Across Complete Semantic Root Flows

`tests/agent/test_run_source_composition.py` consumes the stable source service
in `f9bfa5c`, original role mapping in `086a05c`, and checkpoint gates in
`29b3d5c`. The complete RunGraph uses GraphCoordinator, AgentSourceService,
RoleCandidateService, AgentLedger, ModelGateway, actual SDK serialization and
both SQLite stores. Model dispatch verifies the active request_once position;
the stopped completion candidate is checked against its exact root checkpoint.

The one-step flow uses four role attempts and five measured assemblies including
its initial control context. Two dependent steps use six attempts and seven
assemblies. Both preserve the original planner basis, keep distinct role
assemblies, settle all graph segments, and stage exactly one completion candidate.
The two-step case keeps the first acceptance valid as the second step adds
evidence. Actor counters are exact and no acceptance invalidation is appended.

Final verification: both cases passed in 151.090s without skips after the final
pending-write and concurrent-stop checkpoint hardening. The HTTP response bodies
and composition root remain fixtures. Source authorization, registration and
semantic acceptance use actual services; Run remains running and its workspace
claim is retained. This round does not enable production bootstrap, tool/model
continuation, machine acceptance, terminal Run success or A6 recovery admission.
No live model request was made. The separate derived replay-lineage revocation
regression remains open with A and is not included in this passing round.

## Round 25: Stable Tool Group Observation Counters

RunGraph now uses `group_ref + ':observation'` for the durable observation event,
matching A's transactional tool-progress checker. The evidence reference remains
the next role's trigger; it no longer determines count identity. The plain port
documents rechecking the original mapping, complete result and current sources
inside the committing transaction. No frozen schema or loop-limit policy changed.
A confirmed that production composition will fix a new graph version rather
than silently reuse the earlier algorithm for existing graphs.

`tests/agent/test_observation_recovery.py` kills an actual child after the SQLite
counter commit and before the graph node returns. Reopening discovers the newer
record_observation checkpoint and consumes the same event once, with model/tool
dispatch forbidden and non-counter facts unchanged. Two additional cases cover
same-group replay under another evidence reference and rejection when any of
the three progress digests changes. These use the durable fixture ledger, not
A's business ledger or A6 takeover.

Verification: all 22 RunGraph and observation-recovery tests passed in 253.256s
without skips. Nonincremental strict mypy with normal imports passed for the two
changed production modules. Independent review of the three new tests found no
issue. A's in-progress progress normalization still needs repeated identical
physical-read evidence: per-attempt IDs in progress hashes must not turn unchanged
results into apparent progress. That production dependency remains open.

## Round 26: Original Replay Ancestry And Confirmed Input Evolution

`tests/agent/test_agent_replay_lineage.py` consumes A's stable `55f6750` replay
source service. A real planner plan and adopted actor response establish the
original chain. Revoking only the planner-exclusive source must reject actor
history even though the actor's direct SourceGuard does not contain that source.
All eight acquire/material/expected/binding checks reject across the original
and rebuilt services, without changing original replay records or adding requests.

The positive case applies actual guidance through GraphCoordinator and confirms
both input watermarks and context revision from zero to one. Original history
and continuation bytes remain exactly readable across service reconstruction;
fresh execution-source checks still reject the old decision basis. This separates
historical provenance from permission to act on the current input head.

Verification: both cases passed in 67.956s without skips. Each uses two offline
SDK calls and real source/model/plan ledgers and checkpoints. The failing
reproduction before A's fix is recorded in session-b-source-review.md; no live
request, full Actor continuation or terminal task acceptance is claimed.

The same review document records B's independent read-only review of A's narrow
semantic RunFinalizer, now committed as `6df41b6`. No concrete checkpoint-gate
defect was found. A addressed the review's isolated input-race coverage gap.
Production facade recovery and comparable tool-progress consumers remain separate
rounds pending their stable runtime implementations.

## Round 27: Validated Question Content Comparison

`role_output.question_comparison_digest` validates the complete original proposal
with the existing module contract and publishability checks before computing a
versioned digest of prompt, response schema and allow_skip. Assigned question
keys and context do not reset comparison; wording, constraints and array order
remain exact. The helper neither publishes a question nor authorizes its source.

Verification: 24 question-comparison, legacy role-output and generic role-output
tests passed in 7.103s without skips. Nonincremental strict mypy with normal
imports passed for role_output. Independent events with different question keys
reach the repeated-question limit under the same content digest; exact replay is
idempotent. Malformed and unpublishable proposals cannot produce a digest.

RunGraph still uses its existing comparison behavior while A finishes the current
facade validation. The subsequent coordinated change must bind original candidate
content in the facade and ledger transaction, preserve model-step event identity,
and explicitly choose a new graph version. No frozen schema or public capability
changed, and no live request was made in this round.

## Round 28: Comparable Native Read Progress

`tests/agent/test_tool_progress_composition.py` consumes A's stable `da25580`.
Three independent actor attempts use actual source registration, SDK adoption,
original tool mappings, Windows reads and AgentLedger. The production
record_observation node records exactly one event per original group. Equal
arguments and equal native file results now compare equally despite distinct
attempt, assembly, group and call IDs; the third unchanged observation reaches
max_no_progress=2 and routes to evaluator. A changed third file result instead
resets the streak and permits the next actor.

Both cases passed in 137.270s without skips. Original plan and physical result
facts remain intact, and no duplicate model/tool dispatch or counter event is
introduced. Only SDK response bodies and isolated node orchestration are fixtures.
This round validates progress comparison at the real node/ledger boundary, not
public task execution, a complete facade flow, machine acceptance or A6 recovery.
No live model request was made.

## Round 29: Question Comparison At The Graph Boundary

RunGraph now requires the plain AgentRuntime.question_comparison_digest capability
for a validated QuestionProposal. It accepts only a lowercase SHA-256 digest before
building any loop events, and preserves model_step_id + ':question' as event
identity. Missing capability or malformed output does not fall back to the assigned
question key. The port requires runtime to read original registered content and
recheck the same content during the committing counter transaction.

Six targeted node/restart/process-loss regressions passed in 21.340s without skips.
Distinct model steps and question keys with equal content reach repeated_questions
and block a subsequent request. Exact reentry adds no event; changed content keeps
the next request eligible. Malformed comparison values produce neither counts nor
wait publication. Existing partial actor/question counter recovery still replays
only the missing event after actual child-process loss. Both changed production
modules passed nonincremental strict mypy with normal imports.

A's matching facade/ledger comparison and explicit new graph-version composition
are the next joint acceptance. The graph test ledger is a fixture and does not
replace that transactional consumer check. Frozen wire schemas remain unchanged.

## Round 30: Both SDKs Rebuild The Original Unsent Checkpoint

`tests/agent/test_agent_runtime_recovery.py` consumes A's stable `b324a73` facade.
OpenAI and DeepSeek, each streaming and nonstreaming, run the same complete root
flow and assertions. DeepSeek streaming also preserves its thinking profile.
Each case stops at the first nested request_once with zero HTTP requests, credential
reads or attempts, drains the driver/Gateway, closes the saver, then constructs
fresh runtime/Gateway/driver objects over the same business and checkpoint stores.

The original GraphPosition, immutable role request, assembly, instruction and
model input bytes remain exact. The new active driver verifies each of four SDK
requests. Four roles produce exactly four accepted attempts and one completion
candidate; no tool runs or extra request is created. All segments settle. Run
remains running with its claim retained, since this test does not invoke Finalizer.

All four cases passed in 414.550s without skips. HTTP responses and composition
configuration are fixtures; source registration, model accounting, adoption,
role/plan/evidence logic and both SQLite stores are actual implementations. This
is stopped same-epoch reconstruction, not process death or A6 epoch takeover.
No live request was made. A's separate native-read terminal integration retains
validation_status=not_run and is not machine-acceptance evidence.

## Round 31: Isolated Runtime Task Probe Preflight

The explicit DeepSeek runtime probe now uses actual Run creation, trusted role
instructions, measured source dispatch, role/call registration, native Windows
read, original tool continuation and semantic Finalizer. It preserves a private
synthetic workspace and all business/checkpoint/artifact evidence. The independent
success check requires the random file marker in both the adopted read result
and the formal final message. Request/attempt/token and drain facts are reported
without credentials; failed tasks retain their original state and claim.

Two offline SDK preflight cases passed in 357.724s without skips. Success takes
five requests and one physical read, then atomically publishes a formal result
and releases the claim. The connection-failure case takes one request/attempt,
records local retirement, retains the claim and drains all owned resources.
A fake secret embedded in the transport exception is absent from the report.
The response fixture now parses the actual Provider outcome/content wrapper.

Dependencies and usage are recorded in session-b-runtime-probe.md. This round
does not include a live request, public execution, machine passed status or G3
acceptance. OpenAI live remains deferred; B6/B7 retain their original gates.

## Round 32: Explicit Citation Scope After Live Refusal

The first isolated runtime live task made three DeepSeek-flash requests and one
successful adopted Windows read. The post-read actor returned a schema-valid
step_candidate citing a tool-history artifact outside the verified evidence list.
RoleOutput correctly refused that citation. All three attempts completed and
retired locally; the recovering Run retains its claim, and graph/model/tool drains
succeeded. Native usage was 8,391 input + 287 output = 8,678 tokens, including
1,536 cached input tokens. Cost is unknown; this is a failed task, not G3 success.
The immutable databases/artifacts/report remain at the location recorded in
session-b-runtime-probe.md.

Trusted role instructions now use version devflow.role-instructions.v2 and
explicitly permit only evidence_id values from the verified agent-state evidence
array in evidence_ids. Empty verified evidence requires an empty citation array;
tool-history/data/call references do not independently authorize citations. Parser,
known-evidence checks and source authority are unchanged. Existing Runs keep their
fixed instruction binding and cannot silently adopt the new bytes.

All 26 instruction, legacy/generic role-output and actual facade configuration
tests passed in 9.029s without skips. The changed production module passed strict
nonincremental mypy with normal imports. A confirmed the failed-task interpretation
and is preserving the same authority boundary. A's question-comparison consumer
is now stable in f8bd490, with its own 16 runtime/question and 22 B graph regressions
reported passing; the b-runtime-probe-v2 composition explicitly uses the new
question-content and group-observation algorithms.

## Round 33: Real DeepSeek Native Read And Formal Result

The second isolated live task with ee6d662 instruction v2 passed through actual
planner/actor/Windows read/actor/evaluator/reporter and RunFinalizer. Five physical
requests and five completed locally retired attempts produced one adopted native
read and its original continuation. The final formal result contains the exact
random marker independently verified from the read data. Saved database checks
confirm one formal result, one run.finished event, zero unsettled graph segments,
succeeded Run and claim release. All three drain checks passed. Machine validation
remains not_run in the actual terminal event.

DeepSeek-flash ran on its official endpoint without streaming, thinking or SDK
retries. It used 17,488 native input and 696 output tokens (18,184 total; cached
input already included). Including the preserved failed first task, this resumed
runtime experiment used eight physical requests and 26,862 tokens, with one failed
task and one successful task. Monetary cost remains unknown. Locations, timestamps
and report hashes are recorded in session-b-runtime-probe.md; no key entered Git.

This is an isolated synthetic semantic read task. Public execution, the full
G3/T23 task matrix, machine acceptance and A6 remain unfinished. OpenAI live is
still deferred and B6/B7 still wait for their agreed contracts and runtime gates.

## Round 34: Question Limits Across Real Answers And Input Application

`tests/agent/test_question_composition.py` consumes A f8bd490 and the actual
facade/source/role/Human/Input/AgentLedger services. A fixed new graph version
binds question-comparison semantics. The first planner question is answered,
resumed at its original wait and confirmed as input before a second independently
adopted question is asked. Different keys and source snapshots do not reset equal
content comparison. Rebuilding the runtime preserves both counts; the second
answer applies normally, but a third model request is blocked at the loop limit.

A positive case changes the prompt/schema and reaches a third prepared checkpoint
without sending a third HTTP request. A forged canonical-looking digest is rejected
by the actual counter transaction with no loop event, proposal or question row.
Both answered questions retain settled original intents and two applied input
receipts; completed segments, attempts and the retained Run claim are checked.

All three cases passed together in 80.577s without skips. Initial test development
incorrectly expected a pre-control node pause; the graph intentionally interrupts
after control_boundary at input_sync. The final test checks that actual position
and the persisted control reason/limit, without changing production graph logic.
SDK reply content remains a fixture. No new live request or A6 claim is made.

## Round 35: Actual SDK Accounting And Owned Root Retirement

`tests/models/test_facade_usage.py` and `test_owned_graph_stop.py` consume A's
stable 4d2918a owner interfaces. Both official SDK profiles run the same streaming
facade/root assertions; DeepSeek includes its thinking configuration. Complete
responses without usage remain adoptable, charge the exact conservative hold,
and survive reconstruction without another request. Trusted later usage revises
only the charged delta; repeated evidence is idempotent and conflicting evidence
is rejected. Measured partial output is charged without continuation or candidates.

The original active graph and actual SDK stream also exercise stop before send,
stop during partial output, and delayed stream closure. Bounded drain timeout and
cancelling a drain waiter retain original work. Late retirement preserves unknown
attempt status and conservative fees, never adopts or retries. Original saved
outcomes and graph positions are checked; fresh empty coordinators cannot attest
historical execution. Transport closes once, all original graph segments settle,
and repeated drain does not create attempts or fee records.

All ten cases passed together in 93.797s without skips after 4d2918a. Initial test
development incorrectly expected a cancelled request to enter retry_gate; the
actual stopped Gateway returns stale, and the final test verifies that original
checkpoint outcome and the absence of retry references. This round proves local
same-process retirement only: Run remains nonterminal with its claim retained.
Formal cancellation, old-process recovery and public control are separate gates.
No live request or credential access occurred; HTTP and secrets are test fixtures.

## Round 36: Fixed Capacity Refuses Before Any Provider I/O

`tests/context/test_facade_capacity.py` fixes a small input allowance before the
actual facade is configured. Both Provider profiles then refuse mandatory control
context at the original root preparation boundary with CONTEXT_LIMIT_EXCEEDED.
There is no assembly, model step, attempt, budget account, tool execution, credential
resolution or HTTP transport. All role configuration bytes remain exact; widening
the same Run's configuration is rejected before refusal, and reconstruction cannot
reopen the recovery-blocked Run afterward. The real graph and writers stop.

Two cases passed in 8.508s without skips against A 4d2918a. The current coordinator
records the failed graph segment as unknown and retains the Workspace claim; no
run.finished event or formal result exists. This is the local deterministic hard
refusal, not E10's required failed/not_run terminal workflow. A was notified of
that remaining error-finalization dependency. No live request was made, and the
test policy does not calibrate a real model's capacity.

## Round 37: Exact Receipt Recovery And Formal SDK Cancellation

`tests/agent/test_cancellation_receipts.py` consumes A 43bbe37 and 4d2918a.
Actual input checkpoint/segment settlement followed by a failed business callback
initially reproduced an incorrect abandoned disposition. A now retains original
AppliedInputs/WaitEvidence on the owning coordinator and confirms them after drain.
The regression checks the exact saved input batch/position, one applied event,
unchanged checkpoint and no new graph action. A second case confirms an already
consumed answered wait after its original business callback failed, while keeping
the answer's independently unapplied input truthful. No resume is repeated.

`tests/models/test_facade_cancellation.py` exercises both actual streaming SDKs
inside the active root graph. A delayed close first causes bounded cancellation
settlement to refuse, retaining the original attempt, claim and unfinished Run.
Releasing that same close then permits one formal cancelled result and finished
event, exact conservative token charge and claim release. Original request/attempt,
checkpoint, terminal evidence, no-adoption/no-retry and one transport close are
verified. Command and settlement receipt replay create no request, event or fee.

All four cases passed together in 36.559s without skips against stable A 43bbe37.
The finished validation status remains not_run. These cases cover current-process,
same-epoch owned cancellation; public control, old-owner recovery, deterministic
failure finalization and machine acceptance remain separate work. No live request
was made and no A/C implementation file was changed by B.

## Round 38: Cancellation Before The First Driver Exists

Two additional facade cases consume A 1b13865 for both fixed Provider profiles.
The actual Run already owns its Workspace claim and role configuration, but has
no graph segment or execution history. Cancellation completes without creating a
driver, model step, attempt, credential lookup, transport, tool or budget account.
The original coordinator proves zero drivers and zero segments against that empty
history. Exactly one finished event is saved, the claim is released and the same
terminal receipt is returned on retry. Both cases passed in 2.821s without skips.
This does not authorize an empty new coordinator to certify historical execution.

## Round 39: Actual Root Retry Admission And Original Attempt Accounting

`tests/models/test_facade_retry.py` runs both streaming SDK profiles through the
actual root, facade, source checks and checkpoint dispatch gate. A first HTTP 429
produces one retired failed attempt with conservative charges and persisted retry
time. Advancing before that time, including after facade/Gateway/coordinator
reconstruction, sends nothing. At the exact saved retry time the root reaches its
original request_once checkpoint and reserves a new attempt with the current
step version. Original input bytes, model configuration and wire request content
remain identical. The second accepted response enters the original planner
candidate registration; adoption replay produces no third request or charge.

Two refusals cover instruction withdrawal during backoff and real guidance arriving
after retry readiness but before dispatch. Both keep the original attempt, fees
and input immutable with no new reservation or credential access. Repeated HTTP 429
cannot reset the per-step attempt limit by rebuilding services: two conservative
charges remain, all holds are released, and the third request is refused. These
refusals retain the Run claim and do not invent a formal failed result.

All eight cases passed together in 78.271s without skips. The successful retry
cases were then extended through actual candidate registration and both passed
in 34.980s. Independent read-only review found no concrete defect. Initial test
development corrected a wrong error-code spelling and event-table name; no
production change was required. The stable execution dependency is A 4d2918a;
A's later terminal-only failure work remains separate and is not consumed here.

This is same-process, same-epoch service reconstruction over the original saver,
not old-process recovery or G3 completion. HTTP is controlled fixture transport;
no live request, real secret access or frozen contract change occurred.

## Round 40: Inflight Pause Intent And Guidance Through Both SDKs

`tests/models/test_facade_controls.py` holds each actual streaming SDK before its
terminal frame inside the original active root request. A real pause command
permits that request to complete, retire, charge measured usage and retain adoption,
while blocking another graph segment without reserving one. Continuing with the
current generation reuses the original checkpoint/response for planner candidate
registration with one HTTP request. Replayed commands do not repeat events, stale
generation is rejected and continue leaves the original budget intact.

When real guidance arrives while the same stream is pause-requested, the complete
old response and measured fees remain, but the step is superseded without adoption
or any candidate. Continue first reaches input_sync, applies and confirms the exact
input batch, then prepares a different step/input hash with the new input watermark.
The resulting bundle contains the new user input and no assistant continuation
from the unadopted response. Only the new response becomes a planner candidate;
the original attempt/result remain byte-exact and both requests are charged once.

All four cases passed in 59.257s without skips. After strengthening the bundle
checks to use structured message/continuation fields, both affected cases passed
in 38.935s. Independent read-only review found no concrete issue. No production
code, frozen contract, live API or real credential was changed or used.

A confirmed that running pause currently records requested intent but does not yet
publish a quiescent paused confirmation. These tests explicitly require no
run.paused event and do not claim that confirmation, E06/G3 or old-owner recovery.
The terminal-only capacity failure service remains A's separate in-progress round.

## Round 41: Trim Oversized Message Unions Before Provider Meter Validation

Both actual Provider meters reproduced a Builder defect: individually valid units
with 257 combined messages reached model schema validation before deterministic
optional trimming. Even removable history raised maxItems, and mandatory overflow
escaped as a contract error instead of CONTEXT_LIMIT_EXCEEDED.

Builder now checks assembly bytes and message count before combined measurement.
For an oversized union, it first verifies each complete unit with the original
meter, preserving opaque continuation checks even for units subsequently omitted.
It then removes optional units in the unchanged priority/order and measures the
final selected request. Missing or corrupt continuation bytes still refuse both
profiles; mandatory content is never truncated. Valid previously fitting inputs
keep their existing selection/measurement path and frozen schemas are unchanged.

The four Builder/meter suites passed 55 tests in 29.810s without skips. Both actual
root capacity cases passed in 5.009s, strict mypy passed for the changed module,
and independent review found no concrete defect. The initial two-provider failure
is retained in this record; no live request or additional model capability was used.

## Round 42: Formal Capacity Failure With Original Graph Retirement

`tests/context/test_facade_failure.py` consumes stable A 682018e for both fixed
Provider profiles. The actual first root context exceeds its immutable capacity;
the original coordinator captures that error, records the failure intent and
drains the original graph. No replacement driver, request, credential, tool,
assembly or budget account is created. One failed/not_run formal result and event
commit with claim release and immutable terminal retirement tied to the exact
unknown segment, worker, epoch, request hash and raw evidence.

Original graph segment rows and role configuration bytes remain unchanged.
Checkpoint/write counts do not increase during termination or receipt replay.
Strict drain and graph continuation remain refused for that unknown history;
terminal-only evidence does not manufacture a settled position. The failure has
the actual CONTEXT_LIMIT_EXCEEDED stop reason and no cancellation intent, model
source or fabricated usage. Both consumers passed in 5.446s without skips.

This completes the internal two-profile mandatory-capacity refusal/termination
composition. It is not the frozen G3/E10 production manifest or the full task
matrix. Public execution, old-owner recovery and machine acceptance remain gated.

## Round 43: Bounded Original-Request Retry Advice

The actual SDK transport now captures a trusted local reception time for HTTP429
and 500-599, accepts one bounded Retry-After value, and carries only a plain timing
fact to Provider. Invalid, duplicate, expired and over-60-second hints are ignored.
Server dates cannot replace the local clock. Both SDKs still issue one request,
retain their original cleanup ownership and never sleep or retry internally.

On an eligible failed response, Provider publishes canonical restricted evidence
bound to the exact original request, attempt, step, profile and epoch through the
existing response_ref. The independent model-retry-v1 schema/codec bounds it to
4 KiB and validates exact bytes/hash/size, original result and canonical UTC time.
Raw headers, response error bodies and credentials are omitted. Successful and
partial-stream result codecs and frozen model DTOs are unchanged. The returned
timing fact does not authorize another attempt or prove remote execution stopped.

The SDK/provider/streaming/advice set passed 44 cases in 9.938s; expanded advice
fixtures and reception-before-cleanup cases passed 9 in 4.930s. Two existing
Gateway backoff consumers passed in 8.566s. Strict mypy passed for the three
changed implementation modules. Independent read-only review found no defect.
All 26 schema references and four historical release baselines validate, while
require_all correctly blocks this unpublished domain. No frozen file changed.

A still owns persisted retry_at selection and will review/consume this candidate
before release. This producer round alone does not change retry scheduling or
complete that workflow. No live request or real credential was used.

## Round 44: Shared Health Fault Stops Both Actual SDK Owners

`tests/models/test_shared_health_stop.py` starts two separate ModelGateways for
different Workspace Runs on one real business SQLite store and HealthGate. Each
uses its actual SDK and a blocked partial HTTP stream. A storage exception in the
pause target's tool quiescence check closes both owners immediately, in either
OpenAI/DeepSeek target order. No graph is constructed; source/checkpoint callbacks
are explicit fixture admission, so this is not the full production root workflow.

The other Run's delayed transport close survives drain timeout and cancellation
of a passive waiter. Its original attempt remains unknown and unretired until
that exact close completes. Both original attempts then retire, each keeps its
150-token conservative charge once, all holds clear and no response is adopted or
retried. Both Workspace claims remain, and no paused/finished event is fabricated.
Reopening health does not reopen either old owner: a separately prepared unsent
step remains blocked. No duplicate request, credential lookup or retirement occurs.

Both directions passed in 9.047s without skips. Initial test development fixed an
incomplete OpenAI created-frame fixture and distinguished unavailable delayed
retirement from a settled stale outcome. No production change was made by B.
Independent test review tightened the exact per-Run cancelled/unknown assertion;
both final cases passed in 7.949s with that binding before and after cleanup.
The preceding independent pause review found two faults (delayed emergency stop
and stopping only the current Run); A's HealthGate broadcast/FIRST_EXCEPTION fixes
were re-reviewed with no remaining concrete issue. The stable implementation
dependency is A 3049df2; this consumer does not use A's in-progress deadline path.

## Round 45: Leased Full-Thread Checkpoint Absence

`CheckpointAbsencePort` exposes the actual saver instance/path and a held
`hold_absent_thread` context. The real OS lease, owning event loop, initialized
committed SQLite store and no same-thread driver/queued writer/failure are required.
A single read snapshot checks all namespace checkpoint rows and all write rows,
including orphans. The local gate then remains held across A's takeover CAS while
the SQL lock is released; same-thread driver/writes/deletion and store close refuse.
Other threads remain writable. Cancellation joins the actual queued read/cursor
before releasing its gate. The resolved path comes from the real connection and
is checked against the opened leased path, allowing A to reject a different empty
database. Public graph/schema contracts remain unchanged.

Independent review identified a write-location race: callers could mutate config
after another thread's write was queued and redirect SQL into the inspected thread.
Both write entry points now snapshot the actual location before registration.
Two SQL-queue subcases prove that mutations cannot change thread/namespace/parent.
All 34 absence, existing saver and actual GraphAdapter cases passed in 22.014s,
without skips; both final production modules passed strict mypy. Earlier isolated
22-case saver and 10-case graph checks also passed before the review correction.
An explicit null-parent compatibility case and the queued mutation case passed
together in 0.457s after preserving that original location value.

This capability proves only the held local store has no records for the thread.
A independently verifies old backend death, registered store identity and complete
empty business execution history, then performs claim/epoch CAS within the hold.
There is no checkpoint migration, automatic continuation or old-owner retirement
claim in this round, and the serialized fact is not reusable after context exit.

## Round 46: Both SDKs Reach Formal Deadline Failure After Original Cleanup

`tests/models/test_facade_deadline.py` consumes stable A 3a5957f through the actual
root/facade and both streaming SDK profiles. Immediately before the fixed deadline,
failure intent is refused without stopping the active request. At the deadline,
the original cause/observation is persisted and the original stream stops. A blocked
transport close prevents terminal settlement and preserves the claim, attempt and
absence of a formal result. Releasing that same cleanup permits one failed/not_run
formal message and finished event, exact conservative fees and claim release.

The original request/step/attempt and fixed deadline stay exact; no candidate,
retry or continuation is adopted. The Run's failure cause is the deadline and its
cancel field remains null, even though the local request correctly records a
cancelled stream. After a clock rollback, intent/terminal receipts reuse the first
observation without another drain, driver, request, fee or checkpoint write.

Both cases first passed in 18.578s. Independent review added an exact Run-scoped
single-formal-result assertion; both final cases passed in 20.231s without skips.
This is current-process, same-epoch internal deadline settlement; it does not
provide an automatic timer, old-owner recovery, public control or G3 acceptance.

## Round 47: Original Retry Advice Through Both Actual Root Requests

`tests/models/test_facade_retry_advice.py` consumes stable A bd9db41 and release
2.3.0 a84049a. Both streaming SDK profiles use the actual root, facade, sources,
checkpoint gate and registered retry artifact. A first HTTP 429 carries a
12-second Retry-After and an untrusted future server Date. The trusted SDK clock
fixes the original retry_at; decoding checks the registered request-bound bytes.

Rebuilding the runtime in the same process/epoch and advancing just before that
time produces no new attempt, request or credential read. The original attempt,
budget and usage remain unchanged and jitter is not recomputed. At exact due,
one new attempt uses the original input/wire body and updated step version;
the old attempt and advice remain exact. Both transports close once. Another
rebuild reuses the accepted response without a third request or fee.

The two cases first passed in 24.310s. Independent review identified a missing
post-acceptance budget/usage assertion; after adding exact Run-scoped snapshots,
both final cases passed in 22.210s without skips. Full contracts.check after the
2.3.0 freeze passed 26 schemas, OpenAPI, five baselines and 138 tests in 2.960s.
This is same-process reconstruction, not old-owner recovery or G3 acceptance.
No live request or production code changed in this round.

The B consumer review of A's original-epoch zero-history cancellation found no
concrete issue in the held checkpoint-absence or final transaction boundaries;
A delivered it as 41a14d3. B also supplied a read-only active-time review: a
single Run timer must cover nested work and backoff without adding model elapsed
again, and verified pause/human quiescence is required before excluding idle time.
That next A implementation remains separate from this round's retry evidence.

## Round 48: Confirmed Pause And Original Response Reuse For Both SDKs

`tests/models/test_facade_pause.py` consumes A 3049df2 with both streaming SDK
profiles through the actual root/facade and original Gateway/coordinator owners.
Cancelling a passive confirmation after its real model waiter enters does not
stop the request. Pause/continue/pause changes the generation from 1 to 3; the
old confirmation cannot change the current generation.

The complete response reaches a blocked original transport close. Confirmation
still refuses: no adoption, usage settlement, retirement or paused row is written.
After that same transport closes, the original response is adopted and generation
3 is confirmed once. Exact attempt, budget and usage rows remain unchanged by
confirmation and receipt replay; the original graph position/checkpoint counts
remain unchanged while paused. Continuing generation 4 reaches role registration
with the original step/attempt, no second request/credential lookup or fee, one
paused event and the original Workspace claim. No terminal result is fabricated.

The two cases initially passed in 21.667s. Independent review found that a startup
failure could occur before fixture transport-release cleanup was registered; the
cleanup is now registered at transport construction. Both final cases passed in
26.663s without skips. B made no production change. HTTP bodies and close barriers
remain controlled fixtures; this is same-process pause/continue consumption, not
cross-process recovery, active-time accounting, public control or G3 acceptance.

Remaining B delivery gates: the complete production task/adapter matrix and
machine validation evidence are still pending; old-history checkpoint migration
requires its explicit recovery protocol. OpenAI live testing remains deferred by
the user. B6 compaction and B7 indexes retain their agreed prerequisite gates.
A's unified active-time ledger and later backup coordination are still separate
in-progress dependencies and are not counted as verified by these consumers.

## Round 49: One Active Clock Across Both Actual SDK Roots

`tests/models/test_facade_active_time.py` consumes stable A f5e078f. Both streaming
SDK profiles use the actual root, sources, prepared-step gate, pause service and
one original RunActiveTime. Before the first graph reservation, claimed idle time
is zero. Five seconds spanning root and SDK work are charged once. A reconstructed
timer can read durable facts but cannot charge or reset the original open interval.

Pause-requested tail adds four seconds before actual confirmation closes at nine.
Confirmed idle, receipt replay and continue intent alone do not add time. The next
actual root segment opens interval two; three seconds then produce exactly twelve
seconds total. Original step/attempt, one usage record, twenty native fixture
tokens and role-candidate identity remain intact; no second HTTP request or
credential read occurs. Budget events equal the current budget projection and
are unchanged by duplicate checkpoints or paused/continue-only reads.

During independent consumption review, B reproduced two A defects: an actual
Windows tool could start after its reservation crossed the active limit, and one
hundred rolled-back begins retained one hundred orphan anchors. A fixed physical
claim/process-start rechecks and rejects adoption of over-limit completed facts,
while retaining the original reservation/results. Anchors now retain only the
original/current transaction candidates per Run. B reran both actual tool cases
and four rollback/committed-anchor cases: six passed in 31.775s without skips.
The narrow fix review found no remaining concrete issue in those two findings.

The B dual-SDK tests initially passed in 27.041s; after adding budget-event parity
and fixing the dependency to f5e078f, both final cases passed in 18.595s without
skips. This round changes B tests and this progress record only. The controllable
monotonic clock validates accounting boundaries; automatic periodic supervision,
in-flight exhaustion failure, cross-process open-interval recovery and G3 remain
separate gates. No live request or credential was used.

## Round 50: Original Active Exhaustion Through Both SDK Roots

`tests/models/test_facade_active_failure.py` consumes stable A bc6b24b through
both streaming SDKs, the actual root/facade and two SQLite stores. One nanosecond
before the limit, failure intent is refused without stopping the request or
committing the attempted tick. Exact exhaustion records the original interval,
owner, high-water mark and fixed limit. Delayed original stream closure retains
the claim, unsettled attempt and absence of a formal result. Cancelling a passive
settlement waiter preserves the actual settlement task and original cleanup.

After that same close is released, six seconds of cleanup time remain in the
same interval. The incomplete physical response retains its original request and
conservative token charge once, with no retry, continuation or role adoption.
One failed/not_run result and finished event release the claim; cancellation is
not invented. The terminal artifact preserves the first exhausted measurement.
Intent and terminal receipt replay with both clocks, driver creation and graph
drain forbidden leaves all accounting, events, messages and checkpoints exact.

The initial fixture query incorrectly assumed usage/retirement rows had run_id;
it now joins their original attempt. Independent review also reproduced an early
assertion causing a secondary driver-cleanup timeout. Cleanup is now registered
when the original stream is created and signals both original owners before
releasing its barriers. The two final cases passed in 17.809s without skips.

B's independent review of A's background supervisor found a storage-fault gap:
explicit teardown converted an original drain database error into False without
broadcasting the shared HealthGate stop. A fixed first-fault broadcasting before
joining passive waits. B reran the actual root/delayed SDK/second-coordinator
regression: one passed in 12.432s. Ordinary teardown cancellation and retry also
passed in 8.766s. Those supervisor regressions remain A-owned; this committed B
consumer explicitly requests failure and does not claim automatic supervision
or public production scheduling coverage. No live request was issued.

## Round 51: Automatic Supervision Of Both In-Flight SDK Roots

`tests/models/test_facade_supervision.py` consumes A bc6b24b and the original
stream/ledger fixture fixed in B 467cb0a. The actual retained RunSupervisor,
root, facade and both streaming SDK adapters run together. Its periodic task
persists limit-minus-one-nanosecond without stopping the request; reaching the
limit triggers the original failure intent without another graph dispatch or
an explicit caller failure request. A duplicate supervisor is refused.

Timeout of passive supervisor waits before and after exhaustion leaves the
original watcher active. During delayed SDK close, the background task persists
five additional seconds in the same interval while retaining the claim and
unretired attempt. Releasing that original close yields one formal failed/not_run
result, one conservative usage/retirement, no retry or adopted continuation,
and claim release. The first cause remains exact. Completed wait/teardown with
both clocks forbidden preserves all measured totals, messages and checkpoints.

The initial two cases passed in 23.384s. Final checks added explicit incomplete
response/continuation and budget-total assertions, plus cleanup that releases
the original stream before joining its supervisor on an earlier assertion failure.
Both final cases passed in 27.492s without skips; diff whitespace checks passed.
Only the B test and progress record changed. A's concurrently developing storage
write barrier is not required by or assessed in this test. These are controlled
HTTP and monotonic-clock fixtures around actual internal owners, not production
scheduling, real elapsed-time calibration, cross-process recovery or G3. No live
request, production credential or public capability changed.

## Round 52: Leased Whole-Store Checkpoint Freeze And SQLite Copy

The internal `CheckpointBackupPort`/`FrozenCheckpointStore` capability binds
read-only store path/instance identity, `require_held` and `backup_to(Path)` to
the actual saver lease and owning event loop. Whole-store entry refuses any
driver, queued write, retained write failure, absence hold or closing store.
The installed gate blocks every thread's driver, writes, deletion and close;
read inspection remains available. Public GraphPort and frozen schemas do not
change. A has accepted this narrow composition boundary.

Copy uses the original SQLite connection's backup API, checks pinned saver
3.1.3/table layout and source path, creates an exclusive new ordinary destination,
rejects existing files/sidecars, verifies standalone layout/integrity and fsyncs.
Historical namespaces/checkpoints/writes are copied without payload decoding.
Cancellation retains the actual source query/copy/target cleanup until done;
context exit joins even a started detached copy before reopening writers.
Failure or cancellation can leave staging bytes and never grants a success
receipt. The consumer must await success and validate the complete package.

Independent review found that normal context exit did not recheck the original
lease after its body. The final path checks it after joining copies and before
releasing the gate; a real closed lease descriptor now rejects exit. Final new
and existing saver/absence/GraphAdapter suites passed 48 cases in 25.497s without
skips, including 13 backup cases. All three production modules passed strict
mypy. An extra target-verification cancellation probe passed in 0.268s. Initial
test-only destination connections were not closed by sqlite's transaction context
manager; explicit closing fixed three Windows cleanup errors. Initial iterable
typing and unintended imported test discovery were also corrected.

Before this round B reviewed A's write barrier (stable 022cb51): eight then-current
tests and an additional actual queued-BEGIN writer case passed without a concrete
remaining finding. A owns maintenance admission, original execution quiescence,
business/artifact gates, directory identity/ACLs, manifest verification and package
publication. This B primitive does not complete two-phase backup, G4, old-owner
recovery or production export. See session-b-checkpoint-backup.md for the live API.

## Round 53: Original Watcher Maintenance And Checkpoint Capture

`tests/checkpoints/test_supervisor_capture.py` fixes B's consumers to stable
A 64f652b and B f77ce0a. Four real root/dual-SQLite cases cover acknowledgement
timeout, cancellation before acknowledgement, active exhaustion during capture,
and a fixed deadline reached while the Run is already paused. The first two
delay only the acknowledgement boundary and retain the same watcher, its clock,
claim and ability to acquire another hold.

The capture cases overlap the actual business, artifact and whole-checkpoint
write gates. Persisted Run, budget, interval, event, claim and Message rows remain
unchanged while elapsed time advances. The real SQLite backup preserves every
checkpoint/write row and passes quick_check. Exiting the supervisor hold waits
for the original task to persist elapsed time and the due failure cause. One
failed/not_run result then releases the claim without cancellation or any model
request. A closed pause interval remains byte-for-byte unchanged, including its
original evidence; no synthetic continue or replacement interval occurs.

The four final tests passed in 8.729s without skips. Independent read-only review
found no concrete issue and reran all four in 10.458s without skips; whitespace
checks passed. Earlier read-only review
probes passed four cases in 12.935s; their first draft incorrectly used a UoW
read while business writes were frozen and was corrected to a read-only snapshot.
No production code or public contract changes in this round.

B's review also demonstrated that a HealthGate maintenance reason alone does
not fence new watchers or independent failure requests. A added original-watcher
resume acknowledgement and checks the inner failure settlement, while retaining
the single-watcher scope. Full Lifecycle still needs global registration and
entry fencing, original independent terminal-task ownership, complete package
verification and publication. These tests are internal capture composition,
not a delivered exporter, G4 acceptance or restored-process recovery.

## Round 54: Partial Actor Tools Through Both Actual SDK Roots

`tests/models/test_facade_partial_tools.py` runs the same assertions against
OpenAI Responses and thinking-enabled DeepSeek Chat Completions. The actual
RunGraph, facade, Gateway, source services and Windows native-read catalog
prepare a planner then an actor with an authorized read exposure. Only HTTP
frames and the original task/criterion are fixtures. One case truncates tool
JSON with a length result and native usage; the other delivers valid argument
bytes but no terminal evidence. Neither may produce an executable decision.

Both cases retain exact raw stream artifacts and original request retirement.
Partial native usage charges twenty tokens; absent usage conservatively charges
the original reservation. No actor result is adopted, no continuation is issued,
and no tool group, mapping, call, observation or native read is created. The
retired actor enters a persisted retry boundary, with no second request inside
the graph segment. Rebuilding the runtime and replaying that exact settled
segment preserves all thirteen observed ledger tables and creates no Provider,
credential read or HTTP request. The Run stays nonterminal with its claim.

The initial suite passed the two length cases and failed both EOF cases in
85.217s: A's retry allowlist used MODEL_STREAM_INTERRUPTED but the actual pinned
Provider emits MODEL_STREAM_INCOMPLETE. This contradicted design 05's missing
terminal-evidence retry rule. A fixed only that error-code mapping in cb09f60;
the original cleanup, fresh admission, backoff and budget checks remain intact.
B kept the failing assertion and added explicit retry_at/retry_ref checks.
All four final consumers passed in 96.768s without skips. Independent read-only
review found no remaining concrete issue and reran all four in 89.781s; whitespace
checks passed. No B production or public schema changed.

This supplies narrow T07/T23 component evidence with real SDKs and controlled
HTTP, not live-provider G3 acceptance, production scheduling or a complete fault
matrix. No paid request or production credential was used. A7 global entry and
capture composition and machine validation remain with their existing owners.

## Round 55: Lifecycle Ingress And Original Graph Receipts

`tests/agent/test_lifecycle_receipts.py` consumes A's stable lifecycle ingress
commit 5ff792a at the real root/dual-SQLite confirmation boundary. A failed
business confirmation leaves the original input checkpoint saved and its graph
segment settled. The
strict retirement and terminal-only retirement paths each reject external
confirmation while ingress is held. All seven observed business tables and every
checkpoint/write row remain unchanged. Releasing ingress permits only the
captured AppliedInputs/GraphPosition receipt to be confirmed once; replay leaves
the same rows, graph segment and claim intact without credentials or model I/O.

A third case keeps ingress closed while the original watcher observes active
time exhaustion. Its explicitly registered nested failure settlement confirms
that same saved input, emits exactly one input.applied and one failed/not_run
result, and releases the claim. Foreign confirmation remains refused before and
after settlement. The completed watcher's removal invalidates the original hold
snapshot, preventing it from being reused as a current watcher-set proof.

B's independent review originally reproduced both public confirmation methods
bypassing the gate. A added operation scopes to confirm_retired and
confirm_for_termination; registered settlement tasks retain their explicit
admission. The two final rejection/replay cases passed in 3.843s, and the nested
watcher confirmation case passed in 3.534s without skips. Eleven focused A gate,
actual ingress, retained subprocess-worker and desktop queue tests passed in
8.455s without skips. Independent read-only review found no concrete issue and
reran all three B consumers in 5.850s without skips. An earlier probe incorrectly
paired terminal confirmation with strict-only drain; it was corrected to use
drain_for_termination.

No remaining concrete finding was identified in the reviewed ingress scope.
The gate alone does not prove complete owner quiescence or checkpoint retirement:
the capture coordinator must still verify original owners, suspend the exact
watcher set, hold all three storage gates, and release those gates before waiting
for actual watcher resume and reopening external ingress. No complete exporter,
G4, public execution or machine acceptance is claimed. No B production code or
frozen schema changed, and no paid request was made.

## Round 56: Actual Graph Checkpoint Store Binding

The independent plain `runtime/ports/checkpoint_binding.py` defines frozen
`CheckpointStoreBinding(store_path, store_instance_id)` and runtime-checkable
`CheckpointBoundGraph.checkpoint_store_binding()`. DurableGraphAdapter derives
this binding from its actual saver at construction. Each read checks that its
compiled graph and adapter still use that original saver, the path and instance
are unchanged, and the original store lease/open state/event loop remain valid.
The graph operation entry also checks the binding before acquiring a driver.
No frozen GraphPort or public schema changed.

The descriptor remains readable after driver stop and during a held store
freeze; reading it performs no SQLite query or checkpoint deserialization. It
is a local identity, not a drain proof or authorization to recover old history.
A must record it from the actual driver before compacting that driver and
compare it with the live capture store. A owns durable owner/file identity,
inventory, frozen-store holds and refusal when original binding is unavailable.

Six new real-saver cases cover exact connection-derived identity, stop/freeze
reads, alternate stores in the same directory, changed adapter/compiled-graph
savers, changed path/instance, reopening the same path, closed/lost leases and
foreign event loops. The six cases plus ten existing graph driver tests passed
in 11.063s without skips. Strict mypy passed both changed production modules.
Eight prepared-model/completion gate and three lifecycle-receipt regressions
also passed in 18.241s. Independent read-only review found no concrete issue and
reran the six new tests in 1.056s without skips; whitespace checks passed.

This follows B's read-only review of A's in-progress RuntimeCapture. All eight
existing capture tests passed in 14.549s, but additional actual-root probes
found three gaps: failed watcher restoration during hold acquisition reopened
healthy ingress; a different empty saver could be frozen/copied while the real
graph store stayed writable; and source SQLite faults were broadcast only after
store release/watcher resume. A owns those fixes. The wrong-store reproduction
copied zero checkpoints while the original had three; independent review also
confirmed the original saver could still acquire a driver. This B increment
provides the missing binding source; it does not claim RuntimeCapture acceptance
or a complete exporter. No paid request or credential access occurred.

A subsequently consumed the actual driver binding and revised both failure
paths. B reran the three exact counterexamples against the updated candidate:
all passed in 5.369s. Acquisition restoration failure closes health, the wrong
store is refused at construction, and a real source SQL error broadcasts before
delayed checkpoint release with only one health revision increase. This is a
narrow fix review; A's complete RuntimeCapture round was still awaiting its
owner's final validation and commit when B prepared this handoff.

## Round 57: Stable Runtime Capture With Nested Wait And In-Flight SQLite Copy

`tests/checkpoints/test_runtime_capture.py` consumes stable A e7e8864 and B
1aba49c. The first real root/dual-SQLite case enters an actual nested model
question, then uses RuntimeCapture to copy every root/child checkpoint and
pending-write row without deserializing payloads. The standalone SQLite image
passes quick_check. The original wait, question record, closed human-wait
interval, graph position and claim survive unchanged; capture creates no new
model request or credential read. The original saver rejects driver acquisition
while frozen and accepts it only after release. The callback proof expires.

The second case blocks the real SQLite backup progress callback on its actual
worker. Cancelling both passive run() and wait() callers leaves that same copy,
watcher, business/artifact gates and original saver freeze held. Unrelated saver
driver/write attempts are also refused. At the active-time limit, no business
row changes until the copy completes. After release the original watcher
acknowledges its elapsed-time checkpoint, records the due cause, and creates one
failed/not_run result with claim release and no cancellation intent. The exact
checkpoint copy remains readable and no HTTP or credential access occurs.

The first two-case run took 22.018s: nested capture passed; the second test's
post-release assertion incorrectly read stop_reason from the public Run
projection. It was corrected to query the read-only business snapshot, and the
targeted case passed in 2.216s without skips. No production change was needed.
Independent read-only review found no concrete issue and reran both final cases
in 20.116s without skips. Whitespace checks passed.

This covers the stable internal freeze/copy composition, not business/artifact
export, manifest publication, restoration, G4 or installed lifecycle behavior.
The question uses the actual SDK with offline HTTP; no paid request was made.

## Round 58: Bounded Checkpoint Copies And Source Failure Classification

`FrozenCheckpointStore.backup_to` adds compatible max_bytes/timeout_seconds
keywords, defaulting to 256 MiB and 30 seconds. The original logical SQLite page
size is checked before destination allocation or source integrity scanning,
including data committed only in WAL. The original retained task counts queue
time, checks every real backup progress step, uses SQL progress handlers for
integrity work, and closes acquired resources even when acquisition crosses the
deadline. Repeated caller cancellation still joins real work and preserves the
original freeze/lease until completion; no outer wait_for abandons SQLite.

The plain CheckpointBackupError distinguishes target/capacity/timeout failures
from StorageError for independently confirmed source read, identity, layout or
integrity failures. Source faults retain priority when the clock expires or
target cleanup also fails. Exact source binding permits SQLite's empty internal
temp database while refusing attached databases and nonempty temporary objects.
No frozen GraphPort, public schema, checkpoint payload or business ledger changed.

Fifteen new cases cover exact/default limits, committed WAL, early refusal,
actual progress/queued deadlines, repeated cancellation, acquired-resource
cleanup, growth by an external writer outside the local gate, fsync/sidecar
refusal, native SQLITE_INTERRUPT, source error priority and unsupported schemas.
The 51-case saver/absence/backup/root-capture combination passed in 39.303s with
no skips. Strict mypy passed all three changed production modules. Initial
source quick_check integration exposed empty SQLite temp initialization and was
corrected before final verification; precise Row-to-tuple conversion also fixed
the strict comparison check. Existing progress-injection consumers now retain
the production progress callback alongside their test barrier.

Independent read-only review found no blocking issue and reran the 15 limit
cases in 5.680s without skips. A separate actual btree-page corruption probe
confirmed StorageError(SOURCE_CORRUPT) before target creation while the original
freeze stayed held. No checkpoint payload was deserialized.

B also independently reviewed A's business SQLite primitive. Its original 18
tests passed in 4.469s, but two real-source fault-injection probes found that
deadline checks and target close failures could each hide an already confirmed
source storage error. Both P1 findings were sent to A for owner-side correction;
B did not edit those A files. This increment enables bounded internal copying,
not complete export/publication/restoration or G4. No paid model call occurred.

## Round 59: Complete Export Of An Answered Paused Nested Graph

`tests/checkpoints/test_backup_export.py` consumes stable A cb20b7f and B
be1179c through the actual original Run supervisor, graph/checkpoint adapter,
human service, native private staging and full package exporter/verifier.
OpenAI nonstreaming and DeepSeek streaming with thinking each make one actual
SDK request against offline HTTP to create a registered nested question. The
user answer is recorded while the Run remains paused, leaving its exact resume
intent pending and graph interrupt unconsumed at export time.

Both cases verify byte-exact copied checkpoint/write rows across root and child
namespaces, unchanged business SQL content, manifest root/child checkpoint
references, and every registered Run/catalog artifact's original bytes, size and
hash. The copied answer remains received and its intent pending. Export and
verification cannot deserialize graph payloads, consume the answer, open a new
model request, change the closed active-time interval, or release the Run claim.
There is exactly one published directory and no pending directory after success;
rejoining exporter.wait returns the original publication receipt.

The original Run still refuses resume while paused. After an explicit continue,
it consumes the same original intent; replay of the same original segment returns
the same position with no extra HTTP or credential access. The previously
published package still verifies and retains its earlier captured business state.
No backup is opened as a new graph driver and no restored execution is claimed.

Initial execution reached both actual waits but the test passed PauseCommand's
action and idempotency key in the wrong positional order, producing the expected
pre-dispatch rejection (2 errors, 29.777s). The fixture now uses named arguments.
Both final cases passed in 37.614s without skips; no production fix was needed.
Independent read-only review found no blocking issue and checked actual-provider
composition, snapshot assertions, original continuation and cleanup. Its two
coverage suggestions were added: the exact original supervisor task must remain
alive, and a nonzero accumulated active interval must stay unchanged while mock
time advances during the answered/paused wait. Both strengthened cases passed
in 47.352s without skips; whitespace checks passed. The review did not duplicate
the complete long-running test selection.
This is internal exporter consumption on Windows, not public lifecycle, restore,
power-loss durability or G4 acceptance. There were no paid model requests.

After B58, B also independently confirmed A's final source/target classification
and cancellation fixes: six business error-priority cases (1.500s); three live
registry/destination cases (5.586s); two original export-owner cancellation and
known-publication cases (4.848s); a separate source-failure-after-repeated-owner-
cancel probe (2.125s); and three copied-registry/original-raw cases (11.510s).
No remaining concrete issue was identified in those reviewed windows. A retains
the production changes and their permanent regressions in cb20b7f.

## Round 60: Reject Ambiguous Non-Streaming Provider JSON Before SDK Parsing

Two independent actual-SDK probes reproduced a B2 defect: duplicate completion,
output or usage members in a successful non-streaming HTTP body were collapsed
by SDK JSON parsing before the Provider's strict validation. Both providers
could report completed output with an opaque continuation despite contradictory
original members. Streaming already rejected such ambiguity.

The shared SDK transport now obtains the bounded original response bytes through
the SDK response context and decodes them with the existing strict contract JSON
parser. Duplicate members (including escaped aliases), non-finite numbers,
invalid Unicode, excess nesting and non-object documents become the existing
MODEL_RESPONSE_INVALID failure before publication. Successful documents retain
their original JSON values and private continuation fields. Request generation,
no-retry settings, HTTP status and Retry-After handling remain with the SDK;
direct body-read timeout/connection errors keep the original unknown outcome.
Repeated cancellation still joins actual response and transport cleanup.

The new shared tests/adapter_contracts/test_runtime_providers.py runs identical
assertions against both actual providers, AgentRuntime, ModelGateway and nested
persistent graph using offline HTTP. Ambiguous completion and usage cannot
produce role candidates, plans, executable calls, continuation or formal results.
The original attempt retires, unknown usage charges its reservation once, and
neither repeated segment delivery nor rebuilt Gateway dispatch resends HTTP.
This is controlled protocol-fault evidence, not hosted model or G3 acceptance.

Initial execution exposed two test-only assumptions: asyncio.gather normalizes
cancelled-task exception subclasses, and the production Gateway returns fault
for a terminal failed step rather than unavailable. The tests now await the
original cancelled task directly and assert the existing failed-step contract;
no production Gateway or cancellation behavior was changed for those failures.
The first 20-test selection had two cancellation assertion failures (7.819s),
and four root cases reached only the incorrect final replay assertion (30.448s).

The final 66-case Provider/SDK/streaming/retry/projection selection passed in
17.180s without skips, and the modified production module passed nonincremental
strict mypy. Independent read-only review found no blocking issue and separately
verified both providers' body-read timeout/connection faults and repeated
cancellation during response close. No real credentials or paid endpoints were
used. The final 36-case production Gateway/source integration selection passed
in 177.554s without skips, including all four new shared root cases and existing
six-tool/generic source consumers. All 102 selected tests passed. Whitespace
checks passed; only the four B-owned implementation/test/progress paths belong
to this round. B6/B7 and live-call constraints remain unchanged as reconfirmed by
the user during this round.

## Round 61: Reject Foreign Checkpoint Stores Before Initialization

The direct open_checkpoint_store entry previously let SDK setup add tables and
switch WAL on an unrelated SQLite database. Initialization now shares the exact
pinned langgraph-checkpoint-sqlite 3.1.3 layout check with backup verification,
including task_path, both primary keys, schema objects, user_version and
application_id. Only an empty unowned database may receive the two tables;
creation is atomic and the layout is checked again under BEGIN IMMEDIATE before
WAL is enabled. Existing opaque checkpoint/write payloads are not deserialized.
Legacy layouts are explicitly rejected; this is not an implicit migration.

Independent review reproduced two additional preflight windows: opening an
unknown hot rollback journal read/write can recover and change it before layout
rejection, and even mode=ro can create WAL/SHM for a foreign WAL database. The
preflight uses immutable reads when no nonempty WAL exists. With a surviving
WAL it streams the main file and WAL into a temporary child of the original
store directory, then lets SQLite read only that private copy. Source file
identity, size, timestamps and sidecar presence are checked before and after;
SHM is not copied and no payload is decoded. No backup-size limit is imposed on
the store. This recovery-only branch requires temporary disk space for main+WAL.
Nonempty rollback journals remain an explicit recovery refusal, not an automatic
repair. The original store lease and trusted directory remain prerequisites.

The real connect/setup/preflight/close tasks stay owned through repeated caller
cancellation. A failed actual close retains its resource and lease in process,
so GC or a second open cannot pretend that cleanup completed. Temporary copies
are removed only after their actual SQLite connection closes. This is an
internal fail-closed boundary, not a new public recovery or backup capability.

Nineteen actual initialization tests cover foreign/legacy/partial/extra objects,
versions, actual SDK schema text, empty initialization and opaque reopening,
writer races, second-table rollback, hot-journal process death, both compatible
and foreign schema committed only in WAL, close failure, and repeated cancelled
initialization. The final 72 initialization/saver/absence/backup tests passed in
88.252s, followed by 27 actual graph/binding/prepared-step/bootstrap tests in
96.002s; no skips. All three production modules passed nonincremental strict
mypy. Initial fixture failures were corrected: A's exact-whitespace mutation
fixture required retaining upstream DDL spelling; the writer-lock fixture now
acquires its competing lock after read-only preflight; its snapshot helper uses
immutable mode so the test itself does not create sidecars. A temporary probe's
unclosed SQLite handle was cleaned up after the child exited.

A was notified that its earlier bootstrap mode=ro preflight has the same
sidecar consideration; B did not edit A's composition. No credentials, paid
models, frozen schema, public APIs or B6/B7 gates changed in this round.

## Round 62: Trim Optional Replay Groups After Projected Capacity Refusal

Two legal optional DeepSeek tool continuations, each with 4.5 million reasoning
characters, expanded a small model input bundle beyond the meter's fixed 8 MiB
wire limit. ContextBuilder previously propagated that capacity refusal before
its deterministic whole-unit trimming, even though mandatory context fit.

The builder now handles only the meter's explicit CONTEXT_LIMIT_EXCEEDED as a
reason to try whole-unit selection. Before removing any unit after a rejected
union, it measures and validates each unit independently, including its opaque
continuation. Source, protocol, profile and invalid-measurement errors still
propagate. A single unit that cannot be independently verified within the meter
limit still fails closed. Mandatory overflow, fixed limits, priority ordering,
chronology, source guards and Provider dispatch are unchanged.

The permanent regression obtains two completed responses through the actual SDK
against offline HTTP, preserving distinct steps, attempts and call mappings.
It confirms the union really exceeds the meter hard limit, both optional groups
are omitted as complete units, output equals the mandatory-only baseline, and
the manifest is deterministic. Missing or modified artifacts in either group
remain rejected; making both groups mandatory still fails. Building never adds
requests or credential reads beyond the two fixture response acquisitions.

The new case passed in 21.772s. The full 57-case old/generic builder, both meter
and generic composition selection passed in 553.606s without skips; the host
showed substantial scheduling delays during this concurrent verification. Both
builder modules passed nonincremental strict mypy. Independent read-only review
found no blocking issue and verified four small capacity/source/protocol probes
without repeating the long suite. No new live calls or shared contract changes.

## Round 63: Read Exact Stopped Scheduler Boundaries

The independent plain StoppedBoundaryReader exposes
inspect_stopped_boundary(expected) on DurableGraphAdapter. Its frozen local
StoppedBoundaryFacts contains the original GraphPosition, control_status,
verified control_reason/control_task when available, an optional root completion
candidate, and an optional ModelRetryBoundary with the original nested task,
PreparedModelStep and ModelOutcome. GraphPort, graph-v1 and public schemas are
unchanged. A still owns retry readiness, admission, receipts and termination.

Inspection requires the actual stopped driver, live original saver binding and
no active or uncertain writes. It holds the original driver read operation,
checks actual saver tuples along the exact root/child namespace and task chain,
rejects pending side effects/errors, and rechecks the latest exact position and
store binding. Only the original task's empty ancestor static interrupt is
allowed. HITL uses its existing typed wait inspection. Caller cancellation
cannot detach the actual read or permit a competing driver before it drains.

Root control_reason can persist after its producing node. A current verified
cause therefore requires two actual parent links with consecutive loop metadata,
the original control_boundary task and transition write, and the prior allowed
node's matching reason, route and control-branch writes. Other root boundaries
return not_control; insufficient lineage is unverified with no reason. Actual
Human return currently carries wait_route but leaves an inherited ready field;
the new reader explicitly returns unverified in that case. It does not invent a
new failure cause or silently alter the existing graph version's behavior.

Eight new real SQLite/LangGraph cases passed in 43.100s without skips: stopped
and reopened current control, stale identity/position, inherited initial reason,
nested retry without another request, exact completion/pending-write rejection,
real withdrawn Human control, missing source receipt, corrupt retry facts, and
cancelled-reader ownership. The initial four-case selection passed in 13.884s.
Twenty-four existing graph/binding/prepared-gate cases passed in 89.191s without
skips, and all three changed/new production modules passed nonincremental strict
mypy. No model HTTP, credentials, business mutations or frozen releases were
added by this inspection. A receives the stable port after this round's review.

Independent review identified one valid boundary initially rejected: a completed
model child remains attached to its stopped parent wrapper before the wrapper
collects its output. The reader now checks that child's exact original namespace,
identity and checkpoint, with no remaining tasks, interrupts or pending writes,
before returning an ordinary boundary. A real unavailable model result can then
finish its original wrapper and reach a verified MODEL_RESPONSE_INVALID control
boundary without a second request. A pending write on that completed child still
rejects. The focused case passed in 8.328s; all nine final cases passed in 42.314s
without skips and the three production modules again passed strict mypy.

C independently reverified B61's exact installed archive under the original
20-second startup limit: two subsequent backend launches and full Electron
workspace/session restart flow passed. The first timeout remains recorded in
C53 71322ee; there is no confirmed B61 startup regression.

B also reviewed A50's bootstrap consumption of ReadOnlyPreflight without editing
A files. Actual close failure keeps the inspection, store lease and original
DataDirectoryLease; business initialization still follows checkpoint acceptance.
The two selected close-failure and surviving-WAL consumer cases passed in 1.659s
without skips. No blocking issue was found in that narrow reviewed path.

## Round 64: Frozen Profile Reconstruction Across Both Providers

The new profiled recovery consumer combines A49 437b180 and B63 e5974e4 with
the actual RunGraph, role/source services, ModelGateway and both SQLite stores.
It creates a queued Run with an explicit FrozenRunProfile, replays its original
creation receipt even when the current preset registry is empty, and configures
all four roles from the persisted profile. Requirements, loop policy, graph/state
version, instruction version/hash/schema and every dispatch policy field are
checked against that original profile. Output 777 and timeout 13 deliberately
differ from the fixture's legacy defaults.

At the original unsent model checkpoint there are no attempts, credentials or
HTTP requests. The test closes the actual saver after drain, rebuilds services,
reopens the same store, and verifies the exact original position and immutable
input before progressing through planner, actor, evaluator and reporter. Every
settled position is read through inspect_stopped_boundary. The original prepared
step gate verifies each dispatch; four attempts retire and the graph reaches an
exact completion candidate while Run status stays running, claim stays held and
no run.finished event exists. Formal termination remains A's separate barrier.

Coverage is OpenAI and DeepSeek, each non-streaming and streaming; DeepSeek
streaming enables thinking. It is not a complete thinking/model matrix. HTTP
uses actual SDKs over MockTransport, and workspace observation is an explicit
fixture. Empty tools do not prove actor tool authorization. Same-process
service/saver reconstruction does not prove process death, epoch takeover,
public scheduling, the installed active lifecycle or G3 acceptance.

The initial single case reached the final event assertion but used the wrong
test table name events (95.915s); corrected to run_events without changing
production behavior. All four initial cases then passed in 436.195s without
skips. Independent review requested non-default dispatch parameters and explicit
profile-to-ledger comparisons; these were added before final verification.
All four final cases passed in 391.270s without skips. The latest independent
read-only review found no blocking issue. Test compilation and whitespace checks
passed. This round changes only the new B consumer and B documentation; no
production algorithm, frozen contract or public capability changed.

The provider README now reflects strict pre-SDK JSON decoding, published 2.2.0
generic model/context boundaries, 2.3.0 retry advice and actual Gateway/facade
consumption. The new plan's LC01-LC04 reuse requirements were reviewed: retain
LangGraph and the currently validated SDKs; no demonstrated duplication calls
for an extra wrapper in this round. Provider-native structured output remains
unevaluated/disabled, distinct from strict local role-output validation. B6/B7
and paid-call gates remain unchanged. A owns the architecture guard update for
underscore package names; no shared plan or dependency files were edited by B.

## Round 65: Stopped Retry Facts Against The Actual Attempt Ledger

The existing dual-provider Retry-After consumer now reads B63's stopped boundary
at the real nested retry_gate. It compares the complete original PreparedModelStep,
provider attempt, retry reference, error code, task and namespace with the actual
ModelGateway records. Repeated inspection never invokes model_retry_ready and
does not change attempts, budget, credentials, transport count or HTTP requests.
A mismatched epoch is rejected. Rebuilt services over the same saver return the
same stopped facts; this is not a process-restart or new-epoch recovery test.

One microsecond before the stored 12-second deadline, executing the original
retry_gate creates its new checkpoint but retains the same attempt/outcome and
does not send HTTP. At the exact deadline, read-only inspection still returns
the same facts. Only actual Gateway readiness and subsequent graph advancement
reach request_once; its boundary contains no retry fact, and the previous
position is rejected as stale. The existing assertions then prove exactly two
physical requests, identical original input, distinct attempts, preserved first
retirement/advice, exact combined token charge and idempotent accepted replay.

Both actual streaming SDK consumers passed in 31.052s without skips, using
MockTransport and fixture clocks. Test compilation and whitespace checks passed.
No Provider, graph algorithm, retry timing, frozen schema or A service changed.
The stable dependencies are B63 e5974e4 and the existing A retry consumer bd9db41;
the in-progress A RunDriver and coordinator read wrappers are not invoked.

C55 9e690c0 independently consumed installed A50 de06033/B61 initialization:
three real Electron rejections preserved foreign-WAL/hot-journal source bytes,
identities and timestamps with no business/artifact initialization, while the
compatible WAL-only schema started, closed and reopened. C records nine checks
over five launches with the unchanged startup limit. This is installed preflight
evidence, not active Run execution or G3.

## Round 66: Exact Completion Continuation Lineage

The new internal CompletionContinuationInspector reads the original saved
continuation operation after its adapter has stopped and drained. The plain
immutable proof contains origin/prepared/current positions, candidate reference,
continuation ID and prepared/applied phase. It changes neither GraphPort nor
frozen schemas. Existing advance(origin, continuation_id=...) remains the only
operation used by these tests; no new business continuation authorization is
implemented or implied. A51's original-candidate refusal remains unchanged.

Real RunGraph/saver probes establish the pinned lineage: the original completion
checkpoint owns the deterministic aupdate_state task's four writes; its direct
update successor clears completion, fixes continuation_id and boundary_kind;
only that successor's original gate may set trigger_ref and reach input_sync.
The reader accepts no further ancestor search. It checks exact task/namespace,
identity, consecutive metadata steps, pending writes, complete state and original
store binding. Wrong references, epoch/task changes, missing receipts, pending
gate writes without a successor, later graph progress and payload corruption
reject. Cancelled passive inspection retains the real read and exclusive driver
ownership until actual drain. Same-store reopen retains the same proof without
new model/tool effects; the runtime ledger in this test is an explicit fixture.

The first five cases passed in 131.983s without skips. Independent review then
reproduced a hidden scheduling defect: changing an unrelated channel version
still returned a valid proof. The reader now checks exact channel_versions,
versions_seen and updated_channels transitions and preserves unrelated metadata.
The initial added test failed because the first check used the base checkpoint
helper's format 2; an actual pinned RunGraph probe verified format 4 instead.
After correction, the focused prepared/applied corruption case passed in 28.458s.
LangGraph 1.2.25, checkpoint 4.3.2 and SQLite saver 3.1.3 are explicitly required.
The three production modules pass strict mypy. The final six continuation cases
and nine existing stopped-boundary cases passed together in 181.144s without
skips. Independent narrow re-review found the channel scheduling defect closed
and no new blocking issue. Whitespace checks passed.

B's separate read-only A51 review found a retained-loop cleanup issue: after the
original RunDriver task is cancelled at an idle paused boundary, repeated
stop_and_drain calls propagate the historical CancelledError although original
supervisor drain has succeeded. A real dual-store narrow probe reproduced it in
12.492s with zero graph history/HTTP and the claim retained. A has the exact
finding: preserve wait()'s result, but independently join original turn/cleanup
tasks when proving drain. No A file was edited and no A51 acceptance is claimed.

C56 cdfeacb independently removed demo history from fresh/damaged desktop local
storage and repeated installed workbench/preflight checks. These are desktop
startup observations, not active Run execution. B6/B7, public generation and
additional paid requests remain behind their existing gates.

## Round 67: Uncalled Human Child Boundary

A51's real question consumer exposed a valid pre-wait boundary rejected by B63.
The pinned engine attaches an empty StateSnapshot to the human wrapper before
its first invocation. B reproduced the failure in 13.169s with an actual
RunGraph and SQLite saver; the child had no checkpoint ID, metadata or state.
The old reader mistook it for a completed stored child.

The reader now distinguishes that exact empty shape, binding the original
saver, thread and parent-task-derived namespace. Parent pending writes must be
entirely empty. The saver checks both checkpoints and writes in the exact child
namespace and all delimiter-separated descendants; orphan writes and descendant
records reject, while similarly prefixed sibling history does not. The query
requires the original drained driver, actual lease, committed store and saver
lock. Cancellation joins the actual query before releasing its resources. This
is a local ordinary-boundary fact, not old-owner recovery or unknown retirement.

The four new cases cover store reopen/no effects, actual wait entry/consumption,
orphan/descendant/parent writes, malformed empty snapshots and cancellation of
a real blocked SQLite query. Initial tests had an async-generator rows helper
and an invalid injected checkpoint ID, corrected without relaxing production
checks. Three new rejection/ownership cases passed in the next 40.881s run; its
positive case reached consumption and exposed the separate post-consumption
parent-interrupt issue recorded below. With the positive assertion scoped to
this entry fix, it passed in 16.227s. Nine old stopped-boundary cases passed in
the initial combined run, and 25 saver/absence cases passed in 19.996s, no skips.
Both changed production modules passed strict mypy. Independent narrow review
found no blocker in the empty-child/query checks.

The follow-on B68 defect is not closed by this commit: after original resume,
the child has a durable wait_consumption and next=post_wait_boundary, but its
unfinished parent wrapper still carries the original interrupt. The generic
reader currently rejects it. A51 must wait for exact consumed-interrupt proof;
neither B nor A bypasses that check. A's detached-turn SQL fault fix was separately
reverified in 14.136s, with synchronous storage_fault after the outer loop was
cancelled. No A files, public contracts or paid-call settings changed.

## Round 68: Original Consumed Interrupt At The Stopped Boundary

Two real graph/saver cases reproduced B63's refusal after original resume in
8.687s. The Human child was already at post_wait_boundary with its consumption
saved, while each unfinished wrapper retained the same original interrupt.
The new reader verifies the current bounded ancestor chain, exact task-derived
namespaces and full parent maps, then the direct await_human predecessor's
original resume target, interrupt, receipt and branch writes. The child state
may change only consumption and the branch. Pinned checkpoint format, channel
versions and scheduling are checked; the proof grants no business confirmation,
approval, side-effect execution or old-owner recovery authority.

The real SDK historical snapshot injects its original saver and checkpoint_map;
initial shape assertions rejected these valid additions and were corrected to
verify their exact identities. The two positive cases then passed in 12.243s.
Five original-consumption/mutation/cancellation cases passed in 41.342s.
Independent review reproduced an ancestor format gap; every record now requires
the pinned format, loop source, integer step and valid versions. Six expanded
cases passed in 52.886s, and strict checks passed for both production modules.
Interrupt and resume comparisons preserve JSON types, including True versus 1.
Original stopped-boundary/unstarted/Human/Workflow regression passed 29 cases
in 138.150s without skips. Passive read cancellation retains the actual task and
exclusive driver until completion; repeated reads and store reopen add no effects.

A's first real retained-question rerun reached the reader successfully but
returned RUN_DRIVER_CONTROL_UNVERIFIED after 70.312s. The historical human
wrapper's residual interrupt prevented classifying an ordinary input_sync
return. A kept its refusal. B now checks the exact direct parent, completed
original child, normal wait_route, original consumption, wrapper output/branch
writes and unchanged remaining root state before reporting not_control. Missing
return writes or a changed pause route remain unverified; inherited raw reason
is unused. The real RunGraph positive and mutation case passed in 14.165s.
The final seven new cases plus nine stopped-boundary cases passed together in
94.374s without skips. A second narrow review reproduced a Python equality gap
in normal-return original/child evidence; both comparisons now preserve JSON
types. The added original interrupt and child receipt True-versus-1 mutations
passed with the real RunGraph positive case in 16.673s. Both changed production
modules passed strict mypy again. A's final five-request consumer is independent
and still running at this round's commit; no acceptance is inferred from it.

The following B69 gap is explicitly open: after a nested Human child finishes,
its outer ToolCycle wrapper may retain the original interrupt across later
inspect/execute/verify boundaries. This round proves only the current
post_wait_boundary, not that later history. It remains rejected pending exact
original ancestry proof. A51 covers direct questions and does not claim the
later nested approval path. No A/C files, frozen schemas, public capabilities,
paid requests or B6/B7 gates are changed.

## Round 69: Original Tool Approval Descendants

The fixed one-call and two-call consumers reproduced the B68 limitation against
dcdd294 in 17.843s: after post_wait_boundary, the outer original interrupt remains
while ToolCycle reaches inspect_call, execute_one_tool and verify_message_group.
The earlier concurrent run saw a missing in-progress module and is not counted
as the baseline failure. The new candidate walks only consecutive original
checkpoint parents in that same namespace and immutable tool group, with a
2048-checkpoint hard bound. Each permitted node must have complete original
task writes, matching resulting state, channel versions and scheduling. The
anchor must retain its exact completed Human child, post-wait return and original
await/resume/consumption proof. It never grants an approval or executes a tool.

The real one-call probe passed in 12.836s. Two positive consumers including store
reopen after the first result passed in 47.374s. Three original-receipt, intervening
state/write/version/parent and passive-cancellation cases passed in 114.798s.
Denial and stale remaining calls passed in a separate case in 66.861s: denial
executes zero calls, and stale closes the remaining group after only the first
physical fixture result. Three production modules passed strict mypy.

Independent review then found a second-call static boundary gap: the outer old
interrupt survives while the next Human child is prepared but not entered. The
candidate now separately verifies the old original ToolCycle history and the
new child's exact parent/task/request and absence of interrupt or consumption.
The permanent test uses distinct persistent wait/call receipts and requires
each original resume and confirmation before that call's fixture authorization.
A requested a temporary pause in new long test matrices while its retained
five-request question test was repaired and completed; B finished its already
running tests and resumed only after A released that scheduling hold.
No public capability, paid request or B6/B7 gate changes.

A51 is now stable at 6d1d2c0. A reports the final direct-question consumer passed
in 413.556s with five accepted attempts, the original answer intent and input,
one formal succeeded result and claim release. That semantic test uses an
injected active clock; production budgets/timeouts are unchanged and separate
timer tests remain authoritative. Its earlier timeouts and test-cleanup failures
remain recorded by A. This closes the actual B68 consumer, not a G3 result.

After A released the temporary test scheduling hold, B69's distinct second-call
approval case passed in 60.495s. It proves that the second call enters, resumes
and confirms its own wait before fixture authorization. All three affected
production modules passed strict mypy again. Independent static re-review found
no blocker within this scope. Later unentered-withdrawal child variants remain
explicitly rejected, with no inferred approval or guessed recovery evidence.
The final three ToolCycle consumers, four history/mutation cases, seven original
consumption cases and nine stopped-boundary cases passed together: 23 tests in
364.084s without skips. The tests use real graph/checkpoint SQLite and explicit
fixture business authorization, not a production tool or public Run grant.
Whitespace checks passed. Only B implementation, tests and documentation belong
to this round's commit.

## Round 70: Retained Driver Provider Consumers

This round consumes A51 6d1d2c0 with the original retained RunDriver, production
profile/source/role/Gateway services, a Windows workspace and both SQLite stores.
OpenAI Responses and DeepSeek Chat Completions use the same assertions through
their actual SDKs with offline HTTP barriers and fixed non-streaming profiles.
The injected active clock isolates ownership semantics; it does not replace the
existing actual timer/exhaustion consumers or change production timeouts.

The pause consumer requests pause during the original planner HTTP operation,
cancels only a passive pump waiter, then releases the original response. It checks
one accepted and retired attempt, 20 measured tokens, unchanged persisted input,
no checkpoint writes while paused, and reuse of that same accepted attempt and
proposal when continue reaches actor. The actor request is already in flight
when cancelled. A second consumer holds the original transport close and checks
that the retained turn, claim and cancelling status remain until actual cleanup;
no formal result may appear during that hold. Both check conservative charges
for cancellation without usage, released reservations, no retry, unique formal
cancelled result, not_run validation, and original command/result replay.

The first OpenAI close-barrier consumer passed in 48.886s. Independent static
review found no resource ownership blocker and confirmed cleanup releases test
I/O barriers before draining original owners and closing the saver. This is a
same-process consumer of the internal retained pump, not public generation,
full approval execution, paid service validation, or G3. No A/C production paths,
frozen schemas, B6/B7 gates, live credentials or public capabilities change.

The final shared consumer suite passed all four cases in 251.433s without skips.
Each provider preserves the first planner's exact accepted attempt and request
through pause/continue, then cancels the distinct in-flight actor. Each also
passes original delayed transport cleanup with no premature result or claim
release. All cancellation token reservations are charged conservatively without
usage, both token/time reservations return to zero, and repeated terminal reads
and original cancel receipts add no result, event, attempt or charge. No production
implementation changed; this round commits only the shared test and this record.

## Round 71: Later Unentered Approval Withdrawal

The real two-call graph reproduced the remaining B69 rejection in 43.716s:
after the first confirmed fixture approval executes its own call, the second
approval can be withdrawn before entering a Human interrupt. Its actual stopped
post_wait_boundary was rejected while the root retained the first interrupt.
The candidate adds an exact read of this later child, including original
prepare, recheck, optional await withdrawal, settlement and post-wait return.
Every transition retains the original namespace/parent, dispatch/binding,
state, task writes and channel scheduling. A completed unentered wrapper is
not a consumption anchor; traversal continues to the first approval's exact
await/resume/consumption proof. No node or runtime operation is invoked by reads.

The first implementation correctly read the stopped child but conservatively
rejected its completed wrapper in 45.998s. An isolated diagnostic rerun in
46.626s showed that this never-entered wrapper retains only its output/branch
writes, without an empty interrupt write. The check now requires those exact
outputs and rejects any additional interrupt/resume. Two production modules
passed strict mypy. Independent static review found no blocker and requested
explicit original-consumption and injected-resume counterexamples; both are
included alongside recheck/inspect withdrawal and reopen consumers.

The three initial withdrawal/reopen/mutation consumers passed in 212.417s
without skips. The final three production modules passed strict mypy; independent
static review also confirmed that completed withdrawal output cannot anchor the
old consumption proof. Four new cases and the original consumed-approval suite
passed together: 18 tests in 461.640s without skips. This includes the prior
second independently approved call, receipt/write/identity mutations, original
read cancellation ownership, and normal Human return. Whitespace checks passed.
Only the five B implementation/test/documentation paths belong to this commit.
The fixture settles its own explicit test ledger; real business withdrawal and
tool execution authorization remain with A, and public/live/B6/B7 gates are unchanged.

In parallel, A requested a read-only review of its candidate execution-owner
composition. The current release_terminal implementation retains actual driver
or supervisor tasks and broadcasts source faults. A short real SQLite probe in
15.567s confirmed that a missing source table closes shared health and the owner,
model and coordinator gates while retaining the original handle; no HTTP request
was sent. No A files were modified. This candidate review does not claim A53
stable delivery or public generation authorization.

## Round 72: Production Execution Owner Read Consumers

A53 is now stable at 3efa45d. This round consumes AgentExecutionOwner's actual
service construction, original registered BackendOwner, data-directory lease,
checkpoint store, Windows workspace, immutable Run profile and retained pump.
B does not assemble separate Source/Role/Gateway services or replace a checkpoint
callback after construction. An explicit internal start remains a trusted test
capability; no public generation grant or installed active execution is claimed.

One shared case uses each real SDK with offline HTTP, sequentially. The intended
path is planner, native read tool call, original actor continuation, evaluator
and reporter, followed by the pump's actual Finalizer. The consumer checks file
bytes, provider call/output pairing, DeepSeek original reasoning continuation,
registered original mapping/replay, accepted and retired attempts, settled
reservations, one observation and one formal result with not_run validation.
Repeated start/wait and terminal handle release must add no business facts.
The semantic test injects a fixed active clock; production limits and existing
real-clock timer consumers remain unchanged. Cleanup always drains the original
owner before closing the saver. DeepSeek uses its own frozen binding and Run;
the unrelated OpenAI queued Run remains untouched.

Independent static review found no blocker in provider binding, original replay
assertions or cleanup ordering. The first real consumer exposed a test fixture
mistake: A's no-tool fixture workspace is beneath its data directory. The first
tool preparation correctly refused CONTROL_DATA_WORKSPACE_OVERLAP after two
completed model steps, leaving eleven settled graph segments, one unknown
segment and no tool execution. The B fixture now registers a separate temporary
workspace and a new Run, retaining the original queued Run. The original test's
owner drain did not finish and its confirmed test processes were stopped; this
failed attempt is not acceptance evidence. A is reviewing the retained unknown
driver versus capture-idle distinction in local owner cleanup.

The next attempt failed during fixture creation in 7.941s because A54's in-flight
creation-intent query used a column name different from its new migration. A
confirmed and fixed that shared-tree integration window. B continued against an
isolated 3efa45d worktree, verifying every imported devflow/contracts/tests module
comes from that baseline and loading only the new B consumer externally. Thus
the round does not depend on uncommitted A54 code. The corrected OpenAI consumer
passed in 322.163s; DeepSeek then passed in 328.928s, two distinct cases with no
skips. Both assert all five attempts accepted and retired, 100 native tokens,
zero reservations, original call/result replay, one observation, one formal
succeeded result with not_run validation, claim release and unchanged business
facts after terminal handle release. Independent review confirmed the separate
workspace's cleanup follows original owner/saver/data-lease cleanup and the
DeepSeek binding/profile/meter digest remain consistent. Whitespace checks passed.
No A/C/L paths, public or frozen contracts, remote telemetry, paid calls, or
B6/B7 gates are changed. This is internal production composition consumption,
not public generation or the G3 task matrix.

## Round 73: Reuse LangChain Model Interfaces

The user directed B to avoid reimplementing model SDK behavior and evaluate
LangChain's existing interfaces. B installed langchain-openai 1.8.7 and
langchain-deepseek 1.2.1 into an isolated candidate directory, retaining the
project's langchain-core 1.9.1, openai 2.54.0 and httpx 0.29.0 versions. No shared
environment, dependency lock, fixed Run profile or production selection changed.

Actual offline ChatModels prove Responses call/opaque-reasoning replay, DeepSeek
tool and cached usage extraction, one request on 429 with retries disabled, and
handler cancellation. The probe also reproduces DeepSeek reasoning loss on
assistant replay, synthetic last chunks after incomplete EOF, duplicate-member
collapse and missing-usage normalization. A narrow pinned conversion override
restores DeepSeek reasoning without implementing SDK calls or streaming again.
The final eight cases passed in 6.573s with no skips, explicit clients and isolated
tracing/gateway environment. Original raw evidence, completion/usage checks and
retained cleanup remain application responsibilities.

The decision and exact production integration requirements are recorded in
session-b-langchain-models.md. ChatOpenAI/ChatDeepSeek are the preferred next
Provider candidate. Before production selection, the candidate must consume the
same Gateway factory/meter and existing Provider contracts, with A locking the
versions and a distinct adapter profile. This round is a reproducible evaluation,
not a completed production replacement or G3 acceptance. No paid requests were
made, and B6/B7 remain disabled.

## Round 74: Explicit LangChain Provider Candidate

Following the user's reuse direction, the new model-v2 factory constructs the
existing Generic Providers with ChatOpenAI/ChatDeepSeek invocation. It preserves
the original Gateway DTO, source/exposure checks and pure request projector;
the same instance is measured by GenericRequestMeter. A distinct immutable
adapter profile is required. Optional integration versions are checked, and
construction is lazy with no client, artifact, credential or network I/O.
The only stable SDK change extracts its existing invocation block for reuse;
the old path keeps its behavior and passes 45 affected tests in 10.047s.

The candidate reuses package SDK calls and chunk conversion, retaining the
application's bounded original evidence, native usage and completion validation.
The pinned payload hook preserves exact verified continuation and argument fields.
Protected invocation avoids ambient tracing/configure hooks; actual-generator
ownership joins early close, repeated cancellation and failed response cleanup.
Before physical send, one bound endpoint/method, canonical content/types and
exact measured byte count are checked. No retry, fallback, parser repair or
second request is introduced. Complete native failure responses retain original
evidence and measured usage even when package normalization rejects them.

Initial dotted adapter-ID failures, six bounded-error/cleanup assertion failures,
the forwarding-generator cleanup probe, and the final normalized-failure usage
finding were fixed without weakening existing acceptance assertions. Exact
details and package-sensitive hooks are in session-b-langchain-models.md.
The final combined 55 cases passed in 19.628s, no skips, with actual ChatModels
and offline HTTP. This includes 34 shared transport/streaming/projection cases,
nine shared generic meter cases and 12 candidate-specific cases. The final run
preserves the existing project dependencies ahead of the isolated candidate path,
including langsmith 0.16.8; no environment or lock is upgraded.
The three affected production modules passed strict mypy with no suppressions,
and scoped whitespace checks passed.

A received the fixed API and test evidence and will explicitly integrate its
factory/measurement/transport-identity checks and lock the new profile. Current
production selection and existing Runs remain on their original fixed adapters.
The candidate is not public generation or G3/T23 real-service acceptance. No
paid calls, secrets, frozen schema changes, or B6/B7 enablement occur this round.
In parallel, A55 20af9ed closes B72's unknown-driver local shutdown issue while
preserving unknown business history and the stricter capture/replay gates; the
narrow independent review found no new blocker and did not repeat the long chain.

## Round 75: First Start Requires an Unused Whole Thread

Independent review reproduced a first-start gap using the real saver and nested
graph fixture in 2.317s: when the root checkpoint is absent but the same thread
has orphan writes in a child namespace, start created three new root checkpoints
and advance executed the operation node. A root latest lookup was insufficient
evidence that this was a new graph thread.

DurableGraphAdapter.start now checks every namespace in both checkpoints and
writes before its first ainvoke, while holding the original driver gate. The
internal saver reader checks pending and failed operations before and after the
query and requires the original open lease, loop and committed connection.
It shares the existing all-namespace absence query without deserializing any
historical payload. Repeated reader cancellation joins actual SQLite work before
releasing its lock; a newly admitted write invalidates the read. Existing
hold_absent_thread retains its exclusive mutation fence and live-proof lifetime.
No graph recovery, implicit deletion or legacy checkpoint migration is added.

Eight new tests passed in 12.465s without skips: root/child/deep history and orphan
writes, real reopening, unrelated-thread success and actual node execution,
cancelled queued writes, prior failed writes with no rows, source SQL refusal,
repeated query cancellation and a write admitted during the read. Rejected
starts preserve exact original rows and execute no graph node. Independent
review rechecked three key cases in 2.076s with no findings. The 35 affected
graph/absence/writer regressions passed in 33.553s; strict mypy passed for both
production modules, and scoped whitespace checks passed.

In parallel, A56's revocation receipt review found a persisted non-object cancel
receipt escaped as TypeError while shared health stayed healthy. A fixed the
original replay decoder and added its permanent regression; B's exact short
consumer now observes RUN_AUTHORIZATION_RECEIPT_CORRUPT and storage_fault in
1.255s. A56 is stable at 5a928c9. A is proceeding with B74's explicit LangChain
factory/meter and dependency integration separately. This round changes only B
startup history checks, tests and this record; no public/frozen contract, paid
request or B6/B7 gate changes are included.

## Round 76: LangChain Retry Advice Contract Coverage

The LangChain candidate runner now reuses the six existing RetryAdviceSDKTests.
This closes an untested candidate boundary without adding model implementation:
original 429/503 advice, receive time before cleanup, bounded/duplicate/invalid
header refusal, exact request/result/ref binding, sanitized evidence and single
physical request/closure all retain the existing contract. Both providers and
both transport modes are exercised; normal successful responses are not advice.

The six additional cases passed in 7.921s, then the full expanded 61-case suite
passed in 25.346s with no skips. This is the first full candidate run directly in
the shared environment after A installed the pinned integration packages; no
isolated path injection or B dependency edit is used. Package versions match
B74, including the retained project langsmith 0.16.8. Scoped whitespace checks
passed. A57 is covering its paired factory/meter, exact transport ownership and
actual Gateway/reopen cases separately; this round does not duplicate that
matrix or claim its unfinished production integration. No paid calls, public
capabilities, frozen contracts or B6/B7 gates change.

## Round 77: Capacity Omission Reasons for Duplicate Context Groups

Independent review reproduced a valid optional duplicate group failing final
manifest validation after its retained representative was removed for capacity.
The duplicate reason requires a selected unit with the same complete message
hash and source IDs; keeping that reason after removing its representative made
both context versions reject an otherwise valid mandatory-only request.

The builder now records each duplicate's original representative. After whole
unit trimming, only a representative omitted for capacity propagates that reason
to its duplicates. Mandatory representatives, groups with different source IDs,
selection order, replay validation and the manifest contract remain unchanged.
No content or source authorization is inferred from a discarded duplicate.

Three permanent tests reproduced ten failing subcases in 3.990s before the fix
and passed in 5.259s afterward. They cover token, request-byte and message limits,
deterministic output, selected versus candidate source sets, same text under
different sources, and retained mandatory duplicates. The generic test uses
both actual Provider projectors/meters with no credential resolution or HTTP.
All 79 affected builder, document and meter tests passed in 46.122s without
skips, and the production builder passed strict mypy. An initial unittest
discovery command rejected the namespace test directory before collecting any
tests; the final run explicitly names the six existing test modules.
Independent review of the final six-line production change and its regressions
found no remaining issue.

A57's new explicit LangChain factory and transport checks received a narrow
read-only review. A is separately verifying its fixed original HTTP inner
object and cleanup against pointer replacement, and owns the production
integration commit. This round does not duplicate those Gateway tests or claim
A57 is stable before that commit. No paid calls, dependency edits, public or
frozen contracts, or B6/B7 gate changes are included.

## Round 78: LangChain Failure and Original Cleanup Composition

A57 is stable at a42cba0. It explicitly selects B74's ChatOpenAI/ChatDeepSeek
factory by the original persisted adapter profile, pairs the same Provider with
measurement, and verifies original transport ownership. Its pinned dependency
and CI integration is complete for that internal path; existing profiles keep
their SDK adapter. B's narrow review of the factory/lock and retained original
HTTP inner found no remaining blocker. A's successful provider/mode cases were
not repeated.

The new B consumer reuses A's source/dispatch fixture and existing partial-tool
SSE data. Six actual ChatModel/Gateway/SQLite cases cover both providers with
length-limited output, complete argument bytes but missing terminal evidence,
and cancellation of a passive graph waiter during delayed response close.
Dispatch uses the actual active prepared-step verifier, not the fixture's
historical-state scan. A standalone request outside its active segment is
rejected without reserving an attempt or reading credentials.

Partial output stays failed at the original retry gate with exact raw bytes,
no continuation or accepted response, and one original usage/retirement record.
Native usage is charged once; missing usage retains the conservative reservation
charge. Gateway decision-source access rejects the unadopted attempt. Rebuilding
sources/Gateway/driver on the same stores and executing the not-yet-ready retry
gate leaves every business record unchanged with one physical request and close.
While the original close is blocked, no retirement/retry receipt exists, the
token reservation and workspace claim remain, and drains cannot claim completion.
Cancelling the waiter retains the actual graph/request task until close is joined.

The first case passed in 11.295s. All six cases passed together in 116.754s,
without skips; compilation and scoped whitespace checks passed. Independent
review found no blocker and confirmed the cleanup order. This is not an actual
RoleCandidateService/ToolCycle or full AgentExecutionOwner execution proof;
empty mapping tables are only a refusal assertion at this model boundary.
No public capability, paid request, frozen contract, dependency edit or B6/B7
enablement is included. A58's original-owner desktop shutdown remains separate.

## Round 79: Explicit Original Retry Resolution Candidate

A approved an independent plain retry-resolution boundary. The frozen value
binds the entire original identity, prepared input and retry outcome to one
runtime decision receipt. A owns wait/ready/superseded admission and immutable
receipt semantics. The graph does not infer supersession from an error string,
and runtime failures never fall back to the legacy boolean method.

An explicit candidate compiler uses graph version
devflow-run-graph-retry-resolution-v1/state 4. The adapter rejects old/new
compiler and identity mixing before graph I/O. The original nested retry_gate
consumes the decision: wait remains parked, ready returns to the original
request_once, superseded emits stale with the original attempt and follows the
existing parent input_sync route. A separate model_retry_resolution channel
retains the entire original retry and receipt; frozen ModelOutcome/GraphPort
and existing compilation behavior are not rewritten.

Seven new graph/port cases passed across the initial six successes and one
corrected test rerun. The initial 54.027s run included one test misuse of a
reader that requires a driver hold; the correction uses the existing absence
context and passed in 5.559s. Cases include real two-store reopen, wrong original
bindings, explicit refusal, unchanged old behavior, and an actual child process
killed after receipt commit but before graph save. Reentry reuses the original
position/receipt without another request. The 26 existing workflow, boundary
reader and prepared-step gate regressions passed in 92.900s without skips.
Strict mypy passed all four production modules with an isolated nonincremental
cache; an earlier shared-cache mypy internal dependency-fixup failure returned
no source diagnostics. Scoped whitespace checks passed.

A's current production retained pump still uses its existing boolean retry
gate. This candidate is not active authorization or a completed stale-source
business continuation: A must implement and persist the decisions, select the
new profile explicitly, and construct the next fresh role request. Details are
in session-b-retry-resolution.md. No public/frozen contract, paid call,
dependency edit or B6/B7 gate changes occur.

In parallel, A58 shutdown review found historical business/idempotency conflicts
were being treated as source storage faults. A corrected the classification
and added a permanent consumer. B's narrow review of that correction and the
retained final close/evidence worker found no remaining concrete issue; A owns
the separate shutdown tests and release.

## Round 80: Retain Received Evidence Through Final Client Close

Four real offline provider/adapter combinations reproduced loss of an already
decoded response when cancellation arrived during final HTTP client closure.
The original SDK and LangChain adapters share this ownership layer. The thin
transport now retains native response/stream evidence through original cleanup;
Provider saves validated evidence and usage while still refusing output adoption
and continuation on cancellation or timeout. LangChain continues to own model
invocation and chunk conversion; no second model implementation is introduced.

Final review also reproduced cancellation of the original close task itself.
Evidence-bearing cancellation now requires that exact task to have completed
successfully. Failed or cancelled cleanup retains its failure and cannot become
proof of retirement. Seven tests cover 26 provider/adapter subcases. Two actual
Gateway/dual-SQLite/ModelCall consumers show delayed client close keeps the
original reservation and claim; after joined cleanup, the original cancelled
attempt records raw bytes and 20 measured tokens exactly once, with no retry,
adoption, continuation or tool planning. Repeated stop/drain does no new work.

All nine new tests passed together in 21.775s without skips after the final
guard. Before that guard, the existing LangChain runner passed 61 cases in
15.390s and the native SDK/provider group passed 52 in 9.879s; directly affected
paths are covered by the final nine. Three production modules passed final
nonincremental strict mypy and scoped whitespace checks. Original four-case
response-loss failures (6.568s) and four-case close-task-cancellation failures
(4.314s) remain documented in session-b-langchain-models.md. A's independent
narrow review found no blocker in response retention and cleanup-error ordering.

A58 is separately stable at e1fa771. This round does not claim its installed
shutdown path, a full AgentExecutionOwner workflow, public generation or G3.
No paid requests, frozen contracts, dependency changes or B6/B7 enablement occur.

## Round 81: Verify the Original Question Control Return

The stopped-boundary reader deliberately rejected Human control returns because
the root retained an older control_reason. Actual consumed-question and
withdrawn-unentered fixtures reproduced the resulting pause/continue gap:
both returned unverified even though the original completed Human child had
returned paused. The two corrected reproduction tests failed in 14.508s.
An earlier test helper mistakenly constructed an async generator as a tuple;
that setup error was fixed before the production failure was measured.

The reader now proves the exact question child, its request, namespace and
parent; the original await consumption or unentered settlement; its post-wait
output; and the two root transitions through control_boundary to input_sync.
It reuses the pinned checkpoint/channel-version verifier. Only that child's
paused, stopping or recovery_required route becomes a verified control fact.
The root's inherited reason remains irrelevant. Missing or changed proof stays
unverified, while actual source read errors still propagate. The shared
unentered helper retains approval as its default and requires an explicit
question kind for this new caller.

No node, graph state, GraphPort or business authorization changes. A must still
read current pause/cancel/source/budget facts before continuing. The new reader
does not finalize a Run or approve any model/tool execution. Existing stopped
positions can be read without checkpoint migration, and a reopened consumed
question continues to the original prepare_role boundary without consuming its
answer again.

Five new tests include exact full-table read-only/reopen checks, both unentered
and consumed paths, stopping/recovery facts, missing original writes, changed
question/intent/marker/parent and invalid channel/package versions. Mutation
helpers restore the original raw write rows, including task_path and index;
two initial end-of-test restoration mismatches were helper failures, while all
production rejection assertions passed. Final verification is recorded below.

The final combined run passed all 25 new and affected stopped/consumed/withdrawn
boundary tests in 207.753s without skips. All three production modules passed
nonincremental strict mypy after correcting two explicit type-narrowing errors;
no suppressions were added. Scoped whitespace checks passed. This is actual
tracked-saver/root-graph evidence with a durable fixture ledger, not a new
five-request production driver or installed-desktop acceptance run. No model
network, paid call, dependency/public contract change or B6/B7 enablement occurs.

In parallel, A59's narrow credential review found one startup path decoding a
corrupt persistent Provider configuration as ValueError without closing shared
health. The original short fixture reproduced healthy/unsealed/installed state
in 7.770s with no HTTP or driver handle. A added the narrow
EXECUTION_CONFIGURATION_CORRUPT conversion; its permanent consumer passed in
7.034s with storage_fault, original owner sealed and credential slot blocked.
No remaining concrete issue was found in the reviewed credential lifetime.
A's independent static review of the new question proof found no blocker.

## Round 82: Retained Driver Consumes the Original Question Pause

One short production-service consumer now covers the B81 reader through A51's
actual retained RunDriver. Unlike A51's earlier pause-before-answer workflow,
this test pauses after the original answer has been consumed and confirmed,
while the admitted post-wait node is about to read current control state.
A test event wraps the original bound after_wait method and then calls it
unchanged; it does not supply a route or bypass either ledger or graph proof.

At that boundary the original resume segment is settled, the unique question
intent is settled, the question is marked settled, its wait slot is released,
and the unique answer is received with cursors (1,0). The real pause command
makes the original Human child return paused. Its root still carries inherited
control_reason=ready, but the original coordinator reader returns verified
paused from the child's exact lineage. Repeated notification while paused
leaves checkpoints, writes, segments, intent and HTTP count unchanged.

Continue uses the same retained loop and supervisor, applies the one original
answer with one confirmed input-application receipt and cursors (1,1), and
starts a new planner step. The original accepted question step/attempt remain
byte-exact. Answer-command replay returns its original receipt without adding
input or intent. Cancellation at the second HTTP barrier joins original
cleanup, charges the original attempts once, creates one formal cancelled
result/not_run event and releases the claim. Replayed cancellation does no
new work.

The initial consumer passed in 40.726s. After adding exact resume-segment,
wait-slot, input-application and answer-replay assertions, the final single
test passed in 46.581s without skips:

`python -m unittest tests.models.test_question_control_driver -v`

This is a DeepSeek native SDK fixture with offline HTTP and two real SQLite
stores, fixed semantic-test clock and real Windows workspace. It reuses A51's
internal profile fixture; it is not installed desktop generation, native-grant
acceptance, a new LangChain transport test or the five-request success matrix.
A61 3bc41e8 is separately stable and includes the earlier B81 configuration
corruption review fix. No production code, dependency, schema, live request or
B6 gate changed. B7's engine ownership is now recorded from T's explicit user
handoff; B will consume those tools through the existing fixed contracts.

## Round 83: Retain Complete Response Bodies Through Original Close

Four offline provider/adapter combinations reproduced a separate loss window
before B80's final-client guard: HTTPX had received the whole nonstream body,
but cancellation during its response close prevented read() from returning.
The original failures took 5.624s and produced no response_ref or measured usage.

The shared HTTP ownership layer now retains bounded successful nonstream bytes
and their actual EOF. Only successful original body and client closure permits
strict decoding into the existing evidence-bearing cancellation. The original
response close is retained exactly once and joined by context exit and later
Provider.aclose; failures or cancelled close tasks cannot become retirement.
Invalid, incomplete, oversized, error-status or secret-bearing bodies do not
become evidence. No output adoption, continuation, retry or replacement request
is added. ChatOpenAI/ChatDeepSeek still own model invocation.

Four new transport tests cover 20 subcases. Two real LangChain Gateway/ModelCall
consumers with both SQLite stores prove the original reservation and claim
remain while body close is held. Joined cleanup then stores the native response,
20 measured tokens and one retirement for the same cancelled attempt. Original
mapping/role/tool tables stay empty, repeated drain adds no work, and the claim
is not released merely because the local model owner stopped.

Final combined native SDK/Provider/streaming/retry/B80/B83 run passed 69 tests
in 62.366s, no skips; the existing LangChain runner passed 61 in 24.658s.
All three transport/provider modules passed nonincremental strict mypy.
Independent review found no blocker and separately confirmed body-failure
priority across subsequent client-close cancellation in a 2.970s probe.
Detailed commands, initial failures and scope are in session-b-langchain-models.md.

Only the common SDK transport, two B test modules and B evidence documents
changed. No dependency, frozen contract, credential, paid call or public
capability changed. B6 stays gated; the full task/old-history recovery matrix
and A's explicit retry/completion continuation integration remain unfinished.

## Round 84: Verify Normal Question Returns Against Original Consumption

A real tracked-saver question fixture reproduced a distinct history gap in the
normal human -> input_sync path. Removing the original await node's __resume__
write left the completed wrapper intact, and the stopped reader still returned
not_control. The first regression failed in 7.984s. Unlike B81's control-return
proof, this path only checked the final child and wrapper values/writes.

Normal proceed/input_sync returns now share B81's strict question proof:
original root/child namespace, parent and request; actual await consumption or
unentered settlement; post-wait output; exact wrapper writes and channel
scheduling. A malformed history is unverified or rejected. SQLite source
errors propagate to the original caller instead of becoming unverified facts.
The current root's inherited control_reason remains irrelevant. This is only
read evidence; A still owns fresh admission and terminal decisions. No graph
topology, state version, ordinary GraphPort or frozen schema changed.

Five new tests cover both normal routes with entered and unentered outcomes,
unchanged checkpoint/write tables during inspection and reopen, continuation
without a second answer consumption, missing original writes, changed child
request/intent/marker/parent/version/scheduling, missing unentered settlement
and a real missing-table source error. The initial expanded run had three
fixture failures because its four cases shared one business ledger; separate
ledger files corrected that setup without relaxing production checks.

Final verification passed 26 tests in 146.870s, no skips:

`python -m unittest tests.agent.test_question_return_boundary tests.agent.test_human_control_boundary tests.agent.test_consumed_boundary tests.agent.test_stopped_boundary -v`

Both changed production modules passed nonincremental strict mypy. This round
contains no model network request or installed desktop acceptance, and does not
enable B6, migrate a checkpoint or select B79's new retry graph. The existing
task/recovery matrix and A retry/completion business integration remain open.

The parallel A62 read-only review reproduced malformed revoked_at being filtered
out of the desktop profile snapshot before source validation (one probe, 3.625s).
A fixed snapshot and registration capacity to validate all managed heads before
excluding legitimate revocations. Its permanent exact consumer passed in 3.644s,
including zero registration writes and shared storage_fault. An initial rerun
used an incorrect test class name and executed no case; the recorded result is
from DesktopProfileRegistryTests. B did not edit or commit A's files.

## Round 85: Preserve the Original Tool Group After Approval Control

A real RunGraph/tracked-saver fixture reproduced an incomplete-group gap: an
approval consumed before pause returned its ToolCycle to input_sync, and
continue requested another actor before either original call executed. The
regression failed in 10.507s. A confirmed its exact original after_wait method
is repeatable and read-only after settled business confirmation.

The independent tool-control graph candidate adds a static recheck_after_wait
node. It retains the original group, call cursor, request, entry and consumption
through pause/stop/recovery. Proceed still rechecks the original call; pending
input closes and verifies the group before root input synchronization. Its
compiler requires devflow-run-graph-tool-control-v1/state4 and tool-control.v1.
Old profiles/compiler/checkpoints are unchanged; the retry-resolution candidate
is not implicitly combined. There is no new execution authority or business
receipt. A still owns admission, cancellation and formal termination.

Stopped inspection verifies the exact consumed or unentered Human lineage and
every subsequent control write, including namespace, parent, immutable group,
channel versions and scheduling. It does not call the runtime. Ten new tests
cover pause/reopen, both distinct approvals, denial/staleness, pending input,
stop/recovery, real source SQL failure, invalid routes, retained cancelled
waiters, version separation and missing/tampered original writes.

Final candidate/history/workflow/compiler/root regression passed 25 tests in
195.467s without skips. Six production/port modules passed isolated
nonincremental strict mypy. Seven legacy approval/withdrawal cases separately
passed within the earlier 17-case run. That run failed the new marker guard
because the node's old typed input omitted its new channel; the candidate now
declares its extended state type. An earlier expanded test also corrected its
own original-write cache before injecting a forged resume. Initial failures,
exact commands and the 16.217s focused repair check are preserved in
session-b-tool-control.md. Independent static review found no remaining
concrete blocker; A's confirmation covered the existing after_wait semantics,
not independent validation of the whole candidate.

No paid request, credential access, public capability, frozen schema or A/C
file changed. Production candidate selection, remaining recovery/task matrix,
B79/B66 business integration and B6 publication gates remain unfinished. T's
index-engine ownership remains separate from B's fixed-tool consumption.

## Round 86: Actual Runtime Consumption Of Retained Tool Control

Two new tests select B85's graph/state before Run creation and compose the real
source, role, mapping, approval, patch, model, coordinator and pause services.
ChatDeepSeek uses the locked LangChain adapter with offline HTTP; the Windows
workspace and patch effect are actual. Only planner/actor requests are made.

After the original approved resume is settled, pause is requested inside the
admitted post-wait node. The unmodified after_wait returns paused; the original
group stops at recheck_after_wait. Actual pause confirmation, exact read-only
inspection and a RUN_PAUSED rejection preserve the same checkpoint/write rows.
The resume ledger's original driver/writer stop proof is decoded and checked.

Continue executes the same mapped call exactly once, with one reservation and
authorization, actual file journal and complete group result. Original approval,
intent, mapping and accepted attempts remain unchanged; known-result/receipt
replay adds nothing. With actual guidance instead, InputService first retires
the unreserved call as input_superseded and files as not_applied. The candidate
registers that complete original group before input_sync, without a write,
reservation, authorization or premature input application.

The continuation case first passed in 35.500s. An initial guidance assertion
incorrectly expected a separate closure row and failed in 28.539s; the actual
InputService disposition was already committed. Corrected exact assertions
passed both tests in 86.347s. Independent static review recommended explicit
pause-code, original resume proof and cleanup checks; after adding them the
final pair passed in 76.507s/no skips. All original owners drain before saver
exit, with driver/writer stopped and zero pending writes required.

Command: `python -m unittest tests.agent.test_tool_control_runtime -v`.
Detailed scope is in session-b-tool-control.md. This round changes only the B
consumer and evidence, not production selection, a frozen profile, retained
pump, public generation or full workflow acceptance. No paid request or secret
access occurred. B79/B66 business integration, B6, recovery and the broader
task matrix remain open.

## Round 87: Cancel The Retained Approved Group With Atomic Result Retry

One new B86-fixture consumer uses actual RunCancellationService and the same
original graph/model/tool owners at the paused recheck_after_wait position.
It forbids graph advance/resume and physical patch writes during settlement.
The original unreserved call becomes cancelled/not_started, and its file
journal becomes not_applied without reservation or patch authorization.

A real SQLite missing-table error after the result Message insert rolls back
the final transaction: no formal result pointer/Message/finished event, claim
retained and shared storage_fault. Original approval, settled intent, provider
mapping, accepted model attempts, graph segments and checkpoint/write rows are
unchanged. Retry on the same service commits one formal cancelled/not_run
result and releases the claim, preserving the already settled tool facts.
Original command/result receipt replay adds no records or tool disposition.

Final targeted test passed in 25.421s without skips. Two earlier test assertion
errors (35.103s and 30.900s) confused optional projection fields and business
columns; the corrected test reads the original row plus terminal event/projection.
Production code was not changed. Commands and exact limits are recorded in
session-b-tool-control.md. The B86 pair was unchanged and not repeated.

Only the B consumer/evidence changed. No new paid call, secret read, production
profile selection, public capability or frozen schema; candidate activation,
B79/B66 business integration, machine acceptance, broader recovery/task
coverage and B6 remain separate unfinished work.

## Round 88: Retained Pump With Explicit Candidate Profile

A new FrozenRunProfile fixes B85 graph/state, LangChain model, patch exposure
and execution settings before Run creation. The actual RunDriver/Supervisor,
activity service and original coordinator/model/tool owners consume it. A
separate legacy Run remains untouched; there is no production preset switch.

Two offline ChatDeepSeek requests reach the actual approval. After consumption,
a real pause returns through unchanged after_wait and the pump confirms paused
at recheck_after_wait. Wakeups leave checkpoint/segments unchanged. Continue
preserves the original loop/watcher, approval, intent, mapping and model facts,
and produces exactly one actual Windows patch write, authorization/reservation
and complete group result. A second pause after the committed observation
event prevents a new actor; actual cancellation preserves the effect and graph
history, commits one cancelled/not_run result and releases the claim.

Final test passed in 146.167s/no skips:
`python -m unittest tests.agent.test_tool_control_driver -v`.
The test uses a fixed semantic clock, not evidence of real-time budget behavior.
Initial repeated-catalog CAS (3.012s) and incompatible aliased-super fixture
(185.667s timeout, cleanup completed) were corrected without production edits.

An additional control window remains open: pausing immediately after original
verify_tool_group but before same-segment observation accounting reproduced
unknown/GRAPH_OPERATION_UNVERIFIED and pump RUN_RECOVERY_REQUIRED twice
(71.351s, 139.326s). Static tracing reaches AgentLedger._basis fresh admission.
The exact observed position/error and reproduction were sent to A. The final
positive consumer pauses after the observation event commits; this is an
explicit scope distinction, not a fix for that window. Details are retained in
session-b-tool-control.md for the next implementation round.

Only the B test and evidence changed. Production graph selection, broader
approval control windows, B79/B66 business integration, machine acceptance,
old-history recovery, G3 and B6 remain unfinished. No paid request, secret read,
dependency, frozen schema or A/C file changed.

## Bug-Fix Ownership Update

On 2026-12-07 the user directed all future bug fixes to the dedicated
`bug修复` chat (`01a25046-06f5-7410-9ea1-7eec45260b20`). B continues its remaining
feature work, ordinary interfaces and integration consumers. When B finds a
defect, it hands off the reproduction, observed facts, affected paths and
compatibility constraints; it does not implement the repair in parallel.

The B88 observation/pause window has been sent to that chat, with A1 notified
to coordinate ownership of AgentLedger and RunGraph. Its two actual failures
and suspected admission path remain documented in session-b-tool-control.md.
The inner exception is not yet independently established and no repair is
claimed. At handoff there were no running B test commands or uncommitted B
implementation changes. B will consume the verified repair after its stable
commit, without weakening the existing source or unknown-state checks.

## Round 89: Compose Explicit Retry And Retained Approval Control

A1 confirmed the next graph composition needs B79 retry decisions and B85
retained approvals together. The new compile_controlled_run_graph fixes
devflow-run-graph-controlled-v1, state 5 and controlled-run.v1. It reuses both
original child node implementations, adds their state channels and exact
compiler/identity/marker checks, and permits the existing strict tool-history
reader to recognize that explicit new version. Old compilers and profiles are
unchanged; no checkpoint is migrated.

Five real-saver tests passed in targeted groups: retry wait/reopen/ready followed
by two independently consumed and paused approvals; superseded retry returning
to input_sync; unentered withdrawal after retry; wrong-input decision rejection;
and the four compiler/identity combinations plus marker/version refusals. The
two main corrected tests passed in 58.984s and the two later cases in 27.606s;
supersession passed in the initial 17.643s run whose other two cases hit a new
test-only async-generator helper error. Four production modules passed strict
normal-import nonincremental mypy. Details and limits are recorded in
session-b-controlled-graph.md.

The five affected old retry/tool-control/root-flow regressions then passed
together in 76.218s without skips. A1 confirmed the interface need but did not
perform a code review in its current round; no independent review is claimed.

This is new graph composition with deterministic fixture business decisions,
not production retry authorization or candidate activation. B88 observation
pause repair remains with the dedicated bug-fix chat. A's retry receipts/profile
selection, B66, existing-history recovery, machine applicability, G3 and B6
remain unfinished. No paid call, secret read, A/C edit or frozen schema change.

## Round 90: LangChain Missing-Usage Settlement Consumer

Four actual source/Gateway/ModelCall consumers select the locked LangChain
adapter for both providers in streaming and nonstreaming mode. The exact active
checkpoint gate refuses standalone dispatch. Complete tool responses without
usage retain their original response, mapped call and continuation; adoption
does not depend on billing availability. Unknown usage charges the full
reservation without retrying the model. Actual transport close, retirement and
raw streaming evidence are checked.

Same-store source/Gateway/adapter reconstruction reuses the accepted response
without another HTTP request or credential lookup. A trusted fixture billing
revision adjusts the account by one delta, preserves all original request and
response facts, and emits one budget event. Repeated correction after another
Gateway reconstruction is idempotent; conflicting content and quality
regression are rejected without new records. No tool is executed or authorized
by this model-boundary fixture.

OpenAI nonstreaming passed in 20.778s; the other three cases passed together in
55.239s, with no skips. Test compilation and scoped whitespace checks passed.
Only tests/models/test_langchain_usage_composition.py and B evidence changed.
Detailed limits are in session-b-langchain-models.md. No independent review,
real billing endpoint, paid request, process-restart test, public generation or
G3 acceptance is claimed. All earlier feature/integration gates remain open.

Separately, the requested A64 read-only review reproduced a persisted receipt
classification defect in 11.408s without any model call: duplicate JSON in the
original guidance receipt returns ContractError/HTTP422 with health still
healthy and owner unsealed. The exact fixture/SQL and source chain were sent
to the bug-fix chat and A1. B did not edit their code or claim the fix; malformed
stored data must remain distinct from rejected user answer values.

## Round 91: Combined Graph Result Recovery After Process Death

The B89 candidate now has two actual child-process kill consumers. After the
original retry resolution, accepted planner/actor and first consumed approval,
the child opens the same two stores at the exact execute_one_tool position.
It commits a fixture dispatch/result and blocks before returning to the graph.
The test requires its committed marker and live process, kills and joins that
process, then reopens the saver and fixture runtime. The original position and
all preexisting receipts remain unchanged.

A known result is consumed without another first-call dispatch. The second
call still needs its own original approval and remains parked through pause
and another store reconstruction before proceeding once. An unknown result
instead returns recovery_required; no second approval, result, dispatch or
model request appears, and another reconstruction retains those exact facts.
The fixture never supplies production authorization or an epoch takeover.

Both targeted tests passed without skips: unknown 84.108s, known 66.009s. There
were no initial failed runs. Compilation and scoped whitespace checks passed.
Only tests/agent/test_controlled_graph_crash.py and B evidence changed; no
production edits, external calls or independent review are claimed. Full
commands, original-process checks and fixture limits are recorded in
session-b-controlled-graph.md.

This strengthens B1/B5 candidate recovery evidence. A retry transactions and
explicit profile selection, B66 business continuation, old-owner recovery,
machine validation, G3 and B6 remain unfinished. B88 repairs stay with the
bug-fix chat. Following the user's coordination preference, this routine
verified round is recorded locally without a cross-chat status broadcast.

## Round 92: Consume T's Named Schemas Through LangChain

The new model consumer uses T's eleven actual candidate input schemas, the
existing FixedToolProjection/ToolRegistry, explicit langchain_models_v1 factory
and the same Provider's request meter. Both providers and transport modes send
the exact verified schemas and measured bytes, decode two complete native call
groups and reconstruct original continuation with a changed current exposure
inside the same fixed catalog. Original ToolRefs/call IDs/reasoning/raw SSE stay
bound to the original group. Missing original exposure refuses before secret
resolution or HTTP. The old and current ToolIds are distinct fixture identities;
the Run catalog is never upgraded during replay.

Ten negative subcases place an invalid named-tool argument after a valid call.
The entire group fails without complete output or continuation, retaining the
native response evidence. Actual original HTTP/stream closure is checked. All
HTTP is local and no tool, index, process or file mutation executes.

Final five-test suite passed in 104.724s without skips; compilation and scoped
whitespace checks passed. Initial fixture-only contract and streaming assertion
failures are recorded in session-b-named-tools.md. No production repair or
independent review is claimed. Only tests/models/test_named_tool_consumption.py
and the two B evidence files change.

T now owns the real index/parser/embedding engines under the updated handoff;
B does not duplicate them. Formal catalog publication, generic Gateway and
progress/resource composition remain A/T/C prerequisites. Existing combined
graph/retry and completion business integration, old-history recovery, machine
validation, hosted capacity calibration, G3 and B6 gates remain open. No paid
request, real credential, public capability or frozen schema changed. Routine
coordination remains in these local records, as requested by the user.

## Round 93: Default-Disabled Resource Management Child Graph

Following A2's explicit minimal boundary (`48cfe56`), B introduces a plain
ResourceGraphRuntime and independent compile_resource_graph child. It fixes
the original resource/launch/Run/epoch, full invocation and immutable decision,
operation and result references. Identity is devflow-run-graph-resource-v1,
state 6, marker resource-graph.v1. No production parent or profile selects it.

Inspection, one query/terminate and settlement are separate static boundaries.
Wait performs no resource I/O. Observed-running is not settlement; unknown and
an operation beyond the fixed ceiling remain blocked across reopening. Only
an explicit settlement receipt returns input_sync, leaving current parent
admission and actual cleanup/claim decisions to A. The graph invokes neither
models nor T/C directly and creates no resource business ledger.

Nine real-saver/durable-fixture tests passed together in 72.081s without skips,
including three real child-process kills after original decision/observed/
unknown result commit. Decisions and results are reused without repeating a
fixture dispatch; distinct terminate, direct settlement, binding counterexamples,
input refusal and runtime-error retention are covered. Four architecture tests
passed in 3.340s; both new production modules pass strict mypy. Initial fixture
digest/bytes failures and exact commands are in session-b-resource-graph.md.
No independent review is claimed.

This implements the isolated B resource graph protocol, not background process
enablement or C stop proof. A2 still owns durable resource receipts/reservations,
CAS/authority/rate/budget and actual C cleanup. New parent/Gateway integration,
profile/catalog publication and full task acceptance remain open, alongside
retry/completion business integration, old-history recovery, machine validation,
hosted capacity, G3 and B6. No paid request, key read, frozen schema or existing
A/C/T production file changes. Bug repairs remain with the dedicated chat.

## Round 94: Read Original Stopped Resource Boundaries

B adds an independent StoppedResourceReader over the actual retained adapter
and a framework-free ResourceBoundaryReader/StoppedResourceFacts port. It
distinguishes inspect/execute/settle/blocked at the exact original resource
child. Root/child identity, namespace/task/checkpoint, original saver, marker,
parent metadata, pending writes and complete decision/operation/result values
are checked under the existing owned read. No graph node or runtime callback
executes, and returned nested values are detached.

Six actual-saver reader tests plus four architecture cases passed together in
55.738s with no skips; the two new production modules pass strict mypy.
Read-only table equality, reopen, seven tamper/pending-write counterexamples,
explicit unknown versus ceiling, direct settlement and cancelled-reader task
retention are covered. The initial raw/public branch-channel calibration and
intermediate runs are preserved in session-b-resource-graph.md. No independent
review is claimed. A's production resource/owner integration remains required.

The user's latest bug workflow supersedes the earlier dedicated-chat-only rule:
B directly repairs simple bugs and records complex ones in
docs/implementation/bug-list-b-c.md, without sending them directly to the bugfix
chat. Already assigned active-retry and observation repairs retain their current
writers to avoid conflicting edits. B94 does not modify those files or claim
their in-progress tests as stable evidence. Routine status stays in local docs.

All broader acceptance gates listed above remain open. No actual process,
credential, paid request, public capability, frozen schema or old graph changes.

## Round 95: Full Streaming ChatModel Owner Consumption

The B72 full production-owner read contract now also runs with explicitly frozen
langchain_models_v1 streaming profiles. Both actual ChatOpenAI and ChatDeepSeek
use the original AgentExecutionOwner, runtime services, Windows workspace,
dual SQLite stores, retained RunDriver and formal Finalizer. Read-only test
wrappers observe real model construction and the same Provider's measurements;
they return the original implementations' results. No production factory,
checkpoint callback, dependency or graph selection is replaced.

OpenAI passed in 693.263s and DeepSeek in 663.007s, sequentially without skips.
Each verifies five accepted/retired requests and 100 measured tokens, a real
native read, original tool/reasoning continuation, exact original SSE bytes,
one close per HTTP transport, one observation, one formal succeeded/not_run
result, claim release and idempotent handle release. The first OpenAI attempt
reached completion but exceeded its 900-second test observation wait; its
925.257s failed run remains recorded. B95 alone uses a 1800-second test wait;
the old SDK fixture stays at 900 and all production limits remain unchanged.

Production and fixture imports were verified against isolated a9baa7e; only
the two B test modules were loaded from the shared tree. This excludes A65's
then-uncommitted retry changes. Final compilation and scoped whitespace checks
passed. Exact fixture boundaries and version evidence are recorded in
session-b-langchain-models.md. No independent review or paid/live/public/G3
acceptance is claimed.

A65 subsequently delivered e0d9278 separately. B's requested narrow static
inspection of its active retry proof found no definite added blocker, without
running its matrix or treating its previously in-progress evidence as stable.
The broader B completion/resource/recovery/validation/capacity/G3/B6 gates
remain open. New loop-only/product changes are a separate versioned handoff;
they are not silently applied to this verified old-profile consumer.

## Round 96: Loop-Only And Provider Read-Only Handoff

At A1's request, B inspected the current LoopPolicy/event sites, persistent CAS,
controlled ModelCall retry, fixed provider/API schemas, request projection and
locked ChatModel factory. session-b-loop-provider-handoff.md distinguishes the
existing multi-event limits from A1's proposed single logical-model-step count.
It identifies the original register_step transaction as the minimum counting
point, with original replay receipts and explicit cancelled-before-send rules.
Retries of the same step do not count again; their finite/unbounded behavior
must be an explicit decision when old caps/deadlines are removed. Completion
and cleanup of the last step remain permitted. A new profile/graph mode avoids
large old budget values and a typed preparation limit avoids unknown faults.

The support matrix identifies only OpenAI Responses and DeepSeek Chat
Completions as currently implemented. Other APIs/vendors need explicit profiles
and adapter verification; arbitrary base_url replacement or a library's wider
catalog is not evidence of DevFlow support. Multiple key/configuration handling
remains with A/C and each Run's original binding remains fixed.

This is a documented recommendation awaiting A's minimum contract, not code or
policy activation. No new matrix, dependency, credential lookup, external call,
schema or A/C production edit was made. Source links and scoped whitespace were
checked; no independent review is claimed. Existing broader acceptance gates
remain open, and B's newly authorized bug workflow is unchanged.

## Round 97: Typed Logical Preparation And Limit Boundary Design

A1 relayed the user's final logical-step choice: retries do not consume loops;
the new mode has no cumulative deadline/budget or hidden per-step retry cap.
The B96 handoff now marks that tradeoff resolved. B97 documents the minimum
separate preparation capability, original prepared versus limit receipts,
new graph/state selection, stale-channel clearing and an effect-free root
limit gate. The proposed stopped reader binds original child/parent transitions
and the exact refusal; A still owns receipt verification and formal termination.

The design explicitly excludes old LoopPolicy admission caps from the new mode,
preserves original tool/HITL/usage/cleanup and the final admitted step, and leaves
old graph/profile behavior unchanged. It identifies existing active prepared/
retry verifier version checks that must evolve together with the new compiler.
Eight focused acceptance areas distinguish actual-saver proof, A transactional
counting, final-loop behavior and pump settlement from a mere counter fixture.

Only session-b-loop-only-graph-design.md, the previous handoff and this progress
record change. Local source links and scoped whitespace were checked. This is
a design handoff, not executable delivery, a passing new test suite, public
activation or goal completion. Implementation waits for A's stable limits helper
and exact receipt contract as requested; no paid request or other owner's edit.

## Round 98: Explicit Logical-Loop Graph And Original Limit Proof

A67 4dee810 fixed the shared limits representation and authorized B's independent
candidate. B98 adds plain PreparedLogicalModel/ModelLoopLimit values, the
LogicalModelRuntime preparation capability and StoppedModelLoopLimit reader
port. Limits bind the original config hash and opaque business receipt, without
fabricating a step/attempt/ModelOutcome for refusal. The new compiler explicitly
requires devflow-run-graph-loop-only-v1/state7/logical-loops.v1. Legacy graph
versions/profiles, frozen schemas and producers do not change.

New role preparation clears old model/retry/completion channels. The limit path
does no model/tool/decision parsing and parks at an inert root loop_limit_gate.
The new compiler never calls old LoopPolicy counter/limit or repeated-question
admission methods. Original plan/evidence, observation, Human and retained
ToolCycle semantics remain. Active request/retry proofs bind the new exact
preparation, parent request/role and original child namespace.

StoppedModelLoopReader reads the original stopped adapter/saver and proves the
root wrapper, completed preparation child, exact receipt and complete parent
writes/channel versions. Reopen is read-only; foreign/corrupt request, count,
receipt, configuration digest, old outcome and pending errors refuse. Cancelled
inspection retains its original task/store hold through completion. A must
still verify its business receipt and own final termination/claim release.

The final joint command passed 40 tests in 270.418s without skips: 11 new port/
actual-saver cases, nine legacy workflow cases, five controlled graph cases,
eight prepared-gate cases, three retry-gate cases and four architecture checks.
Eight affected production modules passed strict mypy; scoped whitespace passed.
The new tests include an actual killed child after fixture preparation commit,
same ordinal/request reuse on reopening, repeated original retry, final report,
final question, two separately confirmed approvals with pause/continue, no I/O
at limit, inert gate advances and retained cancelled-reader ownership.

Initial fixture failures and their corrections are preserved in
session-b-loop-only-graph-design.md. A secondary port-only check passed two
tests/one strict module and found no definite port blocker; no independent
whole-graph/reader review is claimed. No paid/credential/network call, dependency,
public capability, A/C source edit or production loop-only completion claim.
Actual A transaction concurrency/receipt, model accounting and formal limit
settlement remain future consumers. Overall B completion gates stay open.

## Round 99: Validate Oversized Optional Replay Before Whole-Unit Omission

A confirmed B3 defect remained after B62: a single optional ContextUnit could
contain multiple complete original replay groups whose expanded request exceeded
8 MiB. The builder rejected that individual unit during replay validation before
it could omit it, although the mandatory goal fit. The permanent regression
first failed in 36.544s with two actual SDK/MockTransport DeepSeek responses and
their original continuation material; no external endpoint was contacted.

Both meters now count the complete projected JSON without retaining a wire
copy, validating its full shape, UTF-8, finite values and history before emitting
the specific ValidatedRequestOverflow. The builder rechecks the measurement's
profile and values, permits only optional whole-unit omission, and still rejects
mandatory overflow, ordinary unverified capacity errors, malformed projected
tails and missing/tampered original replay. Normal byte measurements, counter
identities, RequestMeter method signatures and public schemas remain unchanged.

The final selected context suite passed 82 tests in 95.114s without skips:
both builders/meters, the three new overflow tests, and both document codecs.
Coverage includes actual two-provider SDK byte parity/continuation, separate
versus combined replay units, both original-artifact corruption positions,
mandatory overflow and invalid JSON following an oversized prefix. Four changed
production modules passed strict mypy; scoped whitespace passed. The first
corrected actual-replay test separately passed in 35.396s; the three new tests
passed in 5.615s before the joint suite.

A secondary read-only review of the four production modules and focused tests
found no definite blocker; it ran no additional tests and does not establish
wider runtime acceptance. This simple B-local correction follows the current
bug workflow and needs no bug-chat escalation. There are no A/C edits, dependency
changes, credential lookups, paid requests or public capability changes. B98
still awaits A's real transactional logical-step/limit producer and termination;
the overall B goal remains active.

## Round 100: Real Role-Origin And Logical Preparation Receipt Consumption

B100 consumes stable A70 ba8e8e6 with B98's explicit loop-only compiler and
actual SQLite saver. New tests use the real GraphCoordinator, AgentRuntime
role-source registration, ContextBuilder and ModelGateway preparation receipt.
They compare each original role request against its complete settled graph
advance origin, then compare the child/root preparation with the original
business receipt. Rebuilding the facade and reopening the saver preserve all
original IDs, inputs, counts and checkpoint/write rows without extra dispatch.

At max_loops=2, two preparations consume ordinals 1 and 2; N+1 creates only its
typed limit receipt. The original stopped limit proof equals that receipt
before and after reopening. No new artifact/context/model step/attempt is
created by the limit call, all graph segments settle, and the Run remains
running with its original claim. Formal limit termination remains A's next
integration, not a result inferred by the graph.

The one model-effect boundary is explicitly an unsent-stale test replacement
which first verifies the original active prepared checkpoint. There are no
actual attempts, HTTP, usage, credentials or tools. The new-mode Run itself
still uses A's explicit SQL setup, not production creation. These tests establish
the preparation/source/checkpoint composition, not full loop-only execution.

The first test had two fixture-only envelope-comparison failures, preserved in
session-b-loop-only-graph-design.md. Corrected single cases passed in 9.199s and
20.964s; the final two-case run passed in 30.882s with zero skips. No production
module changed, so no new production type-check claim is made. Scope checks and
whitespace checks accompany the explicit test/document commit. A secondary
read-only review found no definite blocker in the original-position/receipt
comparisons, saver cleanup/reopen or test composition. It ran no additional
tests and is not full loop-only acceptance.

The same round records A71's requested read-only attempt-envelope assessment in
session-b-loop-provider-handoff.md: existing ChatModels and pure meter can be
reused, while request/result validation, the separate result version hook,
unchanged output/continuation binding and Retry-After request binding need an
explicit new codec. The old <=100 contract is not widened or bypassed. A's
stable new schema/validator remains the prerequisite for B Provider integration.
No dependencies, public schema/profile, paid calls or other owner's files change;
B's full goal remains active.

## Round 101: Explicit Large-Attempt ChatModel Provider

B101 consumes A71 66c1db0's published model-attempt.v1 outer request/result
without rewriting an original number or widening old model.v2. The independent
create_attempt_provider factory requires langchain_attempt_v1 and returns the
same object used by GenericRequestMeter. A small result-fields hook leaves
input/output/continuation at model.v2. AttemptLangChainTransport reuses the
pinned ChatOpenAI/ChatDeepSeek invocation, streaming and actual cleanup; its
exact adapter identity is separate from the old default.

New ordinary validators bind unchanged output/continuation originals to the
full new validated request. Retry-After selects the new codec explicitly and
retains the full canonical request hash. A still owns original-request/result
registration, attempt sequencing, retirement, source/adoption, runtime retry,
accounting, factory selection and limit termination. No runtime, public profile,
package lock or other owner's file changes in this increment.

Seven new test methods cover both providers/modes, original attempt 101 and
maximum safe integer, same-object wire measurement, reopened native replay,
old/new/mixed refusal, complete available source fields, partial evidence,
Retry-After and repeated cancellation during original client cleanup. The
initial suite passed in 12.861s; final Provider/document/retry suite passed
38 tests in 22.578s, and the official LangChain runner passed 61 in 37.587s,
all without skips. Five changed/new production modules passed strict mypy.
The suites overlap and are not claimed as 99 distinct cases.

The first joint command invoked the opt-in LangChain tests without the runner's
fixed profile injection: 50 cases in 27.673s, 47 passed and three failed. The
official runner corrected that command, with no production workaround. A
secondary narrow static review found no blocker; its old-version negative
case suggestion was applied before final verification. Detailed interfaces and
evidence are in session-b-attempt-provider.md. No credentials or external/paid
requests were used. Full loop-only runtime execution and B's overall goal
remain incomplete.

## Round 102: One Provider Replacement Contract Across All Envelopes

The existing shared Provider assertion set now runs unchanged semantic checks
against frozen modules-v2, generic model.v2 and the explicit model-attempt.v1
Provider from B101. Each suite covers both providers, with original attempt 101
for the new envelope. Test-only factories supply each protocol's validators,
original tool material and complete expected invocation. No production behavior,
SDK, public profile or runtime accounting changes.

The common cases retain exact identity and usage, partial/no-executable-output,
pre-secret refusal, original input/continuation integrity, one-request failure,
local cancellation cleanup, echoed-secret exclusion and storage-failure behavior.
The tool assertion now checks the full invocation. Duplicate JSON arguments are
otherwise schema-valid, preventing an unrelated missing-field error from masking
the actual duplicate-key boundary. All adapters have registered cleanup and the
cancelled original request is joined in finally.

Initial and final runs each passed 36 tests without skips in 14.495s and 14.476s.
Standard discovery confirms 36 cases, preserving the original suite class and
the existing shared runner. Detailed scope is appended to
session-b-attempt-provider.md. These are offline FixtureTransport contracts;
B101's separate actual ChatModel HTTP/stream evidence is not duplicated or
promoted to full runtime acceptance. No production type-check or independent
review is claimed for this test-only round. No A/C source, dependencies,
credential file or paid requests changed. The overall B goal remains active;
new-mode runtime accounting/dispatch/limit termination and existing gated work
still require their respective producers and acceptance evidence.

## Round 103: Attempt Evidence Through Registered Dispatch Ownership

Four new B consumers compose stable A73 64ed944's source/spec/dispatch owner with
B101's attempt Provider, actual SQLite/artifact registration and installed
ChatModels over offline HTTP. Both providers preserve original attempt 101 and
its bytes. The two incomplete-stream cases retain exact raw evidence and known
usage without an executable output or continuation. The two repeated-cancel
cases block the actual HTTP client's close, retain the original request through
both cancellations, then join cleanup and return received usage through
ProviderCancelled. Each case observes one request, one credential resolution
and one close; repeated owner close does not replay the operation.

These use A73's explicit SQL Run/attempt setup, not new production reservation.
The entire attempt row and accepted pointer remain unchanged, including during
blocked cleanup; raw artifact registration is checked against its original Run,
hash, size and classification. A returned partial/cancelled result is not a
Gateway retirement, adoption or formal Run result. New-mode accounting/events,
reservation/send/settle/retry and final limit termination remain pending.

Final four tests passed in 46.248s without skips. The first run failed in
44.556s: three final SQL assertions used wire DTO column names, and the first
DeepSeek case closed before any HTTP so did not reach its intended window.
The fixture now uses the real SQL columns and explicitly loads installed
ChatModels before the unchanged 5s request timer. No production timeout or
protocol parser changed, and no cold-start performance claim is made. Original
tasks are released/joined in finally on failures. The A production diff was
compared with stable 64ed944 before committing B's independent paths.

Detailed evidence is appended to session-b-attempt-provider.md. No production
module, A/C source, dependency, public capability, credential file or paid call
changes. No fresh production type-check or independent review is claimed.
The B inventory now records A66's explicit controlled-profile selection and
A2's accepted B88 fix, without erasing the remaining recovery/loop-only gates.
Overall B completion remains unproven and the original goal stays active.

## Round 104: Explicit Large-Attempt Role Preparation

The new role_output_attempt entry points consume A71's explicit envelope and
B101's unchanged model.v2 output/continuation without renumbering requests.
The original generic entry point keeps its codecs; a private typed helper
shares four-role requirements and native-tool candidate generation. A distinct
immutable prepared type prevents automatic protocol selection in either binder.
Complete original request/source/response hashes accompany the candidate.

Output artifacts cannot themselves prove request-only fields such as attempt
number or request ID. A must still verify the adopted result, immutable request
and conditional registration. Its current RoleCandidateService remains on the
old protocol; this round neither changes that producer nor declares new-mode
Gateway settlement/adoption integrated. Native call mapping stays A-owned.

Eight new offline Provider-to-role checks initially passed in 8.136s and passed
again in 7.859s with a fresh owned fixture transport; 25 existing role and
instruction regressions passed, while their combined command contained one
incorrect architecture-module loader error. The corrected four architecture
checks passed separately in 1.212s. Both changed/new production modules passed
strict mypy. Independent static diff review found no definite blocker and ran
no tests. Detailed API, scope and command history are recorded in
session-b-attempt-provider.md. No frozen schema, dependency, paid request or
other owner's implementation changes; B6 remains disabled and the full B goal
is still active.

## Round 105: Compaction Contract And Publication Prerequisites

B105 records the missing B6 handshake in session-b-compaction-contract.md,
grounded in current source and design 11/12. The independent-domain proposal
separates original leaf coverage and approved semantic material, model summary
text, immutable memory content and validity projection, prepared candidate,
successor input link, stopped graph proof and A's adoption receipt. It identifies
the existing components that can be reused and the exact facts they cannot
prove. No candidate schema is added to the active public catalog.

The proposal aligns compactor steps with the user-selected logical-loop count
and distinguishes original same-step retry from repeatedly preparing a fresh
summary over unchanged sources. It also specifies a typed limit before creating
any successor link, mandatory/protocol-required content exclusions, source
revocation and exact commit/checkpoint recovery windows. Independent static
review identified three ambiguities, corrected in the document: limit return
type/no false adoption, retryable partial-stream handling, and the distinction
between storing continuation and being allowed to omit it from a later request.

Three existing disabled-role/parser/context-manifest tests passed in 2.842s
without skips. They confirm today's gate only, not implementation of the new
documents or publication/recovery behavior. Production code, frozen schemas,
existing profiles, credentials and paid calls are untouched. B6 remains off;
the proposed finite bounds and transaction/graph handshake require consumer
agreement and versioned delivery before activation. Overall B work is ongoing.

## Round 106: Loaded Compaction Leaf And Exact Quotation Checks

The independent pure candidate in context/compaction_sources.py verifies
runtime-supplied SourceGuard/current sources against complete immutable UTF-8
originals, then produces ordered excerpts and exact byte quotations. Plain
candidate values live in runtime/ports/compaction_sources.py. All selected
sources must have matching originals and nonoverlapping excerpts; source scope,
version, validity, expiry, whole-original hash and UTF-8 are checked first.
Quotes retain exact original CRLF/Unicode bytes and their named excerpt range.
The output includes original sizes/hashes and a full guard/material digest.

Finite aggregate bounds also cover JSON escaping. Summary/opaque reasoning/
continuation/credential categories are refused, while classification and
authorization remain trusted runtime facts. This is not the complete source
coverage contract: protocol-removal permission, transitive lineage, protected
execution statuses, Session ownership and mandatory-quote completeness still
need A/B selection and publication facts. It is not wired into any model call,
graph, builder, runtime or released schema; compaction stays disabled.

Ten new tests passed in 2.998s without skips, both production modules passed
strict mypy, and seven existing architecture/disabled-gate checks passed in
4.330s. Scope and exact limits are appended to session-b-compaction-contract.md.
Independent static review found no definite blocker and ran no extra tests.
No dependencies, frozen schema, A/C source, credentials or external calls
changed. The overall B objective remains active.

## Round 107: Structured Compaction Narrative And Reference Parsing

The new independent parser in context/compaction_summary.py accepts bounded
UTF-8 JSON, B106's prepared material and trusted original fact references. It
requires explicit narrative sections, original excerpt citations, the complete
ordered fact/quote reference sets and coverage of all selected excerpts. Model
fields cannot supply outcome/status, permissions, tool calls or publication
identities. Original quotations and fact references remain separate from model
narrative; the canonical result binds original body/material/catalog hashes.

Material dataclasses are revalidated rather than trusting their stored digest:
source shape, exact excerpt bytes/hash/ranges, same-source sizes/kinds, original
quote slices and canonical material hash are checked. The shared encoding helper
preserves B106's digest format. Global item/reference and byte limits apply.
Plain values live in runtime/ports/compaction_summary.py, with no framework or
runtime dependencies. No graph, builder or role dispatcher consumes the result.

This is ParsedCompactionSummary, not PreparedSummary or ready/adopted. Actual
projection bytes/status, completeness of runtime-selected facts, full original
response/request/adoption, current source applicability and publication still
need their later explicit validators/transactions. Valid citations cannot prove
natural-language truth; a permanent test makes that limitation observable.

Twelve new methods plus ten B106 regressions initially passed in 3.006s and
finally in 3.086s without skips. Three production modules passed strict mypy;
seven architecture/disabled-role/parser/manifest checks passed in 4.751s.
Independent static review found no definite blocker and ran no tests. Exact
shape, bounds and limitations are recorded in session-b-compaction-contract.md.
No new dependency, public schema/capability, other owner's implementation,
credential lookup or model request. B6 stays disabled and the overall goal
remains active.

## Round 108: Attempt Gateway Stream Retirement And Accounting Consumption

Four new consumers use stable A76 5e62af7, installed ChatOpenAI/ChatDeepSeek,
registered sources/dispatch/artifacts and real SQLite Gateway reservation and
settlement. OpenAI without a terminal stream event conservatively retains
unknown usage; DeepSeek without DONE retains measured usage but cannot produce
an executable response. Both retire, preserve their raw bytes, and retry the
same logical step only at its original persisted backoff time. Attempt numbers
advance from 1 to 2, original input stays fixed, and logical count remains one.

The accepted second attempt supplies A's original DecisionSource to B104 role
preparation. The full original request hash is retained; both old protocol and
the matching original partial request/source/response are rejected. No role
candidate is published. Rebuilding the Gateway reuses the original accepted
response without another request, credential resolution or account/event write.
Every actual Gateway is retained and locally stopped/drained; rebuilding is
not claimed as proof of old-owner recovery or strict retirement ownership.

The other pair holds the original HTTP client close after receiving all response
bytes and usage. Repeated stop plus the fixture's original 0.05s retirement
timeout yields unknown while reservations and original cleanup remain. After
release, actual retirement and 120 measured tokens settle exactly once, while
the original unknown row, absent adoption/retry, workspace claim and nonterminal
Run remain. New accounting.updated schema3 events are validated and their final
payload equals the authoritative account. No legacy budget.updated is emitted.

Final four tests passed in 54.583s without skips; normal module discovery now
contains exactly four. First OpenAI run failed in 19.254s on a test incorrectly
calling strict drain_run before signal_stop. The next command accidentally
discovered an imported old TestCase: 26 methods in 247.622s, all 22 old methods
passed while the four new methods exposed wrong callback-count and unknown-row
expectations. Module-only support imports now prevent duplicate discovery.
Test assertions were aligned with actual checkpoint recheck/late cleanup rules;
no production timeout, ownership or unknown semantics changed.

Independent static review identified the drain/ownership assumptions and a
partial-parser negative case that could fail early on mismatched attempt IDs.
Those were corrected before the final run, with original first_request now
matching its partial evidence. Review ran no tests. Full details are appended to
session-b-attempt-provider.md. This is A76's explicit Run/role/config and fixed
checkpoint-callback fixture, not a logical root execution, conditional role
publication, formal terminal result, production creation or G3. Production
sources match stable A76; no dependencies, real secrets or external calls changed.
The overall B goal remains active.

## Round 109: Accepted Replay Into The Next Actual Attempt

Two nonstreaming consumers combine stable A76 Gateway, A77 role registration
and A78 replay with installed ChatOpenAI/ChatDeepSeek over offline HTTP. After
first acceptance and original candidate/replay registration, they stop/drain
the original Gateway, reconstruct the services and build a second context from
only the original replay source. Its real Attempt Provider/meter receives the
complete registered continuation and historical exposure material.

The second actual request preserves OpenAI encrypted reasoning or DeepSeek
reasoning_content exactly; its byte length equals the registered measurement.
Both attempts retire and publish distinct step candidates, retaining all first
attempt and artifact facts. Original source withdrawal then rejects both replay
materials, including the indirect second lineage, while original decisions
remain readable and fresh authority is refused. Two logical steps, two physical
attempts and 240 measured tokens match validated accounting.updated events.
No tool call, formal result, finished event or claim release is asserted.

OpenAI passed in 31.240s and DeepSeek in 30.412s, each one test with no skips;
normal module discovery contains exactly two. Independent static review found
no definite blocker and ran no tests. It clarified that both chains are
nonstreaming and only the first-result boundary includes reconstruction. The
production dependency diff against A78 120d813 is empty. Exact evidence and
fixture limits are in session-b-attempt-provider.md. No dependency, production
code, public schema/capability, credential or paid request changed. This does
not establish the production logical root, normal creation or G3; B6 remains
off and overall B responsibilities remain ongoing.

## Round 110: Original Factual DTOs Alongside Summary Narrative

The new independent context/compaction_facts.py candidate validates complete
runtime-supplied ToolSummary, ChangeSummary, ValidationRecord and
CurrentValidation originals using frozen v2 schemas and existing API semantics.
Plain input/output values live in runtime/ports/compaction_facts.py. Each fact
binds the exact raw bytes/hash/size, selected SourceVersion, source category and
all its ordered excerpt ranges. Every selected factual source must be supplied;
model narrative cannot substitute status or omit its required reference.

Original bytes remain separate from B107 narrative, retaining unknown/partial/
inconclusive/not_run and all other original statuses, scope/environment hashes,
timestamps and reasons. Historical validation scope need not equal a current
assessment. The parser neither recomputes current status nor proves model text
true. Context/workspace and validation Run IDs are checked, while tool/change
Run ownership and complete required selection remain runtime responsibilities.
A null pagination cursor is explicitly insufficient to prove a full snapshot.

Twelve new methods passed in 3.243s; 26 B106/B107 and architecture regressions
passed in 4.608s; three existing disabled-role/context gates passed in 2.719s.
All had no skips and both new production modules passed strict mypy. Independent
design review clarified category/hash/pagination/scope boundaries; it ran no
tests and is not an implementation review. Final code was locally inspected.
Exact API, limits, evidence and unresolved gates are recorded in
session-b-compaction-contract.md. No old module/schema, dependency, credential,
model call or public capability changed. This is a loaded-record parser, not
PreparedSummary, publication, runtime fact completeness or B6 activation.
The overall B goal remains active.

## Round 111: Last Logical Slot Applies Its Original Report

One offline OpenAI consumer uses stable A76 Gateway/A77 roles/A78 replay and
A79's actual logical graph/facade with four slots fixed at fixture creation.
All four semantic roles send through installed ChatModels, original sources and
actual GraphCoordinator checkpoint verification. The last reporter response is
accepted and registered before root dispatch, while no completion candidate or
formal result yet exists. The same process drains original local objects,
closes the saver and reconstructs services at the exact original graph position.

The report then applies without another context, model preparation or send.
Two legitimate bounded graph segments are added; four logical steps, four
completed/retired attempts, 80 measured tokens and zero reservations remain.
The actual stopped adapter verifies completion for RunFinalizer. An injected
run.finished transaction failure rolls back registered terminal facts and keeps
the claim. Original retry commits one succeeded/not_run result and releases
the claim. Receipt replay reads neither graph nor publication capabilities and
changes no business, model or checkpoint/write fact. No fifth step, legacy
loop policy, budget.updated event or tool call occurs.

Final test passed in 281.549s with no skips; module discovery contains exactly
one. First two runs failed in 194.937s and 198.798s on test assumptions: the
report candidate was already registered in ModelCall.validate_result, and the
two report-application graph segments correctly increase graph accounting.
Assertions now reflect those facts. Source inspection also replaced an
unexecuted nonexistent SQL validation_status assertion with the real finished
event field. No production implementation was changed. Independent static
review found no definite blocker and ran no tests; local review checked the
subsequent assertion adjustments. All command sessions and original cleanup
completed before commit.

Details and dependency boundaries are in session-b-attempt-provider.md. This
uses explicit SQL Run/configuration creation, not a public producer or retained
ExecutionOwner/RunDriver. Reopen is same-process/same-epoch, not process death
or migration. Transaction rollback does not claim to remove pretransaction
unregistered artifact files. No tools, managed supervisor, machine validation,
full G3, real credential reads or paid requests are involved. B6 stays disabled
and overall B responsibilities remain ongoing.

## Round 112: Complete Original Compactor Response Binding

An independent pure parser now binds B110's factual-summary result to an
explicitly selected original model.v2 or model-attempt.v1 request/result.
Both branches use their existing codecs, preserve model.v2 output artifacts,
and retain full canonical envelope digests. It verifies exact restricted raw
response bytes/hash/size, complete stop/no tools, compactor role, original
context/profile/step/attempt/exposure/provenance and complete continuation
metadata correspondence before extracting the summary body. A new plain frozen
DTO retains protocol, both original hashes, raw ArtifactRef and factual result.
It carries no accepted/retired/ready/adopted authorization.

Thirteen new tests passed in 6.478s, 38 related/architecture tests in 5.146s,
and three existing disabled-role/context gates in 2.688s; all without skips.
Both production modules passed strict mypy. The initial 6.305s suite had one
test mistake treating model.v2 output as invalid in the new envelope, and the
first type-check found the size constant imported through a non-exporting
module. Both local issues were corrected, with no old production changes.
Four offline Generic/Attempt Provider fixture scenarios cover both suppliers
and both envelopes; they do not invoke ChatModels, HTTP or external generation.
Independent design review found no definite blocker and ran no tests. Local
implementation inspection and scoped whitespace checks completed.

Actual input/material selection, original business adoption/retirement, current
source validity, complete required facts, semantic truth/benefit, publication
and crash/graph replay remain outside this parser. The material/input gap has
an explicit negative-authority test and is not inferred from equal context.
All B6 gates remain closed. Details are in session-b-compaction-contract.md;
no old dispatcher/schema, dependency, real credential or public capability
changed. The overall B goal remains active.

## Round 113: Original Incomplete Stream Retries Within One Logical Slot

A single offline installed-ChatOpenAI consumer now joins B108 stream evidence
to stable A84's actual durable retry gate and retained RunDriver. Its explicit
SQL fixture selects streaming and max_loops=1 before immutable registration;
normal Run/profile creation remains outside this consumer. The actual first
partial response is stored and retired but cannot publish a plan or decision.
Its original SSE bytes and conservative unknown-usage charge remain intact.

The original wait receipt and graph position survive a reconstructed read-only
retry service and another driver poll unchanged. At the persisted due time,
ready reuses the same input/model step and exact HTTP body, with no context
rebuild. Complete step/outcome/identity and both original receipt origins match
the corresponding actual settled graph advances. Only the second response
publishes a planner candidate and plan. Actor N+1 preparation reaches the typed
loop gate, producing one failed/not_run event and releasing the claim. Two
retired attempts count as one logical step; HTTP objects close once each and
all model charges/reservations and original artifacts are verified.

Final test passed in 44.362s with no skips; normal discovery finds exactly one.
Earlier versions passed in 45.960s and 44.054s, then an added receipt assertion
failed in 55.082s because it read the versioned GraphPosition envelope as flat
JSON. It now uses the formal decoder. Independent static review ran no tests;
it also prompted complete SSE delta fields and a finally-based cleanup path.
Final adjustments were inspected locally and verified by the final run. No
production implementation/type-check, dependency or schema changed. Evidence
and scope are in session-b-attempt-provider.md. No paid call, credential-file
read, public capability, machine validation, process recovery or complete G3
claim is involved. B6 stays disabled; the overall B goal remains active.

## Round 114: Last Logical Question Consumes Its Original Answer

The actual logical RunDriver consumer now fixes max_loops=1 before immutable
fixture creation and accepts one planner question through offline installed
ChatOpenAI. While paused, answering creates one original pending intent and
received input; another actual driver poll changes no checkpoint, model,
accounting or command fact. Continue consumes the exact original wait once and
confirms one input application before N+1 returns the typed loop limit. No
context rebuild or second model request is allowed. The original failure
service creates one failed/not_run result, releases the claim, and leaves one
logical step, one retired attempt and 20 measured tokens. Terminal receipt
replay changes no facts.

The first actual question chain failed in 28.788s: QuestionWaitService parsed
the intentional NULL Run deadline as a string, leaving its graph segment
unknown. Inspection found the same assumption in two HumanWaitService guards.
All three now use the existing read_run_limits(...).deadline_exceeded helper,
which validates the immutable configuration hash and stored projections.
Cancellation priority, explicit question/approval expiry, pause and source
checks retain their original ordering. This narrow fix creates no deadline,
changes no schema and does not treat arbitrary NULL as unlimited.

An initial repaired chain passed in 46.351s. The final three new tests passed
in 49.057s with no skips, including a no-cumulative-deadline approval decision
and a corrupt-config refusal with unchanged wait facts. Six selected legacy
approval/question expiry, pause and Run-deadline regressions passed in 57.841s
with no skips; strict mypy passed both changed production modules. Discovery
contains exactly three new tests. Independent static review covered the three
guards and found no definite remaining issue; it ran no tests. The corruption
test establishes StorageError classification, not a HealthGate broadcast.

Verification used the isolated d282d39 worktree to avoid A's concurrent Owner
implementation; both production and both test files byte-match shared main.
Initial Run/profile creation remains an explicit SQL/startup fixture, and the
approval tests retain the existing synthetic graph-position evidence boundary.
This is not production Owner question/approval acceptance, process recovery,
native tool execution or G3. A85 6773cf7 and A86 aa59c4b are separately stable
with their own evidence and were not rerun here. No dependency, public contract,
real credential or paid request changed. B6 remains disabled and the overall
B goal remains active.

## Round 115: Created Logical Runs Use Their Original Question Owner

Two consumers now close B114's SQL/startup-fixture gap using real RunService
creation, a validated immutable logical profile and A86's original production
AgentExecutionOwner. OpenAI nonstreaming and DeepSeek streaming run the same
assertions through installed ChatModels over offline HTTP. Provider registry,
profile/meter hash, graph/state7 and max_loops=1 are fixed before creating the
only Run. Startup configure_from_run and actual checkpoint verification are
unchanged. Real Windows BackendOwner/workspace, both SQLite stores and original
Driver/Supervisor own the lifecycle.

The accepted last-slot question reaches an actual persistent wait. Confirmed
pause permits one received answer and original pending intent but no graph or
input advancement. A real Driver poll and exact answer replay preserve the
whole business database and checkpoint/write rows. Continue consumes that
original position/intent once, applies one matching input batch and reaches
the typed N+1 limit with context construction and sending forbidden. Only one
model step/attempt, 20 measured tokens and one original HTTP close remain.
Each Run publishes one failed/not_run result, releases its workspace claim,
and replays terminal Driver/Owner/answer receipts without writes or new calls.
The original Owner then releases its terminal handle after actual cleanup.

Final OpenAI passed in 87.827s and DeepSeek in 84.678s, one test each with no
skips. First OpenAI setup failed in 8.453s because the test omitted a default
ModelBinding field; it now serializes the complete DTO. The next 60.425s run
reached the real question but used a run_id-only query helper for tables keyed
by attempt. Those assertions now read the exact single-Run fixture and the
original intent ID. No production fix or behavior relaxation was required.
Both final tests used identical test bytes in the isolated 2379af5 worktree;
normal module discovery contains exactly two cases. Local static review and
scoped whitespace checks completed; no new independent review or production
type-check is claimed for this test-only round.

This verifies internal production composition, not native generation grants,
HTTP/desktop input delivery, installed execution, tool execution, process
recovery, machine validation or full G3. Clocks and production timeouts were
not patched. Existing SDK implementations, dependencies, schemas and real
credentials were untouched; no paid request was made. B6 remains disabled
and the overall B responsibilities remain ongoing.

## Round 116: Compaction Material Is Bound To Its Original Input

A new pure renderer preserves the full selected B106 material and B110 factual
originals as one deterministic user data unit. Its 64 KiB encoded-byte bound
includes escaping and metadata, fitting the frozen message bound without
clipping or splitting. It reuses factual verification before encoding rather
than inventing a narrative. Exact quotes, source order, complete fact bytes,
historical statuses and uncertainty are retained as data.

The companion parser explicitly selects model.v2 or model-attempt.v1, preserves
the original attempt number and checks the full request plus original raw input
ref/bytes. The retained model.v2 bundle must match the step's role, context,
profile, catalog and exposure metadata. It accepts exactly one byte-identical
user data message with neutral process provenance, plus only system messages;
assistant/tool replay, continuation and fabricated input identity are refused.
Plain frozen results retain the complete request/input/data/material/fact
bindings without ready/adopted or execution rights.

Sixteen new tests passed in 6.221s, 51 affected/architecture regressions in
9.518s and three existing disabled-compactor gates in 3.297s, all with no skips.
Strict mypy passed all three production files. Independent static review found
no definite blocker and ran no tests. It identified a composition requirement
now covered by a counterexample: B112/B116 equal request hashes alone do not
prove the same selected material. Consumers must preserve the same validated
material/facts or compare their complete bindings. All initial checks passed;
scoped final source/test inspection and whitespace checks completed.

This supplies byte containment for loaded material, not authoritative selection,
current source validity, actual dispatch, instruction trust, adoption/retirement,
semantic fidelity or publication. B6 remains disabled. No public schema,
production role/graph, dependency, real credential or paid request changes are
included. Only three production files, one test and the two B documents belong
to this round. Details and remaining gates are in session-b-compaction-contract.md;
the overall B goal remains active.

## Round 117: One Material Selection Binds The Complete Compactor Exchange

A pure exchange entry now invokes B116 input and B112 response validation with
one original request/material/facts selection. Its frozen result retains both
complete bindings and their combined digest. It does not accept caller-built
parsed DTOs or treat request-hash equality alone as material correspondence.
The original explicit protocol codec validates before detaching request data.
No existing parser, role, graph, contract or source producer changes.

Two installed ChatModel consumers prove original data survives actual offline
OpenAI nonstreaming and DeepSeek streaming projection. The same Provider object
measures the exact sent byte length; empty compactor exposure sends no tools.
Each uses original attempt 101, performs one physical fixture request/close,
retains measured 13/7 usage and model.v2 output/continuation, and parses the
complete exchange repeatedly without I/O or saved-artifact mutation. A third
DeepSeek stream contains complete JSON text but no terminal evidence: the
original raw stream survives, continuation stays absent, the exchange is refused
and no second send occurs. These fixtures do not grant production summary use.

The initial eight cases passed in 8.128s. Independent static review plus a 4.442s
probe found a P2: generic JSON detachment normalized an invalid IntEnum before
the old strict-type gate. Local repair uses the original explicit codec first;
a new IntEnum/string-subclass regression passed in 0.099s. Final combined
acceptance passed 45 cases in 18.236s with no skips, including nine new cases,
the affected input/response tests, architecture and disabled-role gates.
Both new production files passed strict mypy after repair. Final repair and
scoped source checks were local; no new independent post-repair review is claimed.

This prepares one safe composition for future runtime use. Selection authority,
current sources, required-fact coverage, instruction trust, actual business
adoption/retirement, semantic benefit, publication and crash replay remain
unfinished. B6 stays disabled. No paid request, real credential, SDK rewrite,
dependency, frozen schema or public capability changed. Only two new production
files, their test and two B documents are included; the full B goal stays active.

## Round 118: Created Logical Owner Completes With Streaming DeepSeek

One focused consumer fills the remaining provider/mode gap beside A86's existing
OpenAI nonstreaming four-role success case. It creates the only Run through the
real profile factory/service with max_loops=4, explicit attempt protocol,
logical graph/state7 and no cumulative budget/deadline. The original registered
Windows BackendOwner, two stores, AgentExecutionOwner, Driver and Supervisor
execute planner, actor, evaluator and the last permitted reporter. No SQL Run
insertion, production clock, request timeout, role verifier or finalizer is
replaced. Original legacy loop-policy methods are forbidden by test sentinels.

Installed ChatDeepSeek streaming uses offline HTTP. The exact Provider measured
at dispatch owns the captured original transport, and repeated measurements
equal its actual sent byte length and fixed profile hash. All four accepted
attempts validate against their original request/result protocol. Retained
model.v2 output/continuation preserves the complete request binding, terminal
and DONE evidence, original raw SSE and private fixture reasoning. Each wire
and original HTTP transport closes once. This checks continuation retention;
it is not a native-tool replay test.

Finalization produces one succeeded/not_run result with the exact report bytes
and hash, one run.finished event and no failure receipt. Four logical steps,
four retired attempts and 80 measured tokens remain, with zero reservations,
no tools/legacy loop rows and no workspace claim. Terminal wait/start/read
replay preserves the entire business database and both checkpoint tables,
with no fifth credential lookup/request. The original Owner releases its
terminal handle through actual cleanup.

The single new test passed on its first run in 316.788s with no skips, using
the isolated 8b723af worktree and the existing locked virtual environment.
Shared and tested file hashes match. Independent static review found no
definite issue and ran no tests; normal module execution discovered exactly
one case. Scoped final whitespace/source checks completed. No production
type-check or repeat of the existing OpenAI/tool matrices is claimed.

Only the new B test and two B evidence documents are included. A's simultaneous
native-tool Owner integration is outside this evidence. Internal trusted
Owner start is not public/native generation, installed execution, process
recovery, machine validation or G3. No real credential, external/paid call,
dependency, frozen schema or public capability changed. B6 remains disabled
and the overall B goal is unfinished.

## Round 119: Logical Native Read Continues To Formal Success

The new single consumer extends A90's last-slot read/limit evidence through the
next actual model request and final success. It creates one logical Run via
the real registered profile and RunService, using exact read8, five allowed
logical steps and installed ChatDeepSeek streaming. The original production
Owner/Driver, Windows workspace, source services, both SQLite stores and
Finalizer remain in use. There is no fixed clock or replacement model/tool/
source/graph service; only provider response bytes use offline HTTP fixtures.

One original native read is adopted and its completed group verified once.
The second actor's persisted input retains the exact original assistant output
and continuation. Actual HTTP carries the same original tool call/private
reasoning and complete registered result data with the original provider/internal
call identities. The test reads and compares original SSE and terminal/DONE
evidence, full mapping/group/replay rows and unchanged workspace bytes. Legacy
LoopPolicy methods are forbidden, and no legacy loop rows/events are created.

All five logical steps/attempts are accepted and locally retired, with 100
measured tokens, zero reservations and one close per original transport. The
last permitted reporter produces one exact formal succeeded/not_run Message,
one finished event and one completion candidate; the claim is released. Original
wait/start/tool-result replay preserves the complete business database and both
checkpoint tables without a sixth request. Terminal-owner release adds no
business facts.

The first run failed in 85.657s because the test borrowed a no-tool workspace
beneath the control data directory. The production overlap refusal was correct;
the fixture now registers an independent Windows directory before Run creation.
The second run reached reporter response but exceeded the 600s passive wait,
ending in 615.822s with original cleanup complete. Local static review also
corrected the test to decode the existing outcome/content wrapper before its
inner tool-history JSON; the timed-out run had not reached that assertion.
Final verification passed one test in 795.052s, with no skips, using the existing
full LangChain consumer's 1800s observation bound. Production clocks, request
timeouts and all semantic assertions remain unchanged.

All verification used isolated 43edb99 and identical final test bytes. Independent
static review after the workspace fix found no definite issue and ran no tests;
final wrapper/observation-bound review was local. No production type-check or
repeat of A's limit/old-SDK matrices is claimed. Repeated unyielding graph work
(including 92.812s and 93.406s preparation spans) is recorded as open complex
B-BUG-004. This functional pass is not a responsiveness fix or a full performance
acceptance. No bugfix chat was messaged.

Only one B test, two B evidence documents and B/C's bug intake belong to this
round. Subsequent A91 CLI/A92 patch Owner commits are outside the tested baseline.
Public generation, installed execution, patch/process success, old-owner recovery,
machine validation and G3 remain separate. No real credential, paid call,
dependency, production schema or capability changed. B6 remains disabled and
the full B goal stays active.

## Round 120: Fixed Compactor Instructions Bind To Original Input

The new independent candidate renderer combines code-owned rules with the exact
local schema used by the existing summary parser. It accepts no source text or
caller instructions. The bounded immutable result retains version, schema,
content and hash. Rules preserve exact fact/quote IDs and order, excerpt coverage,
aggregate limits and historical uncertainty; source instructions remain data.

A companion parser first performs B116's original strict protocol, request,
ref/hash and material/fact checks, then requires exactly the current system
instruction and original user data message. Changed text or schema, additional
system messages and fabricated process provenance fail even when the input ref
is validly rebound. Its digest includes the original parsed input, instruction
version/hash and schema hash. No old role, graph, profile or producer is changed.

Twelve new tests passed in 7.342s, including installed ChatOpenAI nonstreaming and
ChatDeepSeek streaming with offline HTTP. Both assert exact instruction/data
bytes, same-Provider measurement, original attempt 101, one call/close and retained
13/7 usage/output/continuation. Sixty-nine affected/architecture/disabled-gate
regressions passed in 22.162s, all without skips. Three production modules passed
strict nonincremental mypy. Independent static review found no definite issue
and ran no tests; initial checks passed without a repair cycle.

This proves fixed instruction/input correspondence, not model adherence,
semantic fidelity, source authority or summary publication. B117 exchange
composition still requires the same full original input/material/facts binding.
B6 remains disabled pending source selection, release, conditional adoption,
graph linkage and replay evidence. No credential-file read, paid call, dependency,
frozen schema or public capability changed. Three production files, two test
files and two B evidence documents belong to this round; the full goal is open.

## Round 121: Original Preparation Blocking Is Measured And Profiled

An opt-in diagnostic now reproduces B-BUG-004 without the full five-request tool
chain. On isolated ccf3c8a it uses real logical creation/Owner/Driver and both
stores, accepts one offline ChatOpenAI planner response, prepares the actor and
cancels the second original request. No production source/ledger/clock or
timeout is replaced. Ready callbacks posted by a separate thread cannot run
until each original preparation returns.

The final unprofiled run measured planner/actor preparation at 1.884s/5.801s,
loop-thread CPU at 1.656s/4.953s and posted-notification delay at 1.879s/5.771s.
The separate cProfile run records 1395 contract validations and 32 replay binding
checks in actor preparation with only one accepted prior model step. Contract
validation and replay/lineage checks are substantial synchronous CPU consumers;
their overlapping cumulative times cannot be summed. This is neither a claim
of exponential growth nor a full explanation of B119's longer late-history spans.

Initial unprofiled/profiled execution passed in 58.712s/72.708s. Independent
static review found two local diagnostic P2 issues: late baseline recording and
cancellable notification cleanup. Before/after source binding and retained
join now address them; two real-thread regressions passed in 0.224s. Final
unprofiled execution passed in 60.973s on unchanged clean tracked sources. All
runs had no skips, two original HTTP closes, retired attempts, one cancelled/
not_run result and claim release. Repairs received local final review; no new
production type-check or independent post-repair review is claimed.

The production issue remains open in bug-list-b-c.md, with bounded reproduction,
function counts, report hashes and repair constraints in session-b-responsiveness.md.
This narrows the required repair; it does not remove validation, move work across
ownership/thread boundaries or declare responsiveness accepted. No paid call,
credential-file read, dependency/frozen schema or public capability changed.
Only the diagnostic, its two-test module and three B evidence paths are included.
B6 remains disabled and the overall B objective is unfinished.

## Round 122: Complete Historical Summary Data And Measurement

An independent candidate renderer now rechecks the original summary body,
material, context and factual documents, then preserves all exact quotes,
complete factual bytes and original coverage/version/hash metadata. Narrative
is explicitly unverified historical data. The frozen plain output contains
data bytes and binding hashes, not a context unit, source grant or adoption
receipt. The whole representation must fit 64 KiB including JSON escaping;
oversized candidates fail without clipping facts or quotations.

Eight pure cases and two installed ChatModel consumers passed in 8.487s. The
OpenAI nonstreaming/DeepSeek streaming fixtures use the same Provider meter
before and after replacement, retain system/current messages and tool exposure,
and show both growth for short history and savings for longer history. Each
performs one offline request, proves exact measured/sent byte equality and
retains original usage/close assertions. Fixture-selected history is not a
production source selection or permission to remove a complete replay unit.

The first test run exposed three fixture mistakes (stream helper argument,
non-overflowing size example and wrong comparison baseline); all were corrected
without changing production limits. Forty-one affected/architecture/disabled
gate regressions passed in 5.663s, with no skips. Two production modules passed
strict nonincremental mypy. Independent static review found no definite blocker
and ran no tests. Detailed scope and initial failures are retained in the
compaction contract document; semantic-quality/benefit-policy acceptance is
not claimed.

Only two new production modules, one test and these two B documents are in
scope. The missing A selection/ready/adopted handshake was consolidated in one
coordination message. B6 remains disabled pending that contract, publication,
graph linkage and replay evidence. No real credentials, paid calls, dependency,
frozen schema or public capability changed; the overall B goal stays active.

## Round 123: Authenticated Logical HTTP Success Consumer

An independent consumer now follows actual logical desktop bootstrap and its
default registered profile through authenticated workspace/session creation,
original generation prepare/confirm, four roles, formal result, SSE replay,
projection reads and safe shutdown. Installed ChatDeepSeek streaming receives
only offline fixture responses. No original source, role, graph, accounting,
capacity, timeout or completion implementation is replaced. The actor exposes
its original read tools but does not invoke them; max_loops=4 is explicit input.

The first isolated run passed four accepted/retired attempts, 80 tokens, exact
succeeded/not_run report, immutable generation receipt, event replay and claim
release assertions. It then timed out because the test omitted the shutdown GET
that delivers safe_to_exit; original cleanup completed. Static review found two
additional test defects: expecting a CLI exit code from the coroutine and
unconditional deletion after failed close. The fixture now follows the actual
exit protocol and preserves diagnostic directories until original task and
lease release are verified. Two short cleanup counterexamples accompany the
consumer. Final isolated verification passed all 3 tests in 393.031s without
skips. Independent static review confirmed the narrow repairs and ran no tests;
the lease counterexample's method name was clarified afterward without changing
its behavior, followed by 2 cleanup tests passing in 2.568s. Complete commands,
the first failure and evidence limits are in
session-b-attempt-provider.md. No production type-check or duplicate model/tool
matrix is claimed.

Only the new B test and two B evidence documents are in scope. This is
in-process authenticated HTTP evidence, not installed Electron, paid model
quality, machine acceptance or complete G3. B-BUG-004 remains open despite
semantic success. B6 remains disabled pending A's authoritative handshake;
the full B goal remains active. No production, dependency or frozen schema
changes are included.

## Round 124: Committed Replan Replay Diagnostic

An opt-in same-owner probe now retains the exact actor dispatch checkpoint,
invokes its original node to commit a real replan without a saver write, checks
adapter reconstruction and exact ledger replay, then lets the original
coordinator reenter that checkpoint. The first dispatch returns the committed
reason, but replay preserves the old trigger in the next planner's purpose_ref.
The production defect is open as B-BUG-005 in the B/C intake list.

The initial weaker test passed in 102.158s without checking that purpose. Adding
the binding assertion failed in 89.634s. The final opt-in diagnostic places it
after all terminal/cleanup assertions and failed again in 89.206s, without skips.
It verified two offline ChatOpenAI requests, two logical steps/40 tokens, one
replan/invalidation, one finished event, typed loop-limit failure/not_run,
released claim and two original transport closes. No third context/request was
built, so downstream prompt content or unsafe action is not established.

All runs used isolated 3f7d770; final probe bytes match the shared file. This is
controlled business/checkpoint replay, not process-kill or epoch recovery.
session-b-logical-replan.md records exact refs, hashes, command and repair
constraints. The probe is excluded from normal test-name discovery and retains
its nonzero failure. No production repair, independent review, paid call,
credential read, dependency or frozen-schema change is claimed. Only the probe,
B/C bug list and two B evidence documents are in scope. B6 remains disabled;
the complete B goal stays active.

## Round 125: Formal Historical Result Metadata Binding

The new pure prepare_formal_result_fact helper reuses the existing ordinary
HistoricalRunResult DTO/codec and explicitly classified formal_result leaves.
It checks complete byte coverage, original text/hash, full SourceVersion,
message/formal pointer/version and Workspace, then retains original terminal
Run metadata as a separate exact factual document. Old message defaults and
existing frozen schemas remain unchanged.

Every formal-result source now requires one metadata fact in the shared loaded
pipeline. The same bytes survive instructed input, original exchange validation
and rendered historical data; model narrative cannot overwrite failed/cancelled
status. A well-formed different origin/status/Session changes the binding rather
than being rejected as unknowable falsehood: A must compare it with its original
selection/ledger. No current authority or machine acceptance comes from this
pure representation. A96's observation receipt is stable, but ready/successor/
adopted publication remains absent.

Ten new pure tests passed in 0.911s, and 93 affected/architecture/disabled-gate
regressions passed in 14.341s, all without skips. Six production modules passed
strict nonincremental mypy. Initial checks passed; independent final static
review found no definite blocker and ran no tests. The exact interface,
original-versus-metadata hashes, bounds and A97 handoff are recorded in
session-b-compaction-contract.md. No Provider/SDK matrix or long model chain was
repeated. Six B production files, one test and two evidence documents comprise
this round; no dependencies, frozen schema, credential or paid-call changes.
B6 remains disabled and the full B objective is unfinished.

## Round 126: Actual Formal Selection Consumer

Stable A96 source-selection receipts now have a B-owned composition test into
B125 formal metadata. The real runtime fixture registers two seeded historical
formal results (failed inline Message and cancelled original projection), then
prepares an actual context and reads the original source-selection receipt.
Explicit formal_result leaves and complete original metadata survive instructed
input, synthetic exchange parsing and rendered history, including Unicode/CRLF
quotes. A narrative success claim does not overwrite the original terminal
status, and changed source/message/content or rebound status cannot reuse the
original exchange.

Actual source invalidation rejects a new selection while old loaded bytes remain
historical data. Repeated selection has one receipt; observed business and all
checkpoint/write rows are unchanged by B's pure operations. Both cases passed
on the first run in 21.669s without skips using an isolated worktree at 15ac50f.
No model request or credential read occurred. Historical terminal results and
compactor envelopes are fixture inputs, not executed or published summaries.

Only one B test and two B evidence documents are in scope. No production change,
independent review, A97 in-progress dependency, extra SDK matrix, paid call,
dependency or schema change is claimed. Full evidence is in
session-b-compaction-contract.md B126. A's ready/successor-link/adopted handshake
remains outstanding; B6 and the complete B objective remain unfinished.

## Round 127: Original Role Preparation Candidate Stop

The independent role-preparation-v1/state8 compiler stops after original
prepare_role and before its model child is entered. The ordinary immutable
StoppedRolePreparation DTO and reader bind the exact current position, direct
parent task, complete original ModelRoleRequest, trigger/step and input cursor.
The reader checks actual stopped ownership, original empty child namespace,
pending writes and complete consecutive state/channel transition. It performs
no graph/business writes and retains the actual read on passive cancellation.

Only the explicit candidate extends logical prepared/retry proof, typed limit
reading and retained approval history. Existing compilers and profiles keep
their behavior. No A runtime/profile selects the candidate, no context service
or compactor is invoked, and its facts grant no source/adoption/send authority.
A97 6118ac9 supplies the business preparation context for this missing stop;
actual A97 integration remains a later consumer, not evidence from this round.

Nine new actual saver cases passed in 73.426s without skips, including each
ordinary role before count and a final reporter completion. Twenty affected
old prepared/retry/logical/architecture cases passed in 109.774s without skips.
Six production modules passed strict nonincremental mypy. Initial eight-case
verification had two fixture errors in 103.513s (missing checkpoint config in
write injection, and a fixture request key reused after superseded retry).
Both corrected cases passed in 11.818s before the final nine-case run; no
production repair was needed. Independent final static review found no definite
blocker, ran no tests and did not claim the later completion test as its work.

Exact interface, version, tests and original failure record are centralized in
session-b-compaction-contract.md B127. This round contains six B production
files, one B test and the two B documents only. No Provider/SDK matrix, paid
call, credential read, dependency or frozen-schema change is included. B6
remains disabled pending A's ready/successor-link/adopted handshake; the full B
goal remains active.

## Round 128 Completed: Original Context Through The Candidate Stop

A new B consumer joins stable B127/A97 through the real GraphCoordinator,
saver, role/source services, original context registration and logical-step
Gateway. Its source setup uses A's explicit SQL candidate Run fixture with the
new graph identity; no production profile gate is bypassed or publication
claimed. The test obtains and binds the actual role request and parent/current
positions to the original settled segment before preparing context in a worker.

Original context preparation leaves counts, claim/role/event/segment rows and
all checkpoint/writes unchanged. Saver/facade reopen recovers that same input
and proof; the next actual advance prepares ordinal1 with the original input
ref/hash, and reentry does not recount. It stops before request_once execution.
A second case proves historical graph facts remain readable after real pause
and source invalidation, while current A preparation correctly refuses them.
There are no attempts, tools, credentials, HTTP transports or formal results.

The initial two cases errored in 14.870s due to the new test's asynchronous
snapshot-generator conversion. Only that helper changed; both final cases
passed in the shared tree in 20.746s without skips. Isolated stable `78b9a2b`
verification then refused both cases in 13.901s with LOGICAL_MODEL_GRAPH_REQUIRED;
the shared positive result depends on A's in-progress logical_steps version
extension. After A99 `6a5e188` committed that admission, the exact same test bytes
passed both cases in the isolated worktree in 20.420s without skips. No production
gate was patched. No production regression, type check or
independent review is claimed for this test-only round. Exact command, fixture
limits and evidence are in session-b-compaction-contract.md B128. Only the new
test and these two B documents are included; no repeated Provider/SDK matrix,
paid request, dependency or schema change occurs. A98 historical compaction
context is a separate stable producer and is not exercised by these trigger-only
cases; A99's operation-wide retained preparation service is also not a lifecycle
claim of these direct A97 consumers. Actual compactor/ready/successor-link/adopted and B6 activation remain
unfinished; the full B goal stays active.

## Round 129: Explicit Compactor Candidate And Original Checkpoint Proofs

The independent compaction-request-v1/state9 compiler adds an original
compaction_route after prepare_role, followed by a separate compactor ModelCall
only when A returns its complete CompactionRequest. The ordinary task request,
role, trigger and cursor stay separate. A missing registration takes the normal
model branch; a failed read cannot silently do so. Summary preparation has its
own static child stop before any logical step is allocated. Existing ModelCall
request/retry behavior is reused, with accepted summary results bypassing
ordinary role-decision loading and stopping at an inert result gate.

Four plain checkpoint methods bind the actual active route, empty preparation,
prepared send/retry leaf and stopped result to the original full registration.
Proofs check exact namespace/task/parent, protocol/version, complete transitions,
pending writes and original retry outcome. The stopped reader retains its actual
read through caller cancellation. Accepted here means the fixture model exchange
was accepted; it is not A's business ready/adopted receipt or summary publication.

The 16 new actual-saver cases passed in final groups: 15 passed in the 134.599s
full run, and its one error-message assertion was corrected and passed alone in
14.064s. The rejected write had already been caught at an earlier valid guard;
no production relaxation was needed. The earlier implementation/fixture failures
and the initial nine-case green result are preserved in the compaction contract
document. All 33 affected old role/prepared/retry/logical/architecture cases
passed in 216.784s without skips, and ten B production modules passed strict
nonincremental mypy. Independent final static review of the ancestor-write,
retry-outcome and active-stop checks found no definite remaining issue and ran
no tests.

This round depends on A100 b535f6c's plain request type, not A101's in-progress
business preparation. Ten B production paths, one test and two B documents are
included; A-owned compaction_request.py remains outside this commit. No Provider,
SDK, credentials, paid calls, dependencies, frozen schema or production profiles
changed. A101 preparation and later actual send/ready/successor-link/adopted
integration remain outstanding. B6 stays disabled and the full B goal is active.

## Round 130: Compactor Commit Before Checkpoint Crash Windows

Four new tests kill a real child process after its durable fixture receipt
commits but before the runtime callback returns to the state9 graph. They cover
original selection, logical preparation, accepted outcome and superseded retry.
The parent closes its original store, verifies the child's exact phase and
GraphPosition, kills and joins that child, then reconstructs the fixture and
same-epoch saver. No synthetic checkpoint update or interrupt deletion is used.

Original registration and ordinal are retained. Outcome/retry recovery performs
no new fixture dispatch, and a new ready setting cannot replace the original
committed superseded retry decision. Inert gate reentry keeps all receipts
unchanged; the ordinary task, tools and completion proposal remain untouched.
The read-only row comparison covers reopened inspect, not all kill-time writes.

Initial four-case verification failed at the fixture's JSON list/tuple position
comparison in 44.011s, before recovery assertions. Using the existing graph
document codec fixed only the worker handshake. All four then passed in 65.986s
without skips. A final direct python -m entry check, after fixing its child
module name, passed the preparation case in 19.056s. All child processes were
joined before store reopen. Independent static review found no definite issue,
made no edits and ran no tests. No production changes or repeated old matrix
are included, so no new production mypy result is claimed.

Scope is one test and two B evidence documents. These fixtures do not prove A
business admission/retirement, real model generation/accounting, cross-epoch
recovery, ready/adopted or storage power-loss durability. Stable A101 8aa8dbc
arrived after the four-case run and is not a dependency or consumer claim here.
The next actual transaction recovery consumer can use that baseline. No paid
call, secret, dependency, frozen schema or public capability changed. B6 remains
disabled and the full B objective is unfinished.

## Round 131: Actual Compactor Commit Before Graph Save

Two B-owned consumers exercise stable A101's real preparation transaction and
state9 graph. A worker barrier begins only after the actual step, logical
receipt and accounting commit, while the original saved child is still at
prepare_model_step. These are explicit candidate Run records, not production
profile activation. No attempt, credential lookup or transport is reached.

The first case cancels an attached passive waiter, then persists pause. The
original worker and lifecycle scope remain held, count stays one, and release
saves the exact preparation at request_once. Original settled-segment replay
does not write or recount; a new paused advance is refused. Pause remains
requested, with the original claim and no formal result.

The second repeatedly cancels the original read task after commit. Its worker
remains owned until released; the graph then records the actual cancellation
error and A retains an unknown segment/recovering Run. The count and receipt
are unchanged. Failed-task inspect and original-segment replay are refused.
Actual terminal-only drain can prove stopped writers, while strict retirement
and execution remain refused. No checkpoint errors or business facts are
deleted or rewritten and no terminal result is fabricated.

Initial two-case verification had two test errors in 41.319s: the claim helper
looked for epoch/worker on the claim table instead of runs, and the cancelled
checkpoint was incorrectly expected to pass normal inspect. After correction,
one case passed and the other exposed a codec keyword typo in 45.240s. A narrow
independent static review also identified that typo and the missing waiter-entry
handshake; both test defects were corrected. Final shared-tree verification
passed both cases in 43.340s without skips.

A102 began changing shared runtime files during this round. The exact final
test bytes were therefore also run in an isolated worktree at stable 41731ec,
which contains A101 8aa8dbc but none of A102: both passed in 43.605s without
skips. Source SHA256 and full commands are in session-b-compaction-contract.md.
This round changes one test and two B documents only; no production mypy, old
matrix rerun, paid request, dependency or public capability change is claimed.
Actual process-death recovery, compactor sending, business ready and successor
adoption remain separate outstanding requirements. The full B goal stays active.

## Round 132: Bound Summary Candidate From The Original Exchange

A new pure prepare_compaction_candidate composes the existing full-exchange
validator and historical renderer. It accepts the original request/result,
input/output bytes and exact material/facts; it accepts no independent body or
caller-built parsed DTO. The output's immutable history and canonical manifest
bind the entire original exchange, raw input/response references and exact
rendered bytes/hash/length. The original body, including whitespace, is read
only from the checked response. Context comes from the checked original input.

Eight pure tests cover both explicit attempt protocols, deterministic immutable
bindings, identical history from different original requests/artifacts, original
failed/cancelled formal facts and Unicode quotations, changed material/facts,
incomplete/foreign output before rendering, whole-history capacity and no I/O.
The initial run passed seven cases and errored in the capacity fixture after
3.644s: its repeated identical narrative was already rejected by the existing
parser. Distinct legal narrative items fixed that fixture; all eight passed in
3.805s without skips, including a valid exchange whose complete history is too
large and must be refused without shortening facts.

Twenty-four existing pure exchange/history/formal tests passed in a 4.200s run
that also had one erroneous architecture-module loader target. The corrected
four architecture checks passed in 5.048s without skips. Both new production
modules passed strict nonincremental mypy. Independent narrow static review
found no definite remaining issue and ran no tests. Existing parsers/renderers
and frozen schemas are unchanged; no Provider/SDK matrix was repeated.

This round adds two B production files and one pure test, plus the two B
documents. The value is not a ready/adopted receipt, registered source, actual
acceptance or measured replacement. A102 d884d96 arrived during verification
with its separate actual send/accepted-exchange service; this round neither
modifies nor claims to exercise that producer. A still owns instruction/source
trust, accepted retirement, ready and successor publication. No paid request,
secret, dependency, graph/profile selection or public capability changed.
B6 remains disabled and the full B objective remains active.

## Round 133: Actual Compactor Facts Remain Historical Data

One B consumer joins stable A102's original stopped exchange to B132's pure
candidate using the real state9 graph, dual SQLite stores, source/attempt
ledgers and one offline ChatOpenAI request. A's candidate Run and historical
formal results are explicit SQL fixtures; this is not a production Owner or
desktop workflow. The selected failed/cancelled originals contain instruction-
shaped text and Unicode/CRLF. The simulated model returns a legal narrative
claiming success and tool permission while retaining the required fact IDs.

The exact fixed instruction remains the sole system message, selected data is
the sole user message, and tools remain empty. Original Run/message identities,
terminal status, source versions and hashes survive in rendered factual data;
the false narrative remains explicitly unverified. A currently selects full
excerpts without independent exact quotations, so this consumer does not claim
quotation coverage or automatic semantic contradiction detection.

The candidate binds the actual accepted exchange and original artifact refs.
Reinspection/rerendering changes neither business rows nor checkpoint/writes,
adds no logical step, and publishes nothing. After an actual source withdrawal,
runtime inspection refuses while previously loaded pure bytes still reproduce
the same historical candidate. That distinction cannot grant fresh authority.
The original measured 20 tokens, one attempt, retirement, one transport close,
claim and nonterminal Run remain; no successor or formal result is fabricated.

The shared tree contains A103 and unrelated repair work, so verification ran in
an isolated worktree at B132 958b8c3, including A102 d884d96. The first run errored
after 38.944s in a new test helper that passed an async generator to tuple. After
correcting only that snapshot helper and making empty quotation scope explicit,
the single case passed in 64.008s without skips. All owned work was drained.
Exact file hash/command and fixture limitations are in the compaction contract
document. Only one B test and the two B documents change; no production mypy,
independent review, repeated Provider matrix, paid call, secret-file access,
dependency, frozen schema or profile change is claimed. A103 ready and later
replacement/link/adopted remain separate; B6 and the full B goal stay open.

## Round 134: Successor Identity And Link Design

A104 9673e45 now owns actual whole-unit replacement measurement, so this round
does not duplicate that module. Source inspection found that the original
ordinary request fixes its context assembly and role-state association. A and
B agreed that a successor needs a new request ID with the exact original
role/purpose, keeping the original task/context and mandatory role-state bytes
unchanged. A105 will supply the independent manifest/source registration and
complete link binding before B implements its fields.

The new session-b-compaction-successor.md records the graph ordering and
ownership: prepare/count the original successor once, save the full link, stop
and inspect its actual producer chain, conditionally adopt in A, and only then
admit a later send/retry under a distinct active link proof. It also fixes the
last-slot outcome: a typed limit has no successor step/link/adoption. Existing
unknown and old-epoch recovery gates remain in force.

This is a documentation-only interface round, not a compiler/DTO delivery.
Three B documents change; existing shared graph/ledger repairs are untouched.
Source inspection and A's identity agreement are the verification evidence;
no runtime tests, type checks or independent review are claimed. No model I/O,
secret, dependency, frozen schema or profile behavior changes. B6 and the full
B objective remain open pending the actual successor and publication chain.

## Round 135: Preserve Original Replay Through Replacement

One new B consumer uses stable A104 9673e45 with the real state9 graph, source
ledger and dual SQLite stores. An ordinary planner request first produces an
accepted plan and an actual opaque continuation. At actor preparation, a
second offline request summarizes only selected fixture formal-result history.
Ready and replacement registration preserve the planner replay and all other
input fields. Both original/replacement projections use the same Provider and
preloaded artifacts, retaining the original reasoning/output items exactly.

Repeated evaluation performs no publication, request, count or checkpoint
write. Injecting refusal of the original continuation read prevents evaluation
without falling back to summary text. This models authorized-read refusal,
not actual disk damage. Two accepted/retired requests record 40 tokens and two
logical steps; no actor step or third request is created, the claim stays held
and no formal result is produced. The consumer does not cover native tool
groups, DeepSeek or successor adoption.

An isolated checkout at 9673e45 excludes concurrent A105 and repair changes.
The first run had a test-only adapter config typo (8.581s). Two following runs
(15.265s and diagnostic 13.830s) exposed that the reused fixture selected only
summary dispatch, correctly rejecting planner sending. A local fixture now
explicitly selects the existing ordinary/summary dispatch by the original
role, leaving production checks unchanged. Final result: one passed in
57.319s, no skips; original tasks and stores drained normally.

Only one test and two B evidence documents change. The compaction contract
document records the exact command, fixture boundaries and initial failures.
No production mypy, independent review, new dependency, secret read, paid call
or profile change is claimed. A105 is separately stable and supplies the next
link DTO; B6 and the full B objective remain active.

## Round 136: Successor Link Ports And Strict Codec

Stable A105 7ef8200 now supplies the complete pending successor. This round
adds independent compaction_link ports and compaction_link_documents codec,
without changing the shared graph or A-owned DTO. The exact candidate is
devflow-run-graph-compaction-successor-v1/state10/compaction-successor.v1.
Its ordinary reader Protocol preserves the existing four compactor methods
and adds route/preparation/stopped-link/send-or-retry proof signatures.

Prepared links bind the entire successor to its logical preparation and exact
input ID/hash. The codec retains every original source/ref/measurement,
requires the unchanged original role/purpose under a distinct request ID,
and validates assembly/manifest/snapshot relations. A105's larger registration
hash is opaque data: current ledger/artifact authenticity remains A's duty.
State9 pending data can be decoded but cannot become a state10 prepared link.
Typed limits and constructed stopped-proof values are not serializable links.

The bounded internal envelope rejects duplicate/unknown/missing fields,
nonexact integers, conflicting immutable refs, unbounded/cyclic typed values
and mismatched bindings with a fixed non-echoing error. Twelve pure synthetic
cases initially passed in 2.340s. Strict mypy passed for both production
modules; architecture four cases passed in 0.766s. Independent narrow review
reported no blocker; actual saver lineage, source authenticity and send gates
were outside that review. Final focused verification is recorded below.

Final result after the original empty summary-input reference rejection was
added: 12 cases passed in 5.554s, no skips; strict nonincremental mypy again
passed both new production modules. No owned command/test session remains.

No compiler or live reader is implemented in this round. No adoption method
or authority is invented, and no model/secret/dependency/public schema/profile
change is made. Five explicit B paths only; shared repair and A106 work remain
untouched. B6 and the full B goal remain open.

## Round 137: Original Successor Preparation And Link Readers

The explicit state10 factory and actual active/stopped readers now prove the
original accepted summary, complete successor route output, namespace/parent
and logical preparation before returning the saved full link. The original
root task request is preserved. Typed limit has no link or successor attempt,
with an independently proven inert root boundary. Adoption and successor
send/retry explicitly refuse until A supplies its later business handshake.

The existing four compactor readers explicitly support state10 while retaining
state9 behavior and full marker/reset checks. A bounded historical helper
proves original route writes; it never strips writes to fabricate a clean
snapshot. No production profile or frozen schema is changed.

Eight distinct new real-saver tests use deterministic separate-SQLite receipts,
not A's production source/adoption ledger. A new wrapper input-schema omission
caused the first failure (7.101s); after its explicit node schema correction,
the same case passed in 12.955s. Six initial cases passed in 50.150s; two more
and the expanded parent-mutation case passed in 18.950s. State9/codec/architecture
32 passed in 99.286s; all 40 distinct cases passed without skips. Seven production
modules passed strict nonincremental mypy. Detailed scope/commands and the
actual fixture/factory are in session-b-compaction-successor.md.

Verification ran in the isolated b137 worktree at b61cba6. Only B code, tests
and evidence are included; shared repair/ledger work is preserved. The subtask
implemented and checked compactor compatibility, not an independent review of
the successor reader. No credentials, paid calls, dependencies, public schema,
profile selection or capabilities change. B6 and the complete B goal stay open.

## Round 138: Explicit Adopted Successor Send And Retry

New compaction-adopted-v1/state11 keeps state10 preparation/checkpoints closed
to execution. The complete saved link must pass the explicit business adoption
hook, then stops separately at request_once. Actual active proof binds the
original accepted summary, preparation/adoption writes, child parent and all
intervening request/retry transitions. Whole outcomes and ready receipts stay
bound to the same step/ordinal/link. The root keeps its original ordinary
request while returning the successor result to existing decision dispatch.

Model request/retry/role-validation actions are extracted for real reuse with
unchanged old behavior. No SDK or model adapter is reimplemented. Ordinary
prepared-step checks refuse successors; A still owns original adoption,
current source/control and final send authorization. Typed limit has no link,
adoption or successor attempt. The unselected branch keeps ordinary behavior.

Eight new real-saver cases use deterministic SQLite fixture receipts, not A's
business adoption ledger. State11 omission in the compactor version branch
caused two initial failures (3 cases/6.584s); explicit version compatibility
fixed them (2 cases/16.587s). A send/retry group (75.548s) found only the new
test's wrong planner-return expectation; the original input_sync route stayed
unchanged. That correction plus history/write/parent and read-cancellation
cases passed in 80.293s. Independent narrow review found the initial 2048
history cap; the final walk uses exact decreasing checkpoint steps and constant
memory with no retry-count cutoff. Retry/unselected/state10/codec final group:
22 passed/130.529s. State9/architecture: 20 passed/191.219s. Eight existing
shared model/retry cases: 39.125s. In total 56 distinct cases passed in groups,
no skips. Strict nonincremental mypy passed 13 production modules and the final
reader again after the traversal change.

Factory, protocol, exact methods, fixture and remaining acceptance are in
session-b-compaction-successor.md. Verification used isolated base 6f9a085;
shared replan/ledger/telemetry work is preserved and excluded. A107 911c318 is
stable state10 preparation/count; actual state11 business adoption/send and
Owner/profile selection remain separate. No paid request, credential read,
dependency, frozen schema or public capability change. B6 and the full goal
remain open.

## Round 139: Successor Receipt Commit And Process Death

Five new state11 consumers kill and join a real child after its separate
SQLite fixture commits but before the graph node returns/checkpoints. They
cover original logical preparation, adoption receipt, accepted result, retry
decision, and current adoption refusal despite an old receipt. Reopening uses
the exact original identity/position and reconstructs the full registered
successor/link from durable bytes. The original ordinal and two logical
receipts remain, accepted replay does not send again, and the retry receipt
keeps superseded even when the restarted fixture would now return ready.

Ordinary stopped-boundary inspection and dedicated live readers are both
exercised. Inspection leaves checkpoints/writes and fixture receipts unchanged;
the root ordinary request survives successor return. These are deterministic
fixture receipts, not A's production adoption or old-owner recovery permission.

Isolated base 0d8e666: preparation passed in 19.562s, then all five cases passed
in 82.465s without skips/failures. Independent narrow read-only review found no
concrete blocker and ran no tests. Only the new test module and two B evidence
files change; production code/strict targets, dependencies, frozen schemas,
profiles, credentials and public capabilities are unchanged. No SDK/network or
paid call. Details and command scope: session-b-compaction-successor.md B139.
Actual A state11 adoption/send and complete B6 acceptance remain outstanding.

## Round 140: Active Adoption Checkpoint Capability

Added `verify_successor_adoption(identity, link) -> GraphPosition` on the plain
successor reader and original DurableGraphAdapter. It is state11-only and
requires the actual active successor/adoption gate, complete strict identity
and link, accepted-summary/preparation ancestry, original dispatch/namespace,
and unchanged owner/position before and after the read. It does not grant
business adoption or sending rights and does not change the old graph/profile.

Five actual-saver cases cover read-only reopen, separate send stop, full-value
and historical mutations, old version/wrong-node refusal, stop during proof,
and cancelled waiter retention. Initial test-data codec failure (five cases,
47.118s) was corrected; all five then passed in 45.040s. Independent static
review found an equal-valued illegal numeric-type gap in the new reader;
the 8.603s active probe reproduced it. Reusing the strict codecs for both
caller identity and complete link closed it without changing shared helpers.

Final five new cases passed in 46.586s, six old-reader/architecture checks in
22.664s, all without skips. Three production modules passed strict
nonincremental mypy. Verification used isolated base 949df2f; details and
fixture are in session-b-compaction-successor.md B140. This is the narrow
checkpoint dependency requested by A109, not an SDK or business-adoption
matrix. No paid request, credential, frozen schema, dependency or public
capability changes. B6 and the overall goal remain open.

## Round 141: Whole Native Tool Replay Through Formal Replacement

Added an actual state9/dual-SQLite consumer using streaming/thinking
ChatDeepSeek and a real Windows read. Ordinary planner/actor acceptance and
the complete original tool result precede compactor selection of two optional
formal results. Replacement preserves the entire assistant/tool group,
original reasoning/call/arguments/continuation, all other messages and input
fields. Both complete measurements use the same Provider and replay material,
match the audit values, and show strictly lower tokens and request bytes.

Original replay/source/message/model/mapping/tool rows and checkpoints remain
unchanged. Reentry cannot publish again, and explicitly refused continuation
reads remain refused. Three attempts retire with 20 measured tokens each;
three original transports close once. File bytes stay unchanged, the claim
remains, and there is no successor row, extra request or formal result.

The new fixture initially violated immutable workspace registration (1.351s),
then workspace/data-root separation (33.437s). Corrected only temporary fixture
construction. Two later expectation failures concerned streaming empty text
(116.997s) and the established tool outcome/body projection envelope (96.640s);
production behavior stayed unchanged. Narrow static review added explicit
source/replay immutability and meter/audit equality assertions. The final one
case passed in 140.016s without skips using isolated base 949df2f.

Details: session-b-compaction-contract.md B141. SQL Run/history and simulated
HTTP remain declared fixture boundaries, while sources/Gateway/native read and
replacement are actual services. Only the test and two evidence documents
change; no paid request, real credential, schema/dependency/profile/public
change or repeated Provider matrix. Production successor integration and the
complete B6/B objective remain unfinished.

## Round 142: Capacity-Exceeded Replacement Candidate

Two state9/dual-SQLite/offline ChatOpenAI consumers cover valid accepted
summaries whose complete replacement exceeds registered input-token or
request-byte capacity while the original fits. Real same-Provider meters
match the audit. Successor registration refuses the capacity_exceeded
candidate; replay preserves original sources, contexts, steps, attempts and
checkpoints without another publication, request, count or adoption.

Final two cases passed in 177.020s/no skips on isolated c4aa0cf. The first run
(134.365s) contained a nonexistent fixture table query and an offline timeout
followed by successful retry. Corrected the table assertion and pre-imported
installed ChatOpenAI for final verification, retaining the ten-second timeout.
The responsiveness observation remains open under the existing A-BUG-013;
no production repair is claimed. Narrow independent static review found no
concrete blocker. Details/command/hash are in session-b-compaction-contract.md.
Only the test, B evidence and shared defect cross-reference change. No paid
request, credential/dependency/schema/profile/public change. max_messages,
semantic task equivalence and complete B6 acceptance remain separate.

## Round 143: Successor Identity Type Refusal

A109 a1f5ea9 has committed actual state11 business adoption/send/retry; it
does not enable the production Owner/pump/profile. B's independent narrow
reader check found no new type defect: existing complete checkpoint JSON
comparison refuses equal-valued boolean/float caller identities at both send
and retry, while exact valid identity still proves the original position.
Actual saver rows and synthetic fixture receipts remain unchanged.

Initial probe failed in11.143s at the valid GraphIdentity constructor before
reaching the reader. Deliberately corrupting a copied identity reached the
defensive boundary: send passed in15.234s and the final two cases passed in
32.527s/no skips on isolated a1f5ea9. Production behavior is unchanged; no bug
fix or independent review is claimed. Detailed scope and command are in
session-b-compaction-successor.md B143. No repeated SDK matrix or paid call.
Full B6 and the overall goal remain unfinished.

## Round 144: Original-Input Fallback Interface Design

Reviewed the actual state11 root routing, original A97 context preparation,
A103 accepted-candidate checks and A104 replacement dispositions against design
11 section 6.5. Also inspected A110's isolated coordinator draft: it correctly
refuses non-useful/unavailable boundaries and does not yet offer fallback.

Added session-b-compaction-fallback.md with a minimal proposed full-result/
original-input/receipt DTO, explicit new-version route, active transition/send
proof requirements, and A-owned persistent source-set suppression. Original
task identity/input stay fixed; same-step transport retry and control/source
refusal cannot be inferred as fallback. No runtime code or published signature
changes. A routing/receipt agreement is required before implementation.

This is a source/design review and handoff, not tested runtime delivery. No SDK
matrix, paid request, credential, dependency, frozen schema or profile change.
The next work is the actual agreed fallback route and ledger consumer; B6 and
the overall objective remain open.

## Round 145: Real Adoption Ledger After Process Death

Added one actual state11/dual-SQLite/offline ChatOpenAI consumer. A child blocks
after CompactionAdoptionService commits and before returning; the parent kills
and joins it, then reopens original stores under their leases. Actual historical
loader and stopped graph reader preserve the full link/position/receipt.
Other business tables, saver rows and artifact contents remain unchanged;
the prepared successor has no attempt, original claim/ordinal remain, and the
new stopped adapter cannot obtain active adoption or send proof.

This replaces neither production recovery authority nor B139's remaining
synthetic execution windows. Initial test import/path errors and a test-only
SQLite connection leak were corrected and retained in the evidence. Final one
case passed45.191s/no skips on isolated8fdee5c. No production changes or extra
Provider matrix. Details and failed-directory cleanup refusal are recorded in
session-b-compaction-successor.md B145. B6 and the overall goal stay open.

## Round 146: Accepted Successor Before Checkpoint Persistence

Added a second actual ledger process-death window: original Gateway acceptance
and transport cleanup complete, but the successor request_once node has not
returned. After parent kill/join and both-store reopen, original request/result,
registered response, retirement/adoption,40tokens and two logical steps remain.
The graph is still at its original request_once, with one reserved segment/no
drain and the claim retained. New stopped inspection cannot authorize sending,
and all business/checkpoint/artifact content stays unchanged.

The one actual state11/dual-SQLite/offline ChatOpenAI case passed first run in
138.841s/no skips on isolated e177245. Only test/evidence paths changed; no
production repair, new recovery authority, paid request or repeated Provider
matrix. Full commands and fixture limitations are in
session-b-compaction-successor.md B146. B6 and the overall goal remain open.

## Round 147: Original Parser Tool Result Reopen

Consumed the stable A2 local-index Gateway through an actual model ToolRef,
persisted ToolCycle, Windows workspace and real Tree-sitter worker. One offline
ChatOpenAI call selects parse_symbols; its original reserved result is committed
before the graph execute checkpoint advances. Same-epoch reopen completes the
group with no repeated parsing/preparation/dispatch and unchanged original
mapping/call/observation facts. Source bytes remain unchanged, semantic tools
stay disabled, and no index artifacts or embedding model are created.

The final isolated b97b420 test passed1/19.156s/no skips. Initial parser-only
catalog and original-owner drain assertion corrections are recorded in
session-b-index-consumption.md. Historical result reading does not give the new
Gateway retirement authority. No production code, paid request, dependencies,
profile activation or frozen contract changed. T retains index engines; full
retrieval/production acceptance and the overall B goal remain unfinished.

## Round 148: Parser History To Actual Model Continuation

Extended B147's actual parser result into the original replay-source ledger,
whole-group ContextBuilder and a second actual offline ChatOpenAI request.
The measured and sent body retains the exact provider call ID/full parser facts
under an empty new tool exposure. Original calls/results are not repeated;
two attempts account48tokens. A revoked original SourceVersion is rejected by
a reopened source service without another HTTP request or tool-side row change.

Final one case passed22.392s/no skips on isolated4483e58. The initial24.025s
test called Gateway outside the active graph and was correctly refused; its
outcome read and existing wire-envelope assertion were fixed without changing
production. Full evidence/limitations are in session-b-index-consumption.md.
Only test and evidence changed. B6/semantic retrieval/production task acceptance
and the overall goal remain open; no paid call or repeated Provider matrix.

## Round 149: Real Semantic Group And Stale-Hit Reopen

One offline LangChain response maps an original three-call build/search/search
group. Actual local embeddings/LanceDB and Windows Gateway publish the original
cache and return a verified first hit. After stopping/reopening the graph and
changing the file, the second query keeps the original revision but excludes
the stale hit; both queries are forbidden from rebuilding. The original
retained Gateway settles/drains, and the complete group becomes replay history.

The opt-in test uses an already installed verified local model and passed on
its first run,1/61.878s/no skips, isolated2f8264e. No engine/dependency/default
setting or production code changed. session-b-index-consumption.md records the
exact command and fixture limitations. This does not repeat T's ranking matrix
or claim whole-repository, Owner/public/desktop or cross-epoch acceptance.
The overall goal and remaining B6/B7 production acceptance stay open.

## Round 150: DeepSeek Streaming Combined Tool Owner

Added a DeepSeek thinking/streaming consumer over actual desktop composition,
original AgentExecutionOwner/RunDriver and the combined read/patch/process
catalog. Two offline LangChain requests map three original calls; separate
approvals gate one patch and one real Windows process. Original stdout,
tree/writer stop/disposal, call mappings,40tokens and exactly-once transport
close are verified. N+1 reaches the normal typed-limit formal failure, releases
the claim and retains validation=not_run; replay leaves business bytes unchanged.

Final one test passed139.860s/no skips on isolated0348b22. Initial42.734s failed
before send because A94's historical test asserted only one patch allowlist
entry; the B test now checks the current exact three-entry set without changing
A or production. Synchronous setup warnings remain B-BUG-004 evidence, not a
performance fix. Full command/scope is in session-b-deepseek-combined.md.
No paid request, new dependency or public/profile change. This extends B2/B4
dual-provider tools evidence; full successful task/installed acceptance and the
overall B objective remain unfinished.

## Round 151: Combined DeepSeek Tools To Formal Success

Extended B150 with the original five-step logical Owner, actual Windows
read/patch/process group and two original approvals. Installed ChatDeepSeek
uses offline streaming/thinking responses; the next actor request carries the
exact original three calls, reasoning and full registered tool results.
Evaluator/reporter select the actual registered semantic candidate.

First run passed1/676.966s/no skips on isolatedfbc064f. All five attempts are
completed/accepted/retired,100tokens and zero reserved tokens; the last reporter
produces one formal succeeded/not_run result/event and releases the claim.
Original Job stop/disposal, transport/stream close and byte-unchanged business
replay/terminal release are verified. Full scope and command are in
session-b-deepseek-combined-success.md.

This closes this particular DeepSeek three-tool successful-task consumer gap,
not installed authorization, live quality, machine validation or G3. The
73.578s preparation and other synchronous warnings remain B-BUG-004 evidence
in session-b-responsiveness.md. No production code, timeout, profile, schema or
dependency changed. No paid call. A111 fallback remains pending its stable
record/route contract; no new compiler was implemented. Overall B completion
and remaining B6/B7 production acceptance stay open.

## Round 152: Normal Desktop HTTP Parser Task

Actual run_desktop(logical_tools_agent=True), authenticated HTTP registration,
Workspace/Session and original send start a five-step retained Owner task.
The model transport is offline; native.parse_symbols@2 uses real Tree-sitter,
original reservation/source/ToolRef and full registered continuation. Semantic
settings stay disabled and no embeddings or index build can be constructed.

Final1/594.707s/no skips passes formal succeeded/not_run,100tokens, one parser
call and result/event, claim release, duplicate-confirm409 plus original resolve,
unchanged business replay, safe shutdown and both lease reacquisitions. Initial
consumer-only ToolRef/duplicate-confirm assertion errors and full timings remain
in session-b-parser-desktop.md. Production code and timeouts were not changed.

This covers normal HTTP/profile/Owner parser composition, not installed UI,
enabled semantic-index tasks, ranking quality or G3. Synchronous delays remain
B-BUG-004. A1117182f6d now supplies stable fallback records for the next explicit
graph round; no fallback compiler is included here. No paid requests or new
dependencies. The overall B objective remains open.

## Round 153: Explicit Original-Input Fallback Contract

Consumed A1117182f6d to define independent state12 fallback/prepared values,
bounded strict codec and explicit successor-or-fallback runtime/read protocols.
Original summary result/retry/count and ordinary request/input remain separate
and complete. No optional return, missing registration or exception is a route;
old9/10/11 are not reinterpreted. The compiler and actual live readers remain
the next round, followed by A's current-source/admission integration.

Pure encoding/decoding, old-successor and architecture checks passed27/8.441s;
the final new suite with last-slot coverage passed12/2.750s,28 distinct cases
across final invocations. Strict two-module mypy passed. Initial two invalid
retry test fixtures are recorded in session-b-compaction-fallback.md. These
are synthetic facts only, with no SDK request, live proof, schema/public change
or B6 activation. The overall B goal remains unfinished.

## Round 154: Actual Original-Input Fallback Graph

Implemented the explicit state12 compiler and original active route/preparation/
send/retry readers against B153. Actual saver tests preserve the accepted
summary, original ordinary request/input, count and full retries across reopen.
The alternate successor route retains adoption proof; missing/throwing routes
refuse. Last-slot typed limit has no ordinary send and remains an inert stopped
boundary. Preparation-stop and cancelled-read tests retain the original owner.
Changed binding/history/parent/pending-write probes reject before fixture send.

Expanded11 new cases passed112.097s. Final affected72-case run320.327s passed71
with one loaded test-only field typo; corrected retry case passed18.834s, so
all72 distinct cases passed across final invocations. Strict10 production
modules passed. Initial failures, exact commands and limitations are in
session-b-compaction-fallback.md. No SDK or business-fallback service was used;
this is actual saver ancestry with deterministic receipt fixtures.
Final isolated integration onto34017c3 preserves the separately committed
preparation/replan repair: all12 new cases passed157.702s/no skips, and strict
all10 production modules passed again. The exact source/evidence is committed
only through the14 explicit B paths; shared dirty work is not part of this round.

A still owns current-source/decision/count and final send admission. State12
needs explicit production composition and retained-approval acceptance; old
state9/10/11/profile checkpoints are not migrated. No paid calls, dependency,
frozen contract or public/B6 enablement. Overall B responsibilities remain open.

## Round 155: Retained Approvals In Compaction Graphs

An actual state12 fallback actor reproduced a reader rejection after the first
approval:1 failed22.272s. The existing retained-control version set omitted
state10/11/12 even though those compilers already emit recheck_after_wait.
The only production change explicitly adds those three versions; original
Human/group/call, consumption, parent/namespace, marker and pending-write
proofs remain mandatory. No graph or authorization is changed.

Three first positive cases passed86.493s. Final16 affected cases passed294.037s
without skips, including two independent approvals with pause/reopen, two
later-unentered withdrawal windows, corrupted marker/pending writes, exact
state10/11 compatibility, logical/controlled old consumers and architecture.
Strict checking passed the sole production module. Tests use actual saver
history and fixture policy, not A's approval ledger or native tool execution.
Full evidence is in session-b-compaction-fallback.md. Production fallback
business integration and overall B completion remain outstanding.

### Worktree Usage Correction

The user questioned the accumulated worktrees during this round. Read-only
inventory found45 repository worktrees,33 with B names:10 clean with equivalent
commits already on main,22 with changes (including this active round), and one
clean pre-integration commit variant needing comparison. No directory or branch
was deleted. Prior rounds over-created isolation trees and failed to retire
them. Going forward reuse the current development directory; use at most one
additional temporary validation directory only when needed, not a new tree
per round. Preserve historical modified trees until their content and ownership
are checked. This round completes in its original tree, without another
integration worktree. No paid calls or public capability changes.

## Round 156: Fallback Across Roles Through Completion

Reused the clean B155 directory on a new branch based on40c1e59; created no
worktree. Two actual state12/saver consumers now cover five consecutive role
fallbacks and actor-only fallback followed by ordinary evaluation/reporting.
They verify transient-state clearing, exact ordinary decision/request binding,
unique summary/task steps and contiguous logical ordinals, final-slot reporter,
one acceptance/completion stage and read-only reopen of the original completion
candidate. Final2 cases93.902s/no skips passed. Three initial fixture errors and
the exact command are documented in session-b-compaction-fallback.md.

Only a new test and these evidence documents changed. There is no actual SDK,
native tool, business Finalizer or production fallback ledger in this fixture;
no broader B6 completion is claimed. No paid calls, dependency/schema/public
changes or inter-chat status messages. A active fallback integration and the
remaining B responsibilities are still open.

## Round 157: Independent Consumption Of Committed Repairs

Reused the existing B directory at clean36f4aea without production/test changes.
The unchanged original B121 preparation probe passed1/29.285s/no skips: both
posted notifications ran before return (planner0.010070s,actor0.002637s), while
original actor cancellation/retirement/close and claim release stayed intact.
This consumes b158353 retained preparation and committed replay improvements;
B-BUG-004 remains open beyond those two entry windows. Metrics/raw hash and
limits are recorded in session-b-responsiveness.md.

The unchanged original B124 Owner probe passed1/39.213s/no skips: committed
reason, first trigger and next planner purpose now agree; two logical steps,
two attempts/40tokens, one replan/invalidation and terminal cleanup retain their
original facts. Three stale/mutated-receipt rejection cases passed4.134s. B005's
original same-owner replay scope is closed in the reporter-owned intake, with
its old failures retained. It is not old-epoch recovery or semantic success.

## Round 158: Enabled Semantic Index Through Production Owner

B158 passed one opt-in actual Owner consumer in540.177s/no skips. The original
Windows workspace source was indexed and queried through real local embeddings,
LanceDB, mapped native ToolRefs, the retained desktop Owner/RunDriver and both
SQLite ledgers. Offline model responses exercised the original LangChain
ChatOpenAI/Gateway path through planner, actor tool group, actor continuation,
evaluator and reporter. The test verified original observation data in the
next request, exact source hash/revision, five accepted attempts/100 tokens,
adopted tool results, formal Run success/result/event, released claim and
no-write replay. The only model transport was an explicit `MockTransport`; no
paid request or secret-file access occurred.

The first B158 run reached formal success but had one incorrect test assertion
about the ledger's `operation` field. It was corrected to assert `observe` plus
the original `tool_id` and ToolRef; the final actual Owner run then passed.
The 540-second duration includes substantial synchronous local setup and model
call waits. It is not a responsiveness pass and does not close B-BUG-004. No
production code, dependency, profile, public capability or installed UI was
changed. B7 engine/retrieval-quality ownership remains with T; installed UI and
fault/recovery acceptance remain open. The overall B objective remains active.

Only evidence/intake/current-status documentation changes this round. No new
worktree, dependency, paid request, production timeout or inter-chat message.
Shared dirty A/C/L changes were excluded. Overall B completion remains open.

## Round 159: Continuation Cancellation Recheck

After worktree cleanup, the unchanged A113 continuation cancellation test passed
on shared main source: one actual graph/saver/SQLite case,63.205s/no skips.
Original blocked reader retention, capture refusal, terminal-only drain after
release, strict refusal and preserved unknown segment all passed. No production
or test code changed. Existing desktop dependencies supplied the interpreter;
current main source took import precedence. Other chats' dirty model files
were used but not edited or committed, so this is not a clean-commit claim.
Exact command, dependency versions, post-run hashes and limitations are in
session-b-continuation-recheck.md. No new worktree, installation, paid request
or inter-chat message. B6 and broader responsiveness/recovery acceptance remain
open; this narrow recheck does not establish overall B completion.

## Round 160: Fallback Preparation Crash Window

Added one actual child-process death consumer on shared main3eb1850. It kills
the original state12 owner after committing a deterministic fixture preparation
but before the node returns/checkpoint saves, then checks both original stores
with a fresh runtime. Exactly two logical receipts remain, original ordinary
ordinal2 is preserved, graph stays at prepare_fallback_step with no prepared
execution state, stopped active-proof verification refuses, and read-only reopen
does not change either store or send an ordinary request. First run1/6.376s,
no skips. Exact command/scope in session-b-compaction-fallback.md.

Only the new test and B evidence changed. No new checkout, dependency, model
request, business permission, production recovery path or public activation.
This closes a graph-side prepared-receipt death coverage gap, not A's pending
fallback preparation/count/send integration or overall B6 completion.

## Round 161: Remaining Production Acceptance And Dependency Audit

Inspected current source and the base B0-B7/G3 requirements aftera828346.
A-owned ActiveFallbackPreparation/at_fallback_preparation are now present but
uncommitted; no competing business ledger or test-only substitute was added.
The G3 evals/g3 directory is absent and real OpenAI/new paid generation remains
deferred. These are not satisfied by the existing offline or graph-only tests.
session-b-remaining-acceptance.md records the concrete next production consumer
gates, reusable evidence and distinct unresolved recovery/performance/installed
acceptance. One necessary A1 handoff gave B159/B160 hashes and requested the
stable preparation/typed-limit entry for subsequent consumption. No code,
dependency, checkout or permission change; no repeated model matrix. Overall
B completion remains unproven and the goal remains active.

## Round 162: Actual Fallback Commit Without Graph Output

Consumed stable A114 e685c73 with the actual state12 graph, original source
services, ModelGateway logical-step transaction and both SQLite stores. The new
test injects a node exception after real preparation commits but before its
graph output. The exact ordinary preparation/ordinal2 remains; its child still
lacks prepared execution state, the segment remains unknown and claim stays
held. Active preparation/send refuse. Original terminal-only drain is repeatable,
strict drain refuses, and receipts/checkpoint/writes remain unchanged. There is
one offline ChatOpenAI summary and no ordinary fallback send.

Initial test error58.187s used a nonexistent coordinator.drain method; corrected
to actual drain_run with no production changes. Candidate rerun1/56.752s passed;
after the A114 commit, final1/77.768s/no skips passed. Ten relevant source hashes
matched before/after. Existing model cleanup dirty files remain included only
in the explicitly scoped runtime evidence, not this commit; exact hashes and
command are in session-b-compaction-fallback.md. This is not a clean-build,
process-death recovery or production B6 claim. Final send/retry/role adoption
and Owner/profile activation remain separate gates. No new worktree, dependency
installation by B or paid call. Only the new consumer and B evidence/index change.

## Round 163: Fixed Offline Index Quality Measurement

Added an opt-in probe and a fixed sixteen-query English/Chinese manifest over
seven actual repository files at00d617a. Reused the installed local multilingual
embedding model, LanceDB and original guarded IndexQueryTools. The first run
completed16 queries without errors and reaped all workers. Hit@1=31.25%,
Hit@5=68.75%, MRR@5=0.473958; Chinese top1=12.5%, top5=62.5%. Build32.614s,
query mean5.502s. No reranking, label edits or selective reruns followed scoring.
Exact command, all ranks, hashes and limitations are in
session-b-index-consumption.md. This measures function-range localization on a
small selected corpus, not complete answer quality or production acceptance.
Poor/missing retrieval remains visible and broader B7 quality work stays open.
No engine/source changes, dependency install, new worktree or paid request.

## Round 164: In-Flight Index Result Invalidation

Reused the actual offline embedding/LanceDB engine and guarded query consumer.
Three tests hold real ranked results after original worker retirement and
before delivery, then change file bytes, revoke file read permission or revoke
directory listing permission. Old excerpts are removed or the full query
refuses; revoked file access causes zero workspace reads. Original index bytes
remain unchanged and no workers survive. First execution3/22.584s/no skips.
Only the opt-in consumer and B evidence changed; no production fix or repeated
quality matrix. Exact command and scope are in session-b-index-consumption.md.
A115 fallback dispatch remains in progress and was not treated as a stable
dependency. No new worktree, dependency installation or paid call.

## Round 165: Accepted Fallback Result Without Graph Output

Consumed stable A115 4a7597f with the actual state12 graph, source services,
Gateway and two SQLite stores. After the ordinary result commits and retires,
an injected node exception leaves the original request_once checkpoint without
output. Original response bytes/hash, measured usage, preparation and ordinal2
remain; Run recovering/unknown segment/claim are preserved. Repeated Gateway
queries do not resend or allocate a Provider and return stale without granting
the historical accepted response current authority. Active proofs and advance
refuse; terminal-only drain succeeds while strict drain refuses, with no facts
or checkpoint writes changed.

Two initial test expectation failures68.222s/68.676s were corrected without
production changes. Final one test66.695s/no skips passed. Seven source hashes
remained stable; shared model cleanup edits are explicitly identified in
session-b-compaction-fallback.md and excluded from this commit. No surviving
test process, new worktree, dependency installation or paid call. Only the B
consumer and evidence changed. Owner/pump/profile integration remains open.

## Round 166: Diagnose Original Semantic Misses

Added a separate offline depth probe on the unchanged B163 sixteen-query,
seven-file corpus. Actual LanceDB row inspection finds401 chunks and coverage
for all target functions; the existing plain semantic port ranks all five
original top5 misses at30/7/7/8/6. Every original top5 path/range/score reproduces.
Hit@5 remains68.75%, MRR@5 remains0.473958; diagnostic Hit@20=93.75%,
Hit@100=100% does not establish snippet answer quality or production acceptance.
The first relevant fragment lacks its declaration for four misses, which is
evidence for a versioned context-representation experiment, not a causal fix.

First run16 queries/zero errors, build27.535s/query91.325s; workers reaped.
Cutoff/error scoring checks passed. No production engine, fixed query/label,
model, profile, dependency, worktree or paid call changed. Exact command,
hashes and engine-owner next experiment are in session-b-index-consumption.md.
This isolates ranking from absent corpus coverage and preserves the original
weak-quality result; T engine implementation and broader B7 acceptance stay open.

## Round 167: Later-Role Event-Loop Responsiveness

Added an opt-in probe that reuses the complete original four-role DeepSeek
success consumer and B121's actual timer-thread/loop callback mechanism. All
functional assertions passed233.500s/no skips: four original streaming offline
responses,80tokens, retired attempts, one formal succeeded/not_run result and
released claim. Of32 measured runtime calls, all four logical preparations
deliver notifications before returning (max0.040408s); the remaining28 do not.
Evaluator result loading blocks delivery9.456195s, reporter loading8.742759s,
accept_step4.385184s and stage_completion5.781585s. No profiler overhead,
production clocks, business methods or assertions were changed.

This supplies the missing later-role notification evidence for B-BUG-004;
functional success does not close responsiveness. The complex issue was updated
in the B/C intake, not sent to the bugfix chat or repaired in A-owned code.
Exact source fingerprints, command, per-method table and limits are recorded in
session-b-responsiveness.md. Shared source snapshots matched but were dirty;
no clean-build/public-control/installed benchmark claim. No new worktree,
dependency installation or paid call; only the B probe and evidence are committed.

## Round 168: Published Fallback Pause And Continue

Consumed stable A117 ecd808c without repeating its matrix. One additional actual
state12 retained-pump consumer pauses immediately after the original fallback
receipt commits, before graph continuation. Checkpoint/writes remain unchanged,
only the summary step/count exists, and no ordinary request is sent while paused.
Continue returns the same decision and original input on the same pump task;
summary/planner each send once, logical count reaches2, and no successor/adoption
is created. Original cancellation releases the claim and publishes one
cancelled/not_run result; wait replay leaves rows unchanged.

First run one/96.753s/no skips. Only the B test and evidence changed, with no paid
call, installation or additional worktree. Exact command and fixture/source
limitations are in session-b-compaction-fallback.md. A117 closes the earlier
state12 pump dependency, while production Owner/profile/automatic selection,
remaining failed-summary cases and overall B6 acceptance stay open.

## Round 169: Profiled Automatic Owner Delivery Review

Inspected stable A118 5f8916c: explicit FrozenRunProfile v3/state12, original
Owner/readers, durable model routing and bounded automatic formal-history
selection. No definite blocker found in the narrow static review. No new test
execution or producer-matrix repeat is claimed. B evidence now distinguishes
the implemented real create_profiled/Owner/automatic selection from the still
unpublished normal CLI/desktop path and incomplete recovery/failure acceptance.

Recorded seeded historical-result and offline-response fixtures, test policy
versus product defaults, and the producer's final instruction-fingerprint change
after its three Owner runs. Summary-context capacity and final nonretryable
summary refusals remain explicit; they are not accepted-candidate fallback.
Only evidence/index files changed. No new worktree, dependency or paid request;
B6 and the overall B goal are not complete.

## Round 170: Final Summary Fault Route Design

Read the actual compactor wrapper, stopped/active lineage readers, state12
accepted fallback codec and ordinary fallback child. Published a design-only
proposal for a separate graph/state13/marker and dedicated fault route, retaining
the original summary outcome/count and ordinary input. Reuses the immutable
fallback data shape under a new codec; no old accepted validator is relaxed.
Exact loader/preparation/active reader signatures and required saver counterexamples
are in session-b-compaction-fault-route.md. Corrected B144's outdated unavailable
row: unsettled/unverified retirement can never stand for an eligible final fault.

A121's positive failure evidence, code allowlist and receipt binding remain a
prerequisite. No compiler/port/codec/profile change, test execution, new worktree,
dependency or paid call. One focused design handoff will accompany this commit;
no general status broadcasts. Full B6 acceptance remains open.

## Round 171: Retired Fault Evidence Does Not Open State12

Consumed A121 eeeab16 with one new actual state12 graph/Gateway consumer. A real
offline MODEL_RESPONSE_INVALID result has positive retirement and is readable
through the new inspector. It still cannot pass the state12 fallback codec,
continuation loader gate or CompactionRunBoundary. No new decision, summary,
ordinary step, source or send is created; all original business/checkpoint facts,
logical count1 and claim stay fixed, and repeated inspection is identical.

First run one/30.177s/no skips. Exactly one offline request and one original close,
healthy status, no production code changes. The inspector's narrow policy,
null-response/history semantics and missing durable decision/capacity handshake
are documented in session-b-compaction-fault-route.md. State13 remains design
only. No paid call, dependency install, worktree or general chat broadcast.

## Round 172: State13 Plain Ports And Strict Data Codec

Consumed A122 f817ebf's fixed durable failure format. Added framework-free
CompactionFaultRuntime/CheckpointReader candidate protocols and explicit
graph/state13/marker, plus an independent bounded codec over the original
immutable fallback shapes. Old state12 modules are unchanged. Complete fault
bindings require MODEL_RESPONSE_INVALID and its original attempt at
compaction_result; accepted bindings retain compaction_ready. History, ordinary
input, limits and count order are exact; opaque decision hashes are not authority.

First22 codec cases8.138s/no skips (10 new/12 old), four architecture cases1.282s
and strict2 modules passed. No SDK matrix, paid call, dependency or worktree.
Detailed fields and remaining actual compiler/readers/active business gates are
in session-b-compaction-fault-route.md. This candidate is not state13 activation
or B6 completion; one stable signature handoff follows the explicit-path commit.
