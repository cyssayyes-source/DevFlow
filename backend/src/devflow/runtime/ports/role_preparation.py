"""Original role-request checkpoint facts, without context/adoption authority."""

from dataclasses import dataclass
from typing import Protocol

from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.graph import GraphPosition


ROLE_PREPARATION_GRAPH_VERSION = "devflow-run-graph-role-preparation-v1"
ROLE_PREPARATION_STATE_VERSION = 8
ROLE_PREPARATION_PROTOCOL = "role-preparation.v1"


@dataclass(frozen=True, slots=True)
class StoppedRolePreparation:
    """The request was stored before entry into its original model child.

    Runtime must independently verify its registered request, original segment,
    current sources/control and any context or compaction receipt. This value
    does not establish those facts or authorize model preparation/dispatch.
    """

    position: GraphPosition
    origin: GraphPosition
    request: ModelRoleRequest
    trigger_ref: str
    step_id: str | None
    applied_input_seq: int
    context_revision: int


class RolePreparationReader(Protocol):
    async def inspect_role_preparation(self, expected: GraphPosition) -> StoppedRolePreparation:
        """Read the stopped original parent/task transition without graph writes."""
        ...
