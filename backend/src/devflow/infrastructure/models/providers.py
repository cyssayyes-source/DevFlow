"""Frozen-v2 provider protocol mapping and opaque continuation verification.

The SDK receives one request, while budgeting, retries, acceptance and retirement stay
with ModelGateway. Generic tool catalogs require the next published contract.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from collections.abc import Mapping
from datetime import datetime, timezone
from dataclasses import replace
import hashlib
import json
import re
from typing import Any, Protocol

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from contracts.modules_v2 import (
    validate_model_input, validate_model_output, validate_module_request,
    validate_module_response,
)
from contracts.validation import ContractError, loads, validate
from devflow.application.models.ports import (
    JsonObject, ModelArtifacts, ModelBinding, ModelCredentials, ModelToolSchemas,
    ProviderCancelled, ToolSchema,
)
from devflow.application.models.request_projection import build_request_payload

from .sdk_transport import OpenAISDKTransport, ProviderTransportError, ResponseCancelled, _join_close
from .retry_advice import encode_retry_advice
from .documents import validate_model_binding
from .streaming import StreamCancelled, StreamProtocolError, StreamResponse, verify_stream_replay


MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
SCHEMA = "https://schemas.devflow.invalid/v2/modules.schema.json"


class ProviderProtocolError(ContractError):
    def __init__(self, code: str) -> None:
        super().__init__("Provider boundary rejected", code)


class ProviderTransport(Protocol):
    async def send(
        self, binding: ModelBinding, secret: str, payload: JsonObject, *, timeout: float
    ) -> JsonObject | StreamResponse: ...

    async def aclose(self) -> None: ...


def _encode(value: Any) -> bytes:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ProviderProtocolError("MODEL_RESPONSE_INVALID") from None
    if len(encoded) > MAX_ARTIFACT_BYTES:
        raise ProviderProtocolError("MODEL_PAYLOAD_TOO_LARGE")
    loads(encoded)
    return encoded


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _contains_secret(value: Any, secret: str) -> bool:
    if type(value) is str:
        return secret in value
    if type(value) is list:
        return any(_contains_secret(item, secret) for item in value)
    if type(value) is dict:
        return any(secret in key or _contains_secret(item, secret) for key, item in value.items())
    return False


def _inline_schema(value: Any) -> bool:
    if type(value) is dict:
        return not ({"$ref", "$dynamicRef"} & value.keys()) and all(_inline_schema(item) for item in value.values())
    if type(value) is list:
        return all(_inline_schema(item) for item in value)
    return True


def _unknown_usage() -> JsonObject:
    return {"input_tokens": None, "output_tokens": None, "cached_input_tokens": None, "measurement_quality": "unknown"}


def _usage(response: JsonObject, profile: str) -> JsonObject:
    raw = response.get("usage")
    if not isinstance(raw, dict):
        return _unknown_usage()
    if profile == "openai.responses.v1":
        input_tokens, output_tokens = raw.get("input_tokens"), raw.get("output_tokens")
        details = raw.get("input_tokens_details")
        cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
    else:
        input_tokens, output_tokens = raw.get("prompt_tokens"), raw.get("completion_tokens")
        cached = raw.get("prompt_cache_hit_tokens", 0)
    if (type(input_tokens) is not int or type(output_tokens) is not int or type(cached) is not int
            or min(input_tokens, output_tokens, cached) < 0):
        return _unknown_usage()
    if cached > input_tokens:
        raise ProviderProtocolError("MODEL_USAGE_INVALID")
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "cached_input_tokens": cached, "measurement_quality": "measured"}


class _Provider:
    api_profile: str
    provider_id: str

    def __init__(
        self, binding: ModelBinding, *, artifacts: ModelArtifacts,
        credentials: ModelCredentials, tool_schemas: ModelToolSchemas,
        transport: ProviderTransport | None = None,
    ) -> None:
        try:
            validate_model_binding(binding)
        except (ContractError, TypeError, ValueError):
            raise ProviderProtocolError("MODEL_BINDING_INVALID") from None
        if (
            binding.profile["api_profile"] != self.api_profile
            or binding.profile["provider_id"] != self.provider_id
        ):
            raise ProviderProtocolError("MODEL_BINDING_INVALID")
        self._binding = deepcopy(binding)
        self._artifacts, self._credentials, self._tools = artifacts, credentials, tool_schemas
        self._transport = transport if transport is not None else OpenAISDKTransport()
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        self._closed = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._transport.aclose())
        await _join_close(self._close_task)

    async def _read(self, reference: JsonObject) -> bytes:
        self._validate_reference(reference)
        content = await self._artifacts.read(deepcopy(reference))
        return self._verify_content(reference, content)

    @staticmethod
    def _validate_reference(reference: JsonObject) -> None:
        validate("tools.schema.json", reference, "ArtifactRef")
        if reference["classification"] != "restricted_raw" or reference["size_bytes"] > MAX_ARTIFACT_BYTES:
            raise ProviderProtocolError("MODEL_ARTIFACT_INVALID")

    @classmethod
    def _verify_content(cls, reference: JsonObject, content: bytes) -> bytes:
        cls._validate_reference(reference)
        if type(content) is not bytes or len(content) != reference["size_bytes"] or _hash(content) != reference["sha256"]:
            raise ProviderProtocolError("MODEL_ARTIFACT_INVALID")
        return content

    async def _write(self, content: bytes) -> JsonObject:
        reference = await self._artifacts.write(content, classification="restricted_raw")
        validate("tools.schema.json", reference, "ArtifactRef")
        if reference["classification"] != "restricted_raw" or reference["size_bytes"] != len(content) or reference["sha256"] != _hash(content):
            raise ProviderProtocolError("MODEL_ARTIFACT_INVALID")
        return deepcopy(reference)

    def _schemas(self, request: JsonObject) -> tuple[list[ToolSchema], JsonObject]:
        schemas = []
        mapping: JsonObject = {}
        for tool in request["step"]["tools"]:
            schema = deepcopy(self._tools.resolve(tool["name"], tool["version"]))
            if (schema.name, schema.version) != (tool["name"], tool["version"]) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", schema.provider_name):
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            if schema.provider_name in mapping:
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            encoded_schema = _encode(schema.parameters)
            if (
                type(schema.parameters) is not dict or schema.parameters.get("type") != "object"
                or len(encoded_schema) > 65536 or not _inline_schema(schema.parameters)
                or type(schema.description) is not str or len(schema.description) > 1024
            ):
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
            try:
                Draft202012Validator.check_schema(schema.parameters)
            except SchemaError:
                raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID") from None
            schemas.append(schema)
            mapping[schema.provider_name] = deepcopy(tool)
        return schemas, mapping

    def _calls(self, calls: list[JsonObject], mapping: JsonObject) -> list[JsonObject]:
        output = []
        seen: set[str] = set()
        if len(calls) > 6:
            raise ProviderProtocolError("MODEL_TOOL_CALL_LIMIT")
        for call in calls:
            identifier, name, raw_arguments = call.get("id"), call.get("name"), call.get("arguments")
            if type(identifier) is not str or not identifier or len(identifier) > 256 or identifier in seen:
                raise ProviderProtocolError("MODEL_TOOL_CALL_INVALID")
            if type(name) is not str or name not in mapping or type(raw_arguments) is not str:
                raise ProviderProtocolError("MODEL_TOOL_CALL_INVALID")
            arguments = loads(raw_arguments)
            if type(arguments) is not dict:
                raise ProviderProtocolError("MODEL_TOOL_ARGUMENTS_INVALID")
            tool = mapping[name]
            self._tools.validate_arguments(tool["name"], tool["version"], arguments)
            output.append({"provider_call_id": identifier, "invocation": {**tool, "arguments": arguments}})
            seen.add(identifier)
        return output

    def _decode(self, response: JsonObject, mapping: JsonObject) -> tuple[str, list[JsonObject], str]:
        raise NotImplementedError

    async def _history(self, bundle: JsonObject) -> list[JsonObject]:
        artifacts: dict[str, bytes] = {}
        for wrapper in bundle["messages"]:
            continuation = wrapper["continuation_ref"]
            if continuation is None:
                continue
            reference = continuation["artifact"]
            content = await self._read(reference)
            artifacts[reference["artifact_id"]] = content
            envelope = loads(content)
            if isinstance(envelope, dict) and isinstance(envelope.get("transport"), dict):
                raw_ref = envelope["transport"].get("raw_ref")
                self._validate_reference(raw_ref)
                artifacts[raw_ref["artifact_id"]] = await self._read(raw_ref)
        return self.project_history(bundle, artifacts=artifacts)

    def project_history(
        self, bundle: JsonObject, *, artifacts: Mapping[str, bytes],
    ) -> list[JsonObject]:
        """Verify and map preloaded continuation bytes without reads or requests."""
        validate_model_input(bundle)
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
            message = wrapper["message"]
            continuation = wrapper["continuation_ref"]
            if continuation is not None:
                envelope = loads(read(continuation["artifact"]))
                if type(envelope) is not dict or set(envelope) not in ({"codec", "source", "mapping", "response"}, {"codec", "source", "mapping", "response", "transport"}):
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                expected_source = {key: value for key, value in continuation.items() if key != "artifact"}
                version = 2 if "transport" in envelope else 1
                if envelope["codec"] != self.api_profile + f".continuation.{version}" or envelope["source"] != expected_source:
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                if version == 2:
                    transport = envelope["transport"]
                    if (type(transport) is not dict or set(transport) != {"raw_ref", "terminal_seen", "done_seen", "error_code", "truncated"}
                        or transport["terminal_seen"] is not True or transport["error_code"] is not None
                        or transport["truncated"] is not False
                        or type(transport["done_seen"]) is not bool
                        or (self.provider_id == "deepseek" and not transport["done_seen"])):
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                    raw = read(transport["raw_ref"])
                    try:
                        verify_stream_replay(self.api_profile, raw, envelope["response"])
                    except StreamProtocolError:
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID") from None
                if type(envelope["response"]) is not dict or type(envelope["mapping"]) is not dict:
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                for name, tool in envelope["mapping"].items():
                    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                    if type(tool) is not dict or set(tool) != {"name", "version"} or type(tool["name"]) is not str or type(tool["version"]) is not int:
                        raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                text, calls, finish = self._decode(envelope["response"], envelope["mapping"])
                if finish not in {"stop", "tool_calls"} or text != message["content"] or calls != message["tool_calls"]:
                    raise ProviderProtocolError("MODEL_CONTINUATION_INVALID")
                if self.provider_id == "openai":
                    history.extend(deepcopy(envelope["response"]["output"]))
                else:
                    history.append(deepcopy(envelope["response"]["choices"][0]["message"]))
                continue
            if message["role"] == "assistant" and (message["tool_calls"] or self._binding.thinking):
                raise ProviderProtocolError("MODEL_CONTINUATION_REQUIRED")
            if message["role"] == "tool":
                result = json.dumps({"outcome": message["tool_outcome"], "content": message["content"]}, ensure_ascii=False, separators=(",", ":"))
                history.append(
                    {"type": "function_call_output", "call_id": message["tool_call_id"], "output": result}
                    if self.provider_id == "openai" else
                    {"role": "tool", "tool_call_id": message["tool_call_id"], "content": result}
                )
            else:
                history.append({"role": message["role"], "content": message["content"]})
        return history

    def project_request(
        self, bundle: JsonObject, *, artifacts: Mapping[str, bytes],
        tools: tuple[JsonObject, ...], max_output_tokens: int,
    ) -> JsonObject:
        """Project a bounded request using the same binding and schema checks."""
        if type(tools) is not tuple:
            raise ProviderProtocolError("MODEL_TOOL_EXPOSURE_INVALID")
        step = {"tools": deepcopy(list(tools)), "max_output_tokens": max_output_tokens}
        for field in ("tools", "max_output_tokens"):
            validate(SCHEMA + "#/$defs/ModelStepRequest/properties/" + field, step[field])
        history = self.project_history(bundle, artifacts=artifacts)
        schemas, _ = self._schemas({"step": step})
        return self._payload(history, schemas, {"step": step})

    async def request(self, request: JsonObject) -> JsonObject:
        if self._closed:
            raise ProviderProtocolError("MODEL_PROVIDER_CLOSED")
        request = deepcopy(request)
        self._validate_request(request)
        step = request["step"]
        if step["model_profile"] != self._binding.profile or request["credential_ref"] != self._binding.credential_ref:
            raise ProviderProtocolError("MODEL_BINDING_MISMATCH")
        bundle = loads(await self._read(step["input_ref"]))
        self._validate_input(bundle, step)
        payload, mapping = await self._prepare_request(bundle, request)
        secret = await self._credentials.resolve(deepcopy(self._binding))
        if type(secret) is not str or not secret or any(char in secret for char in "\r\n"):
            raise ProviderProtocolError("MODEL_CREDENTIAL_INVALID")
        if _contains_secret(payload, secret):
            raise ProviderProtocolError("MODEL_SECRET_IN_INPUT")
        result: JsonObject = {
            **self._result_fields(step),
            "status": "failed", "context": deepcopy(step["context"]), "model_profile": deepcopy(step["model_profile"]),
            "model_step_id": step["model_step_id"], "attempt_id": request["attempt_id"],
            "attempt_no": request["attempt_no"], "execution_epoch": request["execution_epoch"],
            "response_complete": False, "local_finished_at": "", "finish_reason": "error",
            "response_ref": None, "continuation_ref": None, "usage": _unknown_usage(), "error_code": "MODEL_RESPONSE_INVALID",
        }
        cancellation = False
        received_error: str | None = None
        stream_metadata = None
        retry_after = None
        try:
            async with asyncio.timeout(step["timeout_seconds"]) as timer:
                try:
                    response = await self._transport.send(deepcopy(self._binding), secret, payload, timeout=step["timeout_seconds"])
                except StreamCancelled as exc:
                    cancellation = not timer.expired()
                    response = replace(exc.evidence, error_code="MODEL_CANCELLED" if cancellation else "MODEL_TIMEOUT")
                except ResponseCancelled as exc:
                    cancellation = not timer.expired()
                    received_error = "MODEL_CANCELLED" if cancellation else "MODEL_TIMEOUT"
                    response = exc.response
            if isinstance(response, StreamResponse):
                evidence = response
                response = evidence.response
                if evidence.error_code == "MODEL_SECRET_IN_RESPONSE" or secret.encode() in evidence.raw_bytes or _contains_secret(response, secret):
                    raise ProviderProtocolError("MODEL_SECRET_IN_RESPONSE")
                stream_metadata = {
                    "raw_ref": await self._write(evidence.raw_bytes),
                    "terminal_seen": evidence.terminal_seen, "done_seen": evidence.done_seen,
                    "error_code": evidence.error_code, "truncated": evidence.truncated,
                }
                result["response_ref"] = await self._write(_encode({"codec": self.api_profile + ".evidence.2", "response": response, "transport": stream_metadata}))
                result["usage"] = _usage(response, self.api_profile)
                if evidence.error_code is not None:
                    raise ProviderProtocolError(evidence.error_code)
                if (
                    evidence.terminal_seen is not True or evidence.truncated is not False
                    or type(evidence.done_seen) is not bool
                    or (self.provider_id == "deepseek" and not evidence.done_seen)
                ):
                    raise ProviderProtocolError("MODEL_STREAM_INCOMPLETE")
                try:
                    verify_stream_replay(self.api_profile, evidence.raw_bytes, response)
                except StreamProtocolError as exc:
                    raise ProviderProtocolError(exc.code) from None
            if type(response) is not dict:
                raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
            _encode(response)
            if _contains_secret(response, secret):
                raise ProviderProtocolError("MODEL_SECRET_IN_RESPONSE")
            result["usage"] = _usage(response, self.api_profile)
            if stream_metadata is None:
                result["response_ref"] = await self._write(_encode({"codec": self.api_profile + ".evidence.1", "response": response}))
            if received_error is not None:
                raise ProviderProtocolError(received_error)
            text, calls, finish = self._decode(response, mapping)
            if finish not in {"stop", "tool_calls"}:
                result.update(finish_reason=finish, error_code="MODEL_RESPONSE_INCOMPLETE")
            else:
                source = {
                    "schema_version": self._continuation_version, **self._boundary_fields(step),
                    "model_profile": deepcopy(step["model_profile"]),
                    "source_run_id": step["context"]["run_id"], "source_model_step_id": step["model_step_id"],
                    "source_attempt_id": request["attempt_id"],
                }
                continuation_body = {"codec": self._continuation_codec(stream_metadata is not None), "source": source, "mapping": mapping, "response": response}
                if stream_metadata is not None:
                    continuation_body["transport"] = stream_metadata
                continuation = {**source, "artifact": await self._write(_encode(continuation_body))}
                output = {
                    **self._boundary_fields(step),
                    "schema_version": 2, "context": deepcopy(step["context"]), "model_profile": deepcopy(step["model_profile"]),
                    "model_step_id": step["model_step_id"], "attempt_id": request["attempt_id"], "finish_reason": finish,
                    "message": {
                        "message": {"role": "assistant", "content": text, "tool_calls": calls, "tool_call_id": None, "tool_outcome": None},
                        "provenance": {
                            "source_model_step_id": step["model_step_id"], "source_attempt_id": request["attempt_id"],
                            "source_input_entry_id": None, "based_input_seq": step["context"]["based_input_seq"],
                            "context_revision": step["context"]["context_revision"], "usage_class": "process", "superseded_reason": None,
                        }, "continuation_ref": continuation,
                    },
                }
                self._validate_output(output, request)
                result.update(status="completed", response_complete=True, finish_reason=finish,
                              response_ref=await self._write(_encode(output)), continuation_ref=continuation, error_code=None)
        except (ProviderTransportError, ProviderProtocolError) as exc:
            result["error_code"] = exc.code
            if isinstance(exc, ProviderTransportError):
                retry_after = exc.retry_after
            if exc.code in {"MODEL_TIMEOUT", "MODEL_CONNECTION_ERROR"}:
                result["status"] = "unknown"
        except asyncio.CancelledError:
            cancellation = True
            result["error_code"] = "MODEL_CANCELLED"
        except ContractError:
            result["error_code"] = "MODEL_RESPONSE_INVALID"
        except TimeoutError:
            result.update(status="unknown", error_code="MODEL_TIMEOUT")
        finally:
            secret = ""
        if cancellation:
            result.update(status="cancelled", response_complete=False, finish_reason="cancelled", continuation_ref=None, error_code="MODEL_CANCELLED")
        result["local_finished_at"] = datetime.now(timezone.utc).isoformat()
        if retry_after is not None and not cancellation:
            result["response_ref"] = await self._write(encode_retry_advice(retry_after, request=request, result=result))
        self._validate_result(result, request)
        if cancellation:
            raise ProviderCancelled(result)
        return result

    _continuation_version = 1

    async def _prepare_request(self, bundle: JsonObject, request: JsonObject) -> tuple[JsonObject, JsonObject]:
        schemas, mapping = self._schemas(request)
        return self._payload(await self._history(bundle), schemas, request), mapping

    def _continuation_codec(self, streaming: bool) -> str:
        return self.api_profile + f".continuation.{2 if streaming else 1}"

    def _boundary_fields(self, step: JsonObject) -> JsonObject:
        return {}

    def _result_fields(self, step: JsonObject) -> JsonObject:
        return self._boundary_fields(step)

    def _validate_request(self, request: JsonObject) -> None:
        validate_module_request("model.request", request)

    def _validate_input(self, bundle: JsonObject, step: JsonObject) -> None:
        validate_model_input(bundle, request=step)

    def _validate_output(self, output: JsonObject, request: JsonObject) -> None:
        validate_model_output(output, request=request)

    def _validate_result(self, result: JsonObject, request: JsonObject) -> None:
        validate_module_response("model.request", result, request=request)

    def _payload(self, history: list[JsonObject], schemas: list[ToolSchema], request: JsonObject) -> JsonObject:
        return build_request_payload(
            self._binding, history, schemas, max_output_tokens=request["step"]["max_output_tokens"],
        )


class OpenAIProvider(_Provider):
    api_profile, provider_id = "openai.responses.v1", "openai"

    def _decode(self, response: JsonObject, mapping: JsonObject) -> tuple[str, list[JsonObject], str]:
        if response.get("status") != "completed":
            reason = response.get("incomplete_details") or {}
            if type(reason) is not dict:
                raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
            return "", [], "length" if reason.get("reason") == "max_output_tokens" else "unknown"
        output = response.get("output")
        if type(output) is not list or not output:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        text: list[str] = []
        calls = []
        for item in output:
            if type(item) is not dict:
                raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
            if item.get("type") == "function_call":
                if item.get("status") not in (None, "completed"):
                    return "", [], "unknown"
                calls.append({"id": item.get("call_id"), "name": item.get("name"), "arguments": item.get("arguments")})
            elif item.get("type") == "message":
                if item.get("role") != "assistant" or item.get("status") not in (None, "completed") or type(item.get("content")) is not list:
                    raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
                for content in item["content"]:
                    if type(content) is not dict:
                        raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
                    if content.get("type") == "output_text" and type(content.get("text")) is str:
                        text.append(content["text"])
                    elif content.get("type") == "refusal":
                        return "", [], "content_filter"
                    else:
                        raise ProviderProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
            elif item.get("type") == "reasoning":
                if type(item.get("encrypted_content")) is not str or not item["encrypted_content"]:
                    raise ProviderProtocolError("MODEL_CONTINUATION_REQUIRED")
            else:
                raise ProviderProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
        parsed = self._calls(calls, mapping)
        if not text and not parsed:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        return "".join(text), parsed, "tool_calls" if parsed else "stop"


class DeepSeekProvider(_Provider):
    api_profile, provider_id = "deepseek.chat-completions.v1", "deepseek"

    def _decode(self, response: JsonObject, mapping: JsonObject) -> tuple[str, list[JsonObject], str]:
        choices = response.get("choices")
        if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        choice = choices[0]
        finish = choice.get("finish_reason")
        if type(finish) is not str:
            return "", [], "unknown"
        if finish not in {"stop", "tool_calls"}:
            return "", [], finish if finish in {"length", "content_filter"} else "unknown"
        message = choice.get("message")
        if type(message) is not dict or message.get("role") != "assistant":
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        content = message.get("content")
        if content is not None and type(content) is not str:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        calls = message.get("tool_calls")
        if calls is None:
            calls = []
        if type(calls) is not list:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        normalized = []
        for call in calls:
            if type(call) is not dict or call.get("type") != "function" or type(call.get("function")) is not dict:
                raise ProviderProtocolError("MODEL_CAPABILITY_UNAVAILABLE")
            normalized.append({"id": call.get("id"), **call["function"]})
        parsed = self._calls(normalized, mapping)
        if (finish == "tool_calls") != bool(parsed):
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        if self._binding.thinking and "reasoning_content" not in message:
            raise ProviderProtocolError("MODEL_CONTINUATION_REQUIRED")
        if "reasoning_content" in message and message["reasoning_content"] is not None and type(message["reasoning_content"]) is not str:
            raise ProviderProtocolError("MODEL_RESPONSE_INVALID")
        return content or "", parsed, finish
