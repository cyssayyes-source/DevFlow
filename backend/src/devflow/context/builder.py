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
from devflow.context.documents import (
    ContextDocumentError, encode_context_document, validate_context_document,
    validate_prepared_context,
)
from devflow.context.ports import (
    CapacityPolicy, ContextUnit, HistoryMessage, InputMeasurement, PreparedContext,
    RequestMeter, Role, SourceGuard, SourceVersion, ToolExposureSnapshot,
)


class ContextError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ValidatedRequestOverflow(ContextError):
    """A complete, valid replay whose measured wire request exceeds its limit."""

    def __init__(self, measurement: InputMeasurement) -> None:
        super().__init__("CONTEXT_LIMIT_EXCEEDED", "Projected request exceeds the hard byte limit")
        self.measurement = measurement


_HASH = re.compile(r"[0-9a-f]{64}\Z")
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
    try:
        encode_context_document("SourceGuard", guard)
    except ContextDocumentError as exc:
        raise ContextError("CONTEXT_SOURCE_INVALID", "Invalid source guard") from exc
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


def freeze_tool_exposure(
    *, role: Role, catalog: Mapping[str, Any], profile_sha256: str,
    entries: tuple[Mapping[str, Any], ...],
) -> ToolExposureSnapshot:
    """Freeze an already projected schema map; no discovery or schema weakening."""
    try:
        if len(entries) > 128:
            raise ContextDocumentError()
        document: dict[str, Any] = {
            "catalog": dict(catalog), "role": role, "profile_digest": profile_sha256,
            "entries": [dict(entry) for entry in entries],
        }
        validate_context_document("ModelToolExposure", document)
        document["entries"] = sorted(document["entries"], key=lambda entry: entry["provider_name"])
        data = encode_context_document("ModelToolExposure", document)
    except (ContextDocumentError, TypeError, ValueError) as exc:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Invalid fixed tool exposure") from exc
    if len(data) > 262_144:
        raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure exceeds byte limit")
    return ToolExposureSnapshot(data, sha256(data).hexdigest())


def resolve_exposed_tool(snapshot: ToolExposureSnapshot, provider_name: str) -> dict[str, Any]:
    """Resolve an old response against its original snapshot, never the latest catalog."""
    document = _exposure(snapshot)
    for entry in document["entries"]:
        if entry["provider_name"] == provider_name:
            return dict(entry["tool"])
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
    return dict(document)


