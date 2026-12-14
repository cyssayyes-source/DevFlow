"""Internal resource-only graph candidate; A owns all receipts and admission."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.tools.types import ArtifactRef, ManagedProcessRef, ReservedInvocation


RESOURCE_GRAPH_PROTOCOL = "resource-graph.v1"
RESOURCE_GRAPH_VERSION = "devflow-run-graph-resource-v1"
RESOURCE_STATE_VERSION = 6


class ResourceGraphError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ResourceBoundary:
    identity: GraphIdentity
    process: ManagedProcessRef
    launch_result_ref: ArtifactRef


@dataclass(frozen=True, slots=True)
class ResourceOperation:
    boundary: ResourceBoundary
    sequence: int
    operation_id: str
    operation: Literal["query", "terminate"]
    invocation: ReservedInvocation
    receipt_ref: ArtifactRef


@dataclass(frozen=True, slots=True)
class ResourceOperationResult:
    operation: ResourceOperation
    status: Literal["observed", "unknown"]
    result_ref: ArtifactRef


@dataclass(frozen=True, slots=True)
class ResourceDecision:
    boundary: ResourceBoundary
    decision_ref: ArtifactRef
    disposition: Literal["wait", "query", "terminate", "settled", "unknown"]
    operation: ResourceOperation | None = None
    settlement_ref: ArtifactRef | None = None


class ResourceGraphRuntime(Protocol):
    async def inspect_resource(
        self, boundary: ResourceBoundary, previous: ResourceOperationResult | None,
        position: GraphPosition,
    ) -> ResourceDecision:
        """Read or commit a decision for this original resource and dispatch.

        Bind the original launch result/reservation/process identity and all
        passed values to durable records. Reentry after receipt commit but before
        graph save must return that same decision. Each operation has a stable
        ID, original ReservedInvocation and immutable receipt; sequence begins
        at one and increases only after an observed result. Operation count is a
        graph ceiling, not a reservation grant. The next proposal beyond that
        ceiling is retained but never executed. Wait performs no resource I/O.

        Settled requires the original durable result, actual stopped tree and
        drained writers, zero active processes, exit code and completed cleanup.
        A query observing a running process is not settlement. Pause requested
        cannot be confirmed until this gate is settled. Cancel/deadline/fault
        cleanup belongs to the original runtime owner, independent of the graph.
        """
        ...

    async def execute_resource_once(
        self, operation: ResourceOperation, position: GraphPosition,
    ) -> ResourceOperationResult:
        """Reuse original results before considering any new physical action.

        A verifies the decision receipt, original resource/arguments, invocation,
        reservation, current authority, rate, lifetime, budgets and resource CAS.
        Query cannot authorize terminate. A request exception does not establish
        non-dispatch; retain the original operation and cleanup through recovery.
        Never replay unknown effects. No autonomous retries or model calls.
        """
        ...

"""Original stopped resource facts; runtime still owns every admission decision."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.agent.state.ports import GraphPosition, TaskPosition
from devflow.agent.state.resource import (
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
