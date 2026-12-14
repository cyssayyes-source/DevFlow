"""Explicit attempt-envelope candidate over the existing ChatModel transport.

Only request/result envelopes change. Inputs, outputs and opaque continuation
originals retain model.v2. Runtime owns attempt numbering and dispatch admission.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone

import httpx

from contracts import model_attempt_v1
from devflow.application.models.ports import JsonObject, ModelArtifacts, ModelBinding, ModelCredentials

from .attempt_documents import validate_attempt_output
from .documents import validate_model_binding
from .generic_providers import _GenericProvider
from .langchain_transport import LangChainTransport
from .providers import DeepSeekProvider, OpenAIProvider, ProviderProtocolError, ProviderTransport


ADAPTER_VERSION = "langchain_attempt_v1"


class AttemptLangChainTransport(LangChainTransport):
    """Reuse the pinned invocation and cleanup with an explicit new profile."""

    _adapter_version = ADAPTER_VERSION


class _AttemptProvider(_GenericProvider):
    def __init__(
        self, binding: ModelBinding, *, artifacts: ModelArtifacts,
        credentials: ModelCredentials, tool_artifacts: Mapping[str, bytes],
        transport: ProviderTransport,
    ) -> None:
        validate_model_binding(binding)
        if binding.profile.get("adapter_version") != ADAPTER_VERSION:
            raise ProviderProtocolError("MODEL_BINDING_MISMATCH")
        super().__init__(binding, artifacts=artifacts, credentials=credentials,
                         tool_artifacts=tool_artifacts, transport=transport)

    def _result_fields(self, step: JsonObject) -> JsonObject:
        return {**self._boundary_fields(step), "contract_version": model_attempt_v1.CONTRACT_VERSION}

    def _validate_request(self, request: JsonObject) -> None:
        model_attempt_v1.validate_attempt_request(request)

    def _validate_result(self, result: JsonObject, request: JsonObject) -> None:
        model_attempt_v1.validate_agent_attempt_result(result, request=request)

    def _validate_output(self, output: JsonObject, request: JsonObject) -> None:
        validate_attempt_output(output, request=request)


class AttemptOpenAIProvider(_AttemptProvider, OpenAIProvider):
    """OpenAI Responses with explicit model-attempt.v1 envelopes."""


class AttemptDeepSeekProvider(_AttemptProvider, DeepSeekProvider):
    """DeepSeek Chat Completions with explicit model-attempt.v1 envelopes."""


def create_attempt_provider(
    binding: ModelBinding, *, artifacts: ModelArtifacts, credentials: ModelCredentials,
    tool_artifacts: Mapping[str, bytes], streaming: bool = False,
    http_transport: httpx.AsyncBaseTransport | None = None,
    max_response_bytes: int = 8 * 1024 * 1024,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> AttemptOpenAIProvider | AttemptDeepSeekProvider:
    """Construct without I/O; HTTP ownership transfers only on successful return.

    The same returned object projects input for GenericRequestMeter. Existing
    factories never select this envelope implicitly for old Runs or retries.
    """
    validate_model_binding(binding)
    if binding.profile.get("adapter_version") != ADAPTER_VERSION:
        raise ProviderProtocolError("MODEL_BINDING_MISMATCH")
    implementation = AttemptOpenAIProvider if binding.profile["provider_id"] == "openai" else AttemptDeepSeekProvider
    return implementation(binding, artifacts=artifacts, credentials=credentials, tool_artifacts=tool_artifacts,
        transport=AttemptLangChainTransport(http_transport=http_transport, streaming=streaming,
                                            max_response_bytes=max_response_bytes, clock=clock))
