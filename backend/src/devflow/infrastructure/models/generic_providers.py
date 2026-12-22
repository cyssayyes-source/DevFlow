"""Candidate model-v2 adapters over immutable, preloaded tool material.

Runtime owns artifact read authorization, original step bindings and admission.
These adapters parse calls and replay evidence; they never execute a tool.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import asyncio
import hashlib
import json
from typing import cast

from contracts.validation import loads
from devflow.application.models.ports import JsonObject, ModelArtifacts, ModelBinding, ModelCredentials
from devflow.application.models.request_projection import build_request_payload
from devflow.tools.types import ArtifactRef, ModelToolExposure, ToolAvailability, ToolRef
from devflow.tools.registry import ToolRegistry, VerifiedProviderExposure
from devflow.tools.validation import canonical_bytes, read_artifact, validate_harness

from . import documents_v2
from .documents import validate_model_binding
from .providers import DeepSeekProvider, OpenAIProvider, ProviderProtocolError, ProviderTransport, _Provider
from .sdk_transport import OpenAISDKTransport
from .streaming import StreamProtocolError, verify_stream_replay
from .tool_projection import FixedToolProjection


_BOUNDARY_KEYS = ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")


class _GenericProvider(_Provider):
    _continuation_version = 2
    # project_history concatenates independent message expansions. Removing a
    # whole replay group changes neither the remaining items nor the envelope.
    independent_history_items = True

    def __init__(
        self, binding: ModelBinding, *, artifacts: ModelArtifacts,
        credentials: ModelCredentials, tool_artifacts: Mapping[str, bytes],
        transport: ProviderTransport | None = None,
    ) -> None:
        validate_model_binding(binding)
        if (binding.profile["api_profile"] != self.api_profile
                or binding.profile["provider_id"] != self.provider_id):
            raise ProviderProtocolError("MODEL_BINDING_INVALID")
        if not isinstance(tool_artifacts, Mapping) or len(tool_artifacts) > 4096:
            raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
        material: dict[str, bytes] = {}
        total = 0
        for identifier, content in tool_artifacts.items():
            if (type(identifier) is not str or not identifier or len(identifier) > 256
                    or type(content) is not bytes or len(content) > 1_048_576):
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            total += len(content)
            if total > 32 * 1024 * 1024:
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            material[identifier] = content

        def reader(reference: ArtifactRef, maximum: int) -> bytes:
            try:
                data = material[reference["artifact_id"]]
            except KeyError:
                raise ProviderProtocolError("MODEL_TOOL_MATERIAL_REQUIRED") from None
            if len(data) > maximum:
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            return data

        def unavailable(tool: ToolRef) -> ToolAvailability:
            raise ProviderProtocolError("MODEL_AVAILABILITY_NOT_AUTHORITY")

        self._binding = deepcopy(binding)
        self._artifacts, self._credentials = artifacts, credentials
        self._transport = transport if transport is not None else OpenAISDKTransport()
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None
        self._reader = reader
        self._registry = ToolRegistry(reader, unavailable)
        self._projection = FixedToolProjection(self._binding.profile, self._registry.schemas)

    def _boundary_fields(self, step: JsonObject) -> JsonObject:
        return {"contract_version": "model.v2", **{key: deepcopy(step[key]) for key in _BOUNDARY_KEYS}}

    def _continuation_codec(self, streaming: bool) -> str:
        return self.api_profile + f".model-v2.continuation.{2 if streaming else 1}"

    def _validate_request(self, request: JsonObject) -> None:
        documents_v2.validate_model_document("ModelAttemptRequest", request)

    def _validate_input(self, bundle: JsonObject, step: JsonObject) -> None:
        documents_v2.validate_model_input(bundle, request=step)

    def _validate_output(self, output: JsonObject, request: JsonObject) -> None:
        documents_v2.validate_model_document("ModelOutput", output, request=request)

    def _validate_result(self, result: JsonObject, request: JsonObject) -> None:
        documents_v2.validate_model_document("ModelAttemptResult", result, request=request)

    def _exposure(self, binding: JsonObject) -> tuple[VerifiedProviderExposure, ...]:
        reference = binding["tool_exposure_ref"]
        raw = read_artifact(self._reader, reference, 262_144)
        if hashlib.sha256(raw).hexdigest() != binding["tool_exposure_digest"]:
            raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
        exposure = loads(raw)
        validate_harness("ModelToolExposure", exposure)
        if (exposure["catalog"] != binding["tool_catalog"]
                or exposure["role"] != binding["role"]
                or exposure["profile_digest"] != self._projection.profile_digest):
            raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
        for entry in exposure["entries"]:
            self._registry.register(entry["tool"])
        return self._registry.provider_exposures(
            cast(ModelToolExposure, exposure), expected_profile_digest=self._projection.profile_digest,
            verify_projection=self._projection.verify_projection,
        )

    @staticmethod
    def _mapping(verified: tuple[VerifiedProviderExposure, ...]) -> JsonObject:
        return {entry.provider_name: deepcopy(entry.tool) for entry in verified}

    def _calls(self, calls: list[JsonObject], mapping: JsonObject) -> list[JsonObject]:
        if len(calls) > 6:
            raise ProviderProtocolError("MODEL_TOOL_CALL_LIMIT")
        output: list[JsonObject] = []
        seen: set[str] = set()
        for call in calls:
            identifier, name, raw_arguments = call.get("id"), call.get("name"), call.get("arguments")
            if (type(identifier) is not str or not identifier or len(identifier) > 256
                    or identifier in seen or type(name) is not str or name not in mapping
                    or type(raw_arguments) is not str):
                raise ProviderProtocolError("MODEL_TOOL_CALL_INVALID")
            tool = cast(ToolRef, mapping[name])
            definition = self._registry.definition(tool)
            if len(raw_arguments.encode("utf-8")) > definition["limits"]["max_argument_bytes"]:
                raise ProviderProtocolError("MODEL_TOOL_ARGUMENTS_INVALID")
            arguments = loads(raw_arguments)
            if type(arguments) is not dict:
                raise ProviderProtocolError("MODEL_TOOL_ARGUMENTS_INVALID")
            self._registry.schemas.validate(
                definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"],
            )
            output.append({"provider_call_id": identifier, "provider_name": name,
                           "invocation": {"tool": deepcopy(tool), "arguments": arguments}})
            seen.add(identifier)
        return output

    def _generic_payload(
        self, history: list[JsonObject], verified: tuple[VerifiedProviderExposure, ...],
        max_output_tokens: int,
    ) -> JsonObject:
        payload = build_request_payload(self._binding, history, (), max_output_tokens=max_output_tokens)
        if verified:
            payload["tools"] = [deepcopy(item.schema) for item in verified]
            if self.provider_id == "openai":
                payload["parallel_tool_calls"] = False
        return payload

    async def _prepare_request(self, bundle: JsonObject, request: JsonObject) -> tuple[JsonObject, JsonObject]:
        verified = self._exposure(request["step"])
        history = await self._history(bundle)
        return self._generic_payload(history, verified, request["step"]["max_output_tokens"]), self._mapping(verified)

    def project_request(
        self, bundle: JsonObject, *, artifacts: Mapping[str, bytes],
        max_output_tokens: int, tools: tuple[JsonObject, ...] = (),
    ) -> JsonObject:
        if tools:
            raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
        documents_v2.validate_model_document("ModelInputBundle", bundle)
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 1_048_576:
            raise ProviderProtocolError("MODEL_BINDING_INVALID")
        verified = self._exposure(bundle)
        return self._generic_payload(self.project_history(bundle, artifacts=artifacts), verified, max_output_tokens)

    def project_history(self, bundle: JsonObject, *, artifacts: Mapping[str, bytes]) -> list[JsonObject]:
        documents_v2.validate_model_document("ModelInputBundle", bundle)
        if bundle["model_profile"] != self._binding.profile:
            raise ProviderProtocolError("MODEL_BINDING_MISMATCH")

        def read(reference: JsonObject) -> bytes:
            self._validate_reference(reference)
            try:
                content = artifacts[reference["artifact_id"]]
            except KeyError:
                raise ProviderProtocolError("MODEL_CONTINUATION_REQUIRED") from None
            return self._verify_content(reference, content)

        history: list[JsonObject] = []
        for wrapper in bundle["messages"]:
            message, continuation = wrapper["message"], wrapper["continuation_ref"]
            if continuation is not None:
                envelope = loads(read(continuation["artifact"]))
                if (type(envelope) is not dict or set(envelope) not in (
                    {"codec", "source", "mapping", "response"},
                    {"codec", "source", "mapping", "response", "transport"},
                )):
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                streaming = "transport" in envelope
                source = {key: value for key, value in continuation.items() if key != "artifact"}
                if (envelope["codec"] != self._continuation_codec(streaming)
                        or canonical_bytes(envelope["source"]) != canonical_bytes(source)):
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                mapping = self._mapping(self._exposure(continuation))
                if canonical_bytes(envelope["mapping"]) != canonical_bytes(mapping):
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                if type(envelope["response"]) is not dict:
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                if streaming:
                    transport = envelope["transport"]
                    if (type(transport) is not dict or set(transport) != {
                        "raw_ref", "terminal_seen", "done_seen", "error_code", "truncated",
                    } or transport["terminal_seen"] is not True or transport["truncated"] is not False
                        or transport["error_code"] is not None or type(transport["done_seen"]) is not bool
                        or (self.provider_id == "deepseek" and not transport["done_seen"])):
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                    try:
                        verify_stream_replay(self.api_profile, read(transport["raw_ref"]), envelope["response"])
                    except StreamProtocolError:
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID") from None
                text, calls, finish = self._decode(envelope["response"], mapping)
                if (finish not in {"stop", "tool_calls"} or text != message["content"]
                        or canonical_bytes(calls) != canonical_bytes(message["tool_calls"])):
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                if self.provider_id == "openai":
                    history.extend(deepcopy(envelope["response"]["output"]))
                else:
                    history.append(deepcopy(envelope["response"]["choices"][0]["message"]))
            elif message["role"] == "assistant" and (message["tool_calls"] or self._binding.thinking):
                raise ProviderProtocolError("MODEL_CONTINUATION_REQUIRED")
            elif message["role"] == "tool":
                result = json.dumps({"outcome": message["tool_outcome"], "content": message["content"]},
                                    ensure_ascii=False, separators=(",", ":"))
                history.append(
                    {"type": "function_call_output", "call_id": message["tool_call_id"], "output": result}
                    if self.provider_id == "openai" else
                    {"role": "tool", "tool_call_id": message["tool_call_id"], "content": result}
                )
            else:
                history.append({"role": message["role"], "content": message["content"]})
        return history


class GenericOpenAIProvider(_GenericProvider, OpenAIProvider):
    """OpenAI Responses using the independent candidate model-v2 boundary."""


class GenericDeepSeekProvider(_GenericProvider, DeepSeekProvider):
    """DeepSeek Chat Completions using the candidate model-v2 boundary."""
