"""Prepare original compaction inputs while the original graph owner is held."""

from devflow.runtime.compaction_context import CompactionContextService, RegisteredCompactionContext
from devflow.runtime.compaction_requests import CompactionModelRequests
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit
from devflow.runtime.ports.role_preparation import StoppedRolePreparation
from devflow.runtime.sources import RegisteredContext


class StoppedCompactionPreparation:
    """Internal composition only; returned registrations never authorize a send."""

    def __init__(self, coordinator: GraphCoordinator, contexts: CompactionContextService) -> None:
        if coordinator._scheduler is not contexts.scheduler:
            raise ValueError("Compaction requires the original coordinator and runtime scheduler")
        self.coordinator, self.contexts = coordinator, contexts

    async def prepare_original(self, expected: GraphPosition) -> RegisteredContext | ModelLoopLimit:
        def prepare(facts: StoppedRolePreparation) -> RegisteredContext | ModelLoopLimit:
            return self.contexts.preparation.prepare_original_context(expected.identity, facts.request)

        return await self.coordinator.prepare_at_role_boundary(expected, prepare)

    async def prepare_request(self, expected: GraphPosition, *,
                              unit_ids: tuple[str, ...]) -> CompactionRequest | ModelLoopLimit:
        """Register the original summary intent without preparing or sending a step."""
        def prepare(facts: StoppedRolePreparation) -> CompactionRequest | ModelLoopLimit:
            original = self.contexts.preparation.prepare_original_context(expected.identity, facts.request)
            if isinstance(original, ModelLoopLimit):
                return original
            return CompactionModelRequests(self.contexts)._prepare(facts, unit_ids=unit_ids)

        return await self.coordinator.prepare_at_role_boundary(expected, prepare)

    async def prepare_compaction(self, expected: GraphPosition, *,
                                 unit_ids: tuple[str, ...]) -> RegisteredCompactionContext | ModelLoopLimit:
        def prepare(facts: StoppedRolePreparation) -> RegisteredCompactionContext | ModelLoopLimit:
            original = self.contexts.preparation.prepare_original_context(expected.identity, facts.request)
            if isinstance(original, ModelLoopLimit):
                return original
            return self.contexts.prepare(expected.identity, facts.request, unit_ids=unit_ids)

        return await self.coordinator.prepare_at_role_boundary(expected, prepare)
