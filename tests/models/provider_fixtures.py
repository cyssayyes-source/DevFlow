"""Synthetic factories shared by the offline provider replacement assertions."""

import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError, loads
from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider
from devflow.application.models.ports import ModelBinding, ToolSchema


PROVIDERS = ("openai", "deepseek")
RESPONSES = loads((Path(__file__).with_name("fixtures") / "profiles.json").read_bytes())


def profile(provider):
    return {
        "provider_id": provider, "model_id": "configured-model", "config_version": 1,
        "adapter_version": "b0_fixture_1", "capability_version": "nonstream_fixture_1",
        "api_profile": "openai.responses.v1" if provider == "openai" else "deepseek.chat-completions.v1",
    }


def wrapper(role="user", *, content="Inspect README", **fields):
    return {
        "message": {"role": role, "content": content, "tool_calls": [], "tool_call_id": None, "tool_outcome": None, **fields},
        "provenance": {"source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                       "based_input_seq": None, "context_revision": None, "usage_class": "process", "superseded_reason": None},
        "continuation_ref": None,
    }


class MemoryArtifacts:
    def __init__(self):
        self.contents = {}

    async def write(self, content, *, classification):
        identifier = f"artifact_{len(self.contents)}"
        self.contents[identifier] = content
        return {"artifact_id": identifier, "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content), "classification": classification}

    async def read(self, reference):
        return self.contents[reference["artifact_id"]]


class Credentials:
    def __init__(self):
        self.bindings = []

    async def resolve(self, binding):
        self.bindings.append(binding)
        return "fixture-test-secret"


class Schemas:
    def resolve(self, name, version):
        if (name, version) != ("read_file", 1):
            raise ContractError("Unknown fixture tool")
        return ToolSchema(name, version, "frozen_read", "Read a bounded file range", {
            "type": "object", "additionalProperties": False,
            "properties": {"path": {"type": "string"}, "start_line": {"type": "integer"}, "max_lines": {"type": "integer"}},
            "required": ["path", "start_line", "max_lines"],
        })

    def validate_arguments(self, name, version, arguments):
        validate_tool_arguments(name, version, arguments)


class FixtureTransport:
    def __init__(self, provider):
        self.response = deepcopy(RESPONSES[provider])
        self.calls = []
        self.error = None
        self.closed = False
        self.entered = asyncio.Event()
        self.release = None
        self.drained = False

    async def send(self, binding, secret, payload, *, timeout):
        self.calls.append((binding, payload, timeout))
        self.entered.set()
        try:
            if self.release is not None:
                await self.release.wait()
            if self.error is not None:
                raise self.error
            return deepcopy(self.response)
        finally:
            self.drained = True

    async def aclose(self):
        self.closed = True


async def make_provider(provider):
    artifacts, credentials, schemas = MemoryArtifacts(), Credentials(), Schemas()
    transport = FixtureTransport(provider)
    binding = ModelBinding("https://provider.test/v1", "credential_fixture", profile(provider), thinking=provider == "deepseek")
    implementation = OpenAIProvider if provider == "openai" else DeepSeekProvider
    adapter = implementation(binding, artifacts=artifacts, credentials=credentials, tool_schemas=schemas, transport=transport)
    context = {"run_id": "run_fixture", "workspace_id": "workspace_fixture", "execution_epoch": 1, "context_revision": 0, "based_input_seq": 0}
    bundle = {"schema_version": 2, "context": context, "model_profile": profile(provider), "messages": [wrapper()]}
    reference = await artifacts.write(json.dumps(bundle).encode(), classification="restricted_raw")
    request = {"step": {
        "context": context, "model_step_id": "step_fixture", "expected_step_version": 1,
        "input_ref": reference, "input_hash": reference["sha256"], "model_profile": profile(provider),
        "max_output_tokens": 4096, "timeout_seconds": 60, "tools": [{"name": "read_file", "version": 1}],
    }, "attempt_id": "attempt_fixture", "attempt_no": 1, "execution_epoch": 1,
        "request_id": "request_fixture", "budget_reservation_id": "budget_fixture", "credential_ref": "credential_fixture"}
    return adapter, request, artifacts, credentials, transport


async def continue_request(request, result, artifacts):
    output = loads(await artifacts.read(result["response_ref"]))
    request = deepcopy(request)
    request["step"]["model_step_id"] = "step_next"
    request["attempt_id"] = "attempt_next"
    bundle = {"schema_version": 2, "context": deepcopy(request["step"]["context"]), "model_profile": deepcopy(request["step"]["model_profile"]),
              "messages": [wrapper(), output["message"], wrapper("tool", content="File content", tool_call_id="call_fixture", tool_outcome="succeeded")]}
    reference = await artifacts.write(json.dumps(bundle).encode(), classification="restricted_raw")
    request["step"].update(input_ref=reference, input_hash=reference["sha256"])
    return request
