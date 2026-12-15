"""Candidate successor links and original checkpoint readers, not adoption authority."""

from dataclasses import dataclass
from typing import Protocol

from devflow.agent.ports import ModelOutcome
from devflow.agent.state.compaction_boundary import CompactionCheckpointReader
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel


SUCCESSOR_GRAPH_VERSION = "devflow-run-graph-compaction-successor-v1"
SUCCESSOR_STATE_VERSION = 10
SUCCESSOR_PROTOCOL = "compaction-successor.v1"


@dataclass(frozen=True, slots=True)
class PreparedCompactionLink:
    successor: CompactionSuccessor
    preparation: PreparedLogicalModel


@dataclass(frozen=True, slots=True)
class StoppedCompactionLink:
    position: GraphPosition
    origin: GraphPosition
    link: PreparedCompactionLink


class CompactionSuccessorRuntime(Protocol):
    async def load_compaction_successor(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> CompactionSuccessor:
        """Load the original registration at the active compaction_ready node.

        Missing registration is a refusal, never an ordinary-model fallback.
        The original accepted summary and current scope remain runtime checks.
        """
        ...

    async def prepare_successor_step(
        self, identity: GraphIdentity, successor: CompactionSuccessor,
    ) -> PreparedLogicalModel | ModelLoopLimit:
        """Use the exact active prepare_successor_step proof to count once.

        A typed limit creates neither a prepared link nor adoption. Successful
        preparation alone permits no request; conditional adoption is separate.
        """
        ...


class CompactionSuccessorCheckpointReader(CompactionCheckpointReader, Protocol):
    async def verify_successor_route(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> GraphPosition:
        """Verify active compaction_ready and its original accepted summary."""
        ...

    async def verify_successor_preparation(
        self, identity: GraphIdentity, successor: CompactionSuccessor,
    ) -> GraphPosition:
        """Verify active successor/prepare_successor_step before a step exists."""
        ...

    async def inspect_compaction_link(self, expected: GraphPosition) -> StoppedCompactionLink:
        """Read the stopped successor_adoption_gate and exact prepare lineage.

        Only an actual stopped original adapter can supply these facts. A
        constructed or decoded value does not establish a stopped writer.
        """
        ...

    async def verify_successor_adoption(
        self, identity: GraphIdentity, link: PreparedCompactionLink,
    ) -> GraphPosition:
        """Verify the original active state11 adoption gate and complete link.

        This proves only checkpoint ancestry and current driver ownership.
        Runtime must independently require current business adoption.
        """
        ...

    async def verify_successor_step(
        self, identity: GraphIdentity, link: PreparedCompactionLink, *,
        outcome: ModelOutcome | None = None,
    ) -> GraphPosition:
        """Verify active request_once, or retry_gate with its entire outcome.

        This preserves the complete link; runtime separately checks adoption,
        source validity, ownership and final admission in its transaction.
        """
        ...
