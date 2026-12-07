"""Read-only facts at one stopped graph position, not scheduling authority."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.runtime.ports.agent import ModelOutcome, PreparedModelStep
from devflow.runtime.ports.graph import GraphPosition, TaskPosition


@dataclass(frozen=True, slots=True)
class ModelRetryBoundary:
    task: TaskPosition
    step: PreparedModelStep
    outcome: ModelOutcome


@dataclass(frozen=True, slots=True)
class StoppedBoundaryFacts:
    position: GraphPosition
    control_status: Literal["verified", "not_control", "unverified"]
    control_reason: str | None = None
    control_task: TaskPosition | None = None
    completion_candidate_ref: str | None = None
    model_retry: ModelRetryBoundary | None = None


class StoppedBoundaryReader(Protocol):
    async def inspect_stopped_boundary(self, expected: GraphPosition) -> StoppedBoundaryFacts:
        """Read exact stopped non-HITL facts; unknown control reasons stay absent.

        Runtime still checks its own receipts, retry time and admission. The
        returned facts do not authorize advancement, retry or finalization.
        """
        ...
