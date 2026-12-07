"""Original stopped resource facts; runtime still owns every admission decision."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.runtime.ports.graph import GraphPosition, TaskPosition
from devflow.runtime.ports.resource_graph import (
    ResourceBoundary, ResourceDecision, ResourceOperation, ResourceOperationResult,
)


@dataclass(frozen=True, slots=True)
class StoppedResourceFacts:
    position: GraphPosition
    task: TaskPosition
    phase: Literal["inspect", "execute", "settle", "blocked"]
    boundary: ResourceBoundary
    decision: ResourceDecision | None
    operation: ResourceOperation | None
    result: ResourceOperationResult | None


class ResourceBoundaryReader(Protocol):
    async def inspect_resource_boundary(self, expected: GraphPosition) -> StoppedResourceFacts:
        """Read the exact stopped resource child, never authorize or advance it.

        Runtime verifies its original launch/decision/operation/results and
        current controls independently. A blocked fact cannot be reinterpreted
        as settlement, and an observed result does not prove stopped writers.
        """
        ...
