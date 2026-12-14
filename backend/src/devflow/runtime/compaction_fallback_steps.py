"""Prepare original input only at its retained, registered fallback boundary."""

from dataclasses import asdict, dataclass
from typing import Any

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_attempts import require_compaction_dispatch_position
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.runtime.compaction_fallback_records import RegisteredCompactionFallback, load_original_fallback
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_records import CompactionRecord
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, CompactionFallback
from devflow.runtime.ports.context import PreparedContext
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.common.errors import StorageError


def _origin(tx: SqliteUnitOfWork, runtime: AgentRuntimeService, identity: GraphIdentity,
            position: GraphPosition) -> str:
    if (identity.graph_version, identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
        raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
    require_compaction_dispatch_position(tx, runtime.scheduler, identity,
                                         node="prepare_fallback_step", expected=position)
    row = tx.execute("SELECT id FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                     (identity.run_id,)).fetchone()
    assert row is not None
    return str(row[0])


@dataclass(frozen=True, slots=True)
class FallbackStepPreparation:
    verifier: FallbackContextVerifier
    record: RegisteredCompactionFallback
    compaction: CompactionRecord
    spec: FrozenModelDispatchSpec
    context: PreparedContext
    position: GraphPosition
    segment_id: str

    def request(self) -> dict[str, Any]:
        original = self.record.result.request.original_request
        value, bundle = self.spec.document(), loads(self.context.input_bytes)
        reference = self.record.original_input_ref
        result = {"contract_version": "model.v2", "context": bundle["context"],
            "model_profile": value["model_binding"]["profile"], "role": original.role,
            "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
            "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
            "model_step_id": original.request_id, "expected_step_version": 1,
            "input_ref": asdict(reference), "input_hash": reference.sha256,
            "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        self.spec.check_prepared_step(result)
        return result

    def current(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        if identity != self.record.result.position.identity:
            raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_MISMATCH")
        runtime = self.verifier.runtime
        runtime.gateway._require_open(identity)
        if _origin(tx, runtime, identity, self.position) != self.segment_id:
            raise AdmissionDenied("COMPACTION_FALLBACK_ORIGIN_CHANGED")
        if self.verifier._current(tx, self.record, allow_prepared=True) != (self.compaction, self.spec):
            raise StorageError("COMPACTION_FALLBACK_CORRUPT")

    def check(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: dict[str, Any],
              basis: DecisionBasis, input_token_bound: int, counter_version: str) -> None:
        if (basis != self.compaction.original_basis or canonical_bytes(request) != canonical_bytes(self.request())
                or (input_token_bound, counter_version) != (
                    self.context.measurement.input_tokens, self.context.measurement.counter_version)):
            raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_MISMATCH")
        self.current(tx, identity)


class ActiveFallbackPreparation:
    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.active = ActiveCompactionPreparation(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime
        self.verifier = FallbackContextVerifier(coordinator, runtime)

    async def prepare_fallback_step(self, identity: GraphIdentity,
                                     fallback: CompactionFallback) -> PreparedLogicalModel | ModelLoopLimit:
        return await self.coordinator.at_fallback_preparation(identity, fallback,
            lambda position: self.active._operation(lambda: self._prepare(identity, fallback, position)))

    def _prepare(self, identity: GraphIdentity, fallback: CompactionFallback,
                  position: GraphPosition) -> PreparedLogicalModel | ModelLoopLimit:
        with self.runtime.database.transaction() as tx:
            segment = _origin(tx, self.runtime, identity, position)
            record = load_original_fallback(tx, identity, fallback.result.request.original_request)
            if record is None:
                raise AdmissionDenied("COMPACTION_FALLBACK_REQUIRED")
            expected = CompactionFallback(record.result, record.original_input_ref, record.decision_ref)
            if canonical_bytes(asdict(expected)) != canonical_bytes(asdict(fallback)):
                raise AdmissionDenied("COMPACTION_FALLBACK_CHANGED")
            compaction, spec = self.verifier._current(tx, record, allow_prepared=True)
        self.verifier.verify_registered(record, allow_prepared=True)
        context = self.verifier.replacement._original_selection(compaction.selection)
        preparation = FallbackStepPreparation(self.verifier, record, compaction, spec, context, position, segment)
        return self.runtime.gateway.register_fallback_step(identity, preparation)
