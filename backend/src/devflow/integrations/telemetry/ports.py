"""Optional, metadata-only observations of committed business facts.

These values grant no execution, recovery, accounting or publication authority.
Only the owner of a successful business commit may publish its projection.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol


ObservationKind = Literal["run", "graph", "model", "tool", "wait", "control"]
MeasurementQuality = Literal["measured", "estimated", "unknown"]


@dataclass(frozen=True, slots=True)
class TelemetryUsage:
    """Absolute evidence for one attempt, never a delta or budget charge.

    Null token counts and cost remain unknown. Cached input is a subset of input.
    Prices are intentionally absent until an authoritative price source exists.
    """

    input_tokens: int | None
    output_tokens: int | None
    cached_input_tokens: int | None
    measurement_quality: MeasurementQuality


@dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """Closed allowlist; no free-form text, attributes, artifacts or exceptions.

    Revision must increase for any changed snapshot of the same kind/entity.
    Replays retain that identity and revision. An attempt retry has a new entity.
    identity_at is the immutable observation origin for all its revisions.
    Times are UTC wall timestamps; duration is independently measured by the
    original owner, never inferred by subtracting clocks across processes.
    """

    run_id: str
    kind: ObservationKind
    entity_id: str
    revision: int
    phase: str
    occurred_at: str
    identity_at: str
    parent_kind: ObservationKind | None = None
    parent_id: str | None = None
    execution_epoch: int | None = None
    graph_segment_id: str | None = None
    node: str | None = None
    model_step_id: str | None = None
    attempt_id: str | None = None
    call_id: str | None = None
    wait_id: str | None = None
    provider: str | None = None
    model: str | None = None
    profile: str | None = None
    error_code: str | None = None
    adopted: bool | None = None
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: int | None = None
    usage: TelemetryUsage | None = None


@dataclass(frozen=True, slots=True)
class TelemetryStats:
    accepted: int = 0
    exported: int = 0
    dropped: int = 0
    failed: int = 0
    duplicates: int = 0
    closed: bool = False


class TelemetrySink(Protocol):
    def offer(self, event: TelemetryEvent) -> bool:
        """Nonblocking best effort; false means an observation gap, not failure."""
        ...


class TelemetryLifecycle(TelemetrySink, Protocol):
    def stats(self) -> TelemetryStats: ...

    def close(self, timeout: float = 2.0) -> TelemetryStats:
        """Stop accepting, drain within the bound, discard remaining observations."""
        ...


class NoopTelemetry:
    """Default sink. Does not inspect environment, import SDKs or open resources."""

    def __init__(self) -> None:
        self._closed = False

    def offer(self, event: TelemetryEvent) -> bool:
        return False

    def stats(self) -> TelemetryStats:
        return TelemetryStats(closed=self._closed)

    def close(self, timeout: float = 2.0) -> TelemetryStats:
        self._closed = True
        return self.stats()
