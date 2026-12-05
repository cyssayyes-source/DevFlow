"""Read-only graph recovery facts; runtime owns retirement and admission."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, Protocol

from devflow.runtime.ports.agent import WaitEntry
from devflow.runtime.ports.graph import GraphPosition, TaskPosition


HUMAN_WAIT_MARKER: Final = "human-wait.v2"


@dataclass(frozen=True, slots=True)
class UnenteredWaitProof:
    kind: Literal["unentered_wait"]
    marker: Literal["human-wait.v2"]
    entry: WaitEntry
    origin: GraphPosition
    position: GraphPosition
    awaiting_task: TaskPosition
    parent_checkpoint_id: str


class UnenteredWaitInspector(Protocol):
    async def inspect_unentered_wait(
        self, origin: GraphPosition, entry: WaitEntry,
    ) -> UnenteredWaitProof:
        """Inspect a stopped driver; absence alone never proves an unentered wait.

        Requires the marked original child checkpoint and its direct successor,
        the unchanged ancestor task chain, the original persisted entry, and no
        interrupt, resume, consumption or unresolved writer. Runtime separately
        verifies the original dispatch/epoch and absence of a dispatched intent.
        This proof neither retires the wait nor grants permission to advance.
        """
        ...
