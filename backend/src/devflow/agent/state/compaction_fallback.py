"""Explicit original-input continuation values, not business authorization."""

from dataclasses import dataclass
from typing import Protocol, TypeAlias

from devflow.agent.ports import ModelOutcome
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.compaction_link import CompactionSuccessorCheckpointReader
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel


FALLBACK_GRAPH_VERSION = "devflow-run-graph-compaction-fallback-v1"
FALLBACK_STATE_VERSION = 12
FALLBACK_PROTOCOL = "compaction-fallback.v1"


@dataclass(frozen=True, slots=True)
class CompactionFallback:
    result: StoppedCompactionResult
    original_input_ref: ArtifactRef
    decision_ref: str


@dataclass(frozen=True, slots=True)
class PreparedCompactionFallback:
    fallback: CompactionFallback
    preparation: PreparedLogicalModel


CompactionContinuation: TypeAlias = CompactionSuccessor | CompactionFallback


class CompactionFallbackRuntime(Protocol):
    async def load_compaction_continuation(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> CompactionContinuation:
        """Select an explicit registration at the original compaction_ready.

        Only exact CompactionSuccessor or CompactionFallback values select a
        route. Missing, conflicting or invalid decisions refuse; no exception,
        None or boolean selects fallback. Runtime proves the complete original
        accepted summary, immutable decision and current admission under its
        active checkpoint reader. A historical loader alone is insufficient.
        """
        ...

    async def prepare_fallback_step(
        self, identity: GraphIdentity, fallback: CompactionFallback,
    ) -> PreparedLogicalModel | ModelLoopLimit:
        """Count/reuse the original ordinary request and exact original input.

        Runtime checks the active fallback/prepare_fallback_step, original
        decision, current sources/control and unchanged ordinary context. The
        summary count is retained. A typed limit creates no ordinary step;
        a prepared step does not replace the final send or retry fence.
        """
        ...


class CompactionFallbackCheckpointReader(CompactionSuccessorCheckpointReader, Protocol):
    async def verify_compaction_continuation(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> GraphPosition:
        """Verify active root compaction_ready and full accepted-summary ancestry."""
        ...

    async def verify_fallback_preparation(
        self, identity: GraphIdentity, fallback: CompactionFallback,
    ) -> GraphPosition:
        """Verify active fallback/prepare_fallback_step and its original route."""
        ...

    async def verify_fallback_step(
        self, identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
        outcome: ModelOutcome | None = None,
    ) -> GraphPosition:
        """Verify original request_once, or retry_gate with the full retry outcome.

        The exact decision/result/input/preparation and original route ancestry
        remain bound. Proof of checkpoint facts does not authorize sending.
        """
        ...
