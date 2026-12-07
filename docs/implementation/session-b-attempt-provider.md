# B101 Explicit Attempt Provider

## Scope

This candidate consumes A71 `66c1db0` and its published `model-attempt.v1`
request/result codec. It adds no model SDK, dependency, runtime registration,
retry policy or public profile. Existing `langchain_models_v1` factories and
old request protocols keep their behavior. A must explicitly select the new
factory for a Run with the new accounting/attempt mode.

The new adapter version is `langchain_attempt_v1`. The returned Provider uses
the existing pinned `ChatOpenAI` / `ChatDeepSeek` invocation, raw-response and
stream handling, single-request ownership, usage extraction and joined cleanup.
No attempt number or request version is rewritten for an old validator.

## Interfaces

`devflow.infrastructure.models.attempt_providers` exports:

```python
ADAPTER_VERSION = "langchain_attempt_v1"

create_attempt_provider(
    binding, *, artifacts, credentials, tool_artifacts,
    streaming=False, http_transport=None,
    max_response_bytes=8 * 1024 * 1024, clock=...,
) -> AttemptOpenAIProvider | AttemptDeepSeekProvider
```

The factory has the same ownership contract as the old LangChain factory:
construction performs no I/O; a supplied HTTP transport transfers ownership on
successful return. `AttemptLangChainTransport` subclasses the existing transport
only to select the new exact adapter version. The old transport refuses the new
version, and the new transport refuses the old version. The actual inner HTTP
object remains available through `supplied_http_transport` for A's original
dispatch checks. No runtime factory is changed by this B increment.

The returned object is also the `GenericRequestMeter` projector. Use that same
object, profile, streaming/thinking settings, catalog/exposure and immutable
original material for measurement and dispatch. The input/step remains
`model.v2`, so the meter and wire projection require no alternative algorithm.

`devflow.infrastructure.models.attempt_documents` exports:

```python
validate_attempt_output(output, *, request) -> None
validate_attempt_continuation(continuation, *, request) -> None
```

Both first validate the entire new original request. They validate the retained
artifact with the unchanged `model.v2` validator and bind all available original
fields. Output includes context, profile, role, step/attempt IDs, tool catalog,
exposure and internal provenance/continuation. Continuation includes original
Run/step/attempt IDs, profile, role, catalog and exposure. Artifact bytes,
registration/read authority, current source, retirement and adoption remain A's
responsibility. A must still bind the result to the original request with
`contracts.model_attempt_v1.validate_attempt_result(result, request=...)`:
output/continuation do not themselves contain an attempt number or request ID.

Only the shared Provider's new `_result_fields` hook chooses the new envelope.
`_boundary_fields` continues producing `model.v2` output and continuation, with
the original continuation codec and exact native response. Retry-After uses an
explicit new-codec branch and hashes the full canonical original request,
including its real number. It neither schedules nor authorizes another attempt.

## Verification

`tests/models/test_attempt_providers.py` uses installed ChatModels through
`httpx.MockTransport`, synthetic credentials and immutable fixture artifacts.
It covers both providers and both transport modes at attempt 101 and the maximum
safe integer; exact request-byte measurement; reopening and replaying native
continuation; old/new/mixed refusal before credential/HTTP access; complete
available source bindings; partial evidence; original Retry-After binding; and
repeated cancellation during original client close with retained usage.

The cancellation tests release and join the original task in `finally` and
verify one physical mock request and one actual transport close. All calls are
offline. No credential file, external endpoint or paid request is used.

Initial new suite: 7 tests passed in 12.861s, zero skips. Five changed/new
production modules passed strict mypy. Final affected verification, with
`PYTHONPATH=backend/src`:

```text
.venv/Scripts/python.exe -m unittest tests.models.test_attempt_providers tests.models.test_generic_providers tests.models.test_documents_v2 tests.models.test_retry_advice -v
  38 tests, 22.578s, OK, zero skips
.venv/Scripts/python.exe -m tests.models.langchain_transport_contract
  61 tests, 37.587s, OK, zero skips
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/infrastructure/models/attempt_documents.py backend/src/devflow/infrastructure/models/attempt_providers.py backend/src/devflow/infrastructure/models/providers.py backend/src/devflow/infrastructure/models/langchain_transport.py backend/src/devflow/infrastructure/models/retry_advice.py
  5 source files, success
```

These are grouped checks with overlapping existing cases, not 99 distinct new
tests. The first compatibility command incorrectly loaded the opt-in
`langchain_candidate_contract` directly without its runner's profile/transport
fixture injection: 50 tests in 27.673s, 47 passed, two factory errors and one
usage assertion failed under the generic fixture adapter. The official runner
above fixes that invocation; production was not changed to accept that fixture.

A secondary static review found no definite blocker in the production diff or
new tests. Its one coverage suggestion was applied: the transport refusal now
uses the exact old `langchain_models_v1` binding, not a generic fixture marker.
The review ran no tests or network requests and is not a production integration
claim. Scoped whitespace checks passed; all test commands ended before commit.

This is Provider-level evidence. Gateway selection, database ordinals above 100,
uncapped same-step runtime retry, usage/event representation, loop-only public
creation, original owner pumping and formal limit termination require A's
separate integration. It is not full loop-only execution or G3 acceptance.

## B102 Shared Replacement Assertions

