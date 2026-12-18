"""Original compactor preparation and dispatch facts, without send authority."""

from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.documents.agent import decode_agent_document
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.documents_v2 import decode_context_document
from devflow.application.context.compaction_dispatch import require_compaction_origin
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import compaction
from devflow.infrastructure.sqlite.repositories.graph_segments import latest_segment_evidence
from devflow.runtime.compaction_records import CompactionRecord, require_compaction_record
from devflow.runtime.compaction_versions import COMPACTION_GRAPHS
from devflow.runtime.logical_steps import LogicalModelSteps
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.application.common.errors import StorageError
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
        row = compaction.model_request(tx, identity.run_id, step["request_id"])
        if row is None:
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        request = cast(ModelRoleRequest, decode_agent_document(row["request"].encode(), expected_type=ModelRoleRequest))
        record = require_compaction_record(tx, identity, request)
        preparation = LogicalModelSteps(scheduler).prior(tx, identity, request)
        assembly = compaction.context_assembly(tx, identity.run_id, request.request_id)
        if assembly is None or not isinstance(preparation, PreparedLogicalModel):
            raise StorageError("COMPACTION_MODEL_PREPARATION_CORRUPT")
        manifest = decode_context_document("ContextManifest", assembly["manifest"].encode())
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
    if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS:
        raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
    return require_compaction_origin(
        latest_segment_evidence(tx, identity.run_id), identity, scheduler.worker_id, node=node, expected=expected,
    )
