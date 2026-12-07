# B96: Loop-Only And Provider Assessment

Date: 2026-12-07. Status: read-only handoff requested by A1; no new runtime
mode, schema, dependency or graph is implemented here. B95 a14f1ae separately
records the existing streaming ChatModel owner consumers. A65 e0d9278 supplies
the original controlled retry decision service; A66 0183b74 publishes its graph
for new profiles. Neither is a loop-only mode.

Subsequent A1 confirmation: the user selected logical reasoning steps; failed
attempt retries do not consume loops. The new mode has no cumulative budget,
deadline or hidden retry cap; the original step may wait/retry until cancellation.
This resolves the retry choice discussed below. B97's concrete graph/ordinary
port proposal is in [session-b-loop-only-graph-design.md](session-b-loop-only-graph-design.md).

A1 reported the product direction as send-to-start without a second native
confirmation, one configurable max_loops limit instead of the seven cumulative
budgets, and reuse of multiple provider/API-key configurations. A/C own those
entry, configuration and wire changes. B does not infer a new execution grant,
read credentials, change old Runs or remove current guards from that report.

## Current Counting Is Not A Single Loop Limit

The authoritative current implementation is
[decisions.py](../../backend/src/devflow/agent/decisions.py),
[run_graph.py](../../backend/src/devflow/agent/run_graph.py),
[model_call.py](../../backend/src/devflow/agent/model_call.py) and
[agent_ledger.py](../../backend/src/devflow/runtime/agent_ledger.py).

- LoopPolicy has seven positive bounds over six event kinds. max_events counts
  events, not model requests or agent turns. One actor tool response and its
  observation produce separate events; an actor question can produce two.
- First planning, normal evaluator acceptance and the final report do not each
  produce an event. Model retries inside ModelCallGraph do not produce an actor
  event until an accepted decision reaches root dispatch.
- Events use stable model-step/group IDs. The runtime checks original business
  facts and persists each update by CAS. Resume/replayed wrappers cannot charge
  again; a new plan does not reset the same Run's event history.
- The root checks limits before preparing a role and again while dispatching
  decisions/observations. The controlled retry child has its own original
  wait/ready/superseded receipts. It must not use an unrelated root event count
  as evidence that another attempt is authorized.

Renaming max_events or max_step_rounds to max_loops would silently change the
meaning and leave model-only retries outside the limit. Setting the existing
seven bounds to large numbers would also retain hidden limits and old overflow
semantics. Neither is the proposed implementation.

## Recommended Minimum Counting Contract

The latest A1 proposal fits the existing separation of logical step and physical
attempt: one loop is one newly committed model_step, for any role. The original
step's retries, checkpoint replay and waits do not increment it. This is the
recommended minimum contract for A's new mode, not an implemented replacement
policy. It bounds new reasoning steps, not the number of HTTP requests.

| Operation | Proposed loop increment |
| --- | --- |
| First committed planner/actor/evaluator/reporter model step | 1 |
| New retry attempt of the same step after original retirement and ready decision | 0 |
| Reuse of the same prepared/accepted step or original registration receipt | 0 |
| Retry wait polling, graph inspection or wrapper/checkpoint replay | 0 |
| Tool calls/results for the already admitted model response | 0 |
| New actor step using original tool continuation | 1 |
| New step after the original input/step is superseded | 1 |
| Approval/question waiting, answer, pause/continue and input synchronization | 0 |
| Deterministic finalization, cancellation and original cleanup | 0 |
| Refusal before the step registration transaction commits | 0 |

The last registered step may finish, settle usage and apply its original
complete result. Its tool group remains subject to current authorization and
physical-execution checks. Reaching N must prevent a new step N+1; it must not
interrupt cleanup or discard step N's physical facts. A final report produced
on step N may still be formally finalized. A standard planner -> actor/tool ->
actor -> evaluator -> reporter chain consumes five, irrespective of accepted
attempt number. Completing a step that needs another model response cannot
silently grant a sixth loop for evaluation or reporting.

To avoid refund races, the recommended count remains consumed if a registered
step is cancelled or superseded before HTTP. Replaying the same immutable step
does not count again; a failed transaction counts nothing. A limit of one can
therefore permit a planner question and its answer, but prevents a new planner
step for that answer. These visible semantics should accompany the new mode.

