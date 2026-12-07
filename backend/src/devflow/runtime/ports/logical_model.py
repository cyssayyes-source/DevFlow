"""Internal logical-step receipts; runtime owns counting and final admission."""

from dataclasses import dataclass
from typing import Protocol

from devflow.runtime.ports.agent import ModelGraphError, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, TaskPosition


LOGICAL_RUN_GRAPH_VERSION = "devflow-run-graph-loop-only-v1"
LOGICAL_RUN_STATE_VERSION = 7
LOGICAL_RUN_PROTOCOL = "logical-loops.v1"
_MAX_INTEGER = 9007199254740991


def _base(identity: GraphIdentity, request: ModelRoleRequest, decision_ref: str,
          limits_ref: str, max_loops: int) -> None:
    if (not isinstance(identity, GraphIdentity) or not isinstance(request, ModelRoleRequest)
            or type(decision_ref) is not str or not decision_ref.strip() or len(decision_ref) > 512
            or type(limits_ref) is not str or len(limits_ref) != 64
            or any(char not in "0123456789abcdef" for char in limits_ref)
            or type(max_loops) is not int or not 1 <= max_loops <= _MAX_INTEGER):
        raise ModelGraphError("Invalid logical model receipt binding")


@dataclass(frozen=True, slots=True)
class PreparedLogicalModel:
    identity: GraphIdentity
    request: ModelRoleRequest
    step: PreparedModelStep
    decision_ref: str
    limits_ref: str
    ordinal: int
    max_loops: int

    def __post_init__(self) -> None:
        _base(self.identity, self.request, self.decision_ref, self.limits_ref, self.max_loops)
        if (not isinstance(self.step, PreparedModelStep)
                or (self.step.request_id, self.step.role) != (self.request.request_id, self.request.role)
                or type(self.ordinal) is not int or not 1 <= self.ordinal <= self.max_loops):
            raise ModelGraphError("Invalid prepared logical model step")


@dataclass(frozen=True, slots=True)
class ModelLoopLimit:
    identity: GraphIdentity
    request: ModelRoleRequest
    decision_ref: str
    limits_ref: str
    consumed_loops: int
    max_loops: int

    def __post_init__(self) -> None:
        _base(self.identity, self.request, self.decision_ref, self.limits_ref, self.max_loops)
        if type(self.consumed_loops) is not int or self.consumed_loops != self.max_loops:
            raise ModelGraphError("Logical model limit requires the exact consumed count")


class LogicalModelRuntime(Protocol):
    async def prepare_logical_model_step(
        self, identity: GraphIdentity, request: ModelRoleRequest,
    ) -> PreparedLogicalModel | ModelLoopLimit:
        """Atomically register one original step or return its durable limit receipt.

        Runtime checks the registered full request and original limits. Reentry
        reuses the original receipt, even at the limit. A limit creates no step
        or attempt. Retries of an existing step do not increment the count.
        """
        ...


@dataclass(frozen=True, slots=True)
class StoppedModelLoopLimit:
    position: GraphPosition
    task: TaskPosition
    limit: ModelLoopLimit


class ModelLoopLimitReader(Protocol):
    async def inspect_model_loop_limit(self, expected: GraphPosition) -> StoppedModelLoopLimit:
        """Read exact stopped checkpoint facts; never authorize termination."""
        ...
