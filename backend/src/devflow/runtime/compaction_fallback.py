"""Record an explicit original-input decision after a non-useful summary."""

from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_fallback_records import (
    CORRUPT, FORMAT, POLICY, RegisteredCompactionFallback, fallback_command, load_fallback_record,
    original_binding, suppression_binding,
)
from devflow.runtime.compaction_ready import _Prepared
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.compaction_replacement import CompactionReplacementService, MeasuredCompaction, _Measured
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.scheduler import _stamp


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
            prepared = self.ready.inspector._inspect_with(proof, self.ready._prepare)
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
                    now = _stamp(self.runtime.scheduler.clock())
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
                self.runtime.scheduler._ready()
                tx.commit()
            return existing

    async def register(self, expected: GraphPosition) -> RegisteredCompactionFallback:
        return await self.coordinator.at_compaction_result(expected, self._register)
