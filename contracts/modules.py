"""Validate module messages and their bindings, without performing business actions."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .events import validate_event
from .questions import validate_response_schema
from .tools import validate_tool_arguments, validate_tool_result
from .validation import ContractError, read_json, validate


@lru_cache(maxsize=1)
def _contracts() -> dict[str, dict[str, Any]]:
    catalog = read_json(Path(__file__).with_name("modules.json"))
    validate("modules.schema.json", catalog)
    result = {item["id"]: item for item in catalog["contracts"]}
    if len(result) != len(catalog["contracts"]):
        raise ContractError("Duplicate module contract")
    return result


def _contract(contract_id: str) -> dict[str, Any]:
    try:
        return _contracts()[contract_id]
    except (KeyError, TypeError) as exc:
        raise ContractError("Unknown module contract", "UNKNOWN_MODULE_CONTRACT") from exc


def _bounded(value: Any) -> None:
    if len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")) > 1048576:
        raise ContractError("Module message exceeds byte limit")


def _same(left: Any, right: Any, label: str) -> None:
    if left != right:
        raise ContractError(f"Module binding mismatch: {label}", "MODULE_BINDING_MISMATCH")


def _invocation(invocation: dict[str, Any]) -> None:
    validate_tool_arguments(invocation["name"], invocation["version"], invocation["arguments"])


def validate_module_request(contract_id: str, request: Any) -> None:
    contract = _contract(contract_id)
    validate(contract["request_schema"], request)
    _bounded(request)
    if "position" in request:
        _same(request["position"]["graph_thread_id"], f"devflow:run:{request['context']['run_id']}", "graph thread")
    if contract_id == "tools.execute":
        plan, reservation = request["plan"], request["reservation"]
        for key in ("context", "call_id", "execution_policy_digest"):
            _same(plan[key], reservation[key], key)
        _invocation(plan["invocation"])
    elif contract_id == "policy.evaluate":
        _invocation(request["invocation"])
    elif contract_id == "interaction.propose_question":
        validate_response_schema(request["response_schema"])
    elif contract_id == "graph.resume":
        _same(request["position"]["checkpoint_ref"], request["intent"]["expected_checkpoint_ref"], "resume checkpoint")
        _same(request["dispatch_epoch"], request["context"]["execution_epoch"], "dispatch epoch")
    elif contract_id == "graph.apply_inputs":
        if request["from_seq"] > request["to_seq"]:
            raise ContractError("Reversed input batch")
        _same(request["from_seq"], request["context"]["based_input_seq"] + 1, "input batch start")
        _same(request["previous_context_revision"], request["context"]["context_revision"], "previous context revision")
        _same(request["context_revision"], request["previous_context_revision"] + 1, "new context revision")
    elif contract_id == "workspace.write":
        if request["after_image_ref"] is not None:
            _same(request["after_image_ref"]["sha256"], request["expected_after_hash"], "after-image hash")
    elif contract_id == "storage.append_events":
        previous_seq = None
        for event in request["events"]:
            validate_event(event)
            _same(event["run_id"], request["run_id"], "event run")
            if event["run_version"] not in {request["expected_run_version"], request["expected_run_version"] + 1}:
                raise ContractError("Event version is not from this transaction")
            if previous_seq is not None:
                _same(event["seq"], previous_seq + 1, "event sequence")
            previous_seq = event["seq"]
        if len({event["run_version"] for event in request["events"]}) != 1:
            raise ContractError("Event batch has inconsistent run versions")


def validate_module_response(contract_id: str, response: Any, *, request: Any) -> None:
    validate_module_request(contract_id, request)
    validate(_contract(contract_id)["response_schema"], response)
    _bounded(response)
    if response.get("status") == "error":
        return
    if "context" in request and "context" in response and contract_id != "graph.apply_inputs":
        _same(response["context"], request["context"], "context")
    if "call_id" in request and "call_id" in response:
        _same(response["call_id"], request["call_id"], "call")
    if "execution_policy_digest" in request and "execution_policy_digest" in response:
        _same(response["execution_policy_digest"], request["execution_policy_digest"], "policy")
    if contract_id == "tools.execute":
        plan = request["plan"]
        invocation = plan["invocation"]
        validate_tool_result(invocation["name"], invocation["version"], response, call_id=plan["call_id"], arguments=invocation["arguments"])
    elif contract_id.startswith("graph.") and contract_id != "graph.apply_inputs":
        for key in ("graph_thread_id", "graph_version", "state_schema_version"):
            _same(response["position"][key], request["position"][key], key)
        if contract_id == "graph.advance":
            _same(response["pause_generation"], request["pause_generation"], "pause generation")
    elif contract_id == "graph.apply_inputs":
        for key in ("batch_id", "from_seq", "to_seq", "input_ids_hash"):
            _same(response[key], request[key], key)
        expected_context = {**request["context"], "context_revision": request["context_revision"], "based_input_seq": request["to_seq"]}
        _same(response["context"], expected_context, "applied input context")
    elif contract_id in {"model.generate", "model.request"}:
        step = request["step"] if contract_id == "model.request" else request
        _same(response["context"], step["context"], "model context")
        _same(response["model_step_id"], step["model_step_id"], "model step")
        if contract_id == "model.request":
            _same(response["attempt_id"], request["attempt_id"], "model attempt")
        usage = response["usage"]
        if usage["cached_input_tokens"] is not None and usage["input_tokens"] is not None and usage["cached_input_tokens"] > usage["input_tokens"]:
            raise ContractError("Cached input tokens exceed total input tokens")
    elif contract_id in {"execution.capabilities", "execution.prepare"}:
        for key in ("backend_id", "execution_mode"):
            _same(response[key], request[key], key)
        if contract_id == "execution.capabilities" and set(response["supported"]) & set(response["unsupported"]):
            raise ContractError("Contradictory execution capabilities")
    elif contract_id in {"execution.stop", "execution.inspect"}:
        if response["identity"] is not None:
            _same(response["identity"], request["identity"], "process identity")
        if response["state"] == "not_started":
            raise ContractError("An identified process cannot be reported as never started")
    elif contract_id == "execution.dispose":
        _same(response["execution_workspace_ref"], request["execution_workspace_ref"], "disposed workspace")
    elif contract_id == "workspace.inspect":
        for key in ("path", "root_identity"):
            _same(response[key], request[key], key)
    elif contract_id == "workspace.write":
        _same(response["file_change_id"], request["file_change_id"], "file change")
        if response["observation"] is not None:
            for key in ("path", "root_identity", "parent_identity"):
                _same(response["observation"][key], request["expected"][key], key)
        if response["status"] == "applied":
            observed = response["observation"]["observed"]
            _same(observed["exists"], request["operation"] != "delete", "written existence")
            _same(observed["sha256"], request["expected_after_hash"], "written hash")
    elif contract_id == "storage.append_events":
        _same(response["transaction_id"], request["transaction_id"], "event transaction")
        _same(response["run_id"], request["run_id"], "event run")
        _same(response["first_seq"], request["events"][0]["seq"], "first event sequence")
        _same(response["last_seq"], request["events"][-1]["seq"], "last event sequence")
        _same(response["run_version"], request["events"][-1]["run_version"], "event version")
    elif contract_id == "interaction.propose_question":
        for key in ("run_id", "context_revision", "based_input_seq"):
            _same(response[key], request["context"][key], key)
        for key in ("question_key", "prompt", "response_schema", "allow_skip"):
            _same(response[key], request[key], key)
    elif contract_id == "conversations.snapshot":
        for key in ("run_id", "session_id", "source_message_ids"):
            _same(response[key], request[key], key)


def validate_model_input(bundle: Any) -> None:
    validate("modules.schema.json#/$defs/ModelInputBundle", bundle)
    _bounded(bundle)
    pending: set[str] = set()
    seen: set[str] = set()
    for message in bundle["messages"]:
        if message["role"] == "tool":
            if message["tool_call_id"] not in pending:
                raise ContractError("Tool message has no pending assistant invocation")
            pending.remove(message["tool_call_id"])
            if message["tool_outcome"] == "not_executed" and not message["content"].strip():
                raise ContractError("Not-executed tool message requires a reason")
        else:
            if pending:
                raise ContractError("Human or assistant message interrupts an unclosed tool group")
            for call in message["tool_calls"]:
                if call["provider_call_id"] in seen:
                    raise ContractError("Duplicate provider call identity in model input")
                seen.add(call["provider_call_id"])
                pending.add(call["provider_call_id"])
                _invocation(call["invocation"])
    if pending:
        raise ContractError("Model input contains an unclosed tool group")


def validate_model_output(output: Any) -> None:
    validate("modules.schema.json#/$defs/ModelOutput", output)
    _bounded(output)
    seen: set[str] = set()
    for call in output["message"]["tool_calls"]:
        if call["provider_call_id"] in seen:
            raise ContractError("Duplicate provider call identity in model output")
        seen.add(call["provider_call_id"])
        _invocation(call["invocation"])
