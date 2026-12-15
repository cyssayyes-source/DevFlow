"""Explicit adopted-successor graph capability, separate from preparation."""

from typing import Protocol

from devflow.agent.state.compaction_link import PreparedCompactionLink
from devflow.agent.state.ports import GraphIdentity


ADOPTED_GRAPH_VERSION = "devflow-run-graph-compaction-adopted-v1"
ADOPTED_STATE_VERSION = 11
ADOPTED_PROTOCOL = "compaction-adopted.v1"


class CompactionAdoptionRuntime(Protocol):
    async def require_successor_adopted(
        self, identity: GraphIdentity, link: PreparedCompactionLink,
    ) -> None:
        """Recheck the original adoption and current scope before the send stop.

        Returning normally does not replace the active checkpoint proof or
        the runtime's final transactional send and source checks.
        """
        ...