The shared `tests/adapter_contracts/test_providers.py` now runs the same twelve
assertion methods for frozen modules-v2, generic model.v2 and model-attempt.v1.
Each concrete suite covers both providers; the new envelope keeps its original
attempt number 101. Test-only factories select the codec, immutable generic tool
material and expected complete invocation without changing production code.

The common checks cover exact result/output binding, known and unknown usage,
partial response refusal, malformed/unexposed/duplicate arguments, pre-secret
binding checks, corrupt input, native opaque continuation and wrong-source
refusal, one physical fixture request on failure, cancellation cleanup, echoed
secret exclusion and artifact-write failure. Complete calls are compared with
the entire expected invocation, including the generic ToolRef. The duplicate
argument case otherwise conforms to its tool schema, so missing mandatory
fields cannot mask an incorrect last-value-wins JSON parser. The original
request is also compared before and after a successful request.

All factories register adapter cleanup. The cancellation test bounds entry and
releases/joins its original request in `finally`, including an assertion failure.
No variant skips or weakens a common assertion. The existing frozen-suite class
name remains available, and the normal unittest discovery used by `devflow.check`
finds all three concrete suites without a new runner or CI configuration.

Verification from the shared installed environment:

```text
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_providers -v
  initial: 36 tests, 14.495s, OK, zero skips
  final after the duplicate-argument assertion improvement:
  36 tests, 14.476s, OK, zero skips
unittest discovery: tests/adapter_contracts, pattern=test_providers.py
  36 cases discovered
```

The transport here is the existing offline FixtureTransport. This round does
not repeat or replace B101's actual ChatModel/MockTransport stream and cleanup
evidence, and it does not establish a new-mode Gateway composition. No public
profile, dependency, credential file, paid request, A/C file or production module
changes. No new production type-check result or independent review is claimed.

## B103 Registered Dispatch Failure Evidence

Dependency: A73 `64ed944`, with A72 `6b9ffa5` attempt storage and B101's Provider.
`tests/models/test_attempt_dispatch_evidence.py` adds four focused consumers:
both providers with an incomplete stream, and both providers cancelled repeatedly
while the original HTTP client's close is blocked. It composes A73's actual
source registration, persisted dispatch spec, same-object meter/Provider,
SQLite artifact registry and `RunModelArtifacts` with installed ChatModels and
offline HTTP. The underlying request retains attempt 101 and its original bytes.

The partial cases verify that no executable message or continuation is published,
the exact SSE bytes are registered as restricted raw evidence, and received usage
is retained. OpenAI without the terminal usage event remains unknown rather than
zero. The cleanup cases wait at the real injected HTTP close, cancel the request
twice, prove the request remains pending, then release and join the original
close before checking `ProviderCancelled` and its measured usage. All four cases
verify one HTTP request, one credential resolution and one actual HTTP close.
Repeated owner close neither sends again nor closes a replacement resource.

The actual registry row is compared with each original raw reference's Run,
hash, byte size and classification. The entire original attempt row and accepted
pointer remain unchanged throughout: the explicit fixture reservation is still
reserved, without a local retirement ref, result or accepted attempt. Artifact
registration and Provider return are therefore not claimed as Gateway settlement
or business adoption. Production creation, actual attempt reservation/send fence,
accounting/retry and formal loop-limit termination still require A's integration.

Final verification:

```text
.venv/Scripts/python.exe -m unittest tests.models.test_attempt_dispatch_evidence -v
  4 tests, 46.248s, OK, zero skips
```

The first four-case run took 44.556s and failed: three final registry assertions
used DTO field names `sha256/size_bytes` instead of actual SQL
`content_hash/size`; the first DeepSeek case reached close without an HTTP request
and did not exercise its intended cancellation window. Test package loading is
now explicit before the original 5s request timer, consistent with A73's measured
cold-import finding. No production timeout/parser was changed; this round makes
no cold-start performance claim. Each original task is released/joined in
`finally`, including failed assertions. Final production files match A73's
committed diff. No new production change, type-check claim, independent review,
paid request, real credential access or public capability is included.

## B104 Explicit Role Consumption

`agent.role_output_attempt` adds `prepare_attempt_role_output(...)` and
`bind_attempt_role_output(...)`, with the same arguments as the generic role
entry points. Its distinct immutable `PreparedAttemptRoleOutput` is rejected
by both old binders; the new binder likewise rejects old prepared types.
The new entry point validates the complete original model-attempt.v1 request,
decodes the unchanged model.v2 output, and applies B101's explicit original
output/continuation binding. Original request numbers are never rewritten.

The generic entry point retains its original codec and now shares a private
preparation helper with the new entry point. Both use the same four-role
text/requirements rules and agent.v2 native-tool candidate format. Original
ToolRefs, catalog, exposure and provider-call IDs remain intact; A assigns
internal calls/groups. Registered-byte/source checks and group cardinality
remain the existing binder's responsibility, without granting execution rights.
There is no model, artifact, credential or business I/O during preparation.

The result retains a SHA-256 of the **entire canonical original request**.
Fields such as attempt_no, request_id, budget_reservation_id and credential_ref
are absent from ModelOutput: changing them changes this digest but cannot be
disproved from that output alone. A must validate the actual adopted result
against its immutable original request, compare the returned digests, and
register the candidate conditionally. The current RoleCandidateService still
accepts only model.v2; this increment does not change that producer or claim
new-mode adoption, continuation publication or finalization is integrated.

Verification:

