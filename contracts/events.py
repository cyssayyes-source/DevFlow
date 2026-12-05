"""Validate durable events and SSE framing without implementing a stream server."""

import re
from typing import Any

from .questions import validate_question
from .validation import ContractError, validate


_TRANSITIONS = {
    "queued": {"running", "cancelled", "failed"},
    "running": {"waiting_approval", "waiting_input", "recovering", "cancelling", "succeeded", "failed"},
    "waiting_approval": {"running", "failed", "recovering", "cancelling"},
    "waiting_input": {"running", "failed", "recovering", "cancelling"},
    "recovering": {"running", "waiting_approval", "waiting_input", "cancelling", "succeeded", "failed", "recovery_required"},
    "recovery_required": {"recovering", "cancelling"},
    "cancelling": {"recovering", "recovery_required", "cancelled"},
    "succeeded": set(), "failed": set(), "cancelled": set(),
}


def validate_event(event: dict[str, Any], *, version: int = 1) -> None:
    validate("events.schema.json", event, version=version)
    payload = event["payload"]
    event_type = event["type"]
    if event_type == "run.status_changed" and payload["to"] not in _TRANSITIONS[payload["from"]]:
        raise ContractError("Illegal Run status transition")
    if event_type == "message.delta":
        if payload["end_offset"] != payload["start_offset"] + len(payload["text"]):
            raise ContractError("Message delta offsets must count Unicode code points")
    if event_type == "message.finalized" and "content" in payload:
        if payload["content_offset"] != len(payload["content"]):
            raise ContractError("Final message offset must match complete content")
    if event_type == "input.applied":
        if payload["from_seq"] > payload["to_seq"]:
            raise ContractError("Input application range is inverted")
        if payload["context_revision"] != payload["previous_context_revision"] + 1:
            raise ContractError("Input application must advance context revision once")
    if event_type == "question.requested":
        validate_question(payload)
        if payload["run_id"] != event["run_id"]:
            raise ContractError("Question belongs to another Run")


def validate_sse_event(event_id: str, event_type: str, data: dict[str, Any], *, version: int = 1) -> None:
    """Check one persistent frame; heartbeat comments must not use this envelope."""
    validate_event(data, version=version)
    if event_type != data["type"]:
        raise ContractError("SSE event name differs from envelope type")
    if event_id != f"{data['run_id']}:{data['seq']}":
        raise ContractError("SSE id differs from durable Run cursor")


def validate_cursor(run_id: str, after_seq: int | None = None, last_event_id: str | None = None) -> int:
    """Return the exclusive lower bound after checking both supported cursor forms."""
    validate("common.schema.json", run_id, "Id")
    if after_seq is not None:
        validate("common.schema.json", after_seq, "NonNegativeInteger")
    if last_event_id is None:
        return 0 if after_seq is None else after_seq
    if not isinstance(last_event_id, str) or len(last_event_id) > 145:
        raise ContractError("Invalid Last-Event-ID")
    match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_-]*):([1-9][0-9]*)", last_event_id)
    if match is None or match[1] != run_id:
        raise ContractError("Last-Event-ID belongs to another Run or is malformed")
    cursor = int(match[2])
    validate("common.schema.json", cursor, "PositiveInteger")
    if after_seq is not None and after_seq != cursor:
        raise ContractError("after_seq and Last-Event-ID disagree")
    return cursor
