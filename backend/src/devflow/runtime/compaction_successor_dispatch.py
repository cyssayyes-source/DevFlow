"""Original adopted successor sources and explicitly selected Provider input."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any, TYPE_CHECKING

from contracts import model_attempt_v1
from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.dispatch import require_dispatch_position
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.models.documents_v2 import validate_model_input
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.memory.short_term_context import check_history
from devflow.runtime.compaction_adoption_records import load_adoption_record
from devflow.runtime.compaction_attempts import require_compaction_dispatch_position
from devflow.runtime.compaction_successor_authority import require_adopted_successor
from devflow.runtime.compaction_successor_records import SuccessorRecord, require_successor_record
from devflow.runtime.compaction_versions import ADOPTED_SUCCESSOR_GRAPHS
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, measure_dispatch, validate_dispatch_request
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.runtime.ports.context import InputMeasurement
from devflow.runtime.ports.graph import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.runtime.scheduler import RunScheduler

if TYPE_CHECKING:
    from devflow.runtime.agent_sources import AgentSourceService


CORRUPT = "COMPACTION_SUCCESSOR_SOURCE_CORRUPT"


def adopted_source(tx: SqliteUnitOfWork, basis: DecisionBasis) -> SuccessorRecord | None:
    """Resolve immutable lineage only; callers still choose current or historical checks."""
    row = tx.execute("SELECT binding FROM compaction_successors WHERE id=? AND run_id=?",
                     (basis.sources.assembly_id, basis.run_id)).fetchone()
    if row is None:
        return None
    try:
        value = loads(row["binding"])
        identity = GraphIdentity(**value["compaction"]["identity"])
        request = ModelRoleRequest(**value["request"])
        if (identity.graph_version, identity.state_schema_version) not in ADOPTED_SUCCESSOR_GRAPHS:
            raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
        record = require_successor_record(tx, identity, request)
        adopted = load_adoption_record(tx, identity, request)
        if adopted is None:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_NOT_ADOPTED")
        if (record.basis != basis or record.successor != adopted.proof.link.successor
                or basis.run_id != identity.run_id or basis.execution_epoch != identity.execution_epoch):
            raise StorageError(CORRUPT)
        return record
    except AdmissionDenied:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def check_successor_step(tx: SqliteUnitOfWork, record: SuccessorRecord, step: sqlite3.Row) -> None:
    """Check the distinct immutable step against its original measured registration."""
    try:
        successor = record.successor
        original = tx.execute("SELECT manifest FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
            (successor.compaction.original_request.request_id, successor.compaction.identity.run_id)).fetchone()
        if original is None:
            raise StorageError(CORRUPT)
        manifest = loads(original[0])
        value = record.dispatch.document()
        expected = {"contract_version": "model.v2", "context": manifest["context"],
            "model_profile": value["model_binding"]["profile"], "role": successor.request.role,
            "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
            "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
            "model_step_id": successor.request.request_id, "expected_step_version": 1,
            "input_ref": asdict(successor.input_ref), "input_hash": successor.input_ref.sha256,
            "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        record.dispatch.check_step(expected)
        if (canonical_bytes(loads(step["request"])) != canonical_bytes(expected)
                or (step["run_id"], step["id"], step["request_id"], step["role"], step["input_artifact_id"],
                    step["input_hash"], step["input_bound"], step["counter_version"]) != (
                    successor.compaction.identity.run_id, successor.request.request_id, successor.request.request_id,
                    successor.request.role, successor.input_ref.artifact_id, successor.input_ref.sha256,
                    successor.measurement.input_tokens, successor.measurement.counter_version)):
            raise StorageError(CORRUPT)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def _facts(sources: AgentSourceService, scheduler: RunScheduler, tx: SqliteUnitOfWork,
           request: dict[str, Any]) -> tuple[SuccessorRecord, bytes]:
    if sources.scheduler is not scheduler or sources.database is not scheduler.database:
        raise AdmissionDenied("COMPACTION_SOURCE_OWNER_REQUIRED")
    if request["contract_version"] != model_attempt_v1.CONTRACT_VERSION:
        raise AdmissionDenied("COMPACTION_SUCCESSOR_PROTOCOL_MISMATCH")
    step_request = request["step"]
    run = sources._run(tx, step_request["context"]["run_id"])
    identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                             run["graph_version"], run["state_schema_version"])
    scheduler._ready()
    scheduler._authorize_run(tx, identity.run_id)
    step = tx.execute("SELECT * FROM model_steps WHERE id=? AND run_id=?",
                      (step_request["model_step_id"], identity.run_id)).fetchone()
    attempt = tx.execute("SELECT * FROM model_attempts WHERE id=?", (request["attempt_id"],)).fetchone()
    if step is None or attempt is None:
        raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
    adopted = require_adopted_successor(tx, scheduler, identity, step)
    record = require_successor_record(tx, identity, adopted.proof.link.successor.request)
    check_successor_step(tx, record, step)
    expected = loads(step["request"])
    expected["expected_step_version"] = step_request["expected_step_version"]
    value = record.dispatch.document()
    if (canonical_bytes(expected) != canonical_bytes(step_request)
            or canonical_bytes(loads(attempt["request"])) != canonical_bytes(request)
            or step["status"] != "requesting" or step["accepted_attempt_id"] is not None
            or step["current_attempt_id"] != attempt["id"]
            or step["version"] != step_request["expected_step_version"] + 1
            or attempt["status"] not in {"reserved", "requesting"} or attempt["local_retirement_ref"] is not None
            or (attempt["run_id"], attempt["model_step_id"], attempt["execution_epoch"], attempt["worker_id"],
                attempt["request_id"], attempt["attempt_no"], attempt["reserved_tokens"], attempt["reserved_seconds"]) != (
                identity.run_id, step["id"], identity.execution_epoch, scheduler.worker_id, request["request_id"],
                request["attempt_no"], step["input_bound"] + value["max_output_tokens"], value["timeout_seconds"])
            or request["credential_ref"] != value["model_binding"]["credential_ref"]):
        raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
    try:
        position = require_dispatch_position(identity)
    except ValueError as error:
        raise AdmissionDenied("COMPACTION_SUCCESSOR_SEGMENT_REQUIRED") from error
    if (position.kind != "boundary" or position.waits or len(position.tasks) != 2
            or position.tasks[0].node != "successor" or position.tasks[-1].node != "request_once"
            or position.tasks[-1].checkpoint_namespace != "successor:" + position.tasks[0].task_id):
        raise AdmissionDenied("COMPACTION_SUCCESSOR_SEGMENT_REQUIRED")
    require_compaction_dispatch_position(tx, scheduler, identity, node="request_once", expected=position)
    segments = tx.execute("SELECT * FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                          (identity.run_id,)).fetchall()
    if len(segments) != 1 or segments[0]["status"] != "reserved" or segments[0]["finished_at"] is not None:
        raise AdmissionDenied("COMPACTION_SUCCESSOR_SEGMENT_REQUIRED")
    sources.source_check(tx, record.basis, scheduler.clock())
    sources._dispatch_facts(tx, run, record.dispatch)
    return record, canonical_bytes({"step": dict(step), "attempt": dict(attempt), "segment": dict(segments[0]),
        "adoption_ref": adopted.adoption_ref, "binding_sha256": record.successor.binding_sha256})


def _read(sources: AgentSourceService, run_id: str, reference: ArtifactRef) -> bytes:
    content = sources.artifacts.read_internal(reference, run_id=run_id)
    if len(content) != reference.size_bytes or sha256(content).hexdigest() != reference.sha256:
        raise ArtifactIntegrityError("Adopted successor bytes differ from their registration")
    return content


def load_successor_dispatch(sources: AgentSourceService, scheduler: RunScheduler, request: dict[str, Any]
                            ) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
    """Load immutable successor bytes, then recheck the same active reservation."""
    validate_dispatch_request(request)
    try:
        with sources.database.transaction() as tx:
            record, before = _facts(sources, scheduler, tx, request)
        successor, identity = record.successor, record.successor.compaction.identity
        input_bytes = _read(sources, identity.run_id, successor.input_ref)
        manifest_bytes = _read(sources, identity.run_id, successor.manifest_ref)
        assembly_bytes = _read(sources, identity.run_id, successor.assembly_ref)
        snapshot_bytes = _read(sources, identity.run_id, successor.original_snapshot_ref)
        history = _read(sources, identity.run_id, successor.history_ref)
        selection = record.original.selection
        check_history(selection, history)
        evaluation = loads(_read(sources, identity.run_id, successor.evaluation_ref))
        _read(sources, identity.run_id, successor.candidate_ref)
        exposure = _read(sources, identity.run_id, successor.exposure_ref)
        bundle = loads(input_bytes)
        validate_model_input(bundle)
        manifest, assembly = loads(manifest_bytes), loads(assembly_bytes)
        start, end = manifest["original_message_interval"]
        if (type(start) is not int or type(end) is not int or not 0 <= start < len(bundle["messages"])
                or end != start + len(selection.units)
                or manifest["original_message_interval"] != evaluation["original_message_interval"]
                or manifest["replaced_unit_ids"] != [unit.unit_id for unit in selection.units]
                or manifest["replaced_unit_ids"] != evaluation["replaced_unit_ids"]
                or bundle["messages"][start]["message"]["role"] != "user"
                or bundle["messages"][start]["message"]["content"] != history.decode("utf-8")
                or canonical_bytes(bundle) != input_bytes or canonical_bytes(manifest) != manifest_bytes
                or canonical_bytes(assembly) != assembly_bytes
                or assembly != {"format": "devflow.compaction-successor-assembly.v1",
                    "request": asdict(successor.request), "bundle": bundle, "tool_exposure": loads(exposure)}
                or manifest["format"] != "devflow.compaction-successor-manifest.v1"
                or manifest["identity"] != asdict(identity) or manifest["request"] != asdict(successor.request)
                or manifest["compaction"] != asdict(successor.compaction) or manifest["origin"] != loads(record.origin)
                or manifest["state"] != "pending_adoption" or manifest["ready_ref"] != successor.ready_ref
                or manifest["ready_binding_sha256"] != sha256(record.ready_binding).hexdigest()
                or manifest["input_ref"] != asdict(successor.input_ref)
                or manifest["assembly_sha256"] != successor.assembly_ref.sha256
                or manifest["exposure_ref"] != asdict(successor.exposure_ref)
                or manifest["candidate_ref"] != asdict(successor.candidate_ref)
                or manifest["history_ref"] != asdict(successor.history_ref)
                or manifest["evaluation_ref"] != asdict(successor.evaluation_ref)
                or manifest["dispatch_sha256"] != record.dispatch.sha256
                or manifest["measurement"] != asdict(successor.measurement)
                or manifest["source_dependencies"] != [asdict(item) for item in successor.source_guard.sources]
                or manifest["source_validity_digest"] != successor.source_guard.source_validity_digest
                or evaluation["replacement_input_sha256"] != successor.input_ref.sha256
                or evaluation["history_ref"] != asdict(successor.history_ref)
                or evaluation["replacement_measurement"] != asdict(successor.measurement)
                or len(history) != successor.history_ref.size_bytes):
            raise StorageError(CORRUPT)
        with sources.database.transaction() as tx:
            if canonical_bytes(sources._bound(tx, record.basis)) != snapshot_bytes:
                raise StorageError(CORRUPT)
        material, replay = sources.load_model_material(identity.run_id, bundle, server_now=scheduler.clock())
        measurement = measure_dispatch(record.dispatch, bundle, material, replay_artifacts=replay)
        if measurement != successor.measurement:
            raise AdmissionDenied("MODEL_DISPATCH_MEASUREMENT_MISMATCH")
        with sources.database.transaction() as tx:
            after_record, after = _facts(sources, scheduler, tx, request)
            if before != after or after_record != record:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_DISPATCH_CHANGED")
        return record.dispatch, bundle, material, replay, measurement
    except AdmissionDenied:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error
