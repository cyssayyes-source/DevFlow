# LangChain Model Reuse Evaluation

Date: 2026-12-07. User direction: reuse maintained model interfaces instead of
reimplementing model SDK behavior. Decision: use ChatOpenAI and ChatDeepSeek as
the next Provider candidate, keeping only the application's required evidence,
request identity, capacity, admission and ownership adaptation around them.
The candidate is not yet selected by production configuration.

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
