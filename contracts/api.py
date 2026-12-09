"""Validate decoded HTTP contracts without implementing transport or authorization.

Parameter values are already decoded to their JSON types. Header names remain
case-insensitive. The caller authenticates credentials and repeats state-dependent
admission checks inside the command transaction.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from .events import validate_cursor
from .questions import validate_question
from .validation import ContractError, ROOT, _check_json, contract_version, read_json, registry, validate_run_invariants


_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


@lru_cache(maxsize=2)
def _contract(version: int = 1) -> tuple[str, Registry[Any], dict[str, tuple[str, str, dict[str, Any], dict[str, Any]]]]:
    contract_version(version)
    path = ROOT / ("openapi.json" if version == 1 else "openapi.v2.json")
    document = read_json(path)
    resources = registry().with_resource(
        path.as_uri(), Resource.from_contents(document, default_specification=DRAFT202012)
    )
    operations = {}
    for route, path_item in document["paths"].items():
        for method, operation in path_item.items():
            if method in _METHODS:
                identifier = operation["operationId"]
                if identifier in operations:
                    raise ContractError("Duplicate OpenAPI operation identifier")
                operations[identifier] = (route, method, path_item, operation)
    return path.as_uri(), resources, operations


def _operation(operation_id: str, version: int = 1) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    if type(operation_id) is not str or operation_id not in _contract(version)[2]:
        raise ContractError("Unknown HTTP operation", "UNKNOWN_OPERATION")
    return _contract(version)[2][operation_id]


def _resolve(node: dict[str, Any], version: int = 1) -> dict[str, Any]:
    base, resources, _ = _contract(version)
    resolver = resources.resolver(base)
    seen = set()
    while "$ref" in node:
        reference = node["$ref"]
        if reference in seen:
            raise ContractError("Circular OpenAPI reference")
        seen.add(reference)
        resolved = resolver.lookup(reference)
        node, resolver = resolved.contents, resolved.resolver
    return node


def _validate_schema(schema: dict[str, Any], value: Any, version: int = 1) -> None:
    _check_json(value)
    base, resources, _ = _contract(version)
    # $id provides the OpenAPI file's resolution scope for nested external refs.
    validator = Draft202012Validator(
        {"$id": base, **schema}, registry=resources, format_checker=FormatChecker()
    )
    error = next(validator.iter_errors(value), None)
    if error is not None:
        raise ContractError(f"HTTP contract rejected by {error.validator}")


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ContractError(f"{name} must be a string-keyed mapping")
    _check_json(value)
    return value


def _headers(value: Any) -> dict[str, Any]:
    result = {}
    for key, item in _mapping(value, "headers").items():
        normalized = key.lower()
        if normalized in result:
            raise ContractError("Duplicate case-insensitive header")
        result[normalized] = item
    return result


def validate_http_request(operation_id: str, body: Any = None, *, headers: Any = None,
                          path_params: Any = None, query: Any = None, version: int = 1) -> None:
    """Validate one operation's decoded parameters and JSON body using OpenAPI."""
    contract_version(version)
    _, _, path_item, operation = _operation(operation_id, version)
    provided = {"header": _headers(headers), "path": _mapping(path_params, "path_params"), "query": _mapping(query, "query")}
    parameters = {}
    for node in path_item.get("parameters", []) + operation.get("parameters", []):
        parameter = _resolve(node, version)
        location = parameter["in"]
        name = parameter["name"].lower() if location == "header" else parameter["name"]
        parameters[location, name] = parameter
    for (location, name), parameter in parameters.items():
        if name not in provided[location]:
            if parameter.get("required", False):
                raise ContractError(f"Missing required {location} parameter")
        else:
            _validate_schema(parameter["schema"], provided[location][name], version)
    for location in ("path", "query"):
        allowed = {name for source, name in parameters if source == location}
        if set(provided[location]) - allowed:
            raise ContractError(f"Unknown {location} parameter")
    if "requestBody" in operation:
        request = _resolve(operation["requestBody"], version)
        if body is None and request.get("required", False):
            raise ContractError("Missing required request body")
        if body is not None:
            _validate_schema(request["content"]["application/json"]["schema"], body, version)
    elif body is not None:
        raise ContractError("This operation has no request body")
    if operation_id == "streamRunEvents":
        validate_cursor(provided["path"]["id"], provided["query"].get("after_seq"), provided["header"].get("last-event-id"))
    if operation_id == "createRun":
        _validate_budget_limits(body["budget"])


def _validate_budget_limits(limits: dict[str, Any]) -> None:
    if limits["max_attempts_per_step"] > limits["max_model_attempts"]:
        raise ContractError("Per-step model attempts exceed the run limit")
    if limits["max_output_tokens_per_attempt"] > limits["max_total_tokens"]:
        raise ContractError("Per-attempt output token budget exceeds the run limit")