The smallest existing transactional point is
[ModelGateway.register_step](../../backend/src/devflow/runtime/models.py),
called by [AgentRuntimeService.prepare_model_step](../../backend/src/devflow/runtime/agent_runtime.py).
Its (run_id, request_id) branch first reuses the original immutable fingerprint;
the new-step branch inserts model_steps and checks the current original context
before commit. A can atomically check/increment its new Run counter and bind the
step receipt in that same transaction. The existing replay branch must reuse
the original count even when the total has since reached the limit. A snapshot
check before context construction may save pure work but cannot replace this
transactional check. Source artifacts created before refusal grant no loop or
request, and must retain normal artifact ownership/GC handling.

Minimum A facts are a versioned mode and frozen max_loops, durable consumed
count and original Run/epoch/request/step/input fingerprint receipt. No A SQL
transaction spans graph execution. A owns CAS, reconstruction and terminal
disposition; B consumes a typed prepared-step/limit-reached outcome at the new
model preparation boundary. Today's PreparedModelStep-only return cannot
represent a normal limit branch; do not let a normal limit escape as an unknown
graph fault. A new narrow result/port or explicit graph-owned conversion is
needed before implementation. No parallel B ledger or graph-segment count is
required. Existing unknown-writer/effect rules remain independent.

The original review identified the following retry tradeoff: under logical-step counting, a
retryable failure can create more attempts without spending more loops. Removing
both the old per-step retry cap and deadline therefore leaves max_loops unable
to bound repeated 429/timeouts. The subsequent user confirmation explicitly
selects waiting/retries until cancellation. No removed cumulative cap is retained
under a technical label; per-attempt timeout, retirement and current admission
remain. An attempt-counted loop would contradict this selected policy.

A new graph/state/profile must select this mode explicitly. Old graphs keep
their old LoopPolicy and budgets. The new mode cannot silently consult old
max_no_progress/max_replans/etc as additional cumulative stop limits; such
observations may remain diagnostics. Technical per-call timeout, context/output
capacity, bounded artifacts, maximum group size and parser limits are separate
capabilities, not replacements for removed cumulative budgets. LangGraph's
per-invocation recursion guard is not the persisted Run loop counter.

## Current ChatModel Support

The current locked integrations are langchain-openai 1.8.7,
langchain-deepseek 1.2.1, langchain-core 1.9.1, openai 2.54.0 and httpx 0.29.0.
This assessment reads the repository and installed-version evidence; it does
not claim a survey of all providers supported by the LangChain ecosystem.

| Provider/API | Current DevFlow support | Evidence/limit |
| --- | --- | --- |
| OpenAI Responses | Explicit langchain_models_v1 / ChatOpenAI; streaming and nonstreaming, native tool and opaque continuation | A57 a42cba0; B74/B78/B80/B83/B90; B95 full streaming read/result. Live OpenAI remains deferred. |
| DeepSeek Chat Completions | Explicit langchain_models_v1 / ChatDeepSeek; streaming and nonstreaming, thinking toggle and original reasoning/tool pairing | Same adapter/Gateway evidence; B95 full streaming read/result. Prior real DeepSeek probes do not certify every model or endpoint. |
| OpenAI Chat Completions | Not an implemented DevFlow API profile | ChatOpenAI library capability alone is insufficient. |
| Other OpenAI-compatible hosts | Not a separately certified provider/profile | A changed base_url does not establish tool, usage, reasoning or completion semantics. |
| Anthropic, Gemini, Mistral, Ollama and other families | No current DevFlow factory/schema/locked integration | Candidate integrations require explicit implementation and verification; no packages were installed here. |

The limits are enforced by
[the frozen provider/API definitions](../../contracts/schemas/v2/common.schema.json),
[request projection](../../backend/src/devflow/infrastructure/models/request_projection.py),
[the explicit factory](../../backend/src/devflow/infrastructure/models/langchain_provider.py)
and [the pinned ChatModel adapter](../../backend/src/devflow/infrastructure/models/langchain_transport.py).
The adapter reuses package invocation and streaming conversion while preserving
the application's measured request, original response/continuation, strict
completion, usage and joined cleanup. Implicit ChatModel/SDK retries and fallback
remain off; explicit runtime retry receipts remain separate.

