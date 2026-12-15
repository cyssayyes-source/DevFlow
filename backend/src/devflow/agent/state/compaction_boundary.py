"""Original compactor checkpoint facts, not summary publication authority."""

from dataclasses import dataclass
from typing import Protocol

from devflow.agent.ports import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.models.retry_resolution import ModelRetryResolution


COMPACTION_GRAPH_VERSION = "devflow-run-graph-compaction-request-v1"
COMPACTION_STATE_VERSION = 9
COMPACTION_PROTOCOL = "compaction-request.v1"


@dataclass(frozen=True, slots=True)
class StoppedCompactionResult:
    position: GraphPosition
    origin: GraphPosition
    request: CompactionRequest
    preparation: PreparedLogicalModel | ModelLoopLimit
    outcome: ModelOutcome | None
    retry_resolution: ModelRetryResolution | None


class CompactionCheckpointReader(Protocol):
    async def verify_compaction_route(
        self, identity: GraphIdentity, original_request: ModelRoleRequest,
    ) -> GraphPosition:
        """Verify the admitted ordinary route before loading its registration."""
        ...

    async def verify_compaction_preparation(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> GraphPosition:
        """Verify the original child preparation before any logical step exists."""
        ...

    async def verify_compaction_step(
        self, identity: GraphIdentity, request: CompactionRequest,
        step: PreparedModelStep, *, outcome: ModelOutcome | None = None,
    ) -> GraphPosition:
        """Verify the exact active leaf against A's original complete request."""
        ...

    async def inspect_compaction_result(self, expected: GraphPosition) -> StoppedCompactionResult:
        """Read original stopped results; accepted does not mean ready/adopted."""
        ...
