"""Bounded offline model-domain codec, preserving frozen provider wire payloads."""

from __future__ import annotations

from dataclasses import asdict
import json
from typing import Any, NoReturn
from urllib.parse import urlsplit

from contracts.modules_v2 import (
    validate_continuation_ref, validate_model_input, validate_model_output,
    validate_module_request, validate_module_response,
)
from contracts.validation import ContractError, loads, validate
from devflow.application.models.ports import ModelBinding


MODEL_SCHEMA_URI = "https://schemas.devflow.invalid/model/v1/model.schema.json"
MAX_DOCUMENT_BYTES = 1_048_576
_KINDS = frozenset({
    "ModelProfile", "ModelBinding", "ModelStepRequest", "ModelAttemptRequest",
    "ModelAttemptResult", "ModelInputBundle", "ModelOutput", "ContinuationRef",
    "OpenAIFunctionProjection", "DeepSeekFunctionProjection",
})


def _reject() -> NoReturn:
    raise ContractError("Model domain binding mismatch", "MODEL_DOCUMENT_INVALID")


def _encode(value: Any) -> bytes:
    pending = [(value, 0)]
    nodes = 0
    minimum_size = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if nodes > 100_000 or depth > 64:
            _reject()
        if type(item) in (dict, list):
            if len(item) > 10_000:
                _reject()
            if type(item) is dict:
                if any(type(key) is not str for key in item):
                    _reject()
                pending.extend((key, depth + 1) for key in item)
                pending.extend((child, depth + 1) for child in item.values())
            else:
                pending.extend((child, depth + 1) for child in item)
            minimum_size += 2 + len(item)
        elif type(item) is str:
            minimum_size += len(item) + 2
        else:
            if item is not None and type(item) not in (bool, int, float):
                _reject()
            minimum_size += 1
        if minimum_size > MAX_DOCUMENT_BYTES:
            _reject()
    content = bytearray()
    try:
        encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        for chunk in encoder.iterencode(value):
            content.extend(chunk.encode("utf-8"))
            if len(content) > MAX_DOCUMENT_BYTES:
                _reject()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        _reject()
    return bytes(content)


def validate_model_binding(binding: ModelBinding) -> None:
    """Validate non-secret configuration; credential ownership is checked by A."""
    if type(binding) is not ModelBinding:
        _reject()
    validate(MODEL_SCHEMA_URI, asdict(binding), "ModelBinding")
    try:
        endpoint = urlsplit(binding.endpoint)
        valid = (
            endpoint.scheme == "https" and bool(endpoint.hostname)
            and endpoint.username is None and endpoint.password is None
            and not endpoint.query and not endpoint.fragment and endpoint.port != 0
            and "\\" not in binding.endpoint
            and all(33 <= ord(char) <= 126 for char in binding.endpoint)
        )
    except ValueError:
        valid = False
    if not valid or (binding.thinking and binding.profile["provider_id"] != "deepseek"):
        _reject()


def validate_model_document(kind: str, value: Any, *, request: Any = None) -> None:
    """Bind responses to the exact attempt when a request is supplied.

    Artifact integrity, current source validity, budget and local writer drain
    are independent runtime obligations, not consequences of decoding JSON.
    """
    if kind not in _KINDS:
        _reject()
    _encode(value)
    validate(MODEL_SCHEMA_URI, value, kind)
    if kind == "ModelBinding":
        validate_model_binding(ModelBinding(**value))
    elif kind == "ModelStepRequest":
        validate_module_request("model.generate", value)
    elif kind == "ModelAttemptRequest":
        validate_module_request("model.request", value)
    elif kind == "ModelInputBundle":
        validate_model_input(value, request=request["step"] if request is not None else None)
    elif kind == "ModelOutput":
        validate_model_output(value, request=request)
    elif kind == "ModelAttemptResult":
        if request is not None:
            validate_module_response("model.request", value, request=request)
        else:
            if value["context"]["execution_epoch"] != value["execution_epoch"]:
                _reject()
            usage = value["usage"]
            if (usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None
                    and usage["cached_input_tokens"] > usage["input_tokens"]):
                _reject()
            if value["continuation_ref"] is not None:
                validate_continuation_ref(
                    value["continuation_ref"], model_profile=value["model_profile"],
                    run_id=value["context"]["run_id"], model_step_id=value["model_step_id"],
                    attempt_id=value["attempt_id"],
                )
    elif kind == "ContinuationRef" and request is not None:
        validate_module_request("model.request", request)
        validate_continuation_ref(
            value, model_profile=request["step"]["model_profile"],
            run_id=request["step"]["context"]["run_id"],
            model_step_id=request["step"]["model_step_id"], attempt_id=request["attempt_id"],
        )


def encode_model_document(kind: str, value: Any, *, request: Any = None) -> bytes:
    if type(value) is ModelBinding:
        if kind != "ModelBinding":
            _reject()
        value = asdict(value)
    validate_model_document(kind, value, request=request)
    return _encode(value)


def decode_model_document(kind: str, content: bytes, *, request: Any = None) -> Any:
    if type(content) is not bytes or not content or len(content) > MAX_DOCUMENT_BYTES:
        _reject()
    value = loads(content)
    validate_model_document(kind, value, request=request)
    return ModelBinding(**value) if kind == "ModelBinding" else value
