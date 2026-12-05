"""Offline native-tool model documents with immutable replay scope.

This protocol is distinct from frozen modules v2. Validation checks metadata,
not artifact bytes, catalog membership, current policy or business admission.
Providers separately load the exact authorized artifacts and verify projections.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, NoReturn, cast

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Resource

from contracts.validation import ContractError, SCHEMA_ROOT, loads, read_json, registry

from .documents import MAX_DOCUMENT_BYTES, _encode


MODEL_SCHEMA_URI = "https://schemas.devflow.invalid/model/v2/model.schema.json"
_KINDS = frozenset({
    "ModelProfile",
    "ModelStepRequest", "ModelAttemptRequest", "ModelAttemptResult",
    "ModelInputBundle", "ModelOutput", "ContinuationRef",
})
_BINDING_FIELDS = ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")


@lru_cache(maxsize=16)
def _validator(kind: str) -> Draft202012Validator:
    schema = read_json(SCHEMA_ROOT.parent / "candidates" / "model-v2" / "model.schema.json")
    if schema["$id"] != MODEL_SCHEMA_URI:
        raise RuntimeError("Unexpected native model schema identity")
    Draft202012Validator.check_schema(schema)
    resources = registry().with_resource(MODEL_SCHEMA_URI, Resource.from_contents(schema))
    return Draft202012Validator(
        {"$ref": f"{MODEL_SCHEMA_URI}#/$defs/{kind}"},
        registry=resources, format_checker=FormatChecker(),
    )


def _reject() -> NoReturn:
    raise ContractError("Native model document rejected", "MODEL_DOCUMENT_INVALID")


def _require(condition: bool) -> None:
    if not condition:
        _reject()


def _exact_counts(value: Any) -> None:
    pending = [value]
    while pending:
        item = pending.pop()
        if type(item) is float:
            _reject()
        if type(item) is dict:
            # Only native argument values may contain fractional JSON numbers.
            # All protocol numeric fields are exact integer counters/versions.
            invocation = set(item) == {"tool", "arguments"}
            pending.extend(child for key, child in item.items() if not (invocation and key == "arguments"))
        elif type(item) is list:
            pending.extend(item)


def _shape(kind: str, value: Any) -> None:
    if type(kind) is not str or kind not in _KINDS:
        _reject()
    loads(_encode(value))
    _require(next(_validator(kind).iter_errors(value), None) is None)
    _exact_counts(value)


def _scope(value: dict[str, Any]) -> None:
    _require(value["tool_exposure_digest"] == value["tool_exposure_ref"]["sha256"])


def _same(left: dict[str, Any], right: dict[str, Any], fields: tuple[str, ...]) -> None:
    _require(all(left[key] == right[key] for key in fields))


def _continuation(
    value: dict[str, Any], *, owner: dict[str, Any],
    model_step_id: str, attempt_id: str, original: bool,
) -> None:
    _scope(value)
    _require(value["source_run_id"] == owner["context"]["run_id"])
    _require(value["source_model_step_id"] == model_step_id and value["source_attempt_id"] == attempt_id)
    _same(value, owner, ("model_profile", "tool_catalog"))
    if original:
        _same(value, owner, _BINDING_FIELDS)


def _calls(calls: list[dict[str, Any]]) -> None:
    _require(len({item["provider_call_id"] for item in calls}) == len(calls))
    names: dict[str, Any] = {}
    for call in calls:
        name, tool = call["provider_name"], call["invocation"]["tool"]
        _require(name not in names or names[name] == tool)
        names[name] = tool


def _message(value: dict[str, Any], *, owner: dict[str, Any], original: bool = False) -> None:
    message, provenance = value["message"], value["provenance"]
    role = message["role"]
    _require(role == "assistant" or provenance["source_model_step_id"] is None)
    _require(role == "user" or provenance["source_input_entry_id"] is None)
    _calls(message["tool_calls"])
    continuation = value["continuation_ref"]
    if role == "assistant":
        _require(continuation is not None)
        _continuation(
            continuation, owner=owner,
            model_step_id=provenance["source_model_step_id"],
            attempt_id=provenance["source_attempt_id"], original=original,
        )
        _require(not message["tool_calls"] or continuation["role"] == "actor")
    else:
        _require(continuation is None)
    if role == "tool" and message["tool_outcome"] == "not_executed":
        _require(bool(message["content"].strip()))


def _step(value: dict[str, Any]) -> None:
    _scope(value)
    _require(value["input_ref"]["sha256"] == value["input_hash"])


def _attempt(value: dict[str, Any]) -> None:
    _step(value["step"])
    _require(value["execution_epoch"] == value["step"]["context"]["execution_epoch"])


def validate_attempt_request(request: Any) -> None:
    """Validate one immutable attempt reservation document, not its admission."""
    _shape("ModelAttemptRequest", request)
    _attempt(request)


def validate_model_input(bundle: Any, *, request: Any = None) -> None:
    """Check ordered complete replay units; request is the exact ModelStepRequest."""
    _shape("ModelInputBundle", bundle)
    _scope(bundle)
    pending: list[str] = []
    seen: set[str] = set()
    for wrapper in bundle["messages"]:
        _message(wrapper, owner=bundle)
        message = wrapper["message"]
        if message["role"] == "tool":
            _require(bool(pending) and message["tool_call_id"] == pending[0])
            pending.pop(0)
        else:
            _require(not pending)
            for call in message["tool_calls"]:
                identifier = call["provider_call_id"]
                _require(identifier not in seen)
                seen.add(identifier)
                pending.append(identifier)
    _require(not pending)
    if request is not None:
        _shape("ModelStepRequest", request)
        _step(request)
        _same(bundle, request, ("context", "model_profile", *_BINDING_FIELDS))


def validate_model_output(output: Any, *, request: Any = None) -> None:
    """Check a completed assistant unit against its original attempt."""
    _shape("ModelOutput", output)
    _scope(output)
    _message(output["message"], owner=output, original=True)
    provenance = output["message"]["provenance"]
    for key, expected in (
        ("source_model_step_id", output["model_step_id"]),
        ("source_attempt_id", output["attempt_id"]),
        ("based_input_seq", output["context"]["based_input_seq"]),
        ("context_revision", output["context"]["context_revision"]),
        ("usage_class", "process"),
    ):
        _require(provenance[key] == expected)
    if request is not None:
        validate_attempt_request(request)
        _same(output, request["step"], ("context", "model_profile", "model_step_id", *_BINDING_FIELDS))
        _require(output["attempt_id"] == request["attempt_id"])


def validate_attempt_result(result: Any, *, request: Any = None) -> None:
    """Bind local attempt facts; callers still independently verify retirement."""
    _shape("ModelAttemptResult", result)
    _scope(result)
    _require(result["execution_epoch"] == result["context"]["execution_epoch"])
    usage = result["usage"]
    if usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None:
        _require(usage["cached_input_tokens"] <= usage["input_tokens"])
    if result["response_complete"]:
        _require(result["finish_reason"] in {"stop", "tool_calls"})
    if result["continuation_ref"] is not None:
        _continuation(result["continuation_ref"], owner=result,
                      model_step_id=result["model_step_id"], attempt_id=result["attempt_id"], original=True)
    if result["status"] == "cancelled":
        _require(result["finish_reason"] == "cancelled" and not result["response_complete"])
    if request is not None:
        validate_attempt_request(request)
        _same(result, request["step"], ("context", "model_profile", "model_step_id", *_BINDING_FIELDS))
        _same(result, request, ("attempt_id", "attempt_no", "execution_epoch"))


def validate_model_document(kind: str, value: Any, *, request: Any = None) -> None:
    """Validate one independent model.v2 fact without resolving external data."""
    if kind == "ModelInputBundle":
        # The uniform entry point accepts either original step or full attempt.
        step = request.get("step", request) if type(request) is dict else request
        if request is not None and type(request) is dict and "step" in request:
            validate_attempt_request(request)
        validate_model_input(value, request=step)
    elif kind == "ModelOutput":
        validate_model_output(value, request=request)
    elif kind == "ModelAttemptRequest":
        validate_attempt_request(value)
    elif kind == "ModelAttemptResult":
        validate_attempt_result(value, request=request)
    else:
        _shape(kind, value)
        if kind == "ModelStepRequest":
            _step(value)
        elif kind == "ContinuationRef":
            _scope(value)
            if request is not None:
                validate_attempt_request(request)
                _continuation(value, owner=request["step"], model_step_id=request["step"]["model_step_id"],
                              attempt_id=request["attempt_id"], original=True)


def encode_model_document(kind: str, value: Any, *, request: Any = None) -> bytes:
    validate_model_document(kind, value, request=request)
    return _encode(value)


def decode_model_document(kind: str, content: bytes, *, request: Any = None) -> dict[str, Any]:
    if type(content) is not bytes or not content or len(content) > MAX_DOCUMENT_BYTES:
        _reject()
    value = loads(content)
    validate_model_document(kind, value, request=request)
    return cast(dict[str, Any], value)
