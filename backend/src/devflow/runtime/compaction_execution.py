"""Current original-owner admission at an explicit successor adoption gate."""

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_successor_authority import require_adopted_successor
from devflow.runtime.compaction_successor_context import InspectedSuccessorContext, SuccessorContextVerifier
from devflow.runtime.compaction_successor_steps import _origin
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.compaction_link import PreparedCompactionLink
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition


class ActiveSuccessorAdoption:
    """Recheck an adoption without creating a request, secret or model task."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.active = ActiveCompactionPreparation(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime
        self.verifier = SuccessorContextVerifier(coordinator, runtime)

    def _current(self, tx: SqliteUnitOfWork, identity: GraphIdentity, link: PreparedCompactionLink,
                 position: GraphPosition, inspected: InspectedSuccessorContext) -> None:
        _origin(tx, self.runtime, identity, position, "successor_adoption_gate")
        self.runtime.gateway._require_open(identity)
        step = self.runtime.gateway._read_step(tx, link.preparation.step)
        adopted = require_adopted_successor(tx, self.runtime.scheduler, identity, step)
        if (adopted.proof.link != link or adopted.proof.position != position
                or inspected.record.successor != link.successor):
            raise AdmissionDenied("COMPACTION_SUCCESSOR_ADOPTION_CHANGED")
        self.verifier.check_current(tx, inspected)

    def _check(self, identity: GraphIdentity, link: PreparedCompactionLink, position: GraphPosition) -> None:
        with self.runtime.database.transaction() as tx:
            _origin(tx, self.runtime, identity, position, "successor_adoption_gate")
            self.runtime.gateway._require_open(identity)
            step = self.runtime.gateway._read_step(tx, link.preparation.step)
            adopted = require_adopted_successor(tx, self.runtime.scheduler, identity, step)
            if adopted.proof.link != link or adopted.proof.position != position:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_ADOPTION_CHANGED")
            self.runtime.scheduler._admit(tx, identity)
        inspected = self.verifier.inspect(identity, link.successor.request)
        with self.runtime.database.transaction() as tx:
            self._current(tx, identity, link, position, inspected)

    async def require_successor_adopted(self, identity: GraphIdentity, link: PreparedCompactionLink) -> None:
        await self.coordinator.at_successor_adoption(identity, link,
            lambda position: self.active._operation(lambda: self._check(identity, link, position)))
