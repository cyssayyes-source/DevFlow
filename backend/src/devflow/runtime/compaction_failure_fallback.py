"""Persist an explicit original-input decision after a retired summary failure."""

from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import compaction
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_failure import InspectedCompactionFailure, StoppedCompactionFailure
from devflow.runtime.compaction_failure_records import failure_binding
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.runtime.compaction_fallback_records import (
    CORRUPT, RegisteredCompactionFallback, fallback_command, load_fallback_record,
    original_binding, suppression_binding,
)
from devflow.runtime.compaction_records import CompactionRecord, require_compaction_record
from devflow.runtime.compaction_replacement import CompactionReplacementService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, _PreparationPorts, _provider, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.context.ports import PreparedContext
from devflow.agent.state.ports import GraphPosition
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp


class FailedCompactionFallbackService:
    """Retain the original stopped owner through capacity and atomic receipt.

    A decision suppresses the same formal sources. It does not prepare a step,
    advance a graph, or authorize dispatch. A later versioned continuation must
    separately verify the receipt, original input and current authority.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.coordinator, self.runtime = coordinator, runtime
        self.database, self.sources = runtime.database, runtime.sources
        self.inspector = StoppedCompactionFailure(coordinator, runtime)
        self.replacement = CompactionReplacementService(coordinator, runtime)

    def _current(self, tx: SqliteUnitOfWork, inspected: InspectedCompactionFailure,
                 ) -> tuple[CompactionRecord, FrozenModelDispatchSpec, dict[str, Any]]:
        proof, identity = inspected.proof, inspected.proof.position.identity
        if canonical_bytes(self.inspector.require_failure_evidence(tx, proof)) != canonical_bytes(
                loads(inspected.evidence)["facts"]):
            raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
        record = require_compaction_record(tx, identity, proof.request.summary_request)
        if record.request != proof.request:
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        material = self.inspector.exchange.material
        _, spec, _, _ = material.require_original(tx, identity, proof.request.original_request)
        material.selections._check_registered_sources(tx, record.selection, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.original_basis, self.runtime.scheduler.clock())
        self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
        original = original_binding(tx, record)
        if original["dispatch_sha256"] != spec.sha256:
            raise StorageError(CORRUPT)
        summary_id, original_id = proof.request.summary_request.request_id, proof.request.original_request.request_id
        if compaction.has_replacement_route(tx, identity.run_id, summary_id, original_id):
            raise AdmissionDenied("COMPACTION_FALLBACK_CONFLICT")
        self.runtime.scheduler.admit(tx, identity)
        self.runtime.gateway.require_open(identity)
        return record, spec, original

    @staticmethod
    def _binding(inspected: InspectedCompactionFailure, reference: ArtifactRef,
                 record: CompactionRecord, original: dict[str, Any]) -> dict[str, Any]:
        return failure_binding(reference, loads(inspected.evidence), original, suppression_binding(record.selection))

    def _read_originals(self, inspected: InspectedCompactionFailure, record: CompactionRecord,
                        original: PreparedContext) -> None:
        if self.replacement._original_selection(record.selection) != original:
            raise ArtifactIntegrityError("Original fallback context changed")
        if inspected.response_ref is not None:
            self.inspector._read(inspected.response_ref, run_id=record.request.identity.run_id)
        self.inspector._read(record.context.input_ref, run_id=record.request.identity.run_id)

    def _check_units(self, tx: SqliteUnitOfWork, record: CompactionRecord, original: PreparedContext) -> None:
        run = self.sources.require_source_run(tx, record.request.identity.run_id)
        self.sources.verify_source_units(tx, run,
            loads(original.manifest_bytes), loads(original.input_bytes), self.runtime.scheduler.clock())

    def _register(self, proof: StoppedCompactionResult) -> RegisteredCompactionFallback:
        with self.inspector.exchange.material.operation():
            inspected = self.inspector._inspect(proof)
            identity, request = proof.position.identity, proof.request
            with self.database.transaction() as tx:
                record, spec, original_facts = self._current(tx, inspected)
                existing = load_fallback_record(tx, identity, request.summary_request)
            original = self.replacement._original_selection(record.selection)
            with self.database.transaction() as tx:
                self._check_units(tx, record, original)
            bundle = loads(original.input_bytes)
            tools, replay = self.sources.load_model_material(identity.run_id, bundle,
                                                             server_now=self.runtime.scheduler.clock())
            provider = _provider(spec, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
            measured = measure_dispatch(spec, bundle, tools, provider=provider, replay_artifacts=replay)
            FallbackContextVerifier._capacity(spec, original, measured)
            if existing is not None:
                if (existing.disposition != "summary_failed" or existing.evidence_ref is None
                        or existing.binding != canonical_bytes(self._binding(
                            inspected, existing.evidence_ref, record, original_facts))):
                    raise StorageError(CORRUPT)
                if self.inspector._read(existing.evidence_ref, run_id=identity.run_id) != inspected.evidence:
                    raise ArtifactIntegrityError("Original failed-summary evidence changed")
                self._read_originals(inspected, record, original)
                with self.database.transaction() as tx:
                    if (self._current(tx, inspected) != (record, spec, original_facts)
                            or load_fallback_record(tx, identity, request.summary_request) != existing):
                        raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                    self._check_units(tx, record, original)
                return existing

            publication = self.sources.writer.publish_raw(identity.run_id, inspected.evidence)
            try:
                self.sources._published(publication, identity.run_id, inspected.evidence)
            except AdmissionDenied as error:
                raise ArtifactIntegrityError("Failed-summary publication differs from original evidence") from error
            self._read_originals(inspected, record, original)
            with self.database.transaction() as tx:
                if self._current(tx, inspected) != (record, spec, original_facts):
                    raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                self._check_units(tx, record, original)
                value = self._binding(inspected, publication.reference, record, original_facts)
                encoded, suppression = canonical_bytes(value), canonical_bytes(value["suppression"])
                digest = sha256(encoded).hexdigest()
                existing = load_fallback_record(tx, identity, request.summary_request)
                if existing is None:
                    now = utc_timestamp(self.runtime.scheduler.clock())
                    self.sources.registry.register(tx, publication, kind="compaction_failure_evidence", created_at=now)
                    compaction.insert_failure_fallback(
                        tx, summary_id=request.summary_request.request_id, run_id=identity.run_id,
                        original_id=request.original_request.request_id, original_input_ref=record.selection.input_ref.artifact_id,
                        attempt_id=proof.outcome.attempt_id if proof.outcome else None, retirement_ref=inspected.retirement_ref,
                        response_ref=inspected.response_ref.artifact_id if inspected.response_ref else None,
                        error_code=inspected.error_code, evidence_ref=publication.reference.artifact_id,
                        suppression_key=sha256(suppression).hexdigest(), suppression=suppression.decode(),
                        binding=encoded.decode(), digest=digest, now=now, command=fallback_command(proof),
                        response=loads(canonical_bytes({"binding": value, "sha256": digest,
                            "decision_ref": "compaction_fallback_" + digest})),
                    )
                    existing = load_fallback_record(tx, identity, request.summary_request)
                if existing is None or existing.binding != encoded or existing.disposition != "summary_failed":
                    raise StorageError(CORRUPT)
                self.runtime.gateway.require_open(identity)
                self.runtime.scheduler.require_ready()
                tx.commit()
            return existing

    async def register(self, expected: GraphPosition) -> RegisteredCompactionFallback:
        return await self.coordinator.at_compaction_result(expected, self._register)
