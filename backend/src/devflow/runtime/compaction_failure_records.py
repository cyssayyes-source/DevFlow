"""Read retained failed-summary decisions without current execution authority."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import sqlite3
from typing import Any, cast

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.decisions import DecisionBasis
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.logical_model import preparation
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.compaction_fallback_records import (
    CORRUPT, RegisteredCompactionFallback, fallback_command, original_binding, suppression_binding,
)
from devflow.runtime.compaction_records import (
    CompactionRecord, _agent, _graph, _object, _reference, require_compaction_record,
)
from devflow.runtime.compaction_successor_records import _artifact, _receipt
from devflow.agent.ports import ModelOutcome, ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits


FORMAT = "devflow.compaction-failure-fallback.v1"
POLICY = "original-input-after-retired-summary-failure.v1"


def _require(condition: bool) -> None:
    if not condition:
        raise StorageError(CORRUPT)


def _same(left: Any, right: Any) -> None:
    _require(canonical_bytes(left) == canonical_bytes(right))


def failure_binding(evidence_ref: ArtifactRef, evidence: dict[str, Any], original: dict[str, Any],
                    suppression: bytes) -> dict[str, Any]:
    return {"format": FORMAT, "policy_id": POLICY, "evidence": evidence,
        "evidence_ref": asdict(evidence_ref), "evidence_sha256": evidence_ref.sha256,
        "original": original, "suppression": loads(suppression)}


def _proof(value: Any) -> StoppedCompactionResult:
    proof = StoppedCompactionResult(_graph(GraphPosition, value["position"]),
        _graph(GraphPosition, value["origin"]), compaction_request(value["request"]),
        preparation(value["preparation"]), _agent(ModelOutcome, value["outcome"]),
        compaction_retry(value["retry_resolution"]))
    _same(asdict(proof), value)
    _require(isinstance(proof.preparation, PreparedLogicalModel) and proof.outcome is not None
        and proof.outcome.kind == "fault" and proof.outcome.attempt_id is not None
        and proof.outcome.error_code == "MODEL_RESPONSE_INVALID"
        and proof.position.kind == "boundary" and not proof.position.waits
        and proof.position.next_nodes == ("compaction_result",)
        and proof.position.identity == proof.origin.identity == proof.request.identity)
    return proof


def _preparation(tx: SqliteUnitOfWork, record: CompactionRecord,
                 proof: StoppedCompactionResult) -> sqlite3.Row:
    # These helpers read immutable receipts only; do not call scheduler.prior().
    from devflow.runtime.compaction_attempts import compaction_step_request
    from devflow.runtime.logical_steps import LogicalModelSteps

    identity, summary = record.request.identity, record.request.summary_request
    limits = read_run_limits(tx, identity.run_id)
    _require(limits.max_loops is not None)
    assert limits.max_loops is not None
    command = {"identity": asdict(identity), "request": asdict(summary),
        "limits_ref": record.selection.config_hash, "compaction_request_ref": record.request.decision_ref,
        "compaction_binding_sha256": record.request.binding_sha256}
    retained = LogicalModelSteps.read_receipt(tx, identity, summary, document=command, maximum=limits.max_loops)
    _require(isinstance(retained, PreparedLogicalModel))
    assert isinstance(retained, PreparedLogicalModel)
    _same(asdict(retained), asdict(proof.preparation))
    step = tx.execute("SELECT * FROM model_steps WHERE id=? AND run_id=?",
        (retained.step.model_step_id, identity.run_id)).fetchone()
    assembly = tx.execute("SELECT manifest FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
        (summary.request_id, identity.run_id)).fetchone()
    _require(step is not None and assembly is not None)
    assert step is not None and assembly is not None
    manifest = decode_context_document("ContextManifest", assembly[0].encode())
    schema = "urn:devflow:compaction-output:candidate:v1:sha256:" + sha256(compaction_instruction().schema_bytes).hexdigest()
    _same([step["run_id"], step["id"], step["request_id"], step["role"], step["input_artifact_id"],
        step["input_hash"], step["expected_output_schema"], step["input_bound"], step["counter_version"],
        loads(step["request"]), asdict(cast(DecisionBasis, decode_agent_document(
            step["basis"].encode(), expected_type=DecisionBasis)))],
        [identity.run_id, summary.request_id, summary.request_id, "compactor", record.context.input_ref.artifact_id,
         record.context.input_ref.sha256, schema, manifest["measurement"]["input_tokens"],
         manifest["measurement"]["counter_version"], compaction_step_request(record, manifest), asdict(record.basis)])
    _require(step["status"] == "failed" and step["current_attempt_id"] is None
        and step["accepted_attempt_id"] is None and step["response_ref"] is None
        and proof.outcome is not None and proof.outcome.model_step_id == step["id"])
    return cast(sqlite3.Row, step)


def _attempt_documents(step: sqlite3.Row, attempt: sqlite3.Row, identity: GraphIdentity
                       ) -> tuple[dict[str, Any], dict[str, Any]]:
    request, result = loads(attempt["request"]), loads(attempt["result"])
    validate_attempt_request(request)
    validate_attempt_result(result, request=request)
    original = loads(step["request"])
    fingerprint = request_digest({"request": original, "basis": loads(step["basis"]), "role": step["role"],
        "schema": step["expected_output_schema"], "bound": step["input_bound"], "counter": step["counter_version"]})
    original["expected_step_version"] = request["step"]["expected_step_version"]
    _same(request["step"], original)
    _same([request["attempt_id"], request["attempt_no"], request["request_id"], request["execution_epoch"],
        request["step"]["model_step_id"], request["step"]["context"]["run_id"]],
        [attempt["id"], attempt["attempt_no"], attempt["request_id"], identity.execution_epoch, step["id"], identity.run_id])
    _require(fingerprint == step["request_hash"] and result["status"] == attempt["status"]
        and result["error_code"] == attempt["error_code"] and attempt["execution_epoch"] == identity.execution_epoch
        and (result["response_ref"]["artifact_id"] if result["response_ref"] else None) == attempt["response_ref"])
    return request, result


def _retirement(tx: SqliteUnitOfWork, identity: GraphIdentity, attempt: sqlite3.Row) -> sqlite3.Row:
    row = tx.execute("SELECT * FROM model_retirements WHERE id=?", (attempt["local_retirement_ref"],)).fetchone()
    _require(row is not None and attempt["local_finished_at"] is not None)
    assert row is not None
    _same([row["attempt_id"], row["execution_epoch"], row["worker_id"], row["request_task_done"], row["provider_closed"]],
          [attempt["id"], identity.execution_epoch, attempt["worker_id"], 1, 1])
    return cast(sqlite3.Row, row)


def _retry(tx: SqliteUnitOfWork, proof: StoppedCompactionResult, step: sqlite3.Row, attempt: sqlite3.Row) -> None:
    from devflow.runtime.models import _RETRYABLE

    resolution = proof.retry_resolution
    if resolution is None:
        _require(attempt["attempt_no"] == 1)
        return
    identity, prepared = proof.position.identity, proof.preparation
    assert isinstance(prepared, PreparedLogicalModel)
    _require(resolution.disposition == "ready")
    _same([asdict(resolution.identity), asdict(resolution.step)], [asdict(identity), asdict(prepared.step)])
    outcome = resolution.original_outcome
    previous = tx.execute("SELECT * FROM model_attempts WHERE id=? AND model_step_id=? AND run_id=?",
        (outcome.attempt_id, step["id"], identity.run_id)).fetchone()
    _require(previous is not None)
    assert previous is not None
    _require(previous["attempt_no"] + 1 == attempt["attempt_no"] and outcome.kind == "retry_wait"
        and outcome.model_step_id == step["id"] and previous["worker_id"] == attempt["worker_id"]
        and previous["execution_epoch"] == identity.execution_epoch
        and previous["status"] in {"failed", "unknown"} and previous["retry_ref"] == outcome.retry_ref
        and bool(outcome.retry_ref) and previous["error_code"] == outcome.error_code
        and outcome.error_code in _RETRYABLE and previous["retry_at"] is not None)
    request, result = _attempt_documents(step, previous, identity)
    _require(result["response_complete"] is False
        and datetime.fromisoformat(previous["retry_at"].replace("Z", "+00:00")).tzinfo is not None)
    retirement = _retirement(tx, identity, previous)
    facts = {"step_request_hash": step["request_hash"], "attempt_request_hash": request_digest(request),
        "attempt_result_hash": request_digest(result), "retirement": dict(retirement), "retry_at": previous["retry_at"]}
    rows = tx.execute("SELECT idempotency_key,response_body FROM command_receipts WHERE scope=?",
                      ("model_retry:" + previous["id"],)).fetchall()
    found = False
    for row in rows:
        body = loads(row["response_body"])
        _require(type(body) is dict and set(body) == {"format", "request", "facts", "resolution", "reason"}
            and body["format"] == "devflow.model-retry-decision.v1")
        command = body["request"]
        _require(type(command) is dict and set(command) == {"identity", "step", "outcome", "origin"}
            and request_digest(command) == row["idempotency_key"])
        origin = decode_graph_document(canonical_bytes(command["origin"]), expected_type=GraphPosition)
        _require(isinstance(origin, GraphPosition) and origin.identity == identity and origin.kind == "boundary"
            and not origin.waits and bool(origin.tasks) and origin.tasks[-1].node == "retry_gate")
        _same([command["identity"], command["step"], command["outcome"], body["facts"]],
              [asdict(identity), asdict(prepared.step), asdict(outcome), facts])
        retained = compaction_retry(body["resolution"])
        _require(retained is not None and retained.disposition in {"wait", "ready"} and body["reason"] is None)
        assert retained is not None
        _same(asdict(retained), {"identity": command["identity"], "step": command["step"],
            "original_outcome": command["outcome"], "disposition": retained.disposition,
            "decision_ref": "retry_decision_" + row["idempotency_key"]})
        receipt = tx.find_receipt("model_retry:" + previous["id"], row["idempotency_key"], command)
        _require(receipt is not None and receipt.response_status == 200)
        if retained.decision_ref == resolution.decision_ref:
            _same(asdict(retained), asdict(resolution))
            found = True
    _require(found)


def _facts(tx: SqliteUnitOfWork, record: CompactionRecord, proof: StoppedCompactionResult) -> dict[str, Any]:
    from devflow.runtime.models import ModelGateway

    identity = record.request.identity
    step = _preparation(tx, record, proof)
    assert proof.outcome is not None
    attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND model_step_id=? AND run_id=?",
        (proof.outcome.attempt_id, step["id"], identity.run_id)).fetchone()
    latest = tx.execute("SELECT id FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1",
                        (step["id"],)).fetchone()
    _require(attempt is not None and latest is not None)
    assert attempt is not None and latest is not None
    _require(latest[0] == attempt["id"] and attempt["status"] == "failed" and attempt["started_at"] is not None
        and attempt["retry_ref"] is None and attempt["retry_at"] is None)
    request, result = _attempt_documents(step, attempt, identity)
    _require(result["error_code"] == proof.outcome.error_code == "MODEL_RESPONSE_INVALID"
        and result["response_complete"] is False and result["continuation_ref"] is None and result["finish_reason"] == "error")
    retirement = _retirement(tx, identity, attempt)
    _retry(tx, proof, step, attempt)
    if result["response_ref"] is not None:
        response = _reference(tx, identity.run_id, result["response_ref"])
        _require(response.classification == "restricted_raw")
    initial = tx.execute("SELECT * FROM model_usage_evidence WHERE attempt_id=? AND evidence_id='initial'",
                          (attempt["id"],)).fetchone()
    _require(initial is not None)
    assert initial is not None
    usage = canonical_bytes(result["usage"])
    _same(loads(initial["usage"]), result["usage"])
    _require(initial["revision"] == 1 and initial["usage_hash"] == sha256(usage).hexdigest()
        and initial["charged_tokens"] == ModelGateway._charge(result["usage"], attempt["reserved_tokens"]))
    return {"request": request, "result": result, "retirement": dict(retirement), "initial_usage": dict(initial),
        "reserved_tokens": attempt["reserved_tokens"], "step_request_hash": step["request_hash"],
        "registration_sha256": record.request_sha256, "selection_sha256": record.selection_sha256}


def load_failure_fallback(tx: SqliteUnitOfWork, identity: GraphIdentity,
                          summary: ModelRoleRequest) -> RegisteredCompactionFallback | None:
    """Check retained facts only; current source/control and artifact I/O are separate."""
    try:
        row = tx.execute("SELECT * FROM compaction_failure_fallbacks WHERE id=?", (summary.request_id,)).fetchone()
        if row is None:
            return None
        record = require_compaction_record(tx, identity, summary)
        value = _object(row["binding"], row["binding_hash"])
        _require(set(value) == {"format", "policy_id", "evidence", "evidence_ref", "evidence_sha256", "original", "suppression"})
        evidence = value["evidence"]
        _require(type(evidence) is dict and set(evidence) == {"format", "policy_id", "proof", "facts",
            "material_sha256", "facts_sha256", "summary_input_ref", "response_ref", "fallback_registered"})
        proof = _proof(evidence["proof"])
        _same(asdict(proof.request), asdict(record.request))
        facts = _facts(tx, record, proof)
        context = tx.execute("SELECT binding FROM compaction_contexts WHERE assembly_id=? AND run_id=?",
                             (summary.request_id, identity.run_id)).fetchone()
        _require(context is not None)
        assert context is not None
        context_binding = _object(context[0])
        expected_evidence = {"format": "devflow.compaction-failure-evidence.v1",
            "policy_id": "retired-summary-response-invalid.v1", "proof": asdict(proof), "facts": facts,
            "material_sha256": context_binding["material_sha256"], "facts_sha256": context_binding["facts_sha256"],
            "summary_input_ref": asdict(record.context.input_ref), "response_ref": facts["result"]["response_ref"],
            "fallback_registered": False}
        _same(evidence, expected_evidence)
        evidence_ref = _artifact(tx, identity.run_id, value["evidence_ref"], "compaction_failure_evidence")
        encoded_evidence = canonical_bytes(evidence)
        _require(evidence_ref.sha256 == sha256(encoded_evidence).hexdigest()
            and evidence_ref.size_bytes == len(encoded_evidence))
        suppression = suppression_binding(record.selection)
        expected = failure_binding(evidence_ref, expected_evidence, original_binding(tx, record), suppression)
        _same(value, expected)
        response_id = None if facts["result"]["response_ref"] is None else facts["result"]["response_ref"]["artifact_id"]
        _same([row[key] for key in ("id", "run_id", "original_request_id", "original_input_ref", "attempt_id",
            "retirement_ref", "response_ref", "error_code", "evidence_ref", "suppression_key", "suppression")],
            [summary.request_id, identity.run_id, record.request.original_request.request_id,
             record.selection.input_ref.artifact_id, proof.outcome.attempt_id if proof.outcome else None,
             facts["retirement"]["id"], response_id, "MODEL_RESPONSE_INVALID", evidence_ref.artifact_id,
             sha256(suppression).hexdigest(), suppression.decode()])
        _require(tx.execute("SELECT 1 FROM compaction_ready WHERE id=?", (summary.request_id,)).fetchone() is None
            and tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("compaction_replacement:" + identity.run_id, summary.request_id)).fetchone() is None
            and tx.execute("SELECT 1 FROM compaction_successors WHERE ready_id=? OR original_request_id=?",
                (summary.request_id, record.request.original_request.request_id)).fetchone() is None)
        for table in ("compaction_fallbacks", "compaction_candidate_fallbacks"):
            _require(tx.execute(f"SELECT 1 FROM {table} WHERE id=? OR original_request_id=?",
                (summary.request_id, record.request.original_request.request_id)).fetchone() is None)
        decision = "compaction_fallback_" + row["binding_hash"]
        _same(_receipt(tx, "compaction_fallback:" + identity.run_id, summary.request_id, fallback_command(proof)),
              {"binding": expected, "sha256": row["binding_hash"], "decision_ref": decision})
        return RegisteredCompactionFallback(proof, record.selection.input_ref, None, "summary_failed",
            decision, row["suppression_key"], row["binding"].encode(), "MODEL_RESPONSE_INVALID", evidence_ref)
    except IdempotencyConflict as error:
        raise StorageError(CORRUPT) from error
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error
