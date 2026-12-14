"""Explicit state12 composition over the original model and graph owners."""

from typing import Any

from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_continuation import ActiveCompactionContinuation
from devflow.runtime.compaction_fallback_authority import fallback_for_step
from devflow.runtime.compaction_fallback_steps import ActiveFallbackPreparation
from devflow.runtime.compaction_execution import ActiveSuccessorAdoption
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_successor_steps import ActiveSuccessorPreparation
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import (
    CompactionModelDispatch, FallbackModelDispatch, GenericModelDispatch, SuccessorModelDispatch,
    validate_dispatch_request,
)
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, CompactionContinuation, CompactionFallback,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.agent.state.ports import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.models.ports import ModelProvider
from devflow.application.common.errors import StorageError
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.agent_sources import AgentSourceService


class CompactionOwnerServices:
    """Optional service family created only for an enabled compaction profile."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService,
                 ordinary: GenericModelDispatch) -> None:
        self.model_router = CompactionModelRouter(ordinary, runtime.sources, runtime.scheduler)
        self.preparation = ActiveCompactionPreparation(coordinator, runtime)
        self.successor_preparation = ActiveSuccessorPreparation(coordinator, runtime)
        self.successor_adoption = ActiveSuccessorAdoption(coordinator, runtime)
        self.continuation = CompactionContinuationRuntime(coordinator, runtime)


class CompactionModelRouter:
    """Select a verifier from durable request facts, never from a failed attempt."""

    def __init__(self, ordinary: GenericModelDispatch, sources: AgentSourceService,
                 scheduler: RunScheduler) -> None:
        if ordinary.sources is not sources or sources.scheduler is not scheduler:
            raise ValueError("Model routing requires the original source and dispatch owners")
        self.ordinary, self.sources, self.scheduler = ordinary, sources, scheduler
        self.summary = CompactionModelDispatch(sources, scheduler=scheduler,
            artifacts_factory=ordinary.artifacts_factory, credentials_factory=ordinary.credentials_factory,
            http_transport_factory=ordinary.http_transport_factory)
        self.successor = SuccessorModelDispatch(sources, scheduler=scheduler,
            artifacts_factory=ordinary.artifacts_factory, credentials_factory=ordinary.credentials_factory,
            http_transport_factory=ordinary.http_transport_factory)
        self.fallback = FallbackModelDispatch(sources, scheduler=scheduler,
            artifacts_factory=ordinary.artifacts_factory, credentials_factory=ordinary.credentials_factory,
            http_transport_factory=ordinary.http_transport_factory)

    def _select(self, request: dict[str, Any]) -> GenericModelDispatch:
        validate_dispatch_request(request)
        step = request["step"]
        with self.scheduler.database.transaction() as tx:
            run = self.sources._run(tx, step["context"]["run_id"])
            identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                     run["graph_version"], run["state_schema_version"])
            row = tx.execute("SELECT * FROM model_steps WHERE run_id=? AND id=?",
                             (identity.run_id, step["model_step_id"])).fetchone()
            if row is None or row["role"] != step["role"]:
                raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
            successor = tx.execute("SELECT 1 FROM compaction_successors WHERE run_id=? AND id=?",
                                   (identity.run_id, row["request_id"])).fetchone() is not None
            fallback = fallback_for_step(tx, identity, row) is not None
            summary = row["role"] == "compactor"
            if sum((successor, fallback, summary)) > 1:
                raise StorageError("COMPACTION_DISPATCH_CONFLICT")
            if successor or fallback or summary:
                if (identity.graph_version, identity.state_schema_version) != (
                        FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
                    raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
                return self.summary if summary else self.successor if successor else self.fallback
            return self.ordinary

    def factory(self, request: dict[str, Any]) -> ModelProvider:
        return self._select(request).factory(request)

    def check(self, request: dict[str, Any], provider: ModelProvider) -> None:
        self._select(request).check(request, provider)


class CompactionContinuationRuntime:
    """Pair the original route and preparation services for the state12 protocol."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.route = ActiveCompactionContinuation(coordinator, runtime)
        self.preparation = ActiveFallbackPreparation(coordinator, runtime)

    async def load_compaction_continuation(self, identity: GraphIdentity,
                                           request: CompactionRequest) -> CompactionContinuation:
        return await self.route.load_compaction_continuation(identity, request)

    async def prepare_fallback_step(self, identity: GraphIdentity,
                                    fallback: CompactionFallback) -> PreparedLogicalModel | ModelLoopLimit:
        return await self.preparation.prepare_fallback_step(identity, fallback)
