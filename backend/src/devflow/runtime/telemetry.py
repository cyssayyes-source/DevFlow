"""Pure, bounded projections supplied by owners of committed business facts.

This module neither reads the ledger nor establishes that a commit succeeded.
Callers must supply an explicit allowlisted snapshot after their successful
transaction. Stable identities are correlation keys, never recovery evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import cast

from devflow.integrations.telemetry.ports import (
    MeasurementQuality,
    ObservationKind,
    TelemetryEvent,
    TelemetrySink,
    TelemetryUsage,
)


MAX_EVENT_BYTES = 16384
_MAX_COUNTER = 9007199254740991
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
_ERROR = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z", re.ASCII)
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z", re.ASCII)
_PHASES: dict[str, frozenset[str]] = {
    "run": frozenset({"queued", "running", "waiting_approval", "waiting_input", "cancelling",
                      "recovering", "succeeded", "failed", "cancelled"}),
    "graph": frozenset({"reserved", "settled", "unknown"}),
    "model": frozenset({"reserved", "requesting", "completed", "failed", "cancelled", "unknown"}),
    "tool": frozenset({"planned", "reserved", "started", "succeeded", "failed", "cancelled",
                       "unknown", "not_executed", "denied"}),
    "wait": frozenset({"preparing", "pending", "entered", "decided", "answered", "consumed",
                       "invalidated", "expired", "withdrawn", "not_entered", "unverified", "approved", "denied"}),
    "control": frozenset({"requested", "paused", "active", "continued", "cancel_requested"}),
}
_FIELDS = frozenset(field.name for field in fields(TelemetryEvent))
_REQUIRED = frozenset({"run_id", "kind", "entity_id", "revision", "phase", "occurred_at", "identity_at"})
_IDENTIFIERS = ("run_id", "entity_id", "parent_id", "graph_segment_id", "node", "model_step_id",
                "attempt_id", "call_id", "wait_id", "provider", "model", "profile")
_USAGE_FIELDS = frozenset(field.name for field in fields(TelemetryUsage))


def _token(value: object) -> None:
    if type(value) is not str or not _TOKEN.fullmatch(value):
        raise ValueError("Telemetry identifier is outside the bounded ASCII allowlist")


def _counter(value: object, *, minimum: int = 0) -> None:
    if type(value) is not int or not minimum <= value <= _MAX_COUNTER:
        raise ValueError("Invalid telemetry counter")


def _timestamp(value: object) -> str:
    if type(value) is not str or not _UTC.fullmatch(value):
        raise ValueError("Telemetry timestamps must be bounded UTC wall timestamps")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _usage(value: object) -> TelemetryUsage | None:
    if value is None:
        return None
    if type(value) is TelemetryUsage:
        value = {field.name: getattr(value, field.name) for field in fields(TelemetryUsage)}
    if not isinstance(value, Mapping) or len(value) != len(_USAGE_FIELDS) or set(value) != _USAGE_FIELDS:
        raise ValueError("Telemetry usage must contain exactly the approved fields")
    data = dict(value)
    quality = data["measurement_quality"]
    if quality not in ("measured", "estimated", "unknown"):
        raise ValueError("Invalid telemetry measurement quality")
    for name in ("input_tokens", "output_tokens", "cached_input_tokens"):
        if data[name] is not None:
            _counter(data[name])
        elif quality == "measured":
            raise ValueError("Measured telemetry usage requires all token counts")
    incoming, cached = data["input_tokens"], data["cached_input_tokens"]
    if incoming is not None and cached is not None and cached > incoming:
        raise ValueError("Cached input must be a subset of input tokens")
    return TelemetryUsage(data["input_tokens"], data["output_tokens"],
                          data["cached_input_tokens"], cast(MeasurementQuality, quality))


def project_committed(fact: Mapping[str, object]) -> TelemetryEvent:
    """Validate an explicit metadata snapshot; reject every unapproved field.

    Revision is supplied by the fact owner and covers the whole entity snapshot.
    In particular, usage corrections replace absolute counts on the original
    attempt; they do not create a new attempt or add the reservation charge.
    """
    if len(fact) > len(_FIELDS):
        raise ValueError("Telemetry snapshot has too many fields")
    data = dict(fact)
    if not _REQUIRED <= data.keys() or not data.keys() <= _FIELDS:
        raise ValueError("Telemetry snapshot has missing or unapproved fields")
    kind = data["kind"]
    if type(kind) is not str or kind not in _PHASES:
        raise ValueError("Invalid telemetry kind")
    if type(data["phase"]) is not str or data["phase"] not in _PHASES[kind]:
        raise ValueError("Invalid telemetry phase")
    for name in _IDENTIFIERS:
        value = data.get(name)
        if value is not None:
            _token(value)
    if data["run_id"] is None or data["entity_id"] is None:
        raise ValueError("Telemetry identity is required")
    _counter(data["revision"], minimum=1)
    data["occurred_at"] = _timestamp(data["occurred_at"])
    data["identity_at"] = _timestamp(data["identity_at"])
    for name in ("started_at", "ended_at"):
        if data.get(name) is not None:
            data[name] = _timestamp(data[name])
    for name, minimum in (("execution_epoch", 1), ("duration_ms", 0)):
        if data.get(name) is not None:
            _counter(data[name], minimum=minimum)
    if data.get("error_code") is not None:
        error = data["error_code"]
        if type(error) is not str or not _ERROR.fullmatch(error):
            raise ValueError("Invalid telemetry error code")
    parent_kind, parent_id = data.get("parent_kind"), data.get("parent_id")
    if (parent_kind is None) != (parent_id is None):
        raise ValueError("Telemetry parent kind and identity must be supplied together")
    if parent_kind is not None:
        if type(parent_kind) is not str or parent_kind not in _PHASES:
            raise ValueError("Invalid telemetry parent kind")
        if (kind, data["entity_id"]) == (parent_kind, parent_id):
            raise ValueError("Telemetry observation cannot parent itself")
        if parent_kind == "run" and parent_id != data["run_id"]:
            raise ValueError("Telemetry parent Run must match the fact Run")
        allowed_parents = {"graph": {"run"}, "model": {"run", "graph"},
                           "tool": {"run", "graph", "model"}, "wait": {"run", "graph", "tool"},
                           "control": {"run"}, "run": set()}
        if parent_kind not in allowed_parents[kind]:
            raise ValueError("Telemetry parent kind is incompatible with the fact")
        parent_field = {"graph": "graph_segment_id", "model": "attempt_id", "tool": "call_id"}.get(parent_kind)
        if parent_field is not None and data.get(parent_field) != parent_id:
            raise ValueError("Telemetry parent must match the original related identity")
    if kind == "run" and (data["entity_id"] != data["run_id"] or parent_kind is not None):
        raise ValueError("Run telemetry must use its original unparented identity")
    identity_field = {"graph": "graph_segment_id", "model": "attempt_id", "tool": "call_id", "wait": "wait_id"}.get(kind)
    if identity_field is not None and data.get(identity_field) != data["entity_id"]:
        raise ValueError("Telemetry entity must match its original business identity")
    if kind == "model" and any(data.get(name) is None for name in ("model_step_id", "provider", "model", "profile")):
        raise ValueError("Model telemetry requires its original step and nonsecret profile")
    adopted = data.get("adopted")
    if adopted is not None and (type(adopted) is not bool or kind not in ("model", "tool")):
        raise ValueError("Adoption is only a model or tool business fact")
    usage = _usage(data.get("usage"))
    if usage is not None and kind != "model":
        raise ValueError("Only an original model attempt can carry usage")
    return TelemetryEvent(
        run_id=cast(str, data["run_id"]), kind=cast(ObservationKind, kind),
        entity_id=cast(str, data["entity_id"]), revision=cast(int, data["revision"]),
        phase=data["phase"], occurred_at=cast(str, data["occurred_at"]), identity_at=cast(str, data["identity_at"]),
        parent_kind=cast(ObservationKind | None, parent_kind), parent_id=cast(str | None, parent_id),
        execution_epoch=cast(int | None, data.get("execution_epoch")),
        graph_segment_id=cast(str | None, data.get("graph_segment_id")), node=cast(str | None, data.get("node")),
        model_step_id=cast(str | None, data.get("model_step_id")), attempt_id=cast(str | None, data.get("attempt_id")),
        call_id=cast(str | None, data.get("call_id")), wait_id=cast(str | None, data.get("wait_id")),
        provider=cast(str | None, data.get("provider")), model=cast(str | None, data.get("model")),
        profile=cast(str | None, data.get("profile")), error_code=cast(str | None, data.get("error_code")),
        adopted=adopted, started_at=cast(str | None, data.get("started_at")),
        ended_at=cast(str | None, data.get("ended_at")), duration_ms=cast(int | None, data.get("duration_ms")), usage=usage,
    )


def validate_event(event: TelemetryEvent) -> None:
    if type(event) is not TelemetryEvent:
        raise ValueError("Expected an ordinary telemetry event")
    if event.usage is not None and type(event.usage) is not TelemetryUsage:
        raise ValueError("Expected ordinary telemetry usage")
    project_committed({field.name: getattr(event, field.name) for field in fields(TelemetryEvent)})


def event_document(event: TelemetryEvent) -> dict[str, object]:
    validate_event(event)
    normalized = project_committed({field.name: getattr(event, field.name) for field in fields(TelemetryEvent)})
    document = {field.name: getattr(normalized, field.name) for field in fields(TelemetryEvent)}
    if normalized.usage is not None:
        document["usage"] = {field.name: getattr(normalized.usage, field.name) for field in fields(TelemetryUsage)}
    return document


def encode_event(event: TelemetryEvent) -> bytes:
    encoded = json.dumps(event_document(event), ensure_ascii=True, allow_nan=False,
                         sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(encoded) > MAX_EVENT_BYTES:
        raise ValueError("Telemetry event exceeds the byte limit")
    return encoded


def event_bytes(event: TelemetryEvent) -> bytes:
    return encode_event(event)


def offer_committed(sink: TelemetrySink, event: TelemetryEvent) -> bool:
    """Keep optional observation failures outside the committed business result."""
    try:
        validate_event(event)
        return sink.offer(event)
    except Exception:
        return False


def decode_event(document: bytes) -> TelemetryEvent:
    if type(document) is not bytes or len(document) > MAX_EVENT_BYTES:
        raise ValueError("Telemetry event exceeds the byte limit")
    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate telemetry fields are not permitted")
            value[key] = item
        return value

    value = json.loads(document, object_pairs_hook=unique_object)
    if type(value) is not dict:
        raise ValueError("Telemetry event must be an object")
    return project_committed(value)


def _digest(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def trace_id(run_id: str) -> str:
    _token(run_id)
    return _digest("devflow.telemetry.trace.v1", run_id)[:32]


def observation_id(run_id: str, kind: ObservationKind, entity_id: str) -> str:
    _token(run_id)
    _token(entity_id)
    if kind not in _PHASES:
        raise ValueError("Invalid telemetry kind")
    return _digest("devflow.telemetry.observation.v1", run_id, kind, entity_id)[:16]


def event_id(event: TelemetryEvent) -> str:
    validate_event(event)
    return _digest("devflow.telemetry.event.v1", event.run_id, event.kind, event.entity_id, str(event.revision))[:32]


def project_model_attempt(attempt: Mapping[str, object], *, profile: Mapping[str, object],
                          usage: Mapping[str, object], revision: int, occurred_at: str, adopted: bool,
                          graph_segment_id: str | None = None, node: str | None = None,
                          duration_ms: int | None = None) -> TelemetryEvent:
    """Project a retired attempt and its exact absolute usage evidence revision."""
    if attempt.get("local_retirement_ref") is None or attempt.get("status") not in ("completed", "failed", "cancelled", "unknown"):
        raise ValueError("Only locally retired model attempts may be projected")
    return project_committed({
        "run_id": attempt["run_id"], "kind": "model", "entity_id": attempt["id"],
        "revision": revision, "phase": attempt["status"], "occurred_at": occurred_at,
        "identity_at": attempt.get("started_at") or attempt["reserved_at"],
        "parent_kind": "graph" if graph_segment_id else "run", "parent_id": graph_segment_id or attempt["run_id"],
        "execution_epoch": attempt["execution_epoch"], "graph_segment_id": graph_segment_id, "node": node,
        "model_step_id": attempt["model_step_id"], "attempt_id": attempt["id"],
        "provider": profile["provider_id"], "model": profile["model_id"], "profile": profile["api_profile"],
        "error_code": attempt.get("error_code"), "adopted": adopted, "started_at": attempt.get("started_at"),
        "ended_at": attempt["local_finished_at"], "duration_ms": duration_ms, "usage": usage,
    })


def project_tool_call(call: Mapping[str, object], *, revision: int, occurred_at: str,
                      error_code: str | None = None, graph_segment_id: str | None = None,
                      model_step_id: str | None = None, attempt_id: str | None = None,
                      node: str | None = None, duration_ms: int | None = None) -> TelemetryEvent:
    """Project the final ToolGateway commit; never inspect its raw result."""
    if call.get("finished_at") is None or call.get("status") not in ("succeeded", "failed", "cancelled", "denied", "unknown"):
        raise ValueError("Only committed completed tool calls may be projected")
    adopted = call.get("adopted")
    if type(adopted) not in (bool, int) or adopted not in (0, 1):
        raise ValueError("Invalid committed tool adoption")
    parent_kind = "model" if attempt_id else "graph" if graph_segment_id else "run"
    return project_committed({
        "run_id": call["run_id"], "kind": "tool", "entity_id": call["id"], "revision": revision,
        "phase": call["status"], "occurred_at": occurred_at,
        "identity_at": call.get("started_at") or call["created_at"],
        "parent_kind": parent_kind, "parent_id": attempt_id or graph_segment_id or call["run_id"],
        "execution_epoch": call["execution_epoch"], "graph_segment_id": graph_segment_id, "node": node,
        "call_id": call["id"], "model_step_id": model_step_id, "attempt_id": attempt_id,
        "error_code": error_code, "adopted": bool(adopted), "started_at": call.get("started_at"),
        "ended_at": call["finished_at"], "duration_ms": duration_ms,
    })


def project_run(run: Mapping[str, object], *, occurred_at: str, duration_ms: int | None = None) -> TelemetryEvent:
    epoch = run.get("execution_epoch")
    return project_committed({
        "run_id": run["id"], "kind": "run", "entity_id": run["id"], "revision": run["version"],
        "phase": run["status"], "occurred_at": occurred_at, "identity_at": run["created_at"],
        "execution_epoch": None if epoch == 0 else epoch, "started_at": run.get("started_at"),
        "ended_at": run.get("finished_at"), "duration_ms": duration_ms,
    })


def project_graph_segment(segment: Mapping[str, object], *, revision: int, occurred_at: str,
                          node: str | None = None, duration_ms: int | None = None) -> TelemetryEvent:
    return project_committed({
        "run_id": segment["run_id"], "kind": "graph", "entity_id": segment["id"], "revision": revision,
        "phase": segment["status"], "occurred_at": occurred_at, "identity_at": segment["reserved_at"],
        "parent_kind": "run", "parent_id": segment["run_id"], "execution_epoch": segment["execution_epoch"],
        "graph_segment_id": segment["id"], "node": node, "started_at": segment["reserved_at"],
        "ended_at": segment.get("finished_at"), "error_code": segment.get("error_code"), "duration_ms": duration_ms,
    })


def project_wait(wait: Mapping[str, object], *, revision: int, phase: str, occurred_at: str,
                 duration_ms: int | None = None) -> TelemetryEvent:
    """The owner supplies a revision covering entry/decision/consumption facts."""
    return project_committed({
        "run_id": wait["run_id"], "kind": "wait", "entity_id": wait["id"], "revision": revision,
        "phase": phase, "occurred_at": occurred_at, "identity_at": wait["created_at"],
        "parent_kind": "tool" if wait.get("call_id") else "run", "parent_id": wait.get("call_id") or wait["run_id"],
        "execution_epoch": wait["execution_epoch"], "graph_segment_id": wait.get("confirmed_segment_id"),
        "wait_id": wait["id"], "call_id": wait.get("call_id"), "duration_ms": duration_ms,
    })


def project_control(control: Mapping[str, object], *, revision: int, phase: str, occurred_at: str) -> TelemetryEvent:
    return project_committed({
        "run_id": control["run_id"], "kind": "control", "entity_id": control["id"], "revision": revision,
        "phase": phase, "occurred_at": occurred_at, "identity_at": control["created_at"],
        "parent_kind": "run", "parent_id": control["run_id"], "execution_epoch": control.get("execution_epoch"),
    })