```text
tests.agent.test_role_output_attempt:
  initial: 8 tests, 8.136s, OK, zero skips
  final: 8 tests, 7.859s, OK, zero skips
old role output / generic role output / trusted instruction regression:
  25 real tests passed; combined command also had one test-loader error
  from the nonexistent tests.architecture.test_boundaries module (12.150s)
corrected tests.integration.test_architecture: 4 tests, 1.212s, OK, zero skips
mypy role_output_v2.py + role_output_attempt.py: 2 source files, success
```

The eight new tests use both B101 Providers with offline FixtureTransport,
original attempt 101, all four role branches and the safe-integer maximum.
They cover complete-request hashes, invalid numbers, old/new rejection even at
attempt 1, original source/artifact/profile/catalog/exposure, continuation and
provenance corruption, invented evidence/authority and registered-byte refusal.
These are pure role-consumer checks, not another ChatModel HTTP matrix.
Final fixture cleanup uses a fresh transport for the attempt Provider instead
of reusing the already closed generic-fixture transport; all assertions remain.
A separate static review of the two production modules and new test found no
definite blocker and ran no tests. No frozen schema, dependency, old profile,
runtime owner, credential file or paid request changed; compaction stays closed.

## B108 Gateway Stream Evidence And New Accounting

Dependency: A76 `5e62af7`, with B101 Provider/B104 role preparation and A75
schema3 accounting events. `tests/models/test_attempt_gateway_evidence.py`
adds four focused consumers of real Gateway reservation/send/settlement and
installed ChatModels over controlled offline HTTP. It reuses A76's explicit
loop-only Run/configuration/role-origin setup and fixed prepared-step callback.
No graph position is invented as live proof; this fixture does not establish
actual logical RunGraph execution or production owner composition.

Two stream failures cover both providers. OpenAI's missing terminal event leaves
usage unknown and charges its reservation conservatively. DeepSeek's missing
DONE retains terminal usage but is still MODEL_STREAM_INCOMPLETE. Both record
the exact restricted raw SSE artifact, no executable message or continuation,
one original retirement and a durable retry receipt. Known retry_wait reads do
not change storage or send, although the current checkpoint callback is rechecked.
At the exact stored due time the next actual request retains the original input
and model_step, uses attempt 2 and completes. Expected step version advances;
the full first attempt remains byte-for-byte unchanged. There is one logical
step/receipt, two physical requests and two accounting attempts, with no refund.

After acceptance, ModelGateway.decision_source supplies the original trusted
source for prepare_attempt_role_output. The resulting step_candidate binds the
entire accepted request hash. Frozen old role entry rejects the new envelope.
The partial refusal uses the matching first request, first source and first raw
evidence so an unrelated attempt mismatch cannot mask its actual invalid output.
No candidate is registered and no tool call is created. Subsequent Gateway
rebuild reads the same adopted result/source with no extra HTTP, credentials,
artifact, account or event mutation. All actual instances stay retained until
their local tasks drain; no new instance is treated as the old owner's proof.

Two close-boundary cases receive complete bytes/usage, then hold the original
HTTP client's close. Repeated signal_stop and the unchanged fixture retirement
timeout of 0.05s return MODEL_RETIREMENT_UNVERIFIED. While held, the original
attempt is unknown with no result/retirement/usage evidence yet, its reservation
and workspace claim remain, and drain_run is false. Repeated passive drain does
not change these facts or close a substitute transport. After releasing the
actual client, late cleanup persists received cancelled evidence and measured
120 tokens exactly once but leaves the original attempt status unknown. No
retry/adoption, role publication, finished event or formal Run result appears.
The original owner can then prove retirement; repeat stop/drain writes nothing.

Each new accounting event is decoded/validated under accounting-events.v1,
retains the original Run/limits hash and logical count, and participates in the
contiguous mixed event sequence. Final event payload equals read_loop_accounting;
reserved tokens/seconds are zero only after retirement. No budget.updated event
is substituted for loop-only accounting. The fixture has no managed Run activity
timer, so this round makes no claim about actual elapsed-time supervisor behavior.
The 120-token facts come from the synthetic wire usage (100 input plus 20 output).

Verification and initial failures:

```text
First OpenAI partial method: 1 test, 19.254s, failed
  Fixture called strict drain_run without stopping the original owner first.
First module run: 26 tests, 247.622s, 22 old methods passed / 4 new failed
  An imported TestCase unintentionally expanded unittest discovery.
  Retry callback count included its legitimate backoff recheck.
  Cleanup exceeded the fixture's retirement timeout, so original unknown must remain.
Final AttemptGatewayEvidenceTests: 4 tests, 54.583s, OK, zero skips
Normal loadTestsFromName discovery: exactly 4
```

The fixture now imports the support module, retains every created Gateway and
uses stop_all plus local drain before replacement. Close cases intentionally
wait for the original unavailable/unknown result before release, eliminating a
timing-dependent cancelled-versus-unknown expectation. No production behavior,
request timeout or ownership checks changed. Independent static review raised
the drain/ownership issues and the partial attempt-mismatch false positive;
all are corrected in the passing run. Review itself ran no tests, and no fresh
production type-check is claimed for this test-only round. A76 production diff
was checked unchanged. No new public capability, dependency, credentials or
external/paid request. Logical root dispatch, role-candidate publication/replay,
normal loop-only creation and typed-limit termination remain separate deliveries.

## B109 Accepted Replay Through A Second Registered Send

