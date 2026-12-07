"""Local completion-continuation facts, separate from admission and GraphPort."""

from dataclasses import dataclass
from typing import Literal, Protocol

from devflow.runtime.ports.graph import GraphPosition


@dataclass(frozen=True, slots=True)
class CompletionContinuationProof:
    origin: GraphPosition
    prepared: GraphPosition
    current: GraphPosition
    candidate_ref: str
    continuation_id: str
    phase: Literal["prepared", "applied"]


class CompletionContinuationInspector(Protocol):
    async def inspect_completion_continuation(
        self, origin: GraphPosition, *, candidate_ref: str, continuation_id: str,
    ) -> CompletionContinuationProof:
        """Verify one original update and at most its next completion-gate step.

        The driver must be stopped with drained writers. Runtime independently
        binds the original candidate, continuation intent and dispatch; this
        proof does not grant permission to advance or to retire an unknown step.
        """
        ...
