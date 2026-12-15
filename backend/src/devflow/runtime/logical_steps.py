"""Original logical-step receipts, committed with the model step in one UoW."""

from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.infrastructure.sqlite.repositories.events import append_accounting_update
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest, PreparedModelStep
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import (
    LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, ModelLoopLimit, PreparedLogicalModel,
)
from devflow.agent.state.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.compaction_fallback_records import load_original_fallback, require_summary_not_suppressed
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.compaction_versions import COMPACTION_GRAPHS, SUCCESSOR_GRAPHS
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.validation import canonical_bytes


_FORMAT = "devflow.logical-model-receipt.v1"
_CORRUPT = "LOGICAL_MODEL_RECEIPT_CORRUPT"


def successor_preparation_command(successor: CompactionSuccessor, limits_ref: str) -> dict[str, Any]:
    """Original immutable command bytes, without current owner or admission."""
    return {"identity": asdict(successor.compaction.identity), "request": asdict(successor.request),
            "limits_ref": limits_ref, "successor_receipt_ref": successor.receipt_ref,
            "successor_binding_sha256": successor.binding_sha256}


def ordinary_preparation_command(tx: SqliteUnitOfWork, identity: GraphIdentity,
                                 request: ModelRoleRequest, limits_ref: str) -> dict[str, Any]:
    """Original role and fallback command, independent of the current owner."""
    original = tx.execute("SELECT * FROM agent_role_requests WHERE id=? AND run_id=?",
                          (request.request_id, identity.run_id)).fetchone()
    if original is None or (original["role"], original["purpose_ref"], original["identity"]) != (
            request.role, request.purpose_ref, canonical_bytes(asdict(identity)).decode()):
        raise AdmissionDenied("AGENT_ROLE_REQUEST_MISMATCH")
    document = {"identity": asdict(identity), "request": asdict(request), "limits_ref": limits_ref,
                "role_request_sha256": sha256(canonical_bytes(dict(original))).hexdigest()}
    fallback = load_original_fallback(tx, identity, request)
    if fallback is not None:
        if (identity.graph_version, identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
            raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
        document["fallback_decision_ref"] = fallback.decision_ref
        document["fallback_binding_sha256"] = sha256(fallback.binding).hexdigest()
    return document


class LogicalModelSteps:
    def __init__(self, scheduler: RunScheduler) -> None:
        self.scheduler = scheduler

    def _request(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                 request: ModelRoleRequest) -> tuple[dict[str, Any], int]:
        encode_graph_document(identity)
        encode_agent_document(request)
        if (identity.graph_version, identity.state_schema_version) not in {
                (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                (ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION),
                *COMPACTION_GRAPHS}:
            raise AdmissionDenied("LOGICAL_MODEL_GRAPH_REQUIRED")
        self.scheduler.lease.require_held()
        run = tx.execute("SELECT r.graph_thread_id,r.execution_epoch,r.worker_id,c.graph_version,"
            "c.state_schema_version,c.config_hash FROM runs r JOIN run_configurations c ON c.run_id=r.id "
            "WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or tuple(run)[:5] != (identity.graph_thread_id, identity.execution_epoch,
                self.scheduler.worker_id, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("LOGICAL_MODEL_IDENTITY_CONFLICT")
        limits = read_run_limits(tx, identity.run_id)
        if limits.max_loops is None:
            raise AdmissionDenied("LOGICAL_MODEL_LIMITS_REQUIRED")
        if request.role == "compactor":
            if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS:
                raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
            record = require_compaction_record(tx, identity, request)
            return {"identity": asdict(identity), "request": asdict(request), "limits_ref": run["config_hash"],
                    "compaction_request_ref": record.request.decision_ref,
                    "compaction_binding_sha256": record.request.binding_sha256}, limits.max_loops
        if tx.execute("SELECT 1 FROM compaction_successors WHERE id=? AND run_id=?",
                      (request.request_id, identity.run_id)).fetchone() is not None:
            if (identity.graph_version, identity.state_schema_version) not in SUCCESSOR_GRAPHS:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_GRAPH_REQUIRED")
            successor = require_successor_record(tx, identity, request).successor
            return successor_preparation_command(successor, run["config_hash"]), limits.max_loops
        return ordinary_preparation_command(tx, identity, request, run["config_hash"]), limits.max_loops

    @staticmethod
    def _reference(document: dict[str, Any]) -> str:
        return "logical_" + request_digest(document)

    @staticmethod
    def _steps(tx: SqliteUnitOfWork, run_id: str) -> int:
        return int(tx.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0])

    @staticmethod
    def _step_fingerprint(row: sqlite3.Row) -> str:
        return request_digest({"request": loads(row["request"]), "basis": loads(row["basis"]),
            "role": row["role"], "schema": row["expected_output_schema"], "bound": row["input_bound"],
            "counter": row["counter_version"]})

    def prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
              request: ModelRoleRequest) -> PreparedLogicalModel | ModelLoopLimit | None:
        document, maximum = self._request(tx, identity, request)
        return self.read_receipt(tx, identity, request, document=document, maximum=maximum)

    @staticmethod
    def read_receipt(tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest, *,
                     document: dict[str, Any], maximum: int) -> PreparedLogicalModel | ModelLoopLimit | None:
        """Read immutable preparation facts after the caller verifies command provenance.

        This performs no owner, source-freshness or admission check. Historical
        consumers may use it after sending; execution still uses prior().
        """
        try:
            receipt = tx.find_receipt("logical_step:" + identity.run_id, request.request_id, document)
            row = tx.execute("SELECT rowid AS original_rowid,* FROM model_steps WHERE run_id=? AND request_id=?",
                             (identity.run_id, request.request_id)).fetchone()
            if receipt is None:
                if row is not None:
                    raise StorageError(_CORRUPT)
                return None
            body = receipt.response_body
            if type(body) is not dict or set(body) != {"format", "preparation", "step_request_hash"} or body["format"] != _FORMAT:
                raise StorageError(_CORRUPT)
            result = preparation(body["preparation"])
            if canonical_bytes(asdict(result)) != canonical_bytes(body["preparation"]):
                raise StorageError(_CORRUPT)
            if (result.identity != identity or result.request != request or result.max_loops != maximum
                    or result.limits_ref != document["limits_ref"]
                    or result.decision_ref != LogicalModelSteps._reference(document)):
                raise StorageError(_CORRUPT)
            count = LogicalModelSteps._steps(tx, identity.run_id)
            if isinstance(result, PreparedLogicalModel):
                if row is None:
                    raise StorageError(_CORRUPT)
                ordinal = tx.execute("SELECT count(*) FROM model_steps WHERE run_id=? AND rowid<=?",
                                      (identity.run_id, row["original_rowid"])).fetchone()[0]
                expected = PreparedModelStep(row["request_id"], row["id"], row["role"], row["input_artifact_id"], row["input_hash"])
                if (receipt.response_status != 201 or result.step != expected or result.ordinal != ordinal
                        or not ordinal <= count <= maximum or LogicalModelSteps._step_fingerprint(row) != row["request_hash"]
                        or body["step_request_hash"] != row["request_hash"]):
                    raise StorageError(_CORRUPT)
            elif (receipt.response_status != 200 or row is not None or body["step_request_hash"] is not None
                    or count != maximum):
                raise StorageError(_CORRUPT)
            return result
        except IdempotencyConflict as error:
            raise StorageError(_CORRUPT) from error
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise StorageError(_CORRUPT) from error

    def limit(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
              request: ModelRoleRequest) -> ModelLoopLimit | None:
        """Stage a limit receipt. The caller checks full role authority before commit."""
        document, maximum = self._request(tx, identity, request)
        if request.role == "compactor":
            require_summary_not_suppressed(tx, require_compaction_record(tx, identity, request).selection)
        count = self._steps(tx, identity.run_id)
        if count > maximum:
            raise StorageError(_CORRUPT)
        if count < maximum:
            return None
        result = ModelLoopLimit(identity, request, self._reference(document), document["limits_ref"], count, maximum)
        tx.store_receipt("logical_step:" + identity.run_id, request.request_id, document, 200,
            {"format": _FORMAT, "preparation": asdict(result), "step_request_hash": None}, utc_timestamp(self.scheduler.clock()))
        return result

    def prepared(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
                 step: PreparedModelStep) -> PreparedLogicalModel:
        """Called only after inserting and validating the original step, before commit."""
        document, maximum = self._request(tx, identity, request)
        if request.role == "compactor":
            require_summary_not_suppressed(tx, require_compaction_record(tx, identity, request).selection)
        row = tx.execute("SELECT * FROM model_steps WHERE run_id=? AND request_id=? AND id=?",
                          (identity.run_id, request.request_id, step.model_step_id)).fetchone()
        count = self._steps(tx, identity.run_id)
        if row is None or not 1 <= count <= maximum:
            raise StorageError(_CORRUPT)
        expected = PreparedModelStep(row["request_id"], row["id"], row["role"], row["input_artifact_id"], row["input_hash"])
        if step != expected or self._step_fingerprint(row) != row["request_hash"]:
            raise StorageError(_CORRUPT)
        result = PreparedLogicalModel(identity, request, step, self._reference(document), document["limits_ref"], count, maximum)
        tx.store_receipt("logical_step:" + identity.run_id, request.request_id, document, 201,
            {"format": _FORMAT, "preparation": asdict(result), "step_request_hash": row["request_hash"]},
            utc_timestamp(self.scheduler.clock()))
        append_accounting_update(tx, identity.run_id, utc_timestamp(self.scheduler.clock()))
        return result
