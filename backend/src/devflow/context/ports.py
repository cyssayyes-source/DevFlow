"""Candidate context ports for G0; frozen v2 message documents are reused as-is.

Artifact publication and current-source acquisition belong to the runtime. These
values never grant execution permission and contain no model SDK objects.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Mapping, Protocol


Role = Literal["planner", "actor", "evaluator", "reporter", "compactor"]
SourceStatus = Literal["active", "stale", "superseded", "deleted"]


@dataclass(frozen=True, slots=True)
class SourceVersion:
    source_id: str
    workspace_id: str
    version: int
    validity_version: int
    sha256: str
    status: SourceStatus = "active"
    expires_at: str | None = None


@dataclass(frozen=True, slots=True)
class ContextUnit:
    """One atomic replay unit; ordering is independent of selection priority."""

    unit_id: str
    ordinal: int
    messages: tuple[Mapping[str, Any], ...]
    source_ids: tuple[str, ...]
    mandatory: bool
    priority: int
    trim_group: str | None = None


@dataclass(frozen=True, slots=True)
class CapacityPolicy:
    context_tokens: int
    input_limit_tokens: int
    max_output_tokens: int
    margin_tokens: int
    max_request_bytes: int = 1_048_576
    max_messages: int = 256


@dataclass(frozen=True, slots=True)
class InputMeasurement:
    """Input estimate must be conservative when exact counting is unavailable."""

    input_tokens: int
    quality: Literal["exact", "estimated"]
    counter_version: str
    profile_sha256: str
    request_bytes: int


@dataclass(frozen=True, slots=True)
class ToolExposureSnapshot:
    """Canonical candidate exposure, kept outside the frozen v2 bundle shape."""

    document_bytes: bytes
    sha256: str


class RequestMeter(Protocol):
    def measure(
        self, bundle: Mapping[str, Any], exposure: ToolExposureSnapshot,
    ) -> InputMeasurement:
        """Measure the final provider input, including replay, schemas and overhead.

        Implementations must be deterministic and use already loaded data; this
        port does not authorize artifact reads or any network/model request.
        """
        ...


@dataclass(frozen=True, slots=True)
class SourceGuard:
    assembly_id: str
    context_sha256: str
    source_validity_digest: str
    manifest_sha256: str
    sources: tuple[SourceVersion, ...]


@dataclass(frozen=True, slots=True)
class PreparedContext:
    """Bytes are ready for A's immutable ArtifactStore, not already published."""

    input_bytes: bytes
    input_sha256: str
    manifest_bytes: bytes
    manifest_sha256: str
    source_guard: SourceGuard
    measurement: InputMeasurement
    exposure: ToolExposureSnapshot
    assembly_bytes: bytes
    assembly_sha256: str


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    message_id: str
    run_id: str | None
    session_id: str
    workspace_id: str
    ordinal: int
    message: Mapping[str, Any]
    persistent_user_constraint: bool = False
    input_applied: bool = False


class ContextBuilderPort(Protocol):
    def build(
        self, *, assembly_id: str, context: Mapping[str, Any],
        model_profile: Mapping[str, Any], role: Role,
        units: tuple[ContextUnit, ...], sources: tuple[SourceVersion, ...],
        exposure: ToolExposureSnapshot, capacity: CapacityPolicy,
        server_now: datetime,
    ) -> PreparedContext: ...