Dependencies: A76 `5e62af7`, A77 `6f310e5` and A78 `120d813`.
`tests/models/test_attempt_replay_dispatch.py` adds two nonstreaming consumers,
one per installed ChatModel. Both retain the explicit A76 Run/configuration,
role-origin and prepared-step callback fixtures. They use real source/context
registration, role-candidate publication, replay registration, attempt admission,
settlement and accounting. The second role origin is another explicit fixture
row, not a production AgentRuntime or graph decision.

The first actual offline response is accepted and registered as a step_candidate.
Its unchanged model.v2 output and continuation belong to the original
model-attempt.v1 request/result. After stopping/draining the first Gateway, the
test reconstructs the source service and Gateway and reads the exact original
replay without storage changes. Every Gateway instance remains retained for
cleanup; reconstruction is not old-owner recovery or strict retirement evidence.

The second context contains only the original replay unit and its source
version, with no direct trigger source. The actual Attempt Provider projects
the final input for GenericRequestMeter, using both original continuation/raw
material and historical tool-exposure material. Original role configuration
and exposure are reused. A second logical step is registered and its actual
Gateway/ChatModel HTTP request contains the complete original OpenAI output
(including encrypted reasoning) or DeepSeek assistant reasoning_content.
Wire byte length equals the stored context measurement. Both requests complete,
retire and publish distinct original role decisions; the first attempt and
response/continuation bytes remain unchanged.

Second-result, role and replay reads then reuse the same facts without HTTP,
credential resolution or storage writes. This is an in-place second-result
readback, not another post-second-attempt service reconstruction. Invalidating
the original trigger rejects material acquisition for both registered replays,
including the second replay whose input has only the derived response source.
The second original role decision remains readable while its fresh decision
check is refused. Rejection creates no attempts or accounting/events.

Each test proves two physical HTTP requests, two logical steps, two attempts,
240 measured tokens and exactly one close for each original HTTP transport.
Actual schema3 accounting events validate and the final payload matches the
authoritative account. No budget.updated, tool call, run.finished or formal
result is created; the workspace claim and nonterminal Run remain.

Verification in the shared installed environment:

```text
unittest ...AttemptReplayDispatchTests.test_openai_original_reasoning_reaches_second_registered_attempt -v
  1 test, 31.240s, OK, zero skips
unittest ...AttemptReplayDispatchTests.test_deepseek_original_reasoning_reaches_second_registered_attempt -v
  1 test, 30.412s, OK, zero skips
normal loadTestsFromName discovery: exactly 2
scoped diff against stable A78: production dependencies unchanged
```

Both first runs passed. Independent static review found no definite blocker,
confirmed the recursive-source negative case and retained cleanup ownership,
and clarified the nonstreaming and single-reconstruction boundaries above. It
ran no tests. This round changes only the two-case consumer file and B evidence;
no new production type-check or repeated existing Provider matrix is claimed.
There is no tool execution, logical root, normal Run creation, public capability,
paid call, credential-file read or complete G3 acceptance. B6 stays disabled.

## B111 Last Allowed Report And Formal Completion

Dependencies: A76 `5e62af7`, A77 `6f310e5`, A78 `120d813` and A79 `946a217`.
`tests/agent/test_logical_completion.py` adds one nonstreaming OpenAI consumer
using the installed ChatModel over offline HTTP. It composes the existing A79
fixture without inheriting or importing its TestCase class into discovery.
The fixture selects four logical slots before inserting the immutable Run
configuration. Normal production Run creation and public generation are outside
this test; the input Run/config remains the explicit SQL fixture.

The target boundary is the fourth, reporter response already accepted and its
role candidate already registered, with the root stopped before
dispatch_decision and no completion candidate yet. Each actual GraphCoordinator
segment owns its role origin and prepared-step check. The test retains the
original position, checkpoint/writes, step/attempt/retirement rows and logical
receipts, drains original objects, closes the saver, then reconstructs services
and reopens the same store in the same process and epoch. This is not a claim
of dead-owner recovery or checkpoint migration.

After reopening, the remaining root path must apply the same report and reach
completion_gate without context construction, logical preparation or another
Gateway request. Its two bounded graph segments are counted normally while
logical steps, attempts, token/time charges and reservations remain unchanged.
The actual original stopped adapter supplies the finalizer's
checkpoint proof. A run.finished injection tests rollback of the entire formal
result transaction; original model facts and checkpoint/writes must remain
unchanged. This checks registered business facts, not deletion of unregistered
artifact files written before that transaction. Retrying the original candidate
must publish one succeeded Run result, keep validation not_run and release its
workspace claim. The exact completion receipt must then replay without graph
verification, publication, another model call or any business/checkpoint write.

Verification:

```text
Normal module discovery: exactly 1
First run: 1 test, 194.937s, failed before reopen
  The test incorrectly expected only three role_candidates at reporter dispatch.
  ModelCall.validate_result already registers the fourth final_report candidate.
  Corrected only the fixture assertion; no production behavior changed.
Second run: 1 test, 198.798s, failed after reopen and completion candidate
  The test incorrectly froze graph_steps along with model accounting.
  The two actual report-application segments legitimately increment it by two.
  Now exact non-graph accounting and those two original graph reservations are
  checked separately. A source read also removed an unexecuted assertion against
  nonexistent runs.validation_status; the real run.finished field is checked.
Final corrected run: 1 test, 281.549s, OK, zero skips
Scoped diff/whitespace check passed; only this consumer and B evidence changed.
```

