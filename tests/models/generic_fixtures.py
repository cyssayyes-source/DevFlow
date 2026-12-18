"""Synthetic tool material for both model-v2 adapters and wire meters."""

from copy import deepcopy
import json

from contracts.validation import loads
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.tool_projection import FixedToolProjection
from devflow.application.models.ports import ModelBinding
from devflow.tools.validation import canonical_bytes
from tests.models.provider_fixtures import Credentials, FixtureTransport, MemoryArtifacts, profile, wrapper
from tests.tools.test_harness import HarnessFixture


def tool_response(provider, *, name="echo_fixed", arguments=None, call_id="call_fixture"):
    encoded = json.dumps({"text": "hello"} if arguments is None else arguments)
    if provider == "openai":
        return {"status": "completed", "output": [{"type": "function_call", "call_id": call_id,
                "name": name, "arguments": encoded, "status": "completed"}],
                "usage": {"input_tokens": 13, "output_tokens": 7}}
    return {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
            "reasoning_content": "private fixture reasoning", "tool_calls": [{"type": "function", "id": call_id,
            "function": {"name": name, "arguments": encoded}}]}}],
            "usage": {"prompt_tokens": 13, "completion_tokens": 7}}


async def make_generic_provider(provider, *, role="actor", fixture=None, name="echo_fixed", tool=None, expose_tools=None):
    fixture = HarnessFixture() if fixture is None else fixture
    artifacts, credentials = MemoryArtifacts(), Credentials()
    binding = ModelBinding("https://provider.test/v1", "credential_fixture", profile(provider), thinking=provider == "deepseek")
    projection = FixedToolProjection(binding.profile, fixture.registry.schemas)
    chosen_tool = fixture.tool if tool is None else tool
    definition = fixture.registry.definition(chosen_tool)
    exposure = {"catalog": deepcopy(fixture.catalog), "role": role, "profile_digest": projection.profile_digest,
                "entries": [{"provider_name": name, "tool": deepcopy(chosen_tool),
                "provider_schema_ref": fixture.artifacts.put(projection.project(name, definition))}]
                if (role == "actor" if expose_tools is None else expose_tools) else []}
    exposure_ref = fixture.artifacts.put(exposure)
    context = {"run_id": "run_fixture", "workspace_id": "workspace_fixture", "execution_epoch": 1,
               "context_revision": 0, "based_input_seq": 0}
    fields = {"contract_version": "model.v2", "role": role, "tool_catalog": deepcopy(fixture.catalog),
              "tool_exposure_ref": exposure_ref, "tool_exposure_digest": exposure_ref["sha256"]}
    bundle = {**deepcopy(fields), "schema_version": 2, "context": deepcopy(context),
              "model_profile": profile(provider), "messages": [wrapper()]}
    input_ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
    request = {"contract_version": "model.v2", "step": {**deepcopy(fields), "context": context,
               "model_step_id": "step_fixture", "expected_step_version": 1, "input_ref": input_ref,
               "input_hash": input_ref["sha256"], "model_profile": profile(provider),
               "max_output_tokens": 4096, "timeout_seconds": 60}, "attempt_id": "attempt_fixture",
               "attempt_no": 1, "execution_epoch": 1, "request_id": "request_fixture",
               "budget_reservation_id": "budget_fixture", "credential_ref": "credential_fixture"}
    transport = FixtureTransport(provider)
    transport.response = tool_response(provider, name=name)
    implementation = GenericOpenAIProvider if provider == "openai" else GenericDeepSeekProvider
    adapter = implementation(binding, artifacts=artifacts, credentials=credentials,
                             tool_artifacts=fixture.artifacts.objects, transport=transport)
    return adapter, request, artifacts, credentials, transport, fixture


async def continue_generic(request, result, artifacts):
    output = loads(await artifacts.read(result["response_ref"]))
    request = deepcopy(request)
    bundle = loads(await artifacts.read(request["step"]["input_ref"]))
    bundle["messages"] += [output["message"], wrapper("tool", content="Echoed hello",
                                                      tool_call_id="call_fixture", tool_outcome="succeeded")]
    request["step"]["model_step_id"] = "step_next"
    request["attempt_id"] = "attempt_next"
    ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
    request["step"].update(input_ref=ref, input_hash=ref["sha256"])
    return request
