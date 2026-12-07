# Profile-Selected LangChain Dispatch

Date: 2026-12-07. A57 consumes B74 `e374a3d` and B76 `5e277fd`.
This is explicit internal production assembly, not desktop generation enablement.

## Selection And Ownership

`FrozenModelDispatchSpec` already fixes the original model profile, role,
streaming setting, tool exposure and capacity policy. Only the exact
`adapter_version=langchain_models_v1` selects `create_langchain_provider`.
Existing profiles retain the SDK transport. There is no fallback when the new
profile's packages or capabilities are unavailable, and no existing Run is
rewritten to select the new adapter.

The returned GenericOpenAIProvider/GenericDeepSeekProvider remains the actual
request projector used by `GenericRequestMeter`. Preparation performs pure
measurement over preloaded bytes; the final dispatch check remeasures that same
Provider object. Actual ChatOpenAI/ChatDeepSeek invocation, original response
verification and joined close are B's implementation, documented in
[the model handoff](session-b-langchain-models.md).

`GenericModelDispatch` checks the original provider/transport identity, exact
transport class, streaming mode, model binding, candidate capture transport and
the originally supplied HTTP wrapper and inner transport. External HTTP
allocation happens only after construction and all pure checks pass. The
wrapper retains its original inner for both physical sending and cleanup;
substitution cannot redirect sending or make cleanup lose the original object.
Repeated close joins the same cleanup task. These are trusted composition
checks, not a Python sandbox against arbitrary mutation of private fields.

## Dependencies And CI

The optional `agent` extra pins `langchain-openai==1.8.7` and
`langchain-deepseek==1.2.1`. The lock adds only those packages and their
`tiktoken==0.14.0` / `regex==2026.12.6` dependencies. Existing package versions,
including langchain-core 1.9.1, openai 2.54.0 and httpx 0.29.0, are retained.
`uv lock` and `uv sync --locked --extra dev --extra agent` succeeded.

CI adds `python -m tests.models.langchain_transport_contract` alongside the
existing suites. The candidate modules join the root strict-mypy file list.
The runner reuses 61 shared and candidate contracts, including exact request
bytes, continuation, streaming refusal, usage presence, retry advice and close.
Normal runtime/integration discovery includes A's new tests. Configured CI is
not evidence of a remote CI run.

## Evidence

`tests.integration.test_langchain_dispatch` reuses the actual generic source,
ModelGateway and nested persistent ModelCall graph. Four cases cover OpenAI
and DeepSeek, streaming and nonstreaming. They check the selected production
factory, same-object remeasurement, original provider call/exposure, response
and continuation artifacts, usage of 20 tokens, role parsing and rebuild reuse.
They expose a native tool to the model but do not execute a physical tool.
Their checkpoint/root composition is explicit test infrastructure, not the
complete AgentExecutionOwner or a G3 workflow.

The runtime tests cover exact capture/HTTP identity, unavailable package refusal
before registration/I/O, validation before HTTP allocation, original close and
rebuild/profile substitution. Additional Gateway checks preserve the original
SDK branch and reject transport/inner/streaming substitution before credential
resolution or physical requests.

Recorded verification:

- Four actual Gateway combinations passed in 32.568 seconds without skips.
- Original SDK selection and nested transport substitution: two cases passed
  in 12.889 seconds without skips.
- Initial five runtime cases passed in 36.421 seconds.
- After retaining the original HTTP inner, all five runtime cases passed in
  59.101 seconds. Three final Gateway binding cases passed in 50.355 seconds,
  including both old/new profiles with the replacement pointer left in place:
  neither transport sent, only the original closed, and repeated close stayed
  idempotent. B's final narrow ownership review found no further blocker.
- The four normal Gateway combinations were rerun after that ownership change:
  all passed in 75.684 seconds without skips. All 12 new A cases are verified.
- Existing paired SDK retry/reuse plus architecture: five passed in 13.010
  seconds. No new adapter was substituted into those historical profiles.
- B76's full 61 contracts passed in 25.346 seconds directly in the locked shared
  environment; six added retry-advice cases also passed in 7.921 seconds.
- Final normal-import, nonincremental strict mypy passed for the dispatch and
  two candidate production modules.
- `uv build --wheel` passed as a shared working-tree packaging smoke check.
  That wheel includes concurrent development and is not an immutable installation
  or distribution release.

Initial failures are retained: the integration fixture queried a nonexistent
`role_tool_calls` table; it now checks the actual `role_tool_mappings` table,
and its corrected first case passed in 16.279 seconds. An initial strict check
reported transport-protocol attribute access; explicit SDK-transport narrowing
now precedes inspection. Review also found that checking only the outer HTTP
wrapper permitted replacing its inner, and that cleanup followed the mutable
inner. Final binding retains the original object independently for cleanup.

## Remaining Gates

No public schema, native dialog, capability, default provider, credential source
or shared desktop distribution changes. No paid request or external telemetry.
The native per-Run confirmation, public start/control, original-owner desktop
shutdown and installed lifecycle remain subsequent composition work. B's pinned
private ChatModel hooks require shared regression verification before upgrades;
normalized AIMessage data still cannot replace original completion/usage evidence.
Machine validation applicability, executed-owner recovery and restore/upgrade
remain separate unfinished A responsibilities.
