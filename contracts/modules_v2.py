"""Offline v2 module boundaries; unchanged methods retain frozen v1 semantics.

These checks bind JSON evidence, not artifact bytes or runtime authorization.
Provider adapters must separately verify artifact integrity and replay capability.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from . import modules as v1
from .events import validate_event
from .validation import ContractError, read_json, validate


SCHEMA = "https://schemas.devflow.invalid/v2/modules.schema.json"
_CHANGED = frozenset({"graph.apply_inputs", "model.generate", "model.request", "storage.append_events"})


@lru_cache(maxsize=1)
def _contracts() -> dict[str, dict[str, Any]]:
    catalog = read_json(Path(__file__).with_name("modules.v2.json"))
    validate(SCHEMA, catalog)
    result = {item["id"]: item for item in catalog["contracts"]}
    if len(result) != len(catalog["contracts"]):
        raise ContractError("Duplicate module contract")
    return result


def _contract(contract_id: str) -> dict[str, Any]:
    try:
        return _contracts()[contract_id]
    except (KeyError, TypeError) as exc:
        raise ContractError("Unknown module contract", "UNKNOWN_MODULE_CONTRACT") from exc


def validate_continuation_ref(
    value: Any, *, model_profile: dict[str, Any], run_id: str,
    model_step_id: str, attempt_id: str,
) -> None:
    """Check immutable replay metadata against its exact producer and profile."""
    validate(SCHEMA, value, "ContinuationRef")
    v1._bounded(value)
    for key, expected in (
        ("model_profile", model_profile), ("source_run_id", run_id),
        ("source_model_step_id", model_step_id), ("source_attempt_id", attempt_id),
    ):
        v1._same(value[key], expected, key)


def _message(wrapper: dict[str, Any], *, context: dict[str, Any], profile: dict[str, Any]) -> None:
    message, provenance = wrapper["message"], wrapper["provenance"]
    if message["role"] != "assistant" and provenance["source_model_step_id"] is not None:
        raise ContractError("Only assistant messages may have a model source")
    if message["role"] != "user" and provenance["source_input_entry_id"] is not None:
        raise ContractError("Only user messages may have a human-input source")
    if wrapper["continuation_ref"] is not None:
        validate_continuation_ref(
            wrapper["continuation_ref"], model_profile=profile, run_id=context["run_id"],
            model_step_id=provenance["source_model_step_id"], attempt_id=provenance["source_attempt_id"],
        )


def validate_model_input(bundle: Any, *, request: Any = None) -> None:
    """Validate complete replay units and optionally bind the resolved input to a step."""
    validate(SCHEMA, bundle, "ModelInputBundle")
    v1._bounded(bundle)
    v1.validate_model_input({"schema_version": 1, "messages": [item["message"] for item in bundle["messages"]]})
    for wrapper in bundle["messages"]:
        _message(wrapper, context=bundle["context"], profile=bundle["model_profile"])
    if request is not None:
        validate_module_request("model.generate", request)
        for key in ("context", "model_profile"):
            v1._same(bundle[key], request[key], key)


def validate_model_output(output: Any, *, request: Any = None) -> None:
    """Validate a complete adapter output before runtime decides whether to accept it."""
    validate(SCHEMA, output, "ModelOutput")
    v1._bounded(output)
    wrapper = output["message"]
    v1.validate_model_output({"schema_version": 1, "message": wrapper["message"], "finish_reason": output["finish_reason"]})
    _message(wrapper, context=output["context"], profile=output["model_profile"])
    provenance = wrapper["provenance"]
    for key, expected in (
        ("source_model_step_id", output["model_step_id"]), ("source_attempt_id", output["attempt_id"]),
        ("based_input_seq", output["context"]["based_input_seq"]),
        ("context_revision", output["context"]["context_revision"]), ("usage_class", "process"),
    ):
        v1._same(provenance[key], expected, key)
    if request is not None:
        validate_module_request("model.request", request)
        for key in ("context", "model_profile", "model_step_id"):
            v1._same(output[key], request["step"][key], key)
        v1._same(output["attempt_id"], request["attempt_id"], "model attempt")
        allowed = {(tool["name"], tool["version"]) for tool in request["step"]["tools"]}
        for call in wrapper["message"]["tool_calls"]:
            invocation = call["invocation"]
            if (invocation["name"], invocation["version"]) not in allowed:
                raise ContractError("Model called a tool absent from its request", "MODULE_BINDING_MISMATCH")


def validate_module_request(contract_id: str, request: Any) -> None:
    contract = _contract(contract_id)
    if contract_id not in _CHANGED:
        v1.validate_module_request(contract_id, request)
        return
    validate(contract["request_schema"], request)
    v1._bounded(request)
    if contract_id == "storage.append_events":
        previous_seq = None
        for event in request["events"]:
            validate_event(event, version=2)
            v1._same(event["run_id"], request["run_id"], "event run")
            if event["run_version"] not in {request["expected_run_version"], request["expected_run_version"] + 1}:
                raise ContractError("Event version is not from this transaction")
            if previous_seq is not None:
                v1._same(event["seq"], previous_seq + 1, "event sequence")
            previous_seq = event["seq"]
        if len({event["run_version"] for event in request["events"]}) != 1:
            raise ContractError("Event batch has inconsistent run versions")
    elif contract_id == "graph.apply_inputs":
        v1._same(request["position"]["graph_thread_id"], f"devflow:run:{request['context']['run_id']}", "graph thread")
        if request["from_seq"] > request["to_seq"]:
            raise ContractError("Reversed input batch")
        for actual, expected, label in (
            (request["execution_epoch"], request["context"]["execution_epoch"], "input batch epoch"),
            (request["expected_applied_input_seq"], request["context"]["based_input_seq"], "input batch watermark"),
            (request["from_seq"], request["expected_applied_input_seq"] + 1, "input batch start"),
            (request["previous_context_revision"], request["context"]["context_revision"], "previous context revision"),
            (request["context_revision"], request["previous_context_revision"] + 1, "new context revision"),
        ):
            v1._same(actual, expected, label)
    else:
        step = request["step"] if contract_id == "model.request" else request
        v1._same(step["input_ref"]["sha256"], step["input_hash"], "model input hash")
        if contract_id == "model.request":
            v1._same(request["execution_epoch"], step["context"]["execution_epoch"], "model attempt epoch")


def validate_module_response(contract_id: str, response: Any, *, request: Any) -> None:
    contract = _contract(contract_id)
    if contract_id not in _CHANGED:
        v1.validate_module_response(contract_id, response, request=request)
        return
    validate_module_request(contract_id, request)
    validate(contract["response_schema"], response)
    v1._bounded(response)
    if response["status"] == "error":
        return
    if contract_id == "storage.append_events":
        for key, expected in (
            ("transaction_id", request["transaction_id"]), ("run_id", request["run_id"]),
            ("first_seq", request["events"][0]["seq"]), ("last_seq", request["events"][-1]["seq"]),
            ("run_version", request["events"][-1]["run_version"]),
        ):
            v1._same(response[key], expected, key)
        return
    if contract_id == "graph.apply_inputs":
        for key in ("batch_id", "from_seq", "to_seq", "input_ids_hash", "execution_epoch", "expected_applied_input_seq", "previous_context_revision"):
            v1._same(response[key], request[key], key)
        expected_context = {**request["context"], "context_revision": request["context_revision"], "based_input_seq": request["to_seq"]}
        v1._same(response["context"], expected_context, "applied input context")
        return
    step = request["step"] if contract_id == "model.request" else request
    for key in ("context", "model_profile", "model_step_id"):
        v1._same(response[key], step[key], key)
    v1._same(response["execution_epoch"], step["context"]["execution_epoch"], "model result epoch")
    if contract_id == "model.request":
        for key in ("attempt_id", "attempt_no", "execution_epoch"):
            v1._same(response[key], request[key], key)
    if response["continuation_ref"] is not None:
        validate_continuation_ref(
            response["continuation_ref"], model_profile=step["model_profile"], run_id=step["context"]["run_id"],
            model_step_id=step["model_step_id"], attempt_id=response["attempt_id"],
        )
    usage = response["usage"]
    if usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None and usage["cached_input_tokens"] > usage["input_tokens"]:
        raise ContractError("Cached input tokens exceed total input tokens")
