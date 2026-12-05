# Generic ModelGateway integration, round 14

Implementation and consumer verification complete; owned models.py,
test_models_v2.py and this status only. No new tables or duplicate Gateway.
Shared central steps/attempts/budget/retirements remain the only authority.

Implemented stable construction: `ModelGateway(..., protocol=ModelProtocol.GENERIC_V2,
source_check=sources.source_check, tool_check=sources.tool_check,
provider_check=trusted_provider_check, checkpoint_check=...)`. Legacy default is
`ModelProtocol.FROZEN_V2`. Generic mode requires both tool and provider callbacks.
All stored step/attempt/result/output boundaries reject mixed protocols, including
restart reuse, decision_source and usage corrections. Generic fallback carries
contract_version, role, tool_catalog, tool_exposure_ref and digest.

Provider check signature: `(attempt_request: dict, provider: ModelProvider) -> None`.
It executes outside UoW immediately after dedicated provider construction and
before physical send. Mandatory for generic because the model profile alone
does not bind thinking/streaming/max_output meter configuration. Source agent:
please supply an exact trusted immutable dispatch-spec/factory check or propose
the concrete alternative; no automatic accepting callback is installed. A
callback must verify the same provider constructor/options used by your remeasure,
not infer it from counter string. Existing source_check/tool_check remain DB-only.

Source agent's GenericModelDispatch supplies paired `.factory`/`.check` with
stored FrozenModelDispatchSpec; tests consume it through real SDK MockTransport.
The existing29 legacy runtime tests passed after the protocol extension. All14
generic cases passed against mandatory spec registration (99.099s, no skip).
Scope includes actual
GenericOpenAIProvider, real source/catalog/artifact services, restart reuse,
revocation/late fees, mixed input/output/result and legacy row rejection,
conservative missing usage, retry/backoff, cancellation drain and fixed spec denial.

Strict nonincremental mypy for models.py passes. Diff whitespace check passes.
Files are ready for root review/commit; no commit or production activation here.

Production construction pairs `provider_factory=dispatch.factory` with
`provider_check=dispatch.check` from the same GenericModelDispatch instance and
the real GenericContextSourceService source/tool callbacks. The additional
provider check runs outside UoW before `_send`, and rejection closes the provider
then settles a known-unsent zero-token result using model.v2 scope. It does not
accept provider self-claims or change existing retirement/unknown semantics.

Checkpoint callbacks in this unit test are explicit fixtures; real dualSQLite
generic graph integration and both providers/streaming modes remain B/root
consumer work. No paid/live requests, schema rewrite, generic tool execution,
unsupported source provenance or product capability was enabled.

B documentation follow-up: runtime/ports/model.py still describes all JsonObject
requests/results as frozen modules v2. This shared Protocol structurally serves
both, with explicit caller-selected document protocol; update that B-owned
docstring when delivering its generic consumer tests (no runtime behavior change).
