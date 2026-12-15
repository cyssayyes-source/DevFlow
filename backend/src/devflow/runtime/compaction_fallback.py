"""Record an explicit original-input decision after a non-useful summary."""

from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_candidate_rejection import (
    RejectedCompactionCandidate, inspect_candidate_or_rejection,
)
from devflow.runtime.compaction_fallback_records import (
    CORRUPT, FORMAT, POLICY, RegisteredCompactionFallback, fallback_command, load_fallback_record,
    original_binding, suppression_binding,
)
from devflow.runtime.compaction_ready import _Prepared
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.compaction_replacement import CompactionReplacementService, MeasuredCompaction, _Measured
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, _PreparationPorts, _provider, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRecord, ArtifactRef
from devflow.agent.state.ports import GraphPosition
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp


class CompactionFallbackService:
    """Retain the stopped owner through original evidence and atomic decision.

    This is not a graph route, model preparation or adoption. Only a persisted,
    non-useful replacement is eligible; errors and missing records never imply
    fallback. Any later continuation must recheck original current authority.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.replacement = CompactionReplacementService(coordinator, runtime)
        self.ready = self.replacement.ready
        self.coordinator, self.runtime = coordinator, runtime
        self.database, self.sources = runtime.database, runtime.sources

    def _current(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult, prepared: _Prepared,
                 result: MeasuredCompaction, measured: _Measured, evidence: dict[str, Any],
                 spec: FrozenModelDispatchSpec) -> dict[str, Any]:
        if (self.replacement._current(tx, proof, prepared, result.ready, evidence) != spec
                or self.replacement._existing(tx, proof, result.ready, measured) != result):
            raise StorageError(CORRUPT)
        if result.disposition not in {"no_benefit", "capacity_exceeded"}:
            raise AdmissionDenied("COMPACTION_NON_USEFUL_RESULT_REQUIRED")
        identity, request = proof.position.identity, proof.request
        if tx.execute("SELECT 1 FROM compaction_successors WHERE ready_id=? OR original_request_id=?",
            (request.summary_request.request_id, request.original_request.request_id)).fetchone():
            raise AdmissionDenied("COMPACTION_SUCCESSOR_ALREADY_REGISTERED")
        if tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?",
            (identity.run_id, request.original_request.request_id)).fetchone():
            raise AdmissionDenied("COMPACTION_MODEL_ALREADY_PREPARED")
        record = require_compaction_record(tx, identity, request.summary_request)
        original = original_binding(tx, record)
        if canonical_bytes(original["measurement"]) != canonical_bytes(asdict(result.original_measurement)):
            raise StorageError(CORRUPT)
        return {"format": FORMAT, "policy_id": POLICY, "evidence": evidence,
            "registration_sha256": record.request_sha256, "selection_sha256": record.selection_sha256,
            "ready_ref": result.ready.ready_ref, "evaluation_ref": asdict(result.evaluation_ref),
            "replacement_receipt_ref": result.receipt_ref, "disposition": result.disposition,
            "original": original, "suppression": loads(suppression_binding(record.selection))}

    def _register(self, proof: StoppedCompactionResult) -> RegisteredCompactionFallback:
        with self.ready.inspector.material._operation():
            identity = proof.position.identity
            self.ready._open(identity)
            prepared = inspect_candidate_or_rejection(self.ready.inspector, proof)
            if isinstance(prepared, RejectedCompactionCandidate):
                return self._register_candidate_rejection(proof, prepared)
            with self.database.transaction() as tx:
                evidence = self.ready._current(tx, proof, prepared)
                contents = (prepared.candidate.content, prepared.candidate.history.content, canonical_bytes(evidence))
                ready = self.ready._existing(tx, proof, evidence, contents)
                if ready is None:
                    raise AdmissionDenied("COMPACTION_READY_REQUIRED")
                spec = self.replacement._current(tx, proof, prepared, ready, evidence)
            self.ready._read(ready, contents)
            measured = self.replacement._measure(proof, prepared, ready, evidence, spec)
            with self.database.transaction() as tx:
                result = self.replacement._existing(tx, proof, ready, measured)
                if result is None:
                    raise AdmissionDenied("COMPACTION_REPLACEMENT_REQUIRED")
                binding = self._current(tx, proof, prepared, result, measured, evidence, spec)
            self.replacement._read(result, measured)
            original = self.replacement._original(prepared)
            capacity = spec.document()["capacity"]
            budget = min(capacity["input_limit_tokens"],
                capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"])
            if (budget <= 0 or measured.original.input_tokens > budget
                    or measured.original.request_bytes > capacity["max_request_bytes"]
                    or len(loads(original.input_bytes)["messages"]) > capacity["max_messages"]):
                raise AdmissionDenied("COMPACTION_ORIGINAL_CAPACITY_EXCEEDED")
            encoded = canonical_bytes(binding)
            digest = sha256(encoded).hexdigest()
            suppression = canonical_bytes(binding["suppression"])
            with self.database.transaction() as tx:
                if canonical_bytes(self._current(tx, proof, prepared, result, measured, evidence, spec)) != encoded:
                    raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
                existing = load_fallback_record(tx, identity, proof.request.summary_request)
                if existing is None:
                    now = utc_timestamp(self.runtime.scheduler.clock())
                    tx.execute("INSERT INTO compaction_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                        proof.request.summary_request.request_id, identity.run_id,
                        proof.request.summary_request.request_id, proof.request.original_request.request_id,
                        prepared.material.original.input_ref.artifact_id, result.evaluation_ref.artifact_id,
                        sha256(suppression).hexdigest(), suppression.decode(), encoded.decode(), digest, now))
                    tx.store_receipt("compaction_fallback:" + identity.run_id, proof.request.summary_request.request_id,
                        fallback_command(proof), 201, loads(canonical_bytes({"binding": binding, "sha256": digest,
                            "decision_ref": "compaction_fallback_" + digest})), now)
                    existing = load_fallback_record(tx, identity, proof.request.summary_request)
                if existing is None or existing.binding != encoded:
                    raise StorageError(CORRUPT)
                self.ready._open(identity)
                self.runtime.scheduler.require_ready()
                tx.commit()
            return existing

    def _register_candidate_rejection(self, proof: StoppedCompactionResult,
                                      rejected: RejectedCompactionCandidate) -> RegisteredCompactionFallback:
        identity, request = proof.position.identity, proof.request
        if rejected.error_code != "COMPACTION_CANDIDATE_INVALID":
            raise AdmissionDenied("COMPACTION_CANDIDATE_REJECTION_REQUIRED")
        with self.database.transaction() as tx:
            record = require_compaction_record(tx, identity, request.summary_request)
            if record.request != request or record.selection != rejected.material.original:
                raise StorageError(CORRUPT)
            self.ready.inspector.material.check_material(tx, rejected.material)
            self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
            _, spec, _, _ = self.ready.inspector.material._original(tx, identity, request.original_request)
            original_facts = original_binding(tx, record)
        original = self.replacement._original_selection(rejected.material.original)
        bundle = loads(original.input_bytes)
        tools, replay = self.sources.load_model_material(identity.run_id, bundle,
                                                         server_now=self.runtime.scheduler.clock())
        provider = _provider(spec, tools, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
        measurement = measure_dispatch(spec, bundle, tools, provider=provider, replay_artifacts=replay)
        if measurement != original.measurement:
            raise StorageError("COMPACTION_MEASUREMENT_CHANGED")
        capacity = spec.document()["capacity"]
        input_budget = min(capacity["input_limit_tokens"],
            capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"])
        if (input_budget <= 0 or measurement.input_tokens > input_budget
                or measurement.request_bytes > capacity["max_request_bytes"]
                or len(bundle["messages"]) > capacity["max_messages"]):
            raise AdmissionDenied("COMPACTION_ORIGINAL_CAPACITY_EXCEEDED")
        response_ref = ArtifactRef(**rejected.result["response_ref"])
        evidence = self._candidate_rejection_evidence(proof, rejected, record, response_ref, original_facts)
        evidence_bytes = canonical_bytes(evidence)
        with self.database.transaction() as tx:
            existing = load_fallback_record(tx, identity, request.summary_request)
        if existing is not None:
            expected_binding = (None if existing.evidence_ref is None else canonical_bytes(
                self._candidate_rejection_binding(existing.evidence_ref, evidence, rejected.material.original)))
            if (existing.disposition != "candidate_invalid" or existing.evidence_ref is None
                    or existing.binding != expected_binding):
                raise StorageError(CORRUPT)
            self._read_candidate_rejection(existing, evidence_bytes, rejected, record)
            with self.database.transaction() as tx:
                if (self.ready.inspector._facts(proof, transaction=tx)
                        != (rejected.request, rejected.result)):
                    raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
                self.ready.inspector.material.check_material(tx, rejected.material)
                self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
                self.runtime.scheduler._admit(tx, identity)
                self.ready._open(identity)
            return existing

        publication = self.sources.writer.publish_raw(identity.run_id, evidence_bytes)
        try:
            self.sources._published(publication, identity.run_id, evidence_bytes)
        except AdmissionDenied as error:
            raise ArtifactIntegrityError("Candidate rejection evidence differs from its registration") from error
        self._verify_candidate_rejection_sources(record, rejected)
        with self.database.transaction() as tx:
            current = self.ready.inspector._facts(proof, transaction=tx)
            if canonical_bytes(current) != canonical_bytes((rejected.request, rejected.result)):
                raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
            self.ready.inspector.material.check_material(tx, rejected.material)
            current_record = require_compaction_record(tx, identity, request.summary_request)
            if current_record != record:
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            self.sources.source_check(tx, record.basis, self.runtime.scheduler.clock())
            self.runtime.scheduler._admit(tx, identity)
            self.ready._open(identity)
            if (tx.execute("SELECT 1 FROM compaction_ready WHERE id=?", (request.summary_request.request_id,)).fetchone()
                    or tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                        ("compaction_replacement:" + identity.run_id, request.summary_request.request_id)).fetchone()
                    or tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?",
                        (identity.run_id, request.original_request.request_id)).fetchone()):
                raise AdmissionDenied("COMPACTION_FALLBACK_CONFLICT")
            value = self._candidate_rejection_binding(publication.reference, evidence, record.selection)
            encoded = canonical_bytes(value)
            digest = sha256(encoded).hexdigest()
            suppression = canonical_bytes(value["suppression"])
            existing = load_fallback_record(tx, identity, request.summary_request)
            if existing is None:
                now = utc_timestamp(self.runtime.scheduler.clock())
                self.sources.registry.register(tx, publication, kind="compaction_candidate_rejection", created_at=now)
                tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    request.summary_request.request_id, identity.run_id, request.original_request.request_id,
                    record.selection.input_ref.artifact_id, response_ref.artifact_id, rejected.error_code,
                    publication.reference.artifact_id,
                    sha256(suppression).hexdigest(), suppression.decode(), encoded.decode(), digest, now))
                tx.store_receipt("compaction_fallback:" + identity.run_id, request.summary_request.request_id,
                    fallback_command(proof), 201, loads(canonical_bytes({"binding": value, "sha256": digest,
                        "decision_ref": "compaction_fallback_" + digest})), now)
                existing = load_fallback_record(tx, identity, request.summary_request)
            if (existing is None or existing.disposition != "candidate_invalid"
                    or existing.binding != encoded):
                raise StorageError(CORRUPT)
            self.ready._open(identity)
            self.runtime.scheduler.require_ready()
            tx.commit()
        self._read_candidate_rejection(existing, evidence_bytes, rejected, record)
        return existing

    @staticmethod
    def _candidate_rejection_evidence(proof: StoppedCompactionResult, rejected: RejectedCompactionCandidate,
                                      record: Any, response_ref: ArtifactRef,
                                      original: dict[str, Any]) -> dict[str, Any]:
        return {"format": "devflow.compaction-candidate-rejection-evidence.v1",
            "proof": asdict(proof), "candidate_error_code": rejected.error_code,
            "request_sha256": sha256(canonical_bytes(rejected.request)).hexdigest(),
            "result_sha256": sha256(canonical_bytes(rejected.result)).hexdigest(),
            "summary_input_ref": asdict(record.context.input_ref),
            "summary_input_sha256": sha256(rejected.input_bytes).hexdigest(),
            "summary_input_size_bytes": len(rejected.input_bytes),
            "response_ref": asdict(response_ref), "response_sha256": sha256(rejected.response_bytes).hexdigest(),
            "response_size_bytes": len(rejected.response_bytes), "original": original}

    @staticmethod
    def _candidate_rejection_binding(evidence_ref: ArtifactRef, evidence: dict[str, Any], selection: Any
                                     ) -> dict[str, Any]:
        return {"format": "devflow.compaction-candidate-fallback.v1",
            "policy_id": "original-input-after-invalid-candidate.v1", "evidence": evidence,
            "evidence_ref": asdict(evidence_ref), "evidence_sha256": evidence_ref.sha256,
            "suppression": loads(suppression_binding(selection))}

    def _verify_candidate_rejection_sources(self, record: Any, rejected: RejectedCompactionCandidate) -> None:
        identity = record.request.identity
        checks: tuple[tuple[ArtifactRef, bytes], ...] = (
            (record.context.input_ref, rejected.input_bytes),
            (ArtifactRef(**rejected.result["response_ref"]), rejected.response_bytes),
        )
        original = self.replacement._original_selection(rejected.material.original)
        checks = (*checks, (rejected.material.original.input_ref, original.input_bytes))
        for reference, expected in checks:
            raw = self.sources.artifacts.read_internal(reference, run_id=identity.run_id)
            if raw != expected or len(raw) != reference.size_bytes or sha256(raw).hexdigest() != reference.sha256:
                raise ArtifactIntegrityError("Original compaction rejection source changed")

    def _read_candidate_rejection(self, fallback: RegisteredCompactionFallback, evidence: bytes,
                                  rejected: RejectedCompactionCandidate, record: Any) -> None:
        if fallback.evidence_ref is None:
            raise StorageError(CORRUPT)
        self._verify_candidate_rejection_sources(record, rejected)
        for reference, expected in ((fallback.evidence_ref, evidence),):
            raw = self.sources.artifacts.read_internal(reference, run_id=fallback.result.position.identity.run_id)
            if raw != expected or len(raw) != reference.size_bytes or sha256(raw).hexdigest() != reference.sha256:
                raise ArtifactIntegrityError("Original compaction rejection evidence changed")

    async def register(self, expected: GraphPosition) -> RegisteredCompactionFallback:
        return await self.coordinator.at_compaction_result(expected, self._register)