Independent static review found no definite blocker and ran no tests. It
identified the evidence limits around same-process reopen and unregistered
pretransaction artifacts; those are preserved above. Local source reads
confirmed the registration timing and graph accounting. The final accounting is
four logical steps, four completed/retired attempts and 80 measured tokens, with zero token
or per-attempt time reservations and no legacy budget.updated event. No tool,
RunDriver, supervisor, required machine validation or complete G3 coverage is
claimed. B6 remains disabled; no dependency, production schema, credential-file
read or external/paid model request is involved.

The final passing run proves exact original role-candidate reuse across reopen,
two additional settled report-application segments, unchanged model charges and
logical receipts, atomic rollback and successful original retry. The final
projection is exactly `Requirement explained.`, the unique finished event is
`succeeded`/`not_run`, and cancel/stop reasons stay absent. The completion receipt
replays with publication and verifier calls forbidden. No registered business
fact, model fact or checkpoint/write row changes on this receipt replay. A81's
parallel `b4b6346` adds an optional coordinator limit reader but this consumer
does not configure or call it; its normal graph/Provider/finalizer dependencies
remain unchanged from A79. No new production type-check is claimed for this
test-only round. All original local graph/Gateway cleanup completed and the
test process exited.

## B113 Incomplete Stream Through The Original Logical Retry Gate

Dependencies: A79 `946a217`, A80 `8235fdd`, A81 `b4b6346`, A82 `b44a44f`
and A84 `dccb418`, retaining the previous new-envelope Gateway/role/replay
dependencies. `tests/agent/test_logical_stream_retry.py` composes A82's fixture
without importing its TestCase into discovery. The fixture fixes one logical
slot and streaming dispatch specifications before immutable registration. Its
initial Run/configuration is still an explicit SQL fixture and startup profile
loading is still the existing fixture callback, not normal production creation.

One installed ChatOpenAI consumer receives a text delta without the final
completion event over an offline HTTP transport. Actual source/context services,
GraphCoordinator, logical root/subgraph, Gateway, ModelRetryService, RunDriver
and supervisor own execution. The incomplete attempt closes its original HTTP
objects once, persists the exact captured SSE and partial response artifact,
charges its original reservation because usage is unknown, and reaches the
original stopped retry leaf. It produces no role candidate, plan, replay source
or tool call, and cannot supply an adopted decision source.

The actual gate commits a wait receipt. A reconstructed retry service and an
additional original-driver poll preserve checkpoint/write rows, receipts and
accounting. A fixed fixture clock prevents the initial 0.5-second backoff from
elapsing during inspection; it is advanced only to the persisted retry_at.
The original driver then obtains ready, reuses the same model step/input and
byte-identical HTTP body, and accepts only the completed second planner attempt.
No context rebuild or legacy retry/loop policy is allowed. Both complete retry
receipts retain the exact original step/outcome/identity, identical physical
attempt facts and distinct original graph positions. Each origin matches one
actual settled advance's expected position through the formal GraphPosition
codec, not a fabricated graph-state fixture.

The accepted plan is applied at the last slot; actor preparation returns the
typed N+1 limit without another model step or request. The original loop and
watcher finish with one failed/not_run event and claim release. Assertions keep
one logical step, two retired attempts, original unknown-usage charge plus 20
measured retry tokens, zero reservations, only one accepted planner candidate,
two HTTP sends and two original closes. The first attempt and raw/partial
artifact bytes stay unchanged. All graph segments are settled, accounting
events validate as schema3, no legacy budget.updated occurs, and a repeated
driver wait changes neither business/checkpoint facts nor accounting.

Verification:

```text
unittest tests.agent.test_logical_stream_retry -v
  Initial assertions: 1 test, 45.960s, OK, zero skips
  Standard SSE delta fields completed after static review:
    1 test, 44.054s, OK, zero skips
  Added exact receipt-origin assertions: 1 test, 55.082s, ERROR
    Test incorrectly read a versioned GraphPosition envelope as a flat object.
    Corrected the assertion to use the existing formal decoder.
  Final complete consumer: 1 test, 44.362s, OK, zero skips
normal loadTestsFromName discovery: exactly 1
```

Independent static review ran no tests. It identified the missing fixture delta
fields, suggested exact receipt-origin checks and noted that the inherited
cleanup could skip graph cleanup on a pump drain failure. This B-owned consumer
now attempts original graph cleanup in finally. The final assertion/cleanup
adjustments were inspected locally and exercised in the final passing run.
There was no production defect/change and no new production type-check is
claimed. This adds the retained-loop boundary missing from B108's Gateway-only
stream test, not a repeat of A84's nonstreaming HTTP-429 matrix.

The round covers only OpenAI streaming, no tools, human input, service/process
restart, public producer, machine validation or complete G3 acceptance. The
reconstructed object is a read-only retry service over the same original owners.
No real credentials, paid requests, dependency or schema changes are involved;
B6 stays disabled. All test sessions and original cleanup finished before commit.

## B114 Last-Slot Question, Paused Answer And Original Input Application

The consumer in tests/agent/test_logical_question_limit.py composes A84's
actual logical RunDriver/source/role/Gateway/Human/input services. It fixes
one slot before immutable SQL fixture creation, uses the original startup
profile callback and selects installed ChatOpenAI with offline nonstreaming
HTTP. It does not substitute a graph checkpoint verifier. The stable isolated
baseline is d282d39, including A85's contracts but not A86's concurrently
implemented production Owner. Main and isolated copies of both new tests and
both modified production files were compared by SHA256 and are identical.

