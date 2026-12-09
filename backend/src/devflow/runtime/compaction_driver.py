"""Advance only after original stopped compaction publications are committed."""

from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_ready import CompactionReadyService
from devflow.runtime.compaction_replacement import CompactionReplacementService
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.graph import GraphPosition


class CompactionRunBoundary:
    """Original publication services; selection and model calls stay separate."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        if coordinator._scheduler is not runtime.scheduler:
            raise ValueError("Compaction boundary requires the original coordinator and runtime")
        self.coordinator, self.runtime = coordinator, runtime
        self.ready = CompactionReadyService(coordinator, runtime)
        self.replacement = CompactionReplacementService(coordinator, runtime)
        self.successor = CompactionSuccessorService(coordinator, runtime)
        self.adoption = CompactionAdoptionService(coordinator, runtime)

    async def before_advance(self, expected: GraphPosition) -> None:
        if (expected.identity.graph_version, expected.identity.state_schema_version) != (
                ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION):
            raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
        if expected.next_nodes == ("compaction_ready",):
            await self.ready.register(expected)
            measured = await self.replacement.evaluate(expected)
            if measured.disposition != "useful":
                raise AdmissionDenied("COMPACTION_REPLACEMENT_NOT_USEFUL")
            await self.successor.register(expected)
        elif expected.next_nodes == ("compaction_result",):
            await self.coordinator.inspect_compaction_result(expected)
            raise AdmissionDenied("COMPACTION_RESULT_UNAVAILABLE")
        elif expected.tasks and expected.tasks[-1].node == "successor_adoption_gate":
            await self.adoption.adopt(expected)
