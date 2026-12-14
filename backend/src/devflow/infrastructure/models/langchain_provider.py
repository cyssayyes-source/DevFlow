"""Explicit model-v2 candidate factory; production profile selection belongs to A."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone

import httpx

from devflow.application.models.ports import ModelArtifacts, ModelBinding, ModelCredentials
from .documents import validate_model_binding
from .generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from .langchain_transport import ADAPTER_VERSION, LangChainTransport
from .providers import ProviderProtocolError


def create_langchain_provider(
    binding: ModelBinding, *, artifacts: ModelArtifacts, credentials: ModelCredentials,
    tool_artifacts: Mapping[str, bytes], streaming: bool = False,
    http_transport: httpx.AsyncBaseTransport | None = None,
    max_response_bytes: int = 8 * 1024 * 1024,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> GenericOpenAIProvider | GenericDeepSeekProvider:
    """Construct without I/O; supplied HTTP ownership transfers on successful return.

    The returned Provider is also the pure GenericRequestMeter projector. The
    caller must bind identical profile, thinking, exposure and streaming settings
    to measurement and dispatch, then close the Provider even if never sent.
    """
    validate_model_binding(binding)
    if binding.profile["adapter_version"] != ADAPTER_VERSION:
        raise ProviderProtocolError("MODEL_BINDING_MISMATCH")
    implementation = GenericOpenAIProvider if binding.profile["provider_id"] == "openai" else GenericDeepSeekProvider
    return implementation(binding, artifacts=artifacts, credentials=credentials, tool_artifacts=tool_artifacts,
        transport=LangChainTransport(http_transport=http_transport, streaming=streaming,
                                     max_response_bytes=max_response_bytes, clock=clock))
