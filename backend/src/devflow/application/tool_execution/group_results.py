"""Canonical tool-group evidence shared by settlement and historical replay."""

from hashlib import sha256
from typing import Any, Protocol, cast

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied


class EvidenceFields(Protocol):
    def __getitem__(self, name: str, /) -> Any: ...


def closure_value(closure: EvidenceFields) -> dict[str, Any]:
    return {"kind": "not_executed", "reason": closure["reason"], "evidence_ref": closure["evidence_ref"]}


def result_value(call: EvidenceFields) -> dict[str, Any]:
    return {
        "kind": "result",
        "status": call["status"],
        "adopted": bool(call["adopted"]),
        "result": loads(call["result"]),
    }


def settled_value(closure: EvidenceFields | None, call: EvidenceFields | None) -> dict[str, Any]:
    """An explicit closure takes precedence over the physical cancellation record."""
    if closure is not None:
        return closure_value(closure)
    if call is None or call["status"] in {"planned", "started", "unknown"}:
        raise AdmissionDenied("TOOL_GROUP_RESULT_INCOMPLETE")
    return result_value(call)


def entry(call_id: str, provider_call_id: str, ordinal: int, value: dict[str, Any]) -> dict[str, Any]:
    return {"call_id": call_id, "provider_call_id": provider_call_id, "ordinal": ordinal, "value": value}


def document(run_id: str, group_ref: str, calls: list[dict[str, Any]]) -> dict[str, Any]:
    return {"format": "devflow.tool-group-results.v1", "group_ref": group_ref, "run_id": run_id, "calls": calls}


def replay_reference(prior: EvidenceFields, content: bytes) -> str:
    """The same group cannot acquire a different result during publication."""
    if prior["document"].encode() != content:
        raise AdmissionDenied("TOOL_GROUP_RESULT_CONFLICT")
    return cast(str, prior["evidence_ref"])


def current_calls(content: bytes, registration: tuple[Any, ...] | None) -> list[dict[str, Any]]:
    """Only count progress backed by the registered raw document and current calls."""
    if registration is None:
        raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_REQUIRED")
    if registration != (
        content.decode(),
        "tool_group_result",
        sha256(content).hexdigest(),
        len(content),
        "restricted_raw",
    ):
        raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
    calls = cast(list[dict[str, Any]], loads(content)["calls"])
    for call in calls:
        value = call["value"]
        if (
            value["kind"] == "not_executed"
            and value["reason"] != "denied"
            or value["kind"] == "result"
            and value["status"] == "succeeded"
            and not value["adopted"]
        ):
            raise AdmissionDenied("AGENT_TOOL_GROUP_NOT_CURRENT")
    return calls