def _validate_messages(page: dict[str, Any], *, session_id: str | None = None, run_id: str | None = None,
                       run: dict[str, Any] | None = None, version: int = 1) -> None:
    identifiers = set()
    for message in page["items"]:
        if message["id"] in identifiers:
            raise ContractError("Duplicate message in a page")
        identifiers.add(message["id"])
        if session_id is None:
            session_id = message["session_id"]
        if message["session_id"] != session_id:
            raise ContractError("Message belongs to another Session")
        if run_id is not None and message["run_id"] not in (None, run_id):
            raise ContractError("Message belongs to another Run")
        if "content" in message and len(message["content"]) != message["content_offset"]:
            raise ContractError("Message offset must count complete Unicode code points")
        if version == 2 and run is not None:
            for field, upper in (("based_input_seq", "received_input_seq"), ("context_revision", "context_revision")):
                if message[field] is not None and message[field] > run[upper]:
                    raise ContractError("Message refers to future input context")
            if message["usage_class"] == "run_result":
                if run["status"] not in {"succeeded", "failed", "cancelled"} or message["id"] != run.get("result_message_id"):
                    raise ContractError("Formal message is not the terminal Run result")
            if message["id"] == run.get("result_message_id"):
                if message["run_id"] != run["id"] or message["usage_class"] != "run_result" or message["status"] != "final":
                    raise ContractError("Run result must identify its complete formal result message")
                if message["context_revision"] != run["context_revision"] or message["based_input_seq"] != run["applied_input_seq"]:
                    raise ContractError("Run result uses stale input context")


def _validate_input_page(page: dict[str, Any], run: dict[str, Any] | None = None) -> None:
    applied, received = page["applied_input_seq"], page["received_input_seq"]
    if applied > received:
        raise ContractError("Input page watermarks are inverted")
    if run is not None:
        for field in ("applied_input_seq", "received_input_seq", "context_revision"):
            if page[field] != run[field]:
                raise ContractError("Input page and Run snapshot watermarks disagree")
    previous = None
    identifiers = set()
    run_id = run["id"] if run is not None else None
    for entry in page["items"]:
        sequence = entry["input_seq"]
        if previous is not None and sequence != previous + 1:
            raise ContractError("Input page is not a contiguous ordered interval")
        previous = sequence
        if entry["id"] in identifiers:
            raise ContractError("Duplicate input identifier in a page")
        identifiers.add(entry["id"])
        if run_id is None:
            run_id = entry["run_id"]
        if entry["run_id"] != run_id:
            raise ContractError("Input belongs to another Run")
        if sequence > received or (entry["status"] == "applied") != (sequence <= applied):
            raise ContractError("Input application status disagrees with watermarks")
        if run is not None and run["status"] in {"succeeded", "failed", "cancelled"} and entry["status"] == "received":
            raise ContractError("Terminal Run retains an undisposed input")
    cursor = page["next_after_input_seq"]
    if cursor is not None and (previous is None or cursor != previous or cursor >= received):
        raise ContractError("Next input cursor must continue after this non-final page")
    if previous is not None and previous < received and cursor is None:
        raise ContractError("An incomplete input page must provide a continuation cursor")


def _validate_approval(approval: dict[str, Any], run: dict[str, Any]) -> None:
    if approval["run_id"] != run["id"]:
        raise ContractError("Approval belongs to another Run")
    if approval["context_revision"] > run["context_revision"] or approval["based_input_seq"] > run["received_input_seq"]:
        raise ContractError("Approval refers to future input context")
    display = approval["review"]["arguments_display"]
    if display["mode"] == "inline":
        paths = [field["path"] for field in display["fields"]]
        if len(paths) != len(set(paths)):
            raise ContractError("Approval review contains duplicate argument paths")


def _validate_snapshot(snapshot: dict[str, Any], version: int = 1) -> None:
    _validate_snapshot_facts(snapshot, version)
    _validate_budget_limits(snapshot["budget"]["limits"])


