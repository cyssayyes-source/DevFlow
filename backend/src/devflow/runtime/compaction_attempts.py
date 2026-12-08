"""Original compactor preparation and dispatch facts, without send authority."""

from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import DecisionBasis
from devflow.agent.graph_documents import decode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.compaction_records import CompactionRecord, require_compaction_record
from devflow.runtime.logical_steps import LogicalModelSteps
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.scheduler import RunScheduler


def compaction_step_request(record: CompactionRecord, manifest: dict[str, Any]) -> dict[str, Any]:
    value = record.dispatch.document()
    return {"contract_version": "model.v2", "context": manifest["context"],
        "model_profile": value["model_binding"]["profile"], "role": "compactor",
        "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
        "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
        "model_step_id": record.request.summary_request.request_id, "expected_step_version": 1,
        "input_ref": asdict(record.context.input_ref), "input_hash": record.context.input_ref.sha256,
        "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}


def require_compaction_preparation(tx: SqliteUnitOfWork, scheduler: RunScheduler,
                                   identity: GraphIdentity, step: sqlite3.Row
                                   ) -> tuple[CompactionRecord, PreparedLogicalModel]:
    """Bind the immutable receipt and complete original input, including after retry."""
    try:
        row = tx.execute("SELECT request FROM compaction_model_requests WHERE id=? AND run_id=?",
                         (step["request_id"], identity.run_id)).fetchone()
        if row is None:
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        request = cast(ModelRoleRequest, decode_agent_document(row[0].encode(), expected_type=ModelRoleRequest))
        record = require_compaction_record(tx, identity, request)
        preparation = LogicalModelSteps(scheduler).prior(tx, identity, request)
        assembly = tx.execute("SELECT manifest FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                              (request.request_id, identity.run_id)).fetchone()
        if assembly is None or not isinstance(preparation, PreparedLogicalModel):
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        manifest = decode_context_document("ContextManifest", assembly[0].encode())
        expected = compaction_step_request(record, manifest)
        schema = "urn:devflow:compaction-output:candidate:v1:sha256:" + sha256(
            compaction_instruction().schema_bytes).hexdigest()
        actual = [step["run_id"], step["id"], step["request_id"], step["role"],
            step["input_artifact_id"], step["input_hash"], step["expected_output_schema"],
            step["input_bound"], step["counter_version"], loads(step["request"]),
            asdict(cast(DecisionBasis, decode_agent_document(
                step["basis"].encode(), expected_type=DecisionBasis)))]
        required = [identity.run_id, request.request_id, request.request_id, "compactor",
            record.context.input_ref.artifact_id, record.context.input_ref.sha256, schema,
            manifest["measurement"]["input_tokens"], manifest["measurement"]["counter_version"],
            expected, asdict(record.basis)]
        if canonical_bytes(actual) != canonical_bytes(required):
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        return record, preparation
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT") from error


def require_compaction_dispatch_position(tx: SqliteUnitOfWork, scheduler: RunScheduler,
                                        identity: GraphIdentity, *, node: str,
                                        expected: GraphPosition | None = None) -> GraphPosition:
    """Match the original reserved segment; actual saver ownership is checked separately."""
    if (identity.graph_version, identity.state_schema_version) != (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION):
        raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
    row = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                     (identity.run_id,)).fetchone()
    if (row is None or (row["status"], row["operation"], row["execution_epoch"], row["worker_id"]) !=
            ("reserved", "advance", identity.execution_epoch, scheduler.worker_id)):
        raise AdmissionDenied("COMPACTION_GRAPH_ORIGIN_REQUIRED")
    try:
        request = loads(row["request"])
        position = cast(GraphPosition, decode_graph_document(canonical_bytes(request["expected"]),
                                                             expected_type=GraphPosition))
        if (set(request) != {"expected"} or row["request_hash"] != request_digest({
                "identity": asdict(identity), "operation": "advance", "request": request})):
            raise StorageError("COMPACTION_GRAPH_ORIGIN_CORRUPT")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise StorageError("COMPACTION_GRAPH_ORIGIN_CORRUPT") from error
    if (position.identity != identity or position.kind != "boundary" or position.waits
            or not position.tasks or position.tasks[-1].node != node
            or expected is not None and position != expected):
        raise AdmissionDenied("COMPACTION_GRAPH_ORIGIN_REQUIRED")
    return position
