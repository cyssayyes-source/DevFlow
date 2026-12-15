"""Candidate state13 fault continuation ports; no durable or send authority."""

from typing import Protocol

from devflow.agent.ports import ModelOutcome
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.compaction_fallback import (
    CompactionFallback, CompactionFallbackCheckpointReader, PreparedCompactionFallback,
)
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel


FAULT_GRAPH_VERSION = "devflow-run-graph-compaction-fault-v1"
FAULT_STATE_VERSION = 13
FAULT_PROTOCOL = "compaction-fault.v1"


class CompactionFaultRuntime(Protocol):
    async def load_failed_compaction_fallback(
        self, identity: GraphIdentity, request: CompactionRequest,
    ) -> CompactionFallback:
        """Load the registered decision at the original active compaction_result.

        Runtime requires the complete final fault, positive retirement, original
        receipt and current source/control/capacity under the actual reader.
        None, unavailable, missing evidence or exceptions never select a route.
        The returned value is not a grant to prepare or send without those gates.
        """
        ...

    async def prepare_failed_fallback_step(
        self, identity: GraphIdentity, fallback: CompactionFallback,
    ) -> PreparedLogicalModel | ModelLoopLimit:
        """Count/reuse the original ordinary task under its active preparation.

        Preserve original input, summary count, final attempt and prior retry
        facts. Recheck the decision and current authority in the logical-step
        transaction. A limit creates no ordinary step, prepared model or send.
        """
        ...


class CompactionFaultCheckpointReader(CompactionFallbackCheckpointReader, Protocol):
    async def verify_failed_compaction_continuation(
        self, identity: GraphIdentity, result: StoppedCompactionResult,
    ) -> GraphPosition:
        """Prove active compaction_result and full original fault ancestry.

        The serialized result's name does not assert this active writer stopped.
        Runtime owns independent retirement/receipt and current admission checks.
        """
        ...

    async def verify_failed_fallback_preparation(
        self, identity: GraphIdentity, fallback: CompactionFallback,
    ) -> GraphPosition:
        """Prove failed_fallback/prepare_failed_fallback_step and its route."""
        ...

    async def verify_failed_fallback_step(
        self, identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
        outcome: ModelOutcome | None = None,
    ) -> GraphPosition:
        """Prove request_once, or retry_gate with the original ordinary outcome.

        Match original decision/input/preparation and complete fault-route
        ancestry. The proof never replaces runtime's final send/retry fence.
        """
        ...