def _validate_snapshot_facts(snapshot: dict[str, Any], version: int = 1, *,
                             tool_identity_match: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None) -> None:
    """Shared lifecycle and provenance facts, independent of the limits mode."""
    run = snapshot["run"]
    validate_run_invariants(run, version=version)
    _validate_input_page(snapshot["inputs"], run)
    _validate_messages(snapshot["messages"], session_id=run["session_id"], run_id=run["id"], run=run, version=version)
    if version == 2:
        entries = {entry["id"]: entry for entry in snapshot["inputs"]["items"]}
        for message in snapshot["messages"]["items"]:
            entry = entries.get(message["source_input_entry_id"])
            if entry is not None and (entry["message_id"] != message["id"] or entry["run_id"] != message["run_id"]):
                raise ContractError("Message source does not match its input entry")
    for key, identifier, blocker in (("question", "question_id", "blocking_question_id"), ("approval", "id", "blocking_approval_id")):
        resource = snapshot[key]
        if (resource[identifier] if resource is not None else None) != run[blocker]:
            raise ContractError("Snapshot waiting resource differs from Run blocker")
        if resource is None:
            continue
        if resource["run_id"] != run["id"]:
            raise ContractError("Waiting resource belongs to another Run")
        if resource["context_revision"] > run["context_revision"] or resource["based_input_seq"] > run["received_input_seq"]:
            raise ContractError("Waiting resource refers to future input context")
        if resource["status"] == "pending" and (resource["context_revision"] != run["context_revision"] or resource["based_input_seq"] != run["applied_input_seq"]):
            raise ContractError("Pending interaction uses stale input context")
        if key == "question":
            validate_question(resource)
            if run["status"] == "waiting_input" and resource["status"] != "pending":
                raise ContractError("waiting_input must expose a pending question")
        else:
            _validate_approval(resource, run)
            if run["status"] == "waiting_approval" and resource["status"] != "pending":
                raise ContractError("waiting_approval must expose a pending approval")
    for record in snapshot["validation_records"]:
        if record["run_id"] != run["id"]:
            raise ContractError("Validation evidence belongs to another Run")
    for tool in snapshot["tools"]:
        if tool["context_revision"] > run["context_revision"] or tool["based_input_seq"] > run["received_input_seq"]:
            raise ContractError("Tool summary refers to future input context")
        approval = snapshot["approval"]
        if approval is not None and tool["call_id"] == approval["call_id"]:
            review = approval["review"]
            matches = (tool["tool_name"] == review["tool_name"] and tool["tool_version"] == review["tool_version"]
                       if tool_identity_match is None else tool_identity_match(tool, review))
            if not matches:
                raise ContractError("Approval review does not identify the approved tool")


def _validate_session(session: dict[str, Any], version: int = 1) -> None:
    run = session["current_run"]
    if run is not None:
        validate_run_invariants(run, version=version)
        if run["session_id"] != session["id"] or run["workspace_id"] != session["workspace_id"]:
            raise ContractError("Session projection contains a foreign Run")


def _validate_response_facts(operation_id: str, body: dict[str, Any], version: int = 1) -> None:
    if "error" in body:
        run = body["error"]["details"].get("current_run")
        if run is not None:
            validate_run_invariants(run, version=version)
        return
    if operation_id == "getRun":
        _validate_snapshot(body, version)
    elif operation_id in {"createRun", "retryRun", "cancelRun", "recoverRun"}:
        validate_run_invariants(body, version=version)
        if operation_id == "retryRun" and body["id"] == body["retry_of_run_id"]:
            raise ContractError("Retry must create a distinct Run identity")
    elif operation_id in {"pauseRun", "continueRun", "submitGuidance", "answerQuestion", "decideApproval"}:
        run = body["run"]
        validate_run_invariants(run, version=version)
        if "input" in body:
            entry = body["input"]
            if entry["run_id"] != run["id"] or not run["applied_input_seq"] < entry["input_seq"] <= run["received_input_seq"]:
                raise ContractError("Input receipt is not bound to its Run watermarks")
        if "approval" in body:
            _validate_approval(body["approval"], run)
        if operation_id in {"answerQuestion", "decideApproval"} and run["status"] != "running":
            raise ContractError("Accepted interaction must leave a pending running continuation")
        if operation_id in {"pauseRun", "continueRun", "submitGuidance"} and run["status"] in {"cancelling", "succeeded", "failed", "cancelled"}:
            raise ContractError("Control receipt cannot accept a stopped Run")
    elif operation_id == "listMessages":
        _validate_messages(body, version=version)
    elif operation_id == "listInputs":
        _validate_input_page(body)
    elif operation_id == "createSession":
        _validate_session(body, version)
    elif operation_id == "listSessions":
        for session in body["items"]:
            _validate_session(session, version)
    elif operation_id == "getCurrentValidation":
        if any(record["run_id"] != body["run_id"] for record in body["records"]):
            raise ContractError("Current validation contains evidence from another Run")
    elif operation_id == "listArtifacts" and version == 2:
        for artifact in body["items"]:
            if artifact["id"] == artifact["source_artifact_id"]:
                raise ContractError("Projection must have a distinct artifact identity")


def validate_http_response(operation_id: str, status_code: int, body: Any, *, version: int = 1) -> None:
    """Validate JSON response bodies; SSE frames use events.validate_sse_event."""
    contract_version(version)
    _, _, _, operation = _operation(operation_id, version)
    if type(status_code) is not int or not 100 <= status_code <= 599:
        raise ContractError("Invalid HTTP status code")
    responses = operation["responses"]
    response = responses.get(str(status_code))
    if response is None and status_code >= 400:
        response = responses.get("default")
    if response is None:
        raise ContractError("Status code is not declared for this operation")
    response = _resolve(response, version)
    content = response.get("content", {})
    if "text/event-stream" in content:
        raise ContractError("Validate each persistent SSE frame with validate_sse_event", "STREAM_VALIDATION_REQUIRED")
    if "application/json" not in content:
        if body is not None:
            raise ContractError("Response does not allow a JSON body")
        return
    _validate_schema(content["application/json"]["schema"], body, version)
    _validate_response_facts(operation_id, body, version)
