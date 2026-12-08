"""Prepare one registered successor under its original active graph owner."""

from dataclasses import asdict, dataclass
from typing import Any

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_attempts import require_compaction_dispatch_position
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_successor_context import InspectedSuccessorContext, SuccessorContextVerifier
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.ports.storage import StorageError


def _origin(tx: SqliteUnitOfWork, runtime: AgentRuntimeService, identity: GraphIdentity,
            position: GraphPosition, node: str) -> str:
    if (identity.graph_version, identity.state_schema_version) != (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION):
        raise AdmissionDenied("COMPACTION_SUCCESSOR_GRAPH_REQUIRED")
    require_compaction_dispatch_position(tx, runtime.scheduler, identity, node=node, expected=position)
    row = tx.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                     (identity.run_id,)).fetchone()
    assert row is not None
    return str(row[0])


@dataclass(frozen=True, slots=True)
class SuccessorStepPreparation:
    """A retained worker's inspected bytes; not adoption or sending authority."""

    verifier: SuccessorContextVerifier
    inspected: InspectedSuccessorContext
    position: GraphPosition
    segment_id: str

    def request(self) -> dict[str, Any]:
        record = self.inspected.record
        successor, value = record.successor, record.dispatch.document()
        bundle = loads(self.inspected.input_bytes)
        result = {"contract_version": "model.v2", "context": bundle["context"],
            "model_profile": value["model_binding"]["profile"], "role": successor.request.role,
            "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
            "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
            "model_step_id": successor.request.request_id, "expected_step_version": 1,
            "input_ref": asdict(successor.input_ref), "input_hash": successor.input_ref.sha256,
            "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        record.dispatch.check_prepared_step(result)
        return result

    def check(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: dict[str, Any],
              basis: DecisionBasis, input_token_bound: int, counter_version: str) -> None:
        record = self.inspected.record
        successor = record.successor
        if (identity != successor.compaction.identity or basis != record.basis
                or canonical_bytes(request) != canonical_bytes(self.request())
                or (input_token_bound, counter_version) != (
                    successor.measurement.input_tokens, successor.measurement.counter_version)):
            raise AdmissionDenied("COMPACTION_SUCCESSOR_PREPARATION_MISMATCH")
        if _origin(tx, self.verifier.runtime, identity, self.position, "prepare_successor_step") != self.segment_id:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_ORIGIN_CHANGED")
        self.verifier.check_current(tx, self.inspected)


class ActiveSuccessorPreparation:
    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.active = ActiveCompactionPreparation(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime
        self.verifier = SuccessorContextVerifier(coordinator, runtime)

    async def load_compaction_successor(self, identity: GraphIdentity,
                                        request: CompactionRequest) -> CompactionSuccessor:
        def load(position: GraphPosition) -> CompactionSuccessor:
            with self.runtime.database.transaction() as tx:
                _origin(tx, self.runtime, identity, position, "compaction_ready")
                self.runtime.gateway._require_open(identity)
                self.runtime.scheduler._admit(tx, identity)
                row = tx.execute("SELECT id FROM compaction_successors WHERE run_id=? AND ready_id=?",
                    (identity.run_id, request.summary_request.request_id)).fetchone()
                if row is None:
                    raise AdmissionDenied("COMPACTION_SUCCESSOR_REQUIRED")
                original = ModelRoleRequest(row[0], request.original_request.role, request.original_request.purpose_ref)
                record = require_successor_record(tx, identity, original)
                if record.successor.compaction != request or record.position != position:
                    raise AdmissionDenied("COMPACTION_SUCCESSOR_ORIGIN_CHANGED")
            inspected = self.verifier.inspect(identity, original)
            with self.runtime.database.transaction() as tx:
                _origin(tx, self.runtime, identity, position, "compaction_ready")
                self.verifier.check_current(tx, inspected)
            return inspected.record.successor

        return await self.coordinator.at_successor_route(
            identity, request, lambda position: self.active._operation(lambda: load(position)))

    async def prepare_successor_step(self, identity: GraphIdentity,
                                      successor: CompactionSuccessor) -> PreparedLogicalModel | ModelLoopLimit:
        return await self.coordinator.at_successor_preparation(identity, successor,
            lambda position: self.active._operation(lambda: self._prepare(identity, successor, position)))

    def _prepare(self, identity: GraphIdentity, successor: CompactionSuccessor,
                  position: GraphPosition) -> PreparedLogicalModel | ModelLoopLimit:
        with self.runtime.database.transaction() as tx:
            segment_id = _origin(tx, self.runtime, identity, position, "prepare_successor_step")
            if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                          (successor.request.request_id, identity.run_id)).fetchone() is None:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_REQUIRED")
            record = require_successor_record(tx, identity, successor.request)
            if record.successor != successor:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_CHANGED")
        inspected = self.verifier.inspect(identity, successor.request)
        if inspected.record != record:
            raise StorageError("COMPACTION_SUCCESSOR_CONTEXT_CORRUPT")
        preparation = SuccessorStepPreparation(self.verifier, inspected, position, segment_id)
        return self.runtime.gateway.register_successor_step(identity, preparation)
