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