The first planner question is accepted/retired with one original preparation.
Its actual entered child namespace and wait position remain fixed while the
Run reaches confirmed paused. One answer produces a received input and pending
original intent. Another actual driver state poll and exact answer replay
leave checkpoint/writes, model facts, command/events and accounting unchanged;
no resume or input application occurs while paused.

After continue, context construction and Gateway sending are forbidden by the
test. The original retained Driver and Supervisor consume the exact answer
intent through one settled resume, then one confirmed apply_inputs segment.
The decoded expected GraphPosition/ResumeIntent and original input batch,
origin and applied position all match their persisted dispatch segment IDs.
The new planner preparation returns ModelLoopLimit at consumed=1/max=1,
without a new step or send. Original accounting remains one step/one retired
attempt/20 tokens, with zero reservations. Input counters become 1/1 and
context_revision=1; the blocking question clears. One failed/not_run result
and run.finished event commit and the claim is released. Terminal Driver and
answer receipt replay leave all checked facts unchanged.

The original 28.788s failure exposed three direct deadline string parses in
HumanWaitService._reason/after_wait and QuestionWaitService._reason. The new
mode intentionally stores no Run deadline. These guards now consume the
existing hash-verified read_run_limits helper; they preserve legacy deadlines,
explicit wait expirations and original control/source ordering. The original
failed graph remained unknown and its local owners were drained; no attempt
was made to relabel it settled. All following tests used fresh fixtures.

tests/agent/test_human_optional_limits.py adds two focused business-ledger
cases using explicit SQL loop configuration and existing HumanFixture graph
positions. Twenty years of fixture-clock advancement does not invent a Run
deadline or duplicate the original approval intent. A rollback-only corrupted
config_hash raises RUN_LIMITS_CORRUPT before changing approval/intent facts;
after rollback the original decision remains usable. This is not a native
approval execution or proof of global health broadcast.

Verification, isolated d282d39 plus the four B114 files:

```text
Initial actual logical question: 1 test, 28.788s, ERROR (NULL deadline parse)
After the three-guard fix: 1 test, 46.351s, OK, no skips
Final test_human_optional_limits + test_logical_question_limit:
  3 tests, 49.057s, OK, no skips
Six selected legacy regressions:
  Human expiry and paused decision
  Question expiry and paused answer/guidance
  Late-answer and reconciliation Run-deadline failure
  6 tests, 57.841s, OK, no skips
Strict mypy --no-incremental: human.py + inputs.py, success
Normal unittest discovery: 2 optional-limit cases + 1 graph consumer
```

Independent static review covered the deadline fix and earlier consumer
structure; it ran no tests. Its cleanup and original input-dispatch binding
recommendations were implemented and included in the final run. All original
Gateway/coordinator/adapter cleanup and command sessions completed. This round
does not claim A86 Owner question integration, process restart, tool execution,
machine validation, public generation or full G3. No real credentials, paid
requests, dependencies or frozen schemas changed; B6 stays disabled.

## B115 Actual Creation And Owner Consume The Last Question

tests/agent/test_logical_owner_question.py adds two cases on the immutable
2379af5 baseline: A85 6773cf7 real logical creation, A86 aa59c4b production
Owner, and B114 optional Human/Input deadlines. The tests reuse A's original
platform/response setup by composition, without discovering its TestCases.
Before creating any Run, the existing template is converted to a fully
validated profile2 with explicit ProviderBinding/ModelBinding, streaming mode,
exact profile hash, no LoopPolicy, no actor tools and logical graph/state7.
RunService.create_profiled commits the only Run with max_loops=1 and no
cumulative budget/deadline. Exact creation replay changes no durable facts.

The original registered Windows BackendOwner, saver and business database
construct AgentExecutionOwner with explicit ATTEMPT_V1. configure_from_run
creates its four role configurations normally; no callback, SQL Run insertion,
graph verifier or step-admission method is replaced. Internal owner.start,
scheduler pause/continue and Human answer are trusted test capabilities. The
credential source is an offline marker and all HTTP is MockTransport. Installed
ChatOpenAI uses Responses/nonstreaming; installed ChatDeepSeek uses Chat
Completions/streaming. No other provider/mode combinations are inferred.

Both cases check the same complete behavior:

- One planner request is accepted, retired and registered as ask_question.
  Original request/result validate under model-attempt.v1; the actual HTTP
  endpoint, model, stream mode and empty tool exposure match the fixed profile.
- The real entered question namespace/position remains on the original Driver.
  Confirmed pause followed by an answer stores one received input and original
  pending intent. Another actual Driver state poll and exact answer replay
  preserve the complete business database and both checkpoint tables.
- Continue performs one settled resume of the exact decoded original position
  and intent, then one confirmed apply_inputs whose batch, origin, output
  position and dispatch segment all match. Input counters become 1/1 and
  context_revision=1; the original blocking question clears.
- The next planner preparation reaches the typed loop limit. Context rebuild
  and a second model request are explicitly forbidden. Original model facts
  remain byte-for-byte unchanged: one logical step, one retired attempt and
  20 measured tokens, zero reservations, one HTTP request/credential lookup
  and one original close. There are no tool calls or legacy loop-state rows.
