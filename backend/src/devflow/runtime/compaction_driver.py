"""Advance only after original stopped compaction publications are committed."""

from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_automatic import AutomaticCompactionPreparation
from devflow.runtime.compaction_context import CompactionContextService
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_fallback import CompactionFallbackService
from devflow.runtime.compaction_ready import CompactionReadyService
from devflow.runtime.compaction_replacement import CompactionReplacementService
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.runtime.compaction_versions import ADOPTED_SUCCESSOR_GRAPHS
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.ports import GraphPosition


class CompactionRunBoundary:
    """Original publication services; selection and model calls stay separate."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService, *,
                 policy: CompactionPolicy | None = None) -> None:
        if coordinator._scheduler is not runtime.scheduler:
            raise ValueError("Compaction boundary requires the original coordinator and runtime")
        self.coordinator, self.runtime = coordinator, runtime
        self.ready = CompactionReadyService(coordinator, runtime)
        self.replacement = CompactionReplacementService(coordinator, runtime)
        self.successor = CompactionSuccessorService(coordinator, runtime)
        self.adoption = CompactionAdoptionService(coordinator, runtime)
        self.fallback = CompactionFallbackService(coordinator, runtime)
        self.automatic = (None if policy is None else AutomaticCompactionPreparation(
            coordinator, CompactionContextService(runtime), policy))

    async def before_advance(self, expected: GraphPosition) -> None:
        version = (expected.identity.graph_version, expected.identity.state_schema_version)
        if version not in ADOPTED_SUCCESSOR_GRAPHS:
            raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
        if expected.next_nodes == ("compaction_route",) and self.automatic is not None:
            await self.automatic.prepare(expected)
        elif expected.next_nodes == ("compaction_ready",):
            fallback_enabled = version == (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)
            try:
                await self.ready.register(expected)
            except AdmissionDenied as error:
                if not fallback_enabled or error.code != "COMPACTION_CANDIDATE_INVALID":
                    raise
                # The original service independently proves the rejection and capacity.
                await self.fallback.register(expected)
                return
            measured = await self.replacement.evaluate(expected)
            if measured.disposition == "useful":
                await self.successor.register(expected)
            elif fallback_enabled and measured.disposition in {"no_benefit", "capacity_exceeded"}:
                await self.fallback.register(expected)
            else:
                raise AdmissionDenied("COMPACTION_REPLACEMENT_NOT_USEFUL")
        elif expected.next_nodes == ("compaction_result",):
            await self.coordinator.inspect_compaction_result(expected)
            raise AdmissionDenied("COMPACTION_RESULT_UNAVAILABLE")
        elif expected.tasks and expected.tasks[-1].node == "successor_adoption_gate":
            await self.adoption.adopt(expected)
