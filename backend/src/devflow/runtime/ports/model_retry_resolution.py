"""Internal retry decisions; runtime owns admission and immutable receipts."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity


RETRY_RESOLUTION_GRAPH_VERSION = "devflow-run-graph-retry-resolution-v1"
RETRY_RESOLUTION_STATE_VERSION = 4


@dataclass(frozen=True, slots=True)
class ModelRetryResolution:
    identity: GraphIdentity
    step: PreparedModelStep
    original_outcome: ModelOutcome
    disposition: Literal["wait", "ready", "superseded"]
    decision_ref: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.identity, GraphIdentity)
            or not isinstance(self.step, PreparedModelStep)
            or not isinstance(self.original_outcome, ModelOutcome)
            or self.original_outcome.kind != "retry_wait"
            or self.original_outcome.model_step_id != self.step.model_step_id
            or self.disposition not in {"wait", "ready", "superseded"}
            or not isinstance(self.decision_ref, str)
            or not self.decision_ref.strip() or len(self.decision_ref) > 512
        ):
            raise ModelGraphError("Invalid original model retry resolution")


class ModelRetryResolver(Protocol):
    async def resolve_model_retry(
        self, identity: GraphIdentity, step: PreparedModelStep, outcome: ModelOutcome,
    ) -> ModelRetryResolution:
        """Resolve this exact retired retry and persist its decision receipt.

        Runtime checks original identity/input/attempt/retirement and fresh
        control, source, authorization and budget facts transactionally. Only
        explicit input/source supersession may return superseded. Pause, stop,
        storage failure and unknown execution are refusals, not supersession.
        Reentry after a graph write failure must reuse the same committed
        decision; a wait may later resolve ready/superseded with a new receipt.
        A ready result never replaces final Gateway admission for the send.
        """
        ...
