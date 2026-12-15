"""Original fallback preparation and reserved execution facts, without a send grant."""

from dataclasses import asdict
import sqlite3
from typing import Any

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.dispatch import require_dispatch_position
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_attempts import require_compaction_dispatch_position
from devflow.runtime.compaction_fallback_records import RegisteredCompactionFallback, load_original_fallback
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.logical_steps import LogicalModelSteps, ordinary_preparation_command
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest, PreparedModelStep
from devflow.agent.state.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, CompactionFallback, PreparedCompactionFallback,
)
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.scheduler import RunScheduler


CORRUPT = "COMPACTION_FALLBACK_PREPARATION_CORRUPT"


def fallback_for_step(tx: SqliteUnitOfWork, identity: GraphIdentity,
                      step: sqlite3.Row) -> RegisteredCompactionFallback | None:
    role = tx.execute("SELECT role,purpose_ref FROM agent_role_requests WHERE run_id=? AND id=?",
                      (identity.run_id, step["request_id"])).fetchone()
    if role is None:
        return None
    return load_original_fallback(tx, identity, ModelRoleRequest(step["request_id"], role["role"], role["purpose_ref"]))


def require_fallback_preparation(tx: SqliteUnitOfWork, scheduler: RunScheduler, identity: GraphIdentity,
                                 step: sqlite3.Row, *, current_owner: bool = True) -> PreparedCompactionFallback:
    """Require the unchanged original input, basis, logical receipt and decision."""
    if (identity.graph_version, identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
        raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
    try:
        record = fallback_for_step(tx, identity, step)
        if record is None:
            raise AdmissionDenied("COMPACTION_FALLBACK_REQUIRED")
        original = record.result.request.original_request
        if current_owner:
            preparation = LogicalModelSteps(scheduler).prior(tx, identity, original)
        else:
            limits = read_run_limits(tx, identity.run_id)
            config = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?",
                                (identity.run_id,)).fetchone()
            if config is None or limits.max_loops is None:
                raise StorageError(CORRUPT)
            document = ordinary_preparation_command(tx, identity, original, config["config_hash"])
            preparation = LogicalModelSteps.read_receipt(tx, identity, original,
                document=document, maximum=limits.max_loops)
        compaction = require_compaction_record(tx, identity, record.result.request.summary_request)
        prepared = PreparedModelStep(step["request_id"], step["id"], step["role"], step["input_artifact_id"], step["input_hash"])
        if (not isinstance(preparation, PreparedLogicalModel) or preparation.step != prepared
                or (step["run_id"], prepared.request_id, prepared.role, prepared.input_ref, prepared.input_sha256) != (
                    identity.run_id, original.request_id, original.role,
                    record.original_input_ref.artifact_id, record.original_input_ref.sha256)
                or step["basis"].encode() != encode_agent_document(compaction.original_basis)):
            raise StorageError(CORRUPT)
        return PreparedCompactionFallback(CompactionFallback(record.result, record.original_input_ref,
            record.decision_ref), preparation)
    except AdmissionDenied:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def require_fallback_origin(tx: SqliteUnitOfWork, scheduler: RunScheduler, identity: GraphIdentity,
                            step: sqlite3.Row, *, expected: GraphPosition | None = None) -> PreparedCompactionFallback:
    prepared = require_fallback_preparation(tx, scheduler, identity, step)
    try:
        position = require_dispatch_position(identity)
    except ValueError as error:
        raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_REQUIRED") from error
    if (len(position.tasks) != 2 or position.tasks[0].node != "fallback"
            or position.tasks[-1].node != "request_once"
            or position.tasks[-1].checkpoint_namespace != "fallback:" + position.tasks[0].task_id
            or expected is not None and position != expected):
        raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_REQUIRED")
    require_compaction_dispatch_position(tx, scheduler, identity, node="request_once", expected=position)
    return prepared


def fallback_dispatch_facts(tx: SqliteUnitOfWork, scheduler: RunScheduler, identity: GraphIdentity,
                            step: sqlite3.Row, attempt: sqlite3.Row, request: dict[str, Any]) -> bytes:
    scheduler.require_ready()
    scheduler._authorize_run(tx, identity.run_id)
    prepared = require_fallback_origin(tx, scheduler, identity, step)
    value = request["step"]
    if (request.get("contract_version") != "model-attempt.v1" or step["status"] != "requesting"
            or step["accepted_attempt_id"] is not None or step["current_attempt_id"] != attempt["id"]
            or step["version"] != value["expected_step_version"] + 1
            or (attempt["run_id"], attempt["model_step_id"], attempt["execution_epoch"], attempt["worker_id"],
                attempt["request_id"], attempt["attempt_no"], attempt["reserved_tokens"], attempt["reserved_seconds"]) != (
                identity.run_id, step["id"], identity.execution_epoch, scheduler.worker_id,
                request["request_id"], request["attempt_no"], step["input_bound"] + value["max_output_tokens"],
                value["timeout_seconds"])):
        raise AdmissionDenied("MODEL_DISPATCH_STEP_MISMATCH")
    segments = tx.execute("SELECT * FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                          (identity.run_id,)).fetchall()
    if len(segments) != 1 or segments[0]["status"] != "reserved" or segments[0]["finished_at"] is not None:
        raise AdmissionDenied("COMPACTION_FALLBACK_DISPATCH_REQUIRED")
    return canonical_bytes({"prepared": asdict(prepared), "step": dict(step),
                            "attempt": dict(attempt), "segment": dict(segments[0])})
