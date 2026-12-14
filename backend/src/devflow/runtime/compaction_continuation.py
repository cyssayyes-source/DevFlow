"""Select a committed continuation under the original active state12 route."""

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_attempts import require_compaction_dispatch_position
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.runtime.compaction_fallback_records import RegisteredCompactionFallback, load_fallback_record
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.compaction_successor_context import SuccessorContextVerifier
from devflow.runtime.compaction_successor_records import SuccessorRecord, require_successor_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.compaction_fallback import CompactionContinuation, CompactionFallback
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.application.common.errors import StorageError


_CORRUPT = "COMPACTION_CONTINUATION_CORRUPT"


class ActiveCompactionContinuation:
    """A route selector, not fallback preparation, adoption or send authority."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.active = ActiveCompactionPreparation(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime
        self.fallback = FallbackContextVerifier(coordinator, runtime)
        self.successor = SuccessorContextVerifier(coordinator, runtime)

    def _current(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: CompactionRequest,
                 position: GraphPosition) -> RegisteredCompactionFallback | SuccessorRecord:
        require_compaction_dispatch_position(tx, self.runtime.scheduler, identity,
                                             node="compaction_ready", expected=position)
        self.runtime.gateway._require_open(identity)
        self.runtime.scheduler._admit(tx, identity)
        original = require_compaction_record(tx, identity, request.summary_request)
        if original.request != request:
            raise AdmissionDenied("COMPACTION_REQUEST_CHANGED")
        self.runtime.sources.source_check(tx, original.basis, self.runtime.scheduler.clock())
        if tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?",
                      (identity.run_id, request.original_request.request_id)).fetchone():
            raise AdmissionDenied("COMPACTION_MODEL_ALREADY_PREPARED")
        fallback = load_fallback_record(tx, identity, request.summary_request)
        rows = tx.execute("SELECT id FROM compaction_successors WHERE run_id=? AND ready_id=?",
                          (identity.run_id, request.summary_request.request_id)).fetchall()
        if len(rows) > 1 or rows and fallback is not None:
            raise StorageError(_CORRUPT)
        if not rows:
            if tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                          ("compaction_successor:" + identity.run_id, request.summary_request.request_id)).fetchone():
                raise StorageError(_CORRUPT)
            if fallback is None:
                raise AdmissionDenied("COMPACTION_CONTINUATION_REQUIRED")
            if fallback.result.position != position or fallback.result.request != request:
                raise AdmissionDenied("COMPACTION_FALLBACK_ORIGIN_CHANGED")
            return fallback
        role = ModelRoleRequest(rows[0]["id"], request.original_request.role, request.original_request.purpose_ref)
        successor = require_successor_record(tx, identity, role)
        if successor.successor.compaction != request or successor.position != position:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_ORIGIN_CHANGED")
        return successor

    def _load(self, identity: GraphIdentity, request: CompactionRequest,
              position: GraphPosition) -> CompactionContinuation:
        with self.runtime.database.transaction() as tx:
            original = self._current(tx, identity, request, position)
        if isinstance(original, RegisteredCompactionFallback):
            self.fallback.verify_registered(original)
            selected: CompactionContinuation = CompactionFallback(
                original.result, original.original_input_ref, original.decision_ref)
        else:
            inspected = self.successor.inspect(identity, original.successor.request)
            if inspected.record != original:
                raise StorageError(_CORRUPT)
            selected = original.successor
        with self.runtime.database.transaction() as tx:
            if self._current(tx, identity, request, position) != original:
                raise StorageError(_CORRUPT)
            if isinstance(original, SuccessorRecord):
                self.successor.check_current(tx, inspected)
        return selected

    async def load_compaction_continuation(self, identity: GraphIdentity,
                                           request: CompactionRequest) -> CompactionContinuation:
        return await self.coordinator.at_compaction_continuation(identity, request,
            lambda position: self.active._operation(lambda: self._load(identity, request, position)))
