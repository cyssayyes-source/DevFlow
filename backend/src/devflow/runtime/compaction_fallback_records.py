"""Immutable non-useful summary decisions, without current send authority."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, Literal

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.logical_model import preparation
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_records import (
    CompactionRecord, _agent, _graph, _object, _reference, require_compaction_record,
)
from devflow.runtime.compaction_successor_records import _artifact, _ready, _receipt
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.compaction_selection import CompactionSourceSelection
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from devflow.application.common.errors import StorageError


FORMAT = "devflow.compaction-fallback.v1"
POLICY = "original-input-after-non-useful-summary.v1"
CORRUPT = "COMPACTION_FALLBACK_CORRUPT"
Disposition = Literal["no_benefit", "capacity_exceeded", "candidate_invalid", "summary_failed"]


@dataclass(frozen=True, slots=True)
class RegisteredCompactionFallback:
    result: StoppedCompactionResult
    original_input_ref: ArtifactRef
    evaluation_ref: ArtifactRef | None
    disposition: Disposition
    decision_ref: str
    suppression_sha256: str
    binding: bytes
    evidence_code: str | None = None
    evidence_ref: ArtifactRef | None = None


def _require(condition: bool) -> None:
    if not condition:
        raise StorageError(CORRUPT)


def suppression_binding(selection: CompactionSourceSelection) -> bytes:
    """Whole ordered sources, independent of task/assembly/selection IDs.

    This policy is Run-local and intentionally spans ordinary roles. Changes
    to the selected source versions/validity or frozen policy create a new key.
    """
    instruction = compaction_instruction()
    units = [{key: value for key, value in asdict(unit).items() if key not in {"unit_id", "ordinal"}}
             for unit in selection.units]
    return canonical_bytes({"format": "devflow.compaction-suppression.v1", "policy_id": POLICY,
        "run_id": selection.identity.run_id, "workspace_id": selection.workspace_id,
        "session_id": selection.session_id, "config_hash": selection.config_hash,
        "selection_policy_id": selection.policy_id,
        "instruction_sha256": sha256(instruction.content).hexdigest(),
        "output_schema_sha256": sha256(instruction.schema_bytes).hexdigest(),
        "coverage": "complete-ordered-formal-results", "units": units})


def fallback_command(proof: StoppedCompactionResult) -> dict[str, Any]:
    return {"format": FORMAT, "policy_id": POLICY, "request": asdict(proof.request)}


def original_binding(tx: SqliteUnitOfWork, record: CompactionRecord) -> dict[str, Any]:
    selection = record.selection
    row = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
        (selection.requested_role.request_id, selection.identity.run_id)).fetchone()
    _require(row is not None)
    assert row is not None
    manifest = decode_context_document("ContextManifest", row["manifest"].encode())
    spec = FrozenModelDispatchSpec(row["dispatch_spec"].encode())
    _require(spec.sha256 == row["dispatch_hash"] and manifest["capacity"] == spec.document()["capacity"])
    return {"input_ref": asdict(selection.input_ref), "manifest_ref": asdict(selection.manifest_ref),
        "assembly_ref": asdict(selection.assembly_ref), "exposure_ref": asdict(selection.exposure_ref),
        "basis": asdict(selection.basis), "dispatch_sha256": spec.sha256,
        "measurement": manifest["measurement"], "capacity": spec.document()["capacity"]}


def _proof(value: Any) -> StoppedCompactionResult:
    proof = StoppedCompactionResult(_graph(GraphPosition, value["position"]),
        _graph(GraphPosition, value["origin"]), compaction_request(value["request"]),
        preparation(value["preparation"]), _agent(ModelOutcome, value["outcome"]),
        compaction_retry(value["retry_resolution"]))
    _require(canonical_bytes(asdict(proof)) == canonical_bytes(value)
        and isinstance(proof.preparation, PreparedLogicalModel) and proof.outcome is not None
        and proof.outcome.kind == "accepted" and proof.position.next_nodes == ("compaction_ready",)
        and proof.position.identity == proof.origin.identity == proof.request.identity)
    return proof


def _load(tx: SqliteUnitOfWork, identity: GraphIdentity, summary: ModelRoleRequest
          ) -> RegisteredCompactionFallback | None:
    row = tx.execute("SELECT * FROM compaction_fallbacks WHERE id=?", (summary.request_id,)).fetchone()
    if row is None:
        return None
    record = require_compaction_record(tx, identity, summary)
    ready, ready_ref = _ready(tx, record)
    value = _object(row["binding"], row["binding_hash"])
    _require(set(value) == {"format", "policy_id", "evidence", "registration_sha256", "selection_sha256",
        "ready_ref", "evaluation_ref", "replacement_receipt_ref", "disposition", "original", "suppression"})
    proof = _proof(value["evidence"]["proof"])
    _require(proof.request == record.request
        and canonical_bytes(asdict(proof.position)) == canonical_bytes(ready["position"])
        and canonical_bytes(asdict(proof.preparation)) == canonical_bytes(ready["preparation"])
        and sha256(canonical_bytes(value["evidence"])).hexdigest() == ready["evidence_ref"]["sha256"])
    evaluation = _artifact(tx, identity.run_id, value["evaluation_ref"], "compaction_replacement_evaluation")
    replacement = _receipt(tx, "compaction_replacement:" + identity.run_id, summary.request_id,
        {"format": "devflow.compaction-replacement.v1", "policy_id": "whole-formal-history-strict-reduction.v1",
         "request": asdict(record.request), "ready_ref": ready_ref, "position": ready["position"]})
    replacement_input = _artifact(tx, identity.run_id, replacement["input_ref"], "compaction_replacement_input")
    disposition = value["disposition"]
    _require(disposition in {"no_benefit", "capacity_exceeded"})
    _require(canonical_bytes(replacement) == canonical_bytes({"format": "devflow.compaction-replacement.v1",
        "ready_ref": ready_ref, "input_ref": asdict(replacement_input), "evaluation_ref": asdict(evaluation),
        "evaluation_sha256": evaluation.sha256, "disposition": disposition,
        "receipt_ref": "compaction_replacement_" + evaluation.sha256}))
    suppression = suppression_binding(record.selection)
    expected = {"format": FORMAT, "policy_id": POLICY, "evidence": value["evidence"],
        "registration_sha256": record.request_sha256, "selection_sha256": record.selection_sha256,
        "ready_ref": ready_ref, "evaluation_ref": asdict(evaluation),
        "replacement_receipt_ref": replacement["receipt_ref"], "disposition": disposition,
        "original": original_binding(tx, record), "suppression": loads(suppression)}
    _require(canonical_bytes(expected) == row["binding"].encode()
        and tuple(row[key] for key in ("id", "run_id", "ready_id", "original_request_id", "original_input_ref",
                                      "evaluation_ref", "suppression_key", "suppression")) ==
        (summary.request_id, identity.run_id, summary.request_id, record.request.original_request.request_id,
         record.selection.input_ref.artifact_id, evaluation.artifact_id, sha256(suppression).hexdigest(), suppression.decode()))
    decision = "compaction_fallback_" + row["binding_hash"]
    _require(canonical_bytes(_receipt(tx, "compaction_fallback:" + identity.run_id, summary.request_id,
        fallback_command(proof))) == canonical_bytes({"binding": expected, "sha256": row["binding_hash"],
                                                     "decision_ref": decision}))
    _require(tx.execute("SELECT 1 FROM compaction_successors WHERE ready_id=? OR original_request_id=?",
        (summary.request_id, record.request.original_request.request_id)).fetchone() is None)
    return RegisteredCompactionFallback(proof, record.selection.input_ref, evaluation, disposition,
        decision, row["suppression_key"], row["binding"].encode())


def _load_candidate_rejection(tx: SqliteUnitOfWork, identity: GraphIdentity, summary: ModelRoleRequest
                              ) -> RegisteredCompactionFallback | None:
    row = tx.execute("SELECT * FROM compaction_candidate_fallbacks WHERE id=?", (summary.request_id,)).fetchone()
    if row is None:
        return None
    record = require_compaction_record(tx, identity, summary)
    value = _object(row["binding"], row["binding_hash"])
    _require(set(value) == {"format", "policy_id", "evidence", "evidence_ref", "evidence_sha256", "suppression"})
    evidence = value["evidence"]
    _require(type(evidence) is dict and set(evidence) == {
        "format", "proof", "candidate_error_code", "request_sha256", "result_sha256",
        "summary_input_ref", "summary_input_sha256", "summary_input_size_bytes", "response_ref",
        "response_sha256", "response_size_bytes", "original",
    })
    proof = _proof(evidence["proof"])
    _require(proof.request == record.request and proof.request.summary_request == summary
        and proof.position.identity == identity and proof.position.next_nodes == ("compaction_ready",)
        and value["format"] == "devflow.compaction-candidate-fallback.v1"
        and value["policy_id"] == "original-input-after-invalid-candidate.v1"
        and evidence["format"] == "devflow.compaction-candidate-rejection-evidence.v1"
        and evidence["candidate_error_code"] == "COMPACTION_CANDIDATE_INVALID"
        and row["candidate_error"] == evidence["candidate_error_code"])
    _require(isinstance(proof.preparation, PreparedLogicalModel) and proof.outcome is not None)
    assert isinstance(proof.preparation, PreparedLogicalModel)
    assert proof.outcome is not None
    step = tx.execute("SELECT * FROM model_steps WHERE id=? AND run_id=?",
        (proof.preparation.step.model_step_id, identity.run_id)).fetchone()
    attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND run_id=? AND model_step_id=?",
        (proof.outcome.attempt_id, identity.run_id, proof.preparation.step.model_step_id)).fetchone()
    _require(step is not None and attempt is not None)
    assert step is not None and attempt is not None
    try:
        request = loads(attempt["request"])
        result = loads(attempt["result"])
    except (ValueError, TypeError) as error:
        raise StorageError(CORRUPT) from error
    try:
        if type(request) is not dict or request.get("contract_version") != "model-attempt.v1":
            raise ValueError("Stored model attempt protocol is invalid")
        validate_attempt_request(request)
        validate_attempt_result(result, request=request)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise StorageError(CORRUPT) from error
    response = _reference(tx, identity.run_id, evidence["response_ref"])
    _require(step["status"] == "completed" and step["current_attempt_id"] is None
        and step["accepted_attempt_id"] == attempt["id"] and step["response_ref"] == response.artifact_id
        and attempt["status"] == "completed" and attempt["execution_epoch"] == identity.execution_epoch
        and attempt["local_finished_at"] is not None and attempt["local_retirement_ref"] is not None
        and attempt["response_ref"] == response.artifact_id
        and result.get("status") == "completed" and result.get("response_complete") is True
        and result.get("response_ref") == asdict(response)
        and evidence["request_sha256"] == sha256(canonical_bytes(request)).hexdigest()
        and evidence["result_sha256"] == sha256(canonical_bytes(result)).hexdigest())
    retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?", (attempt["local_retirement_ref"],)).fetchone()
    _require(retirement is not None)
    assert retirement is not None
    _require((retirement["attempt_id"], retirement["execution_epoch"], retirement["worker_id"],
        retirement["request_task_done"], retirement["provider_closed"]) ==
        (attempt["id"], identity.execution_epoch, attempt["worker_id"], 1, 1))
    _require(evidence["summary_input_ref"] == asdict(record.context.input_ref)
        and evidence["summary_input_sha256"] == record.context.input_ref.sha256
        and type(evidence["summary_input_size_bytes"]) is int
        and evidence["summary_input_size_bytes"] == record.context.input_ref.size_bytes
        and evidence["response_ref"] == asdict(response)
        and evidence["response_sha256"] == response.sha256
        and type(evidence["response_size_bytes"]) is int
        and evidence["response_size_bytes"] == response.size_bytes
        and canonical_bytes(evidence["original"]) == canonical_bytes(original_binding(tx, record)))
    evidence_ref = _reference(tx, identity.run_id, value["evidence_ref"])
    evidence_row = tx.execute("SELECT kind FROM artifacts WHERE id=? AND run_id=?",
        (evidence_ref.artifact_id, identity.run_id)).fetchone()
    _require(evidence_row is not None and evidence_row["kind"] == "compaction_candidate_rejection"
        and evidence_ref.classification == "restricted_raw"
        and row["evidence_ref"] == evidence_ref.artifact_id
        and value["evidence_sha256"] == sha256(canonical_bytes(evidence)).hexdigest()
        and evidence_ref.sha256 == value["evidence_sha256"]
        and evidence_ref.size_bytes == len(canonical_bytes(evidence)))
    suppression = suppression_binding(record.selection)
    _require(value["suppression"] == loads(suppression)
        and (row["run_id"], row["original_request_id"], row["original_input_ref"], row["response_ref"],
             row["suppression_key"], row["suppression"]) ==
        (identity.run_id, record.request.original_request.request_id, record.selection.input_ref.artifact_id,
         response.artifact_id, sha256(suppression).hexdigest(), suppression.decode()))
    _require(tx.execute("SELECT 1 FROM compaction_ready WHERE id=?", (summary.request_id,)).fetchone() is None
        and tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
            ("compaction_replacement:" + identity.run_id, summary.request_id)).fetchone() is None
        and tx.execute("SELECT 1 FROM compaction_successors WHERE ready_id=? OR original_request_id=?",
            (summary.request_id, record.request.original_request.request_id)).fetchone() is None)
    decision = "compaction_fallback_" + row["binding_hash"]
    _require(canonical_bytes(_receipt(tx, "compaction_fallback:" + identity.run_id, summary.request_id,
        fallback_command(proof))) == canonical_bytes({"binding": value, "sha256": row["binding_hash"],
                                                     "decision_ref": decision}))
    return RegisteredCompactionFallback(proof, record.selection.input_ref, None, "candidate_invalid",
        decision, row["suppression_key"], row["binding"].encode(), "COMPACTION_CANDIDATE_INVALID", evidence_ref)


def load_fallback_record(tx: SqliteUnitOfWork, identity: GraphIdentity, summary: ModelRoleRequest
                         ) -> RegisteredCompactionFallback | None:
    """Verify historical SQL relations only; this does not authorize continuation."""
    from devflow.runtime.compaction_failure_records import load_failure_fallback

    try:
        evaluated = _load(tx, identity, summary)
        rejected = _load_candidate_rejection(tx, identity, summary)
        failed = load_failure_fallback(tx, identity, summary)
        results = [item for item in (evaluated, rejected, failed) if item is not None]
        _require(len(results) <= 1)
        result = results[0] if results else None
        if result is None:
            orphan = tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("compaction_fallback:" + identity.run_id, summary.request_id)).fetchone()
            _require(orphan is None)
        return result
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def load_original_fallback(tx: SqliteUnitOfWork, identity: GraphIdentity,
                           original: ModelRoleRequest) -> RegisteredCompactionFallback | None:
    """Resolve the original role request through its immutable summary registration."""
    try:
        row = tx.execute("SELECT id,request FROM compaction_model_requests WHERE run_id=? AND task_request_id=?",
                         (identity.run_id, original.request_id)).fetchone()
        if row is None:
            orphan = tx.execute("SELECT 1 FROM compaction_fallbacks WHERE run_id=? AND original_request_id=? "
                "UNION ALL SELECT 1 FROM compaction_candidate_fallbacks WHERE run_id=? AND original_request_id=? "
                "UNION ALL SELECT 1 FROM compaction_failure_fallbacks WHERE run_id=? AND original_request_id=?",
                (identity.run_id, original.request_id, identity.run_id, original.request_id,
                 identity.run_id, original.request_id)).fetchone()
            _require(orphan is None)
            return None
        summary = _agent(ModelRoleRequest, loads(row["request"])["value"])
        _require(summary.request_id == row["id"] and summary.role == "compactor")
        result = load_fallback_record(tx, identity, summary)
        _require(result is None or result.result.request.original_request == original)
        return result
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def _check_suppression(tx: SqliteUnitOfWork, selection: CompactionSourceSelection) -> None:
    key = sha256(suppression_binding(selection)).hexdigest()
    # Validate retained index projections before filtering: a damaged key must
    # not make an existing suppression decision disappear.
    rows = tx.execute("SELECT id FROM compaction_fallbacks WHERE run_id=? UNION "
                      "SELECT id FROM compaction_candidate_fallbacks WHERE run_id=? UNION "
                      "SELECT id FROM compaction_failure_fallbacks WHERE run_id=? ORDER BY id",
                      (selection.identity.run_id, selection.identity.run_id, selection.identity.run_id)).fetchall()
    for row in rows:
        request = tx.execute("SELECT request,identity FROM compaction_model_requests WHERE id=? AND run_id=?",
                             (row[0], selection.identity.run_id)).fetchone()
        _require(request is not None)
        assert request is not None
        recorded_identity = _graph(GraphIdentity, loads(request["identity"]))
        summary = _agent(ModelRoleRequest, loads(request["request"])["value"])
        fallback = load_fallback_record(tx, recorded_identity, summary)
        _require(fallback is not None)
        assert fallback is not None
        if fallback.suppression_sha256 == key and fallback.result.request.original_request != selection.requested_role:
            raise AdmissionDenied("COMPACTION_SAME_SOURCES_SUPPRESSED")


def require_summary_not_suppressed(tx: SqliteUnitOfWork, selection: CompactionSourceSelection) -> None:
    try:
        _check_suppression(tx, selection)
    except AdmissionDenied as error:
        if error.code == "COMPACTION_SAME_SOURCES_SUPPRESSED":
            raise
        raise StorageError(CORRUPT) from error
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error
