# Agent Runtime Composition

Facade implementation complete within the assigned scope, owned by
/root/agent_runtime. No public activation or live requests. All command
sessions have completed; independent facade review found no confirmed defect.
Latest complete runtime suite:10 passed in65.532s,no skips. This includes original
assembly/input artifact reuse when model-step registration is interrupted after
context commit, reconstructed services, same-origin request reuse across guidance,
source/input refusal before any model attempt/credential/HTTP work,selected user
history and both actual SDK streaming first-planner variants. Latest production
module nonincremental strict mypy passed with both progress hooks wired.
Migration0023 moved into the complete migration chain after0022 landed.
Historical-user consumer passed (7.004s,no skips): actual selected unattached
user message appears in the first prepared bundle as optional explicit history
data with no input provenance. Selection follows original ordinal and uses the
new historical_user source kind; formal results remain their separate kind.
The reusable fixture now accepts provider_id/streaming/thinking class options;
both actual streaming-first-planner checks passed (18.717s,no skips), including
DeepSeek thinking,accepted result20 tokens and verified local retirement.
Initial three runtime tests passed (13.963s, no skips), including durable
configuration/rebuild, mandatory instruction bytes and actual graph origin.
Normal-import strict mypy of the new production module passed. Full RunGraph
integration passed (one test,59.063s,no skips) with B29b3d5c active-driver checkpoint
gate: four actual offline SDK requests, exact persisted system instructions,
four accepted attempts, one completion candidate, all segments settled. Run
remains running and keeps its claim; terminal safety is root's separate service.
Five runtime tests passed (26.895s,no skips), including actual prepared-step source
revocation and received-guidance rejection with zero requests/credential reads/
attempts. These safe refusals currently retain the graph segment conservatively
as unknown through existing GraphCoordinator policy; no recovery is fabricated.
One additional real prepare-node race test passed (5.950s): after the first
request commit, guidance cannot create a second request for the same graph origin.
The original watermarks/ID remain immutable and changed role conflicts.0023 now
enforces UNIQUE(run_id,origin), with original lookup before fresh request creation.
New actual input-application test found refresh_control serialized SQL version
rows as tuples, which canonical_bytes correctly rejects once versions are nonempty.
Changed them to JSON arrays; the same real confirmed-input test passed (20.495s).
It verifies actual planner acceptance, guidance batch checkpoint+confirmation,
reconstructed facade refreshing to input/context1, original plan invalidation,
and repeated selection without an extra context assembly or model request.

Current API: AgentRuntimeService(scheduler, store, *, sources, gateway, tools).
The facade consumes the exact ToolCycleService's RoleCandidateService, requires
its source callbacks and the generic ModelGateway to match the actual source
service, and constructs AgentLedger with the accepted-step applicability gate.

configure(identity, requirements=..., loop_policy=..., dispatches=...) fixes all four role dispatch specs and the exact
B role_instruction bytes/version/schema as registered context_instruction artifacts.
Role requests bind the actual reserved graph operation's original expected
position. Existing steps and assemblies are recovered before any new publication.
The initial/control context is explicitly refreshed before graph selection.
Construction requires RoleCandidateService(question_source_check=
sources.question_source_check), HumanWaitService(question_source_check=
roles.question_check), the actual matching ToolCallVerifier and GenericModelDispatch
source/provider callbacks. GraphCoordinator must use the same Human/Input service
instances and the Gateway checkpoint callback must target the ACTIVE driver.
Test fixture driver_factory demonstrates that trusted composition; it never
reopens a parallel active driver or uses a permissive checkpoint callback.

Migration0023 contains role settings and request identity. It is now under normal
migrations after0022; tests use the complete migration chain.

Facade wires tool_progress_check=tools.progress_check with the owner's repaired
semantic progress digests and original DB authorization checks.
Also wired tool_progress_prepare=tools.progress_prepare, the context manager that
preloads bounded immutable native result bytes outside counting UoW; exact refs/
hashes are rechecked by the DB-only callback. Full Windows loop passed again with
this final composition hook (337.927s,no skips). The final extended same-test
RunFinalizer regression passed (388.048s,no skips): after all candidate/running/
claim assertions, production finalization verifies the exact stopped driver and
latest segment/candidate, commits succeeded+one formal result+events+claim release,
and produces the trusted redacted result. run.finished validation_status remains
not_run. Exact receipt replay skips graph verification and adds no messages,
events,attempts,tool calls or artifacts. Exactly5 HTTP requests and1 tool remain.
Authorized replay is wired through sources.replay.acquire/material: whole groups
remain indivisible, original purpose group is mandatory, prior groups are optional
for deterministic cropping, and original continuation bytes feed the pure meter.
The four-role full graph passed again with actual authorized text history replay
(150.935s,no skip). Native Windows read/full RunGraph passed (283.171s,no skip):
planner/actor/read/actor/evaluator/reporter,5 actual offline SDK attempts,1 physical
read and original provider call,1 whole group,1 observation count,1 completion
candidate. The next real SDK request includes both original call ID and full
permitted lines. All graph segments settled, Run running and claim retained.
First fixture setup failed because only read_file was enabled in a three-tool
catalog; corrected all entries before Run freeze. This establishes one successful
tool round, not no-progress normalization (owner is repairing that separately).

Root's new question source hook is now wired. The facade requires the exact
tools.human.question_source_check == roles.question_check binding. prepare_question
reads roles.question_content (immutable registered bytes), gives a stable hashed
request ID and the original QuestionProposal to stage_question. The same source
hook gates publication and subsequent wait transitions transactionally.

Question upstream role codec issue is fixed by root. Facade also binds exact
roles._question_sources==sources.question_source_check. Initial nested test then
found its own stable question ID hashing incorrectly included tuple-valued nested
dataclass data. It now hashes exact primitive original identity/step/attempt/
proposal/key; no protocol serialization is weakened. The actual nested test now
passes (23.509s,no skips): source-bound registered planner question -> confirmed
interrupt -> rebuilt facade/Human/Role services -> original answer/resume receipt
-> one confirmed answer input batch. All graph segments settled, no second model.

Owned deliverables: backend/migrations/0023_agent_runtime.sql,
backend/src/devflow/runtime/agent_runtime.py, tests/runtime/test_agent_runtime.py,
tests/integration/test_agent_runtime.py and this status document. No other paths
were edited by this child. Tests use actual production source/candidate/ledger/
tool/wait/model/checkpoint services; only HTTP model content and fixture setup
are offline. Native read evidence uses real Windows handles. This is a semantic
native-read success path, not machine validation, patch/process Agent acceptance,
A6 epoch takeover/cancellation, public bootstrap activation or G3/live acceptance.