class DeterministicContextBuilder:
    def __init__(self, meter: RequestMeter) -> None:
        self._meter = meter

    def _removal_count(
        self, selected: list[ContextUnit], removable: list[list[ContextUnit]],
        normalized: dict[str, list[dict[str, Any]]], bundle_fields: dict[str, Any],
        exposure: ToolExposureSnapshot, profile_hash: str, budget: int, byte_limit: int,
    ) -> int:
        """Find the first fitting prefix of removals after a validated, oversized request.

        The parent already fits the assembly and message caps. Removing independently
        replayable units cannot increase either. Only explicitly monotone wire meters
        can skip intermediate requests. The caller measures the final selection again,
        including the case where even the mandatory remainder is too large.
        """
        if len(removable) < 2 or getattr(self._meter, "supports_monotone_trimming", False) is not True:
            return 1
        low, high = 1, len(removable)
        while low < high:
            count = (low + high) // 2
            excluded = {unit.unit_id for group in removable[:count] for unit in group}
            messages = [message for unit in selected if unit.unit_id not in excluded
                        for message in normalized[unit.unit_id]]
            candidate = loads(canonical_bytes({**bundle_fields, "messages": messages}))
            measured = self._meter.measure(candidate, exposure)
            self._measurement(measured, profile_hash)
            if measured.input_tokens <= budget and measured.request_bytes <= byte_limit:
                high = count
            else:
                low = count + 1
        return low

    def _bundle_fields(
        self, context: Mapping[str, Any], model_profile: Mapping[str, Any],
        role: Role, projection: dict[str, Any], exposure: ToolExposureSnapshot,
    ) -> dict[str, Any]:
        return {"schema_version": 2, "context": dict(context), "model_profile": dict(model_profile)}

    def _validate_bundle(self, bundle: dict[str, Any]) -> None:
        validate_model_input(bundle)

    def _assembly(self, bundle: dict[str, Any], projection: dict[str, Any]) -> dict[str, Any]:
        return {"schema_version": 1, "bundle": bundle, "tool_exposure": projection}

    def _manifest(self, manifest: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
        return manifest

    def _validate_prepared(self, prepared: PreparedContext) -> None:
        validate_prepared_context(prepared)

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
        bundle_fields = self._bundle_fields(context, model_profile, role, projection, exposure)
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
        unit_digests: dict[str, str] = {}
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
            self._validate_bundle({**bundle_fields, "messages": messages})
            normalized[unit.unit_id] = messages
            unit_digests[unit.unit_id] = _digest(messages)
            unit_ids.add(unit.unit_id)
            ordinals.add(unit.ordinal)
        if not any(unit.mandatory for unit in ordered):
            raise ContextError("CONTEXT_INVALID", "At least one mandatory instruction unit is required")
        selected = list(ordered)
        omitted: dict[str, str] = {}
        duplicates: dict[tuple[str, tuple[str, ...]], ContextUnit] = {}
        duplicate_of: dict[str, str] = {}
        for candidate in sorted(ordered, key=lambda unit: (not unit.mandatory, unit.ordinal)):
            identity = (unit_digests[candidate.unit_id], tuple(sorted(candidate.source_ids)))
            if candidate.trim_group is not None:
                if candidate.mandatory or not isinstance(candidate.trim_group, str) or not candidate.trim_group:
                    raise ContextError("CONTEXT_INVALID", "Only optional units can share a trim group")
                continue
            if identity in duplicates:
                selected.remove(candidate)
                omitted[candidate.unit_id] = "duplicate"
                duplicate_of[candidate.unit_id] = duplicates[identity].unit_id
            else:
                duplicates[identity] = candidate
        # Drop low-priority optional units, oldest first; retain original chronology.
        groups: dict[tuple[bool, str], list[ContextUnit]] = {}
        for unit in selected:
            if not unit.mandatory:
                group = groups.setdefault((unit.trim_group is None, unit.trim_group or unit.unit_id), [])
                if group and group[0].priority != unit.priority:
                    raise ContextError("CONTEXT_INVALID", "Inconsistent trim group priority")
                group.append(unit)
        removable = sorted(groups.values(), key=lambda group: (group[0].priority, group[0].ordinal, group[0].unit_id))
        replay_checked = False
        while True:
            remove_count = 1
            bundle: dict[str, Any] = {
                **bundle_fields,
                "messages": [message for unit in selected for message in normalized[unit.unit_id]],
            }
            data = canonical_bytes(bundle)
            assembly_bytes = canonical_bytes(self._assembly(bundle, projection))
            # Candidate unions may exceed the Provider's message contract even
            # though each unit is valid. Trim whole units before that boundary.
            if len(assembly_bytes) <= capacity.max_request_bytes and len(bundle["messages"]) <= capacity.max_messages:
                try:
                    measurement = self._meter.measure(loads(data.decode("utf-8")), exposure)
                except ContextError as error:
                    if error.code != "CONTEXT_LIMIT_EXCEEDED":
                        raise
                else:
                    self._measurement(measurement, profile_hash)
                    replay_checked = True
                    if measurement.input_tokens <= budget and measurement.request_bytes <= capacity.max_request_bytes:
                        break
                    remove_count = self._removal_count(
                        selected, removable, normalized, bundle_fields, exposure, profile_hash,
                        budget, capacity.max_request_bytes,
                    )
            if not replay_checked:
                # A compact bundle can expand past the meter's wire limit. Do
                # not discard any unit until its full replay has been checked.
                for unit in selected:
                    unit_bundle = {**bundle_fields, "messages": normalized[unit.unit_id]}
                    try:
                        checked = self._meter.measure(loads(canonical_bytes(unit_bundle)), exposure)
                    except ValidatedRequestOverflow as error:
                        self._measurement(error.measurement, profile_hash)
                        if unit.mandatory:
                            raise
                    else:
                        self._measurement(checked, profile_hash)
                replay_checked = True
            if not removable:
                raise ContextError("CONTEXT_LIMIT_EXCEEDED", "Mandatory context or replay units exceed the fixed capacity")
            for removed_group in removable[:remove_count]:
                for removed in removed_group:
                    omitted[removed.unit_id] = "capacity"
            del removable[:remove_count]
            selected = [unit for unit in selected if unit.unit_id not in omitted]
        # A duplicate reason requires its representative in the final selection.
        for unit_id, representative_id in duplicate_of.items():
            if omitted.get(representative_id) == "capacity":
                omitted[unit_id] = "capacity"
        self._validate_bundle(bundle)
        selected_sources = tuple(sorted(
            (source_map[source_id] for source_id in {source_id for unit in selected for source_id in unit.source_ids}),
            key=lambda source: source.source_id,
        ))
        source_digest = _source_digest(selected_sources)
        input_hash = sha256(data).hexdigest()
        assembly_hash = sha256(assembly_bytes).hexdigest()
        manifest = self._manifest({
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
                "unit_sha256": unit_digests[unit.unit_id],
                "selected": unit.unit_id not in omitted,
                "reason": omitted.get(unit.unit_id, "mandatory" if unit.mandatory else "within_capacity"),
            } for unit in ordered],
            "measurement": asdict(measurement), "input_budget_tokens": budget,
            "capacity": asdict(capacity), "model_compaction_enabled": False,
        }, bundle)
        manifest_bytes = canonical_bytes(manifest)
        if len(manifest_bytes) > 1_048_576:
            raise ContextError("CONTEXT_INVALID", "Context manifest exceeds byte limit")
        manifest_hash = sha256(manifest_bytes).hexdigest()
        guard = SourceGuard(assembly_id, _digest(context), source_digest, manifest_hash, selected_sources)
        prepared = PreparedContext(data, input_hash, manifest_bytes, manifest_hash, guard, measurement, exposure, assembly_bytes, assembly_hash)
        try:
            self._validate_prepared(prepared)
        except ContextDocumentError as exc:
            raise ContextError("CONTEXT_INVALID", "Prepared context violates the context contract") from exc
        return prepared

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