- The original failure service commits one failed/not_run event and formal
  result, releases the claim, and retains the original Driver/Supervisor.
  Replaying wait/start/answer changes no database or checkpoint/write fact.
  release_terminal succeeds through original cleanup before resources close.

Verification was sequential in the isolated worktree, using main's locked
virtual environment; backend and test import paths were checked explicitly.

```text
First OpenAI: 1 test, 8.453s, ERROR before Run creation
  Test omitted ModelBinding.thinking; use asdict(ModelBinding(...)).
Second OpenAI: 1 test, 60.425s, ERROR after actual question entry
  The borrowed rows helper requires run_id; retirement/usage tables use
  attempt_id. Read their original single-Run fixture, and query intent by ID.
Final OpenAI nonstreaming: 1 test, 87.827s, OK, no skips
Final DeepSeek streaming: 1 test, 84.678s, OK, no skips
Normal discovery: exactly 2 cases
Shared/isolated test SHA256:
  d3d792d2e67110faec85ef168e595b23831b959cb5c7250f27586052cf47bec4
```

Local source review confirmed production creation/configuration/verification
remain in use and the final assertions refer to actual stored DTO shapes.
There is no new independent review or production type-check claim. No source
defect, production edit, dependency/schema change or timeout/clock adjustment
was needed. All original cleanup and commands finished. This closes the
internal Owner question boundary, not public grants, HTTP/installed controls,
native tools, process death, machine acceptance or complete G3. No real
credential was read and no external/paid call was made; B6 stays disabled.

## B118 Streaming DeepSeek Reaches The Formal Last-Slot Report

tests/models/test_logical_owner_success.py composes the stable logical Owner
fixture on 8b723af. Before creating its sole Run, it fixes the actual registered
DeepSeek binding, profile2, langchain_attempt_v1, streaming=true, logical
graph/state7, empty actor exposure and max_loops=4. It uses actual
RunService.create_profiled and exact creation replay, not an inserted schema2
row. The committed configuration has NULL budget/deadline projections.

Original production configuration, active checkpoint proof, source and role
validation, semantic acceptance and RunFinalizer execute all four roles. The
same original Driver/Supervisor reaches succeeded without an extra model step.
The existing OpenAI nonstreaming four-role test is not duplicated. Installed
ChatDeepSeek and its official client run only over the original offline
MockTransport; model output is explicit fixture data, not a quality evaluation.

The consumer checks:

- Four distinct original Providers and actual HTTP bodies, each using its own
  original transport and repeated same-object measurement matching sent bytes.
- Original attempt request/result validity and accepted-step correspondence;
  four completed, locally retired attempts, all with their unchanged number 1.
- Exact output/continuation binding to each original request, terminal/DONE
  evidence, complete raw SSE bytes and preserved private fixture reasoning.
  Each original wire and transport is closed once.
- Four logical steps/attempts, 80 measured tokens and zero reservations; no
  legacy loop-state rows, tool calls, failure receipt or surviving claim.
- One completion candidate, one exact formal report/hash and one succeeded/
  not_run event. Repeated wait/start/result reads add no request or database/
  checkpoint/write change. Original terminal-owner release also adds no
  business facts.

```text
Baseline: 8b723af, isolated b118-logical-success worktree
Command: python -m unittest tests.models.test_logical_owner_success -v
Result: 1 test, 316.788s, OK, no skips; no earlier failed run
Shared/isolated test SHA256:
  698a1a5685e6ef3e68514b441fb0411e31100051f8bea24353a6d3fc8cb0c30c
Independent static review: no definite issue; no tests run by reviewer
Production edits/type-check: none
```

The fixture keeps the original production timeout and clock. Cleanup retains
the original Owner until it drains before closing saver/leases. The larger
runtime/artifact/SDK matrices were not repeated. Continuation bytes are retained
and validated here; no tool continuation is exercised. Native-tool Owner work
in shared main, public grants, HTTP/installed controls, old-owner recovery,
machine acceptance and G3 remain separate. B6 stays disabled; no real secret,
paid request, dependency or frozen contract changes are part of this round.

## B119 Logical Native Read And Original Streaming Continuation

tests/models/test_logical_owner_read_success.py consumes A90 ea341fe and
A2 c073b90 on the immutable 43edb99 baseline. Its only Run is created through
RunService.create_profiled with a registered DeepSeek binding, explicit
langchain_attempt_v1 streaming profile, logical graph/state7, max_loops=5 and
the exact installed read8 ToolRef. The real Windows workspace is registered
outside the control data directory before Run creation. No Run row, accepted
model response, tool mapping, source fact or graph checkpoint is fabricated.

Original AgentExecutionOwner runs planner, actor tool call, actor continuation,
evaluator and reporter. Only provider response bytes use fixture HTTP. The
native Gateway/WindowsWorkspace reads hello.txt through its original guards;
observation and execution spies delegate to the actual implementations.
Legacy loop-policy reads/writes are forbidden by test sentinels. The original
single-call timeout and clocks remain unchanged; the long test's passive
result-observation bound is independent of those production settings.

Acceptance requires one adopted physical read and exact correspondence between
the original actor attempt, provider_call_id, internal call/group, complete
group evidence and replay-source rows. The next actor's persisted input must
contain the byte-bound original output/continuation. Its actual HTTP message
must retain the original assistant tool call and private reasoning, plus the
original tool outcome and complete result data under the existing two-layer
JSON framing. Original raw SSE/terminal/DONE evidence is read through the
registered refs; no ref is reconstructed from untrusted text.