Multiple stored configurations may select different supported providers for
new Runs. Each Run still fixes one model/configuration/API/adapter version;
switching keys or vendors in response to a failure is a different capability.
API-key storage, selection and revocation remain A/C responsibilities. B's
ModelCredentials port resolves only the selected binding at the original
request boundary; no raw key belongs in graph state or this handoff.

## Implementation Gate

Before B changes code, A should publish the new mode/schema and typed
registration receipt/outcome for the now-selected logical-step semantics.
A/C should also name any additional
provider/API families required beyond the two above. B can then extend the explicit graph/profile
and thin provider adapters without changing old saved state or reconstructing
vendor SDKs. No new test matrix or external request ran for this read-only
round, and no already-tested full owner chain was repeated.

## A71 Attempt Envelope Review

A71 proposes a separate model-attempt.v1 request/result envelope with a positive
safe-integer attempt number. The original step, input, output and continuation
remain exactly model.v2. This is compatible with the current pure projection and
ChatModel transport boundary, but not directly accepted by today's Provider
validators. No attempt number may be rewritten to satisfy an old schema.

The minimal integration points, based on current source inspection, are:

1. A publishes independent request/result schema plus semantic validators that
   accept the full original attempt and bind step, context, profile, exposure,
   epoch, attempt ID/number, response flags, usage and continuation. Prefer an
   A-owned ordinary contracts module; do not edit B's documents_v2.py. Both
   request and result must reject mixed old/new envelopes explicitly.
2. B adds an explicitly selected GenericProvider variant. Its request/result
   validation uses that new codec. The shared Provider currently uses
   _boundary_fields for result, ModelOutput and continuation, so B needs a small
   separate result-envelope hook; changing that shared hook wholesale would
   incorrectly version the retained output/continuation originals.
3. ModelOutput validation currently validates the full old attempt again.
   The candidate must validate unchanged output structure first, then bind it
   to the already validated new original request (step/context/profile/exposure,
   model_step_id and attempt_id). The same applies to original continuation.
   It must not fabricate an old request with a substituted number or version.
4. retry_advice._binding currently recognizes only model.v2 versus frozen v2.
   B must add the explicit new request/result validation branch while retaining
   the existing Retry-After codec and exact full-request hash. A's adoption,
   role/replay and original request-read consumers need the matching distinction.
5. SDK/LangChainTransport receive only ModelBinding and projected vendor payload,
   not the outer attempt DTO. Their invocation/stream/close code and the
   GenericRequestMeter therefore need no new protocol behavior for this change.
   The same candidate Provider object remains the projector used by dispatch.
   An explicit new factory selection can reuse the locked ChatModels packages.

Validation after the new contract is stable should include original attempt
101 and the safe-integer boundary, rejection by the old codec, mixed-envelope
rejection, complete output/continuation equality, partial/Retry-After/usage and
cancelled-close evidence. A's database sequence, retirement and final admission
remain authoritative. This review is read-only source evidence, not a passing
new Provider implementation, released schema or model call.

## B101 Stable Candidate Interface

A71 `66c1db0` now supplies the frozen codec. B's explicit candidate is
`attempt_providers.create_attempt_provider` with adapter version
`langchain_attempt_v1`; its exact transport type is `AttemptLangChainTransport`.
The factory has the old LangChain factory's arguments and supplied-HTTP
ownership contract. Existing factories/profile selection remain unchanged.
Use the same returned Provider object with `GenericRequestMeter` and retain
the original HTTP identity checks when A adds dispatch selection.

The unchanged `model.v2` originals bind to the new request through
`attempt_documents.validate_attempt_output(output, request=original)` and
`validate_attempt_continuation(continuation, request=original)`. Result validation
still uses A's new codec to bind fields absent from those originals, including
the actual attempt number. Retry-After now supports the new envelope explicitly
and preserves the canonical full-request digest. No attempt renumbering occurs.

Both providers and stream modes passed original 101/max-safe-integer, meter,
continuation, mixed-envelope, partial, advice and cancelled-close cases. Final
38 Provider/document/retry tests and the existing official 61-case LangChain
runner passed separately without skips; five modules passed strict mypy.
The exact evidence, initial runner-invocation failure and scope are in
[session-b-attempt-provider.md](session-b-attempt-provider.md). This does not
select a production profile or establish A's new-mode accounting/pump/termination.
