"""Original compaction request facts; construction grants no model authority."""

from dataclasses import dataclass
from typing import Protocol

from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel


@dataclass(frozen=True, slots=True)
class CompactionRequest:
    identity: GraphIdentity
    original_request: ModelRoleRequest
    summary_request: ModelRoleRequest
    context_ref: ArtifactRef
    binding_sha256: str
    decision_ref: str


class CompactionRuntime(Protocol):
    async def load_compaction_request(self, identity: GraphIdentity,
                                      original_request: ModelRoleRequest) -> CompactionRequest | None:
        """Read the original registration; None means no selected compaction."""
        ...

    async def prepare_compaction_step(self, identity: GraphIdentity,
                                      request: CompactionRequest) -> PreparedLogicalModel | ModelLoopLimit:
        """Recheck the actual active origin and commit one logical preparation."""
        ...
