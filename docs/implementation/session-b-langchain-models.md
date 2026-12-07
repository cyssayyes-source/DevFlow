# LangChain Model Reuse Evaluation

Date: 2026-12-07. User direction: reuse maintained model interfaces instead of
reimplementing model SDK behavior. Decision: use ChatOpenAI and ChatDeepSeek as
the next Provider candidate, keeping only the application's required evidence,
request identity, capacity, admission and ownership adaptation around them.
A57 `a42cba0` now selects this implementation for the exact persisted
`langchain_models_v1` profile. Existing Runs retain their original adapter;
this internal integration does not enable public generation.

## Versions And Isolation

| Package | Evaluated version |
| --- | --- |
| langchain-openai | 1.8.7 |
| langchain-deepseek | 1.2.1 |
| langchain-core | 1.9.1, matching the project |
| openai | 2.54.0, matching the project |
| httpx | 0.29.0, matching the project |

The two integrations were installed in an isolated target directory, not the
project environment. Their published requirements accept the project's pinned
core and OpenAI versions. The probe asserts these four package versions and uses
actual ChatModel methods, explicit HTTP clients, offline MockTransport and
max_retries=0. Environment-based tracing/gateway settings are removed for the
probe. No credential file, external generation or telemetry endpoint is used.

Sources: [OpenAI integration](https://pypi.org/project/langchain-openai/1.8.7/),
[DeepSeek integration](https://pypi.org/project/langchain-deepseek/1.2.1/),
[ChatOpenAI documentation](https://docs.langchain.com/oss/python/integrations/chat/openai).
Installed package source was read directly; no SDK implementation was copied.

## Observed Behavior

`tests/models/langchain_candidate_probe.py` is an opt-in experiment, deliberately
outside automatic test discovery until A locks and supplies the optional packages.
Eight short offline cases passed together in 6.573s, with no skips:

| Behavior | Actual observation and consequence |
| --- | --- |
| OpenAI Responses | bind_tools/ainvoke retain call_id and encrypted reasoning through the next function_call_output request; no previous_response_id shortcut is required |
| DeepSeek normal call | tool IDs and ordinary usage/cache-read extraction work through the existing package |
| DeepSeek reasoning replay | received reasoning_content is retained on AIMessage but absent from the next request's assistant message; the small conversion override in the probe restores it without replacing SDK or streaming logic |
| Retry | an actual offline 429 produces exactly one request for each provider with max_retries=0 |
| Partial streaming | DeepSeek EOF without finish_reason or DONE still yields parsed tool calls and a synthetic chunk_position=last; application completion evidence must reject this output |
| Original JSON | duplicate top-level usage members are collapsed before AIMessage; original bounded bytes and strict JSON validation are still needed |
| Usage presence | missing native input tokens become normalized input_tokens=0; missing usage cannot be billed as a proved zero |
| Cancellation | cancellation reaches the original HTTP handler, but the injected HTTP client remains caller-owned until explicitly closed |

Initial six cases passed in 6.899s. After adding the narrow reasoning conversion
and missing-usage case, eight passed in 2.586s. The final 6.573s run adds explicit
synchronous-client refusal and environment isolation; those changes were tested.
These tests record integration behavior, including limitations, rather than
claiming all production replacement requirements already pass.

## Integration Boundary

Reuse ChatModels for SDK invocation, message/tool conversion, response chunks,
normal usage extraction and native structured-output options. Prefer the dedicated
DeepSeek package over a generic OpenAI-compatible base URL. Do not add an automatic
parser repair, retry, fallback, agent loop or additional model request.

Keep the existing ModelProvider DTO and A Gateway boundary. One reserved attempt
still owns one request, its original bounded response bytes, exact profile and
credentials, original call mapping, local close task and retirement proof. The
existing raw-byte/terminal validation remains the acceptance boundary; normalized
AIMessage and partial tool_calls are data, not evidence that a request completed.
Tool arguments and provider continuation must preserve original bytes/fields.

For DeepSeek, the demonstrated subclass only adds reasoning_content to the
package-generated assistant payload. It is a pinned private conversion hook and
must be reverified on package upgrades. Do not copy the package's parser or SDK.
Likewise, keep strict endpoint binding: this version's bind_tools(strict=True)
can select the DeepSeek beta endpoint when using its default API base.

Before production selection, B must run the existing shared Provider tests against
the candidate: exact serialized request measurement, bounded raw evidence,
terminal/partial refusal, opaque continuation, usage presence, repeated cancellation
and actual close/join. A must review the factory/meter pairing and lock dependencies
and a distinct adapter profile; an old Run cannot silently change its adapter.
No frozen schema needs to contain LangChain types. The implementation should remove
duplicated conversion code when the package proves equivalent, with regression
tests for the remaining narrow adaptations.

This evaluation is complete. Production replacement, installed application
integration and G3/T23 acceptance remain separate work; the stable official-SDK
adapter continues serving existing fixed profiles until that candidate is verified.

## B74 Candidate Implementation

The explicit model-v2 factory is
`devflow.infrastructure.models.langchain_provider.create_langchain_provider`.
It accepts the existing `ModelBinding`, artifact and credential ports, preloaded
tool artifacts, streaming flag and optional HTTP transport. Its result is the
existing `GenericOpenAIProvider` or `GenericDeepSeekProvider`, using
`LangChainTransport`. The same returned object is the `GenericRequestMeter`
projector. The distinct adapter version is `langchain_models_v1`; old profiles
are refused. Construction performs no client allocation, credential resolution,
artifact read or network I/O. Supplied transport ownership transfers only on
successful factory return; callers always close a returned Provider, even unused.

LangChain owns its actual SDK calls and chunk conversion. A small pinned
`_get_request_payload` override supplies the existing measured, verified request,
preserving argument strings, Responses opaque items and DeepSeek reasoning.
This version does not replace the application's continuation verifier, pure
request projection or native usage validation with normalized AIMessage fields.
No SDK implementation or SSE parser is copied. HTTP ownership/error mapping is
reused from `OpenAISDKTransport` through its extracted invocation method.

The candidate uses the pinned protected `_agenerate`, `_astream_responses` and
`BaseChatOpenAI._astream` methods with `run_manager=None`. Public Runnable calls
would inherit ambient tracing/configure callbacks, even with an empty callback
list. Calling the actual package generator also permits explicit joined close;
its outer forwarding generators do not join an early close. Chunk timeout and
output format are explicit, and the original request has a total timeout. These
private hooks are version-sensitive and must be reverified before upgrades.

The transport verifies one POST to the exact bound endpoint, canonical JSON
types/content and the measured serialized byte count before sending. It retains
bounded original response bytes, checks complete original JSON/stream evidence,
and joins the original response and client cleanup through repeated cancellation.
ChatModel normalization errors do not discard a completely read native response:
the existing Provider still records its usage and determines acceptance. Read
errors, truncated bodies and failed cleanup cannot use this path. OpenAI's last
chunk only stops further reading; original terminal evidence still decides
completion. DeepSeek requires its original finish and DONE evidence.

`supplied_http_transport` exposes the actual inner transport read-only so A can
recheck the original injected object. At B74, A's `_OwnedProvider.check` still
required exactly `OpenAISDKTransport`. A57 now supplies the explicit factory,
transport type/identity and immutable dispatch-profile checks, paired measurement
settings and dependency lock. There is no automatic fallback or switch for
existing Runs.

## B74 Verification

The opt-in `tests.models.langchain_transport_contract` runner substitutes the
candidate into 34 existing SDK/projection/strict JSON/streaming contracts and
nine existing generic meter contracts, plus 12 candidate-specific cases. The
final 55 cases passed together in 19.628s without skips. Both providers and both
transport modes retain exact request byte counts, Unicode, original tool/opaque
replay, missing usage, partial-stream refusal and cancellation evidence. New
cases cover pure factory/profile refusal, version mismatch, request mutation,
extra request bytes, second physical send, ambient callbacks, environment stream
defaults, SSE errors, empty choices, completion before connection EOF, original
cleanup failure, total timeout and measured native failure responses.

The final run appends the isolated package directory after the project environment:
the project retains langsmith 0.16.8 and pydantic 2.14.4 alongside its pinned core,
OpenAI and HTTPX. The earlier isolated experiments used langsmith 0.16.9. Neither
run changes the project environment or lock. The original SDK's affected suites
also passed independently: 45 cases in 10.047s. This remains offline candidate
acceptance, not A Gateway integration, public generation, paid T23 or G3.
All three affected production modules passed strict mypy using the same optional
package search path; no type suppression was added.

Initial failures remain part of the evidence: a dotted adapter identifier violated
the frozen ID grammar; nested LangChain connection exceptions hid capacity/encoding
errors; oversized error-body cleanup was missing. After fixing these, 34 cases
passed in 9.938s. Independent review added the callback/error/empty-output/stream
default checks. A cleanup-failure probe then exposed an unjoined forwarding
generator; direct actual-generator ownership fixed it. A test initially expected
a nonexistent SSE error code and was corrected to existing MODEL_SERVICE_ERROR.
The last review found normalized native failure could lose measured usage; the
complete-original-body guard and permanent usage/evidence test close that gap.

## B76 Retry Advice and Locked Environment

The candidate runner now also consumes the six existing RetryAdviceSDKTests,
without copying their implementation or changing the Provider. Actual offline
ChatModels cover both providers, both transport modes and both supported model
protocols. The original 429/503 header is captured at the trusted receive clock,
before cleanup, and only bounded sanitized advice is bound to its exact original
request, result and artifact. Duplicate, malformed, out-of-range and nonretryable
headers publish no advice. Successful responses never become retry hints;
requests are sent once and original transport closure occurs once.

The six added cases passed in 7.921s. The full expanded runner then passed all
61 cases in 25.346s with no skips, using the project environment directly:

```powershell
.venv/Scripts/python.exe -m tests.models.langchain_transport_contract
```

A's dependency installation provides langchain-openai 1.8.7, langchain-deepseek
1.2.1, langchain-core 1.9.1, openai 2.54.0, httpx 0.29.0 and the existing langsmith
0.16.8. No isolated package-path injection is used in this run. B does not edit
the shared dependency or lock files. At B76, A57's production factory/meter/identity
and Gateway integration was still a separate in-progress validation, not claimed
by these transport results. No remote requests or telemetry are performed.

## B78 Production Failure Boundary

Stable A57 `a42cba0` supplies profile-selected dispatch and original HTTP ownership.
Its four provider/mode success combinations and factory tests are documented in
[the A handoff](langchain-dispatch-status.md). B's narrow review of the selection,
lock and final original-inner cleanup found no remaining blocker; those tests
were not duplicated in this round.

`tests.models.test_langchain_failure_composition` reuses that source/dispatch
fixture and the existing partial-tool SSE fixtures. It uses the actual active
`verify_prepared_step` callback, original two SQLite stores and ModelCall graph.
Both ChatModels reject length-limited partial arguments and complete argument
bytes without terminal evidence. The failed attempt retains exact raw frames,
one retirement and either measured usage or its conservative reservation charge.
No continuation or accepted response is created, and the actual Gateway rejects
decision-source access. Fresh source/Gateway/driver objects inspect the same
stored retry boundary; running the gate before its saved deadline preserves all
business records and issues no second request or credential lookup.

Two additional cases hold the original response close. While it is held, the
attempt has no retirement/retry receipt, its token reservation and workspace
claim remain, and both graph/Gateway drains report incomplete. Cancelling the
outer graph waiter preserves the actual inner task. Releasing close completes
that same request, closes its transport once and settles the original usage.
Test cleanup releases the barrier and joins actual work before saver teardown.

The first OpenAI case passed in 11.295s; all six cases then passed together in
116.754s without skips. Test compilation and scoped whitespace checks passed;
independent read-only review found no blocker. No production implementation or
shared dependencies changed. This is a model-boundary fixture with same-store
reconstruction, not a reopened-process test, physical ToolCycle execution,
complete AgentExecutionOwner workflow, public generation or G3 acceptance.

## B80 Evidence During Final Client Close

The original client context could replace a decoded response with cancellation
while closing its HTTP transport. Four actual provider/adapter combinations
reproduced missing response evidence and unknown usage in 6.568s, despite a
complete stream having already arrived. This affects both the original SDK
adapter and the LangChain adapter through their shared HTTP ownership layer.

The transport now retains the original decoded response or streaming evidence
through client-context exit. It carries that evidence on cancellation only after
the original HTTP close task has completed successfully. Nonstream evidence uses
an internal ResponseCancelled value; Provider validates and stores the native
response and usage, then reports cancellation or timeout before output decoding
or continuation creation. Streaming retains the existing raw-evidence path.
No extra request, SDK implementation, parser, public DTO or dependency is added.

A final review exposed a distinct failed-cleanup case: cancellation of the
original close task itself must not be mistaken for completed cleanup. Four
subcases reproduced that gap in 4.314s. The final guard checks that exact task's
completion, cancellation and exception state. Failed or cancelled cleanup keeps
its original failure; later aclose still refuses successful retirement. Merely
having received a response is insufficient proof that its owner has stopped.

Seven transport tests cover 26 provider/adapter subcases, including complete and
partial streaming, nonstream responses, timeout, repeated cancellation, cleanup
error and cancellation of the original close task. Two additional actual
ChatModel/Gateway/dual-SQLite/ModelCall tests hold final client close after a
length-limited response with measured usage. Repeated stop leaves the attempt,
reservation and claim unchanged until close finishes. It then records the exact
raw bytes, 20 measured tokens and one original retirement, without adoption,
continuation, retry or tool planning. Repeated drain adds no records or HTTP.
The claim remains because owner stop alone does not finalize cancellation.

All nine new tests passed together after the final guard in 21.775s, without
skips. The existing LangChain runner passed 61 cases in 15.390s and the native
SDK/provider regression group passed 52 in 9.879s before that last guard; the
final nine exercise its directly affected paths. Final nonincremental strict
mypy passed all three production transport/provider modules. Independent narrow
review found no blocker in the response-retention and cleanup-error ordering;
the later original-close-cancellation refinement has its own permanent cases.
This is offline transport and original Gateway settlement evidence, not a full
AgentExecutionOwner, desktop shutdown, public generation or G3 result.

## B83 Evidence During Response Body Close

HTTPX closes a response body before read() returns. Cancellation in that close
window could therefore lose a fully received nonstream response before B80's
decoded-return guard ever saw it. The four native-SDK/LangChain by
OpenAI/DeepSeek combinations reproduced missing response_ref and unknown usage
in 5.624s. This is distinct from final HTTP-client closure.

The existing bounded stream now retains successful nonstream bytes up to the
configured response limit and records actual iterator EOF. Only complete bytes
with successful original body and client cleanup may be strictly decoded into
the existing ResponseCancelled evidence path. Duplicate/invalid JSON, incomplete
body, oversized body, HTTP error status and secret echoes remain rejected.
Provider preserves native response values and measured usage, but still reports
cancelled/timeout and creates neither adopted output nor continuation.

The original response close is also owned by a single retained _CloseOnce.
HTTPX, client exit and later Provider.aclose join that same operation. A failed
or cancelled original close remains failed on repeated cleanup; receiving valid
JSON cannot establish retirement. Streaming uses its existing evidence/reducer
and now shares the same original response-close ownership. LangChain still owns
model invocation and chunk conversion; no replacement SDK, implicit retry,
new public DTO or dependency is introduced.

Four transport tests exercise 20 provider/adapter subcases, including timeout,
repeated cancellation, failure/cancellation of original cleanup, valid bytes
without EOF, duplicate members, secret echo, error status and byte limits.
They passed in 8.353s. Two actual LangChain/Gateway/ModelCall/dual-SQLite
consumers passed in 19.462s: original body close blocks retirement and settlement;
after joined cleanup the cancelled attempt records the native response and
20 measured tokens exactly once, with no retry, adoption, continuation or tool
planning. The original claim remains until runtime terminal disposition.

Final verification after the ownership changes:

- 69 combined native SDK, Provider, streaming, retry-advice, B80 and B83 tests:
  62.366s, no skips.
- Existing LangChain shared runner: 61 tests, 24.658s, no skips.
- Three transport/provider production modules: nonincremental strict mypy passed.
- Independent narrow review found no blocker. Its additional 2.970s probe kept
  the original body failure when client close was subsequently cancelled, and
  confirmed one close per resource.

Commands use the repository environment with unittest modules
tests.models.test_response_close_evidence and
tests.models.test_response_close_settlement for the six new tests;
python -m tests.models.langchain_transport_contract runs the shared candidate
matrix. All HTTP was intercepted locally. This is original model settlement
evidence, not installed shutdown, public generation, cross-epoch recovery or G3.

## B90 Complete Responses Without Usage

Four new consumers exercise the production-selected langchain_models_v1
factory, its exact Provider meter, actual source registration/dispatch/Gateway,
and a persistent ModelCall fixture root. Both providers run in streaming and
nonstreaming mode. The original active adapter verifies the prepared request;
calling the Gateway outside that active graph is refused before credentials or
HTTP. Transport is a local MockTransport and the later billing observation is
an explicitly trusted fixture, not a real vendor billing integration.

A complete native tool response without usage is adopted exactly once. Its
original provider call, ToolRef and continuation survive strict role parsing.
The initial unknown usage consumes the full token reservation and does not
schedule a retry. Streaming additionally preserves the exact original SSE
bytes and terminal evidence. There is one original transport close, retirement
and usage observation; no physical tool, role ledger publication or formal
Run result is created by this model-boundary test.

After draining the original driver/Gateway, new source/Gateway/adapter objects
inspect the same persisted position and reuse the original accepted response.
This is same-store reconstruction, not a new process or reopened store lease.
The trusted revision-2 billing observation adjusts consumed tokens to 20 by one
delta and emits one budget event. Another Gateway reconstruction and identical
billing replay change no records. Conflicting content under the same evidence
ID and regression to unknown usage are rejected. Original input, response,
continuation, model result, accepted attempt and retirement remain unchanged;
only the billing fields, account, usage evidence and one budget event change.
There is one physical HTTP request and one fixture credential lookup per case.

Verification with the repository environment:

- OpenAI nonstreaming: 1 test, 20.778s, passed without skips.
- OpenAI streaming and both DeepSeek modes: 3 tests, 55.239s, passed without skips.
- Test module compilation and scoped whitespace checks passed.

The four tests are in tests.models.test_langchain_usage_composition and can be
run together with `python -m unittest tests.models.test_langchain_usage_composition -v`.
No production or dependency code changed and no independent code review is
claimed. Native SDK usage coverage, A57's measured-usage matrix and B78/B80/B83
failure/cleanup matrices were not repeated. No paid request, real credential,
production graph selection, public capability or G3 completion is implied.

## B95 Full Internal Owner With Streaming ChatModels

The consumer reuses B72's production AgentExecutionOwner/native Windows file
read/formal-result assertions, with an explicit langchain_models_v1 streaming
profile for each provider. Only the shared replay assertion becomes sensitive
to its fixture's declared streaming mode; the original SDK cases stay false.
The five original requests run through planner, actor tool call, actor replay,
evaluator and reporter, followed by the retained pump's actual Finalizer.

The new fixture observes the real ChatOpenAI/ChatDeepSeek construction and the
same Provider's dispatch measurements without replacing either implementation.
Each outgoing request must match its measured byte count, frozen profile and
original HTTP transport. Original stream bytes and terminal evidence are checked
against every registered continuation after the full result. The inherited
assertions retain exact tool mapping, file contents, usage, reservations,
original cleanup, one observation, one formal result, claim release and
idempotent terminal-handle release. A fixed active clock isolates these semantic
assertions from machine load; this round does not replace timer tests.

Production code and fixtures are isolated at a9baa7e in
`C:/Users/24586/.codex/worktrees/b95-langchain-owner/DevFlow`. The shared locked
environment supplies dependencies. The runner prepends the isolated root and
backend/src, verifies devflow/contracts/tests import roots, and explicitly loads
only the two B test modules from the shared tree. Providers run sequentially.
A65's in-progress retry/source changes are excluded from this baseline.

The first OpenAI run reached the completion candidate but exceeded the inherited
900-second observation timeout (925.257s including original-owner cleanup).
It is a failed attempt, not acceptance evidence. Only B95's test wait is now
1800 seconds; the SDK fixture remains at 900. Production model timeout, budget,
clock policy and successful-result assertions are unchanged. No production
defect is inferred from this timeout.

The corrected OpenAI case passed in 693.263s and DeepSeek then passed in
663.007s, two distinct cases without skips. Both include every inherited
result/ownership assertion and the new ChatModel/meter/raw-stream checks:
five accepted and retired attempts, 100 measured tokens, no reservations,
one actual native read, original call/reasoning replay, one formal succeeded
result with not_run validation, released claim, and unchanged business facts
after terminal-handle release. Each original HTTP transport closes once.

The classes are OpenAILangChainExecutionTests and DeepSeekLangChainExecutionTests
in tests.models.test_langchain_execution_owner. On the verified baseline with
these B test changes, either class can be run with `python -m unittest
tests.models.test_langchain_execution_owner.<class> -v`; the two invocations
above used the explicit isolated import procedure. Compilation and scoped
whitespace checks passed. No independent review is claimed. Runtime metadata
still reports langchain-openai 1.8.7, langchain-deepseek 1.2.1,
langchain-core 1.9.1, openai 2.54.0, httpx 0.29.0 and saver 3.1.3.

All HTTP uses a local transport; there is no real secret, paid request, public
generation consent, installed application execution or G3 claim.
