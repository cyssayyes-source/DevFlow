"""Protocol-specific fixtures for one offline Provider assertion set.

FixtureTransport isolates the Provider boundary. Actual ChatModel HTTP/stream
contracts remain in the models suites; these fixtures do not certify dispatch.
"""

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
import json
from unittest.mock import patch

from contracts import model_attempt_v1
from contracts.modules_v2 import validate_model_output, validate_module_response
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.attempt_providers import (
    ADAPTER_VERSION, AttemptDeepSeekProvider, AttemptOpenAIProvider,
)
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.application.models.ports import JsonObject, ModelProvider
from tests.models import generic_fixtures
from tests.models.generic_fixtures import continue_generic
from tests.models.provider_fixtures import (
    RESPONSES, Credentials, FixtureTransport, MemoryArtifacts, continue_request, make_provider,
)


@dataclass(frozen=True)
class ProviderCase:
    resources: tuple[ModelProvider, JsonObject, MemoryArtifacts, Credentials, FixtureTransport]
    expected_call: JsonObject
    validate_result: Callable[..., None]
    validate_output: Callable[..., None]
    continue_request: Callable[[JsonObject, JsonObject, MemoryArtifacts], Awaitable[JsonObject]]


def _frozen_result(value, *, request):
    validate_module_response("model.request", value, request=request)


def _generic_result(value, *, request):
    validate_model_document("ModelAttemptResult", value, request=request)


def _generic_output(value, *, request):
    validate_model_document("ModelOutput", value, request=request)


async def frozen_case(provider):
    resources = await make_provider(provider)
    expected = {"provider_call_id": "call_fixture", "invocation": {
        "name": "read_file", "version": 1,
        "arguments": {"path": "README.md", "start_line": 1, "max_lines": 5},
    }}
    return ProviderCase(resources, expected, _frozen_result, validate_model_output, continue_request)


async def generic_case(provider):
    adapter, request, artifacts, credentials, transport, material = await generic_fixtures.make_generic_provider(provider)
    return _generic_case(provider, adapter, request, artifacts, credentials, transport, material,
                         _generic_result, _generic_output)


async def attempt_case(provider):
    original_profile = generic_fixtures.profile

    def profile(name):
        return {**original_profile(name), "adapter_version": ADAPTER_VERSION}

    with patch.object(generic_fixtures, "profile", profile):
        original, request, artifacts, credentials, _, material = await generic_fixtures.make_generic_provider(provider)
    await original.aclose()
    request.update(contract_version=model_attempt_v1.CONTRACT_VERSION, attempt_no=101)
    transport = FixtureTransport(provider)
    implementation = AttemptOpenAIProvider if provider == "openai" else AttemptDeepSeekProvider
    adapter = implementation(original._binding, artifacts=artifacts, credentials=credentials,
                             tool_artifacts=material.artifacts.objects, transport=transport)
    return _generic_case(provider, adapter, request, artifacts, credentials, transport, material,
                         model_attempt_v1.validate_attempt_result, validate_attempt_output)


def _generic_case(provider, adapter, request, artifacts, credentials, transport, material,
                  result_validator, output_validator):
    transport.response = deepcopy(RESPONSES[provider])
    call = (transport.response["output"][1] if provider == "openai" else
            transport.response["choices"][0]["message"]["tool_calls"][0]["function"])
    arguments = {"text": "hello"}
    call.update(name="echo_fixed", arguments=json.dumps(arguments))
    expected = {"provider_call_id": "call_fixture", "provider_name": "echo_fixed",
                "invocation": {"tool": deepcopy(material.tool), "arguments": arguments}}
    return ProviderCase((adapter, request, artifacts, credentials, transport), expected,
                        result_validator, output_validator, continue_generic)
