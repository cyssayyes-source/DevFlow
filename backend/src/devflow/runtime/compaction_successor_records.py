"""Read an original successor registration without granting current authority."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.decisions import DecisionBasis
from devflow.agent.logical_model import preparation
from devflow.context.builder import canonical_bytes
from devflow.context.documents import decode_context_document, validate_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_records import (
    CompactionRecord, _agent, _graph, _object, _reference, _registered, require_compaction_record,
)
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.context import InputMeasurement, SourceGuard
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.sources import RegisteredContext


_CORRUPT = "COMPACTION_SUCCESSOR_CORRUPT"


@dataclass(frozen=True, slots=True)
class SuccessorRecord:
    successor: CompactionSuccessor
    original: CompactionRecord
    basis: DecisionBasis
    dispatch: FrozenModelDispatchSpec
    position: GraphPosition
    origin: bytes
    binding: bytes
    ready_binding: bytes


def _require(condition: bool) -> None:
    if not condition:
        raise StorageError(_CORRUPT)


def _same(left: Any, right: Any) -> None:
    _require(canonical_bytes(left) == canonical_bytes(right))


def _receipt(tx: SqliteUnitOfWork, scope: str, key: str, command: dict[str, Any]) -> dict[str, Any]:
    try:
        result = tx.find_receipt(scope, key, loads(canonical_bytes(command)))
    except IdempotencyConflict as error:
        raise StorageError(_CORRUPT) from error
    _require(result is not None)
    assert result is not None
    _require(result.response_status == 201 and type(result.response_body) is dict)
    return cast(dict[str, Any], result.response_body)


def _artifact(tx: SqliteUnitOfWork, run_id: str, value: Any, kind: str) -> ArtifactRef:
    ref = _reference(tx, run_id, value)
    row = tx.execute("SELECT kind FROM artifacts WHERE id=? AND run_id=?", (ref.artifact_id, run_id)).fetchone()
    _require(ref.classification == "restricted_raw" and row is not None and row[0] == kind)
    return ref


def _ready(tx: SqliteUnitOfWork, record: CompactionRecord) -> tuple[dict[str, Any], str]:
    identity, request = record.request.identity, record.request
    row = tx.execute("SELECT * FROM compaction_ready WHERE id=? AND run_id=?",
                     (request.summary_request.request_id, identity.run_id)).fetchone()
    _require(row is not None)
    assert row is not None
    value = _object(row["binding"], row["binding_hash"])
    _require(set(value) == {"format", "policy_id", "request", "position", "preparation", "attempt_id",
        "retirement_ref", "evidence_sha256", "candidate_ref", "history_ref", "evidence_ref", "replacement_evaluation"})
    _same(value["request"], asdict(request))
    original = preparation(value["preparation"])
    _require(isinstance(original, PreparedLogicalModel))
    assert isinstance(original, PreparedLogicalModel)
    _require(original.identity == identity and original.request == request.summary_request)
    step = tx.execute("SELECT * FROM model_steps WHERE run_id=? AND id=?", (identity.run_id, row["model_step_id"])).fetchone()
    attempt = tx.execute("SELECT * FROM model_attempts WHERE run_id=? AND id=?", (identity.run_id, row["attempt_id"])).fetchone()
    retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?", (row["retirement_ref"],)).fetchone()
    _require(step is not None and attempt is not None and retirement is not None)
    assert step is not None and attempt is not None and retirement is not None
    _same([original.step.request_id, original.step.model_step_id, original.step.role,
           original.step.input_ref, original.step.input_sha256],
          [step["request_id"], step["id"], step["role"], step["input_artifact_id"], step["input_hash"]])
    _require(step["request_id"] == request.summary_request.request_id and step["role"] == "compactor"
        and step["status"] == "completed" and step["current_attempt_id"] is None
        and step["accepted_attempt_id"] == attempt["id"] and step["response_ref"] == attempt["response_ref"]
        and attempt["status"] == "completed" and attempt["model_step_id"] == step["id"]
        and attempt["execution_epoch"] == identity.execution_epoch and attempt["local_finished_at"] is not None
        and attempt["local_retirement_ref"] == retirement["id"] and retirement["attempt_id"] == attempt["id"]
        and retirement["execution_epoch"] == identity.execution_epoch and retirement["worker_id"] == attempt["worker_id"]
        and retirement["request_task_done"] == 1 and retirement["provider_closed"] == 1)
    _same([value["format"], value["policy_id"], value["attempt_id"], value["retirement_ref"], value["replacement_evaluation"]],
          ["devflow.compaction-ready.v1", "original-exchange-and-formal-history.v1", attempt["id"], retirement["id"], "pending"])
    for field, kind in (("candidate_ref", "compaction_candidate"), ("history_ref", "compaction_history"),
                         ("evidence_ref", "compaction_ready_evidence")):
        ref = _artifact(tx, identity.run_id, value[field], kind)
        _require(ref.artifact_id == row[field])
    _require(value["evidence_sha256"] == value["evidence_ref"]["sha256"])
    ready_ref = "compaction_ready_" + row["binding_hash"]
    _same(_receipt(tx, "compaction_ready:" + identity.run_id, request.summary_request.request_id,
        {"format": "devflow.compaction-ready.v1", "request": asdict(request)}),
        {"binding": value, "sha256": row["binding_hash"], "ready_ref": ready_ref})
    return value, ready_ref


def _load(tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest) -> SuccessorRecord:
    row = tx.execute("SELECT * FROM compaction_successors WHERE id=? AND run_id=?",
                     (request.request_id, identity.run_id)).fetchone()
    _require(row is not None)
    assert row is not None
    binding = _object(row["binding"], row["binding_hash"])
    _require(set(binding) == {"format", "compaction", "position", "request", "context", "basis", "origin",
        "ready_ref", "evaluation_ref", "dispatch_sha256", "measurement", "state"})
    summary = tx.execute("SELECT request FROM compaction_model_requests WHERE id=? AND run_id=?",
                         (row["ready_id"], identity.run_id)).fetchone()
    _require(summary is not None)
    assert summary is not None
    record = require_compaction_record(tx, identity, _agent(ModelRoleRequest, loads(summary[0])["value"]))
    original = record.request.original_request
    _same(binding["compaction"], asdict(record.request))
    _same(binding["request"], asdict(request))
    _require(request.role == original.role and request.purpose_ref == original.purpose_ref
        and request.request_id not in {original.request_id, record.request.summary_request.request_id})
    ready, ready_ref = _ready(tx, record)
    position = _graph(GraphPosition, binding["position"])
    _require(position.identity == identity and position.kind == "boundary" and not position.waits
        and position.next_nodes == ("compaction_ready",))
    _same(ready["position"], binding["position"])
    _require(binding["ready_ref"] == ready_ref)
    replacement = _receipt(tx, "compaction_replacement:" + identity.run_id, row["ready_id"], {
        "format": "devflow.compaction-replacement.v1", "policy_id": "whole-formal-history-strict-reduction.v1",
        "request": asdict(record.request), "ready_ref": ready_ref, "position": binding["position"]})
    _require(set(replacement) == {"format", "ready_ref", "input_ref", "evaluation_ref", "evaluation_sha256",
                                  "disposition", "receipt_ref"})
    input_ref = _artifact(tx, identity.run_id, replacement["input_ref"], "compaction_replacement_input")
    evaluation_ref = _artifact(tx, identity.run_id, replacement["evaluation_ref"], "compaction_replacement_evaluation")
    _same(replacement, {"format": "devflow.compaction-replacement.v1", "ready_ref": ready_ref,
        "input_ref": asdict(input_ref), "evaluation_ref": asdict(evaluation_ref),
        "evaluation_sha256": evaluation_ref.sha256, "disposition": "useful",
        "receipt_ref": "compaction_replacement_" + evaluation_ref.sha256})
    _same(binding["evaluation_ref"], asdict(evaluation_ref))
    context = binding["context"]
    _require(set(context) == {"run_id", "guard", "input_ref", "manifest_ref", "assembly_ref", "exposure_ref"})
    manifest_ref = _artifact(tx, identity.run_id, context["manifest_ref"], "compaction_successor_manifest")
    assembly_ref = _artifact(tx, identity.run_id, context["assembly_ref"], "compaction_successor_assembly")
    guard = cast(SourceGuard, decode_context_document("SourceGuard", canonical_bytes(context["guard"])))
    expected_guard = replace(record.original_basis.sources, assembly_id=request.request_id,
                             manifest_sha256=manifest_ref.sha256)
    _same(asdict(guard), asdict(expected_guard))
    _same(context, asdict(RegisteredContext(identity.run_id, guard, input_ref, manifest_ref, assembly_ref,
                                           record.selection.exposure_ref)))
    basis = replace(record.original_basis, sources=guard)
    _same(binding["basis"], asdict(basis))
    original_row = tx.execute("SELECT * FROM agent_role_requests WHERE id=? AND run_id=?",
                              (original.request_id, identity.run_id)).fetchone()
    snapshot = tx.execute("SELECT s.* FROM agent_context_snapshots s JOIN agent_context_bindings b "
        "ON b.source_ref=s.source_ref AND b.run_id=s.run_id WHERE b.assembly_id=? AND b.run_id=?",
        (original.request_id, identity.run_id)).fetchone()
    _require(original_row is not None and snapshot is not None)
    assert original_row is not None and snapshot is not None
    snapshot_ref = _artifact(tx, identity.run_id, binding["origin"]["snapshot_ref"], "agent_context_snapshot")
    _require(snapshot["source_ref"] == snapshot_ref.artifact_id and snapshot["request_id"] == original.request_id
        and sha256(snapshot["document"].encode()).hexdigest() == snapshot_ref.sha256
        and snapshot["content_hash"] == snapshot_ref.sha256)
    origin = {"role_request": dict(original_row), "basis": asdict(record.original_basis), "snapshot_ref": asdict(snapshot_ref)}
    _same(binding["origin"], origin)
    origin_bytes = canonical_bytes(origin)
    expected_id = "successor_" + sha256(canonical_bytes({"format": "devflow.compaction-successor.v1",
        "compaction": asdict(record.request), "ready_ref": ready_ref, "evaluation_ref": asdict(evaluation_ref),
        "origin_sha256": sha256(origin_bytes).hexdigest()})).hexdigest()
    _require(request.request_id == expected_id)
    assembly = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                           (original.request_id, identity.run_id)).fetchone()
    _require(assembly is not None)
    assert assembly is not None
    _registered(tx, assembly)
    dispatch = FrozenModelDispatchSpec(assembly["dispatch_spec"].encode())
    _require(dispatch.sha256 == assembly["dispatch_hash"] == binding["dispatch_sha256"])
    validate_context_document("InputMeasurement", binding["measurement"])
    measurement = InputMeasurement(**binding["measurement"])
    _require(measurement.profile_sha256 == sha256(canonical_bytes(dispatch.document()["model_binding"]["profile"])).hexdigest())
    _require(binding["format"] == "devflow.compaction-successor.v1" and binding["state"] == "pending_adoption")
    _same([row[key] for key in ("original_request_id", "original_context_id", "original_snapshot_ref", "input_ref",
                                "evaluation_ref", "manifest_ref", "assembly_ref")],
          [original.request_id, original.request_id, snapshot_ref.artifact_id, input_ref.artifact_id,
           evaluation_ref.artifact_id, manifest_ref.artifact_id, assembly_ref.artifact_id])
    receipt_ref = "compaction_successor_" + row["binding_hash"]
    _same(_receipt(tx, "compaction_successor:" + identity.run_id, row["ready_id"], {
        "format": "devflow.compaction-successor.v1", "compaction": asdict(record.request),
        "position": binding["position"], "ready_ref": ready_ref, "evaluation_ref": asdict(evaluation_ref)}),
        {"binding": binding, "sha256": row["binding_hash"], "receipt_ref": receipt_ref})
    successor = CompactionSuccessor(record.request, request, ready_ref, ArtifactRef(**ready["candidate_ref"]),
        ArtifactRef(**ready["history_ref"]), evaluation_ref, input_ref, manifest_ref, assembly_ref,
        record.selection.exposure_ref, snapshot_ref, guard, measurement, dispatch.sha256, row["binding_hash"], receipt_ref)
    return SuccessorRecord(successor, record, basis, dispatch, position, origin_bytes,
                           row["binding"].encode(), canonical_bytes(ready))


def require_successor_record(tx: SqliteUnitOfWork, identity: GraphIdentity,
                             request: ModelRoleRequest) -> SuccessorRecord:
    """Verify original SQL relationships; no artifact reads or current-source checks."""
    try:
        encode_agent_document(request)
        return _load(tx, identity, request)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(_CORRUPT) from error
