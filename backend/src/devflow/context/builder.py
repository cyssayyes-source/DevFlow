"""Pure context assembly over supplied, authorized snapshots and replay units."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import Any, Iterable, Mapping

from contracts.modules_v2 import SCHEMA, validate_model_input
from contracts.validation import ContractError, loads, validate
from devflow.runtime.ports.context import (
    CapacityPolicy, ContextUnit, HistoryMessage, InputMeasurement, PreparedContext,
    RequestMeter, Role, SourceGuard, SourceVersion, ToolExposureSnapshot,
)


class ContextError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_HASH = re.compile(r"[0-9a-f]{64}\Z")
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_ROLES = frozenset({"planner", "actor", "evaluator", "reporter", "compactor"})
_SOURCE_LIMIT = 1024
_UNIT_LIMIT = 256
_CANDIDATE_BYTES = 8_388_608


def canonical_bytes(value: Any) -> bytes:
    """Canonical local JSON encoding; it does not claim RFC 8785 support."""
    try:
        data = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ContextError("CONTEXT_INVALID", "Context must be finite UTF-8 JSON") from exc
    return data


def _digest(value: Any) -> str:
    return sha256(canonical_bytes(value)).hexdigest()


def _integer(value: int, *, minimum: int = 0, maximum: int = 9_007_199_254_740_991) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _now(server_now: datetime) -> None:
    if not isinstance(server_now, datetime) or server_now.tzinfo is None or server_now.utcoffset() is None:
        raise ContextError("CONTEXT_INVALID", "server_now must be timezone aware")


def _source(source: SourceVersion, workspace_id: str, server_now: datetime) -> None:
    if (
        not isinstance(source, SourceVersion) or not isinstance(source.source_id, str) or not source.source_id
        or len(source.source_id) > 256 or source.workspace_id != workspace_id
        or not _integer(source.version, minimum=1)
        or not _integer(source.validity_version, minimum=1)
        or not isinstance(source.sha256, str) or not _HASH.fullmatch(source.sha256)
    ):
        raise ContextError("CONTEXT_SOURCE_INVALID", "Invalid source version or scope")
    if source.status != "active":
        raise ContextError("CONTEXT_SOURCE_STALE", "A context source is no longer active")
    if source.expires_at is not None:
        try:
            expiry = datetime.fromisoformat(source.expires_at.replace("Z", "+00:00"))
        except (AttributeError, ValueError, TypeError) as exc:
            raise ContextError("CONTEXT_SOURCE_INVALID", "Invalid source expiry") from exc
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            raise ContextError("CONTEXT_SOURCE_INVALID", "Source expiry must include timezone")
        if expiry <= server_now:
            raise ContextError("CONTEXT_SOURCE_STALE", "A context source has expired")


def _source_digest(sources: Iterable[SourceVersion]) -> str:
    return _digest([asdict(source) for source in sorted(sources, key=lambda source: source.source_id)])


def verify_source_guard(
    guard: SourceGuard, *, context: Mapping[str, Any],
    current_sources: tuple[SourceVersion, ...], server_now: datetime,
) -> None:
    """Recheck before request reservation, adoption, planning or tool admission.

    A must obtain current_sources from its authoritative facts and retain its own
    transactional admission checks. The function never reads business storage.
    """
    _now(server_now)
    validate(SCHEMA, dict(context), "RunContext")
    if _digest(context) != guard.context_sha256:
        raise ContextError("CONTEXT_SOURCE_STALE", "Context identity or input basis has changed")
    if len(current_sources) > _SOURCE_LIMIT:
        raise ContextError("CONTEXT_SOURCE_INVALID", "Source set exceeds limit")
    current = {source.source_id: source for source in current_sources}
    if len(current) != len(current_sources):
        raise ContextError("CONTEXT_SOURCE_INVALID", "Duplicate current source identity")
    selected = []
    for expected in guard.sources:
        actual = current.get(expected.source_id)
        if actual is None:
            raise ContextError("CONTEXT_SOURCE_STALE", "A context source is missing")
        _source(actual, context["workspace_id"], server_now)
        if actual != expected:
            raise ContextError("CONTEXT_SOURCE_STALE", "A source content or validity version changed")
        selected.append(actual)
    if _source_digest(selected) != guard.source_validity_digest:
        raise ContextError("CONTEXT_SOURCE_INVALID", "Source guard digest does not match its members")


def _tool_ref(value: Mapping[str, Any]) -> None:
    if set(value) != {"tool_id", "version", "definition_digest", "definition_ref"}:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "ToolRef fields do not match candidate contract")
    if (
        not isinstance(value["tool_id"], str) or not value["tool_id"] or len(value["tool_id"]) > 256
        or not _integer(value["version"], minimum=1)
        or not isinstance(value["definition_digest"], str)
        or not _HASH.fullmatch(value["definition_digest"])
    ):
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid fixed tool identity")
    validate("tools.schema.json", value["definition_ref"], "ArtifactRef")
    if value["definition_ref"]["sha256"] != value["definition_digest"]:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Tool definition digest differs from its artifact")


def freeze_tool_exposure(
    *, role: Role, catalog: Mapping[str, Any], profile_sha256: str,
    entries: tuple[Mapping[str, Any], ...],
) -> ToolExposureSnapshot:
    """Freeze an already projected schema map; no discovery or schema weakening."""
    if role not in _ROLES or not isinstance(profile_sha256, str) or not _HASH.fullmatch(profile_sha256):
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Unknown role or profile digest")
    if set(catalog) != {"catalog_id", "version", "catalog_digest", "manifest_ref"}:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid catalog snapshot fields")
    if (
        not isinstance(catalog["catalog_id"], str) or not catalog["catalog_id"]
        or len(catalog["catalog_id"]) > 256 or not _integer(catalog["version"], minimum=1)
        or not isinstance(catalog["catalog_digest"], str)
        or not _HASH.fullmatch(catalog["catalog_digest"])
    ):
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid catalog snapshot")
    validate("tools.schema.json", catalog["manifest_ref"], "ArtifactRef")
    if catalog["manifest_ref"]["sha256"] != catalog["catalog_digest"]:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Catalog digest differs from its manifest")
    if len(entries) > 128 or (role != "actor" and entries):
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Only actor may expose execution tools")
    names: set[str] = set()
    identities: set[tuple[str, int]] = set()
    for entry in entries:
        if set(entry) != {"provider_name", "tool", "provider_schema_ref"}:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid exposure entry")
        name = entry["provider_name"]
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in names:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid or colliding provider tool name")
        _tool_ref(entry["tool"])
        identity = (entry["tool"]["tool_id"], entry["tool"]["version"])
        if identity in identities:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Tool exposed more than once")
        validate("tools.schema.json", entry["provider_schema_ref"], "ArtifactRef")
        names.add(name)
        identities.add(identity)
    data = canonical_bytes({
        "catalog": dict(catalog), "role": role, "profile_digest": profile_sha256,
        "entries": sorted((dict(entry) for entry in entries), key=lambda entry: entry["provider_name"]),
    })
    if len(data) > 262_144:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure exceeds byte limit")
    return ToolExposureSnapshot(data, sha256(data).hexdigest())


def resolve_exposed_tool(snapshot: ToolExposureSnapshot, provider_name: str) -> dict[str, Any]:
    """Resolve an old response against its original snapshot, never the latest catalog."""
    document = _exposure(snapshot)
    for entry in document["entries"]:
        if entry["provider_name"] == provider_name:
            return entry["tool"]
    raise ContextError("MODEL_TOOL_NOT_EXPOSED", "Model requested an unexposed tool")


def _exposure(snapshot: ToolExposureSnapshot) -> dict[str, Any]:
    if len(snapshot.document_bytes) > 262_144 or sha256(snapshot.document_bytes).hexdigest() != snapshot.sha256:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure bytes do not match the fixed digest")
    try:
        document = loads(snapshot.document_bytes.decode("utf-8"))
        fixed = freeze_tool_exposure(
            role=document["role"], catalog=document["catalog"],
            profile_sha256=document["profile_digest"], entries=tuple(document["entries"]),
        )
    except (ContractError, KeyError, TypeError, UnicodeError) as exc:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Malformed tool exposure snapshot") from exc
    if fixed != snapshot:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure snapshot is not canonical")
    return document


class DeterministicContextBuilder:
    def __init__(self, meter: RequestMeter) -> None:
        self._meter = meter

    def build(
        self, *, assembly_id: str, context: Mapping[str, Any],
        model_profile: Mapping[str, Any], role: Role,
        units: tuple[ContextUnit, ...], sources: tuple[SourceVersion, ...],
        exposure: ToolExposureSnapshot, capacity: CapacityPolicy,
        server_now: datetime,
    ) -> PreparedContext:
        _now(server_now)
        if not isinstance(assembly_id, str) or not assembly_id or len(assembly_id) > 256 or role not in _ROLES:
            raise ContextError("CONTEXT_INVALID", "Invalid assembly identity or role")
        validate(SCHEMA, dict(context), "RunContext")
        validate(SCHEMA, dict(model_profile), "ModelProfile")
        if (
            not _integer(capacity.context_tokens, minimum=1)
            or not _integer(capacity.input_limit_tokens, minimum=1)
            or not _integer(capacity.max_output_tokens, minimum=1)
            or not _integer(capacity.margin_tokens)
            or not _integer(capacity.max_request_bytes, minimum=1, maximum=1_048_576)
            or not _integer(capacity.max_messages, minimum=1, maximum=256)
        ):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Capacity limits must be explicit and bounded")
        budget = min(capacity.input_limit_tokens, capacity.context_tokens - capacity.max_output_tokens - capacity.margin_tokens)
        if budget <= 0:
            raise ContextError("CONTEXT_LIMIT_EXCEEDED", "No input capacity remains after output reservation")
        projection = _exposure(exposure)
        profile_hash = _digest(model_profile)
        if projection["role"] != role or projection["profile_digest"] != profile_hash:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure belongs to another role or profile")
        if not units or len(units) > _UNIT_LIMIT or len(sources) > _SOURCE_LIMIT:
            raise ContextError("CONTEXT_INVALID", "Context unit or source count is out of bounds")
        source_map = {source.source_id: source for source in sources}
        if len(source_map) != len(sources):
            raise ContextError("CONTEXT_SOURCE_INVALID", "Duplicate source identity")
        for source in sources:
            _source(source, context["workspace_id"], server_now)
        unit_ids: set[str] = set()
        ordinals: set[int] = set()
        ordered = sorted(units, key=lambda unit: unit.ordinal)
        candidate_size = 0
        normalized: dict[str, list[dict[str, Any]]] = {}
        for unit in ordered:
            if (
                not isinstance(unit.unit_id, str) or not unit.unit_id or len(unit.unit_id) > 256
                or unit.unit_id in unit_ids or unit.ordinal in ordinals
                or not _integer(unit.ordinal) or not _integer(unit.priority)
                or type(unit.mandatory) is not bool or not unit.messages or not unit.source_ids
                or len(set(unit.source_ids)) != len(unit.source_ids)
                or any(source_id not in source_map for source_id in unit.source_ids)
            ):
                raise ContextError("CONTEXT_INVALID", "Invalid or duplicate context unit")
            data = canonical_bytes(list(unit.messages))
            candidate_size += len(data)
            if candidate_size > _CANDIDATE_BYTES:
                raise ContextError("CONTEXT_INVALID", "Candidate context exceeds byte limit")
            messages = loads(data.decode("utf-8"))
            # Every unit must replay on its own; a call/result pair cannot span units.
            validate_model_input({
                "schema_version": 2, "context": dict(context),
                "model_profile": dict(model_profile), "messages": messages,
            })
            normalized[unit.unit_id] = messages
            unit_ids.add(unit.unit_id)
            ordinals.add(unit.ordinal)
        if not any(unit.mandatory for unit in ordered):
            raise ContextError("CONTEXT_INVALID", "At least one mandatory instruction unit is required")
        selected = list(ordered)
        omitted: dict[str, str] = {}
        duplicates: dict[tuple[str, tuple[str, ...]], ContextUnit] = {}
        for candidate in sorted(ordered, key=lambda unit: (not unit.mandatory, unit.ordinal)):
            identity = (_digest(normalized[candidate.unit_id]), tuple(sorted(candidate.source_ids)))
            if identity in duplicates:
                selected.remove(candidate)
                omitted[candidate.unit_id] = "duplicate"
            else:
                duplicates[identity] = candidate
        # Drop low-priority optional units, oldest first; retain original chronology.
        removable = sorted((unit for unit in selected if not unit.mandatory), key=lambda unit: (unit.priority, unit.ordinal, unit.unit_id))
        while True:
            bundle = {
                "schema_version": 2, "context": dict(context), "model_profile": dict(model_profile),
                "messages": [message for unit in selected for message in normalized[unit.unit_id]],
            }
            data = canonical_bytes(bundle)
            assembly_bytes = canonical_bytes({"schema_version": 1, "bundle": bundle, "tool_exposure": projection})
            measurement = self._meter.measure(loads(data.decode("utf-8")), exposure)
            self._measurement(measurement, profile_hash)
            if (
                measurement.input_tokens <= budget
                and len(assembly_bytes) <= capacity.max_request_bytes
                and measurement.request_bytes <= capacity.max_request_bytes
                and len(bundle["messages"]) <= capacity.max_messages
            ):
                break
            if not removable:
                raise ContextError("CONTEXT_LIMIT_EXCEEDED", "Mandatory context or replay units exceed the fixed capacity")
            removed = removable.pop(0)
            selected.remove(removed)
            omitted[removed.unit_id] = "capacity"
        validate_model_input(bundle)
        selected_sources = tuple(sorted(
            (source_map[source_id] for source_id in {source_id for unit in selected for source_id in unit.source_ids}),
            key=lambda source: source.source_id,
        ))
        source_digest = _source_digest(selected_sources)
        input_hash = sha256(data).hexdigest()
        assembly_hash = sha256(assembly_bytes).hexdigest()
        manifest = {
            "schema_version": 1, "policy_version": "deterministic-context.v1",
            "assembly_id": assembly_id, "context": dict(context), "role": role,
            "model_profile_sha256": profile_hash, "input_sha256": input_hash,
            "assembly_sha256": assembly_hash,
            "tool_exposure_sha256": exposure.sha256, "source_validity_digest": source_digest,
            "sources": [asdict(source) for source in selected_sources],
            "candidate_sources": [asdict(source) for source in sorted(sources, key=lambda source: source.source_id)],
            "units": [{
                "unit_id": unit.unit_id, "ordinal": unit.ordinal,
                "mandatory": unit.mandatory, "source_ids": list(unit.source_ids),
                "unit_sha256": _digest(normalized[unit.unit_id]),
                "selected": unit.unit_id not in omitted,
                "reason": omitted.get(unit.unit_id, "mandatory" if unit.mandatory else "within_capacity"),
            } for unit in ordered],
            "measurement": asdict(measurement), "input_budget_tokens": budget,
            "capacity": asdict(capacity), "model_compaction_enabled": False,
        }
        manifest_bytes = canonical_bytes(manifest)
        if len(manifest_bytes) > 1_048_576:
            raise ContextError("CONTEXT_INVALID", "Context manifest exceeds byte limit")
        manifest_hash = sha256(manifest_bytes).hexdigest()
        guard = SourceGuard(assembly_id, _digest(context), source_digest, manifest_hash, selected_sources)
        return PreparedContext(data, input_hash, manifest_bytes, manifest_hash, guard, measurement, exposure, assembly_bytes, assembly_hash)

    @staticmethod
    def _measurement(measurement: InputMeasurement, profile_hash: str) -> None:
        if (
            not isinstance(measurement, InputMeasurement)
            or not _integer(measurement.input_tokens)
            or not _integer(measurement.request_bytes)
            or measurement.quality not in {"exact", "estimated"}
            or not measurement.counter_version or len(measurement.counter_version) > 256
            or measurement.profile_sha256 != profile_hash
        ):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "A compatible request measurement is required")


def select_session_history(
    messages: tuple[HistoryMessage, ...], *, session_id: str, workspace_id: str,
    current_run_id: str, formal_result_message_ids: Mapping[str, str],
) -> tuple[HistoryMessage, ...]:
    """Select historical semantics; never carry provider continuation across Runs."""
    if len(messages) > 4096:
        raise ContextError("CONTEXT_INVALID", "History candidate count exceeds limit")
    seen: set[str] = set()
    ordinals: set[int] = set()
    selected: list[HistoryMessage] = []
    for item in sorted(messages, key=lambda item: (item.ordinal, item.message_id)):
        if item.message_id in seen or item.ordinal in ordinals or not _integer(item.ordinal):
            raise ContextError("CONTEXT_INVALID", "Duplicate history identity or order")
        seen.add(item.message_id)
        ordinals.add(item.ordinal)
        if item.session_id != session_id or item.workspace_id != workspace_id or item.run_id == current_run_id:
            continue
        wrapper = dict(item.message)
        validate(SCHEMA, wrapper, "ModelMessage")
        message = wrapper["message"]
        if message["tool_calls"] or message["role"] in {"tool", "system"}:
            continue
        if wrapper["provenance"]["usage_class"] == "superseded":
            continue
        if message["role"] == "assistant":
            if (
                item.run_id is None or formal_result_message_ids.get(item.run_id) != item.message_id
                or wrapper["provenance"]["usage_class"] != "run_result"
            ):
                continue
        elif message["role"] != "user" or not item.persistent_user_constraint:
            continue
        if wrapper["provenance"]["source_input_entry_id"] is not None and not item.input_applied:
            continue
        wrapper = loads(canonical_bytes(wrapper).decode("utf-8"))
        wrapper["continuation_ref"] = None
        selected.append(HistoryMessage(
            item.message_id, item.run_id, item.session_id, item.workspace_id,
            item.ordinal, wrapper, item.persistent_user_constraint, item.input_applied,
        ))
    return tuple(selected)