The target terminal assertions require five accepted/retired attempts and
logical steps, 100 measured tokens, zero reservations, five original HTTP
closes, settled graph segments, no legacy loop state/events and a released
claim. The report must be one exact formal succeeded/not_run Message and
run.finished event. Original wait/start/tool-result replay must preserve the
entire business database and checkpoint/write tables without another request.
These assertions do not turn semantic acceptance into machine validation.

Verification record:

```text
Baseline: 43edb99, isolated b119-logical-read worktree
Command: python -m unittest tests.models.test_logical_owner_read_success -v
First: 1 test, 85.657s, FAIL with CONTROL_DATA_WORKSPACE_OVERLAP.
  Fixture inherited a no-tool workspace under its control directory.
  Corrected by registering a separate temporary Windows workspace; original
  guard and refusal remain unchanged. Original Owner cleanup completed.
Second: 1 test, 615.822s, ERROR from the passive 600s result wait.
  Reached reporter response; original cleanup completed. Production timeout
  and clock were not changed. Final run uses the existing full LangChain
  consumer's 1800s observation bound, not a Run execution budget.
Local static correction before final run:
  Decode tool outcome/content envelope before nested tool-history content.
  The second run timed out before this assertion; no passed claim is made.
Final: 1 test, 795.052s, OK, no skips; all original cleanup completed.
Shared/isolated final test SHA256:
  3899d0710275ecf2aaba544ab749ea441cfbd02be5fdea58e0434e64b9cfe165
```

Independent static review found no definite issue after the workspace fix;
it ran no tests. Final nested-content assertion review is local. No production
edits, strict production type-check or repeat of A's last-slot limit/old SDK
matrices is claimed. The observed long unyielding graph tasks are separately
recorded as B-BUG-004 in bug-list-b-c.md; this semantic pass does not close that
responsiveness issue. Public/native grants, installed execution, write tools,
process recovery, machine acceptance and G3 remain outside this case. B6 is
disabled. No real credentials, paid endpoint, dependency or frozen schema
changes are involved.

## B123 Authenticated HTTP Generation Through Formal Success

The new tests/models/test_logical_http_success.py uses the immutable a0b5826
baseline, including A94 41ec491, in the isolated b123-logical-http worktree.
It starts the actual logical run_desktop bootstrap and uses authenticated
loopback sockets for profile registration, workspace/session creation, the
original prepare/confirm request, observation, message/projection reads and
shutdown. Only the listening-pipe sink and model HTTP responses are fixtures.
The original desktop profile capacity, single-call timeout and clocks remain
unchanged. max_loops=4 is explicit request input; no cumulative budget or
deadline is synthesized. The fixture uses no real credential file or endpoint.

Installed ChatDeepSeek streaming performs planner, actor, evaluator and reporter
through the original Owner/Driver, source/role registration and semantic
acceptance. Actor receives its original read-only exposure but requests no
tools. The test requires one succeeded/not_run formal result, exact report
projection, four logical steps/attempts, 80 measured tokens, zero reservations,
four original transport closes, no legacy loop rows and released claim. The
original generation receipt and SSE history must replay without another model
request. Synthetic credentials and their hash must not appear in the database;
the credential must not appear in artifact bytes. Final cleanup requires the
original shutdown ID, safe_to_exit evidence, bootstrap completion and reacquired
data-directory lease before temporary directories are removed.

Initial execution passed all formal-result, HTTP replay, accounting and model
retirement assertions, then failed at the passive bootstrap exit wait:
1 test, 526.585s, ERROR/TimeoutError. The test issued the shutdown POST but omitted
the GET that observes safe_to_exit and acknowledges the safe response. Original
cleanup completed after the waiter expired. Static review also identified an
incorrect expected coroutine return value (0 instead of None), and unconditional
TemporaryDirectory cleanup after a failed original close. The test now follows
the existing shutdown protocol and retains diagnostic directories if the actual
close or lease-release proof fails. Two short cleanup counterexamples accompany
the full consumer. Production code, timeouts and acceptance assertions were not
relaxed.

Final verification on unchanged isolated tracked sources: 3 tests, 393.031s,
OK, no skips. This includes the full authenticated consumer and both cleanup
counterexamples. Independent static review confirmed the narrow repairs and
ran no tests. The lease counterexample checks the independent lease gate with
no bootstrap task; it is not an injected failure of the production bootstrap.
Its method name was subsequently clarified, without changing its assertions.
Those two cleanup tests were then rerun: 2 tests, 2.568s, OK, no skips.
No production type-check or repeated Provider/tool matrix is claimed.

```text
Baseline: a0b5826; isolated b123-logical-http worktree
Command: shared .venv/Scripts/python.exe with sys.path=['backend/src','.']
  unittest.main(module='tests.models.test_logical_http_success', verbosity=2)
Final combined run: 3 tests, 393.031s, OK
Final shared/isolated test SHA256 after method-name clarification:
  875044045e8aea111f43937250960bda5f89147535f6e397f7c54bc56098a50b
```

This covers the in-process authenticated API and ordinary semantic result, not
installed Electron, model quality, machine validation, tools or full G3. Long
synchronous preparation remains B-BUG-004. B6 remains disabled pending the
authoritative selection/publication/adoption handshake. No dependency, frozen
schema, public capability or production source changed in this round.
