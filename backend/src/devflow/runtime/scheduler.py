"""Transactional scheduling and one durable reservation per bounded graph segment."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import TYPE_CHECKING, Any, Literal, cast

from contracts.validation import loads, validate
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork, request_digest
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.runtime.owners import BackendOwner
from devflow.runtime.run_authorization import require_run_authorization
from devflow.runtime.run_limits import read_run_limits
from devflow.runtime.graph_retirement import UNRETIRED_GRAPH_SEGMENTS
from devflow.application.runs.admission import (
    AdmissionDenied, AdmissionRequest, PauseStatus, RunAdmission, RunStatus,
    WorkspaceClaim, check_admission,
)
from devflow.application.runs.control import ControlReceipt, PauseCommand
from devflow.agent.state.ports import DrainEvidence, GraphIdentity, GraphPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError

if TYPE_CHECKING:
    from devflow.runtime.activity import RunActivityService
    from devflow.application.workspace_protection.service import WorkspaceProtectionService


Operation = Literal["start", "advance", "resume", "apply_inputs"]


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Clock must return a timezone-aware value")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _event(tx: SqliteUnitOfWork, run_id: str, kind: str, payload: dict[str, Any], now: str) -> None:
    row = tx.execute("SELECT version, last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise StorageError("Unknown Run")
    tx.append_events({"transaction_id": tx.transaction_id, "run_id": run_id,
                      "expected_run_version": row["version"], "events": [{
                          "schema_version": 2, "type": kind, "run_id": run_id,
                          "seq": row["last_event_seq"] + 1, "run_version": row["version"],
                          "occurred_at": now, "payload": payload}]})


@dataclass(frozen=True)
class SegmentReservation:
    segment_id: str
    identity: GraphIdentity
    operation: Operation
    request_hash: str
    worker_id: str


class RunScheduler:
    """Owns business facts only; external graph operations happen after commit.

    Uncertain reservations retain their slot and claim. Lease expiry never
    transfers ownership; an A6 recovery use case must prove retirement first.
    """

    def __init__(self, database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                 *, worker_id: str, capacity: int = 1, clock: Callable[[], datetime] = _utc,
                 owner: BackendOwner | None = None) -> None:
        validate("common.schema.json", worker_id, "Id", version=2)
        if type(capacity) is not int or not 1 <= capacity <= 64:
            raise ValueError("Graph capacity must be between 1 and 64")
        self.database, self.health, self.lease = database, health, lease
        self.worker_id, self.capacity, self.clock = worker_id, capacity, clock
        if owner is not None and (owner.database is not database or owner.lease is not lease or owner.worker_id != worker_id):
            raise ValueError("Backend owner must match the actual scheduler stores and worker")
        self.owner = owner
        self.activity: RunActivityService | None = None
        self.protection: WorkspaceProtectionService | None = None

    def _activity_for(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> RunActivityService | None:
        configured = tx.execute("SELECT 1 FROM active_time_runs WHERE run_id=?", (identity.run_id,)).fetchone()
        if configured is None:
            return None
        if self.activity is None:
            raise AdmissionDenied("ACTIVE_TIME_OWNER_REQUIRED")
        self.activity.ledger.managed(tx, identity)
        return self.activity

    def _ready(self) -> None:
        self.lease.require_held()
        health = self.health.snapshot()
        if health.status != "healthy" or health.maintenance_reasons:
            raise AdmissionDenied("BACKEND_NOT_READY")

    def require_ready(self) -> None:
        """Validate the scheduler's storage lease and health for adapters."""
        self._ready()

    def schedule(self, run_id: str) -> GraphIdentity:
        """Acquire the Workspace claim once. A duplicate never increments epoch."""
        with self.health.lifecycle.operation():
            identity = self._schedule(run_id)
            return identity

    def _authorize_run(self, tx: SqliteUnitOfWork, run_id: str, *, require_native: bool = False) -> None:
        try:
            require_run_authorization(tx, run_id, owner=self.owner, require_native=require_native)
        except (StorageError, sqlite3.DatabaseError):
            self.health.storage_fault("RUN_AUTHORIZATION_STORAGE_UNAVAILABLE")
            raise

    def _schedule(self, run_id: str) -> GraphIdentity:
        validate("common.schema.json", run_id, "Id", version=2)
        with self.database.transaction() as tx:
            self._ready()
            now = self.clock()
            row = tx.execute(
                "SELECT r.*, c.graph_version, c.state_schema_version, c.deadline_at FROM runs r "
                "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,),
            ).fetchone()
            if row is None:
                raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
            self._authorize_run(tx, run_id)
            if row["status"] != "queued" or row["pause_status"] != "active":
                raise AdmissionDenied("RUN_NOT_QUEUED")
            if row["cancel_requested_at"] is not None or row["stop_reason"] is not None:
                raise AdmissionDenied("RUN_STOPPING")
            read_run_limits(tx, run_id).require_time(now)
            if tx.execute("SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
                          "SELECT 1 FROM protection_maintenance WHERE workspace_id=?",
                          (row["workspace_id"], row["workspace_id"])).fetchone():
                raise AdmissionDenied("WORKSPACE_BUSY")
            tx.execute("INSERT INTO workspace_claims VALUES (?, ?, ?)", (row["workspace_id"], run_id, _stamp(now)))
            tx.execute("UPDATE runs SET status='running', version=version+1, execution_epoch=execution_epoch+1, "
                       "worker_id=?, lease_expires_at=?, started_at=? WHERE id=? AND status='queued'",
                       (self.worker_id, _stamp(now + timedelta(seconds=30)), _stamp(now), run_id))
            _event(tx, run_id, "run.status_changed", {"from": "queued", "to": "running"}, _stamp(now))
            identity = GraphIdentity(run_id, row["graph_thread_id"], row["execution_epoch"] + 1,
                                     row["graph_version"], row["state_schema_version"])
            if self.owner is not None:
                self.owner.bind_run(tx, identity, now=_stamp(now))
            self._ready()
            tx.commit()
        if self.protection is not None:
            self.protection.baseline(run_id)
        return identity
    def _admit(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, finishing_preparation: bool = False) -> None:
        self._authorize_run(tx, identity.run_id)
        if self.owner is not None:
            self.owner.require_current(tx)
        row = tx.execute(
            "SELECT r.*, c.graph_version, c.state_schema_version, c.deadline_at FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,),
        ).fetchone()
        if row is None or (row["graph_thread_id"], row["graph_version"], row["state_schema_version"]) != (
            identity.graph_thread_id, identity.graph_version, identity.state_schema_version,
        ):
            raise AdmissionDenied("GRAPH_IDENTITY_CONFLICT")
        run = RunAdmission(identity.run_id, row["workspace_id"], cast(RunStatus, row["status"]),
                           cast(PauseStatus, row["pause_status"]), row["execution_epoch"],
                           row["received_input_seq"], row["applied_input_seq"], row["context_revision"],
                           row["cancel_requested_at"], row["graph_thread_id"], row["graph_version"],
                           row["state_schema_version"], row["blocking_approval_id"], row["blocking_question_id"],
                           row["stop_reason"], read_run_limits(tx, identity.run_id).deadline)
        claim = tx.execute("SELECT * FROM workspace_claims WHERE workspace_id=? AND run_id=?",
                           (row["workspace_id"], identity.run_id)).fetchone()
        bound = None if claim is None else WorkspaceClaim(row["workspace_id"], identity.run_id,
                                                         row["execution_epoch"], row["worker_id"])
        # An already admitted preparation may persist its result before the
        # original graph reaches its pause boundary. This never admits a send.
        if finishing_preparation and run.pause_status == "requested":
            run = replace(run, pause_status="active")
        check_admission(run, bound, self.health.snapshot().admission,
                        AdmissionRequest(identity.run_id, identity.execution_epoch, self.worker_id,
                                         "graph_control", row["applied_input_seq"], row["context_revision"]),
                        now=self.clock())
        activity = self._activity_for(tx, identity)
        if activity is not None:
            activity.ledger.require_available(tx, identity)

    def reserve(self, identity: GraphIdentity, *, segment_id: str, operation: Operation,
                request: dict[str, Any],
                reservation_check: Callable[[SqliteUnitOfWork], None] | None = None) -> SegmentReservation:
        validate("common.schema.json", segment_id, "Id", version=2)
        if operation not in ("start", "advance", "resume", "apply_inputs") or (
                operation in ("resume", "apply_inputs") and reservation_check is None):
            raise AdmissionDenied("WAIT_OR_INPUT_LEDGER_REQUIRED")
        document = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(document.encode("utf-8")) > 1048576:
            raise ValueError("Graph request exceeds byte limit")
        digest = request_digest({"operation": operation, "identity": asdict(identity), "request": request})
        with self.database.transaction() as tx:
            self._ready()
            existing = tx.execute("SELECT request_hash FROM graph_segments WHERE id=?", (segment_id,)).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise IdempotencyConflict("Graph segment is already bound to another request")
                raise AdmissionDenied("GRAPH_SEGMENT_ALREADY_RESERVED")
            self._admit(tx, identity)
            if tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                          (identity.run_id,)).fetchone():
                raise AdmissionDenied("GRAPH_SEGMENT_UNSETTLED")
            if tx.execute("SELECT count(*) FROM (" + UNRETIRED_GRAPH_SEGMENTS + ")").fetchone()[0] >= self.capacity:
                raise AdmissionDenied("EXECUTION_CAPACITY")
            if operation == "start" and tx.execute("SELECT 1 FROM graph_segments WHERE run_id=?", (identity.run_id,)).fetchone():
                raise AdmissionDenied("GRAPH_ALREADY_STARTED")
            if operation in ("advance", "resume", "apply_inputs"):
                previous = tx.execute("SELECT position FROM graph_segments WHERE run_id=? AND status='settled' "
                                      "ORDER BY rowid DESC LIMIT 1", (identity.run_id,)).fetchone()
                if previous is None or loads(previous["position"]) != request.get("expected"):
                    raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
            limits = read_run_limits(tx, identity.run_id)
            used = tx.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (identity.run_id,)).fetchone()[0]
            if limits.budget is not None and used >= limits.budget.max_graph_steps:
                raise AdmissionDenied("GRAPH_BUDGET_EXHAUSTED")
            if reservation_check is not None:
                reservation_check(tx)
            activity = self._activity_for(tx, identity)
            if activity is not None:
                activity.before_reservation(tx, identity)
            tx.execute("INSERT INTO graph_segments (id,run_id,execution_epoch,worker_id,operation,request_hash,request,"
                       "status,reserved_at) VALUES (?,?,?,?,?,?,?,'reserved',?)",
                       (segment_id, identity.run_id, identity.execution_epoch, self.worker_id, operation,
                        digest, document, _stamp(self.clock())))
            self._ready()
            tx.commit()
        return SegmentReservation(segment_id, identity, operation, digest, self.worker_id)

    def settle(self, reservation: SegmentReservation, position: GraphPosition, drain: DrainEvidence) -> None:
        """The coordinator supplies actual inspected position and explicit drain."""
        position_json = encode_graph_document(position).decode("utf-8")
        drain_json = encode_graph_document(drain).decode("utf-8")
        if (position.identity != reservation.identity or drain.identity != reservation.identity
                or not drain.driver_stopped or not drain.writers_stopped or drain.pending_writes != 0
                or drain.write_failures != 0 or drain.checkpoint_id != position.checkpoint_id):
            raise AdmissionDenied("GRAPH_DRAIN_UNVERIFIED")
        with self.database.transaction() as tx:
            self.lease.require_held()
            row = tx.execute("SELECT * FROM graph_segments WHERE id=?", (reservation.segment_id,)).fetchone()
            if reservation.worker_id != self.worker_id or row is None or (
                row["run_id"], row["execution_epoch"], row["worker_id"], row["request_hash"], row["operation"],
            ) != (
                reservation.identity.run_id, reservation.identity.execution_epoch, reservation.worker_id,
                reservation.request_hash, reservation.operation,
            ):
                raise AdmissionDenied("GRAPH_SEGMENT_MISMATCH")
            current = tx.execute("SELECT execution_epoch, worker_id FROM runs WHERE id=?", (row["run_id"],)).fetchone()
            if current is None or (current["execution_epoch"], current["worker_id"]) != (row["execution_epoch"], row["worker_id"]):
                raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
            if row["status"] == "settled":
                if row["position"] == position_json and row["drain"] == drain_json:
                    return
                raise IdempotencyConflict("Graph segment already has different settled evidence")
            tx.execute("UPDATE graph_segments SET status='settled',position=?,drain=?,finished_at=? WHERE id=?",
                       (position_json, drain_json, _stamp(self.clock()), reservation.segment_id))
            activity = self._activity_for(tx, reservation.identity)
            if activity is not None:
                activity.checkpoint_in(tx, reservation.identity)
            tx.commit()

    def mark_unknown(self, reservation: SegmentReservation, *, error_code: str) -> None:
        validate("common.schema.json", error_code, "ErrorCode", version=2)
        with self.database.transaction() as tx:
            self.lease.require_held()
            if reservation.worker_id != self.worker_id:
                raise AdmissionDenied("GRAPH_SEGMENT_MISMATCH")
            changed = tx.execute("UPDATE graph_segments SET status='unknown',error_code=?,finished_at=? "
                                 "WHERE id=? AND run_id=? AND execution_epoch=? AND worker_id=? AND request_hash=? "
                                 "AND status='reserved'",
                                 (error_code, _stamp(self.clock()), reservation.segment_id, reservation.identity.run_id,
                                  reservation.identity.execution_epoch, reservation.worker_id, reservation.request_hash))
            if changed.rowcount != 1:
                raise AdmissionDenied("GRAPH_SEGMENT_MISMATCH")
            row = tx.execute("SELECT status,execution_epoch,worker_id FROM runs WHERE id=?", (reservation.identity.run_id,)).fetchone()
            if row is None or (row["execution_epoch"], row["worker_id"]) != (
                reservation.identity.execution_epoch, reservation.worker_id,
            ):
                raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
            if row["status"] in ("running", "waiting_approval", "waiting_input", "cancelling"):
                tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (reservation.identity.run_id,))
                _event(tx, reservation.identity.run_id, "run.status_changed",
                       {"from": row["status"], "to": "recovering"}, _stamp(self.clock()))
            tx.commit()

    def completed(self, identity: GraphIdentity, *, segment_id: str, operation: Operation,
                  request: dict[str, Any]) -> GraphPosition | None:
        digest = request_digest({"operation": operation, "identity": asdict(identity), "request": request})
        with self.database.snapshot() as connection:
            row = connection.execute("SELECT * FROM graph_segments WHERE id=?", (segment_id,)).fetchone()
            if row is None:
                return None
            if row["request_hash"] != digest:
                raise IdempotencyConflict("Graph segment is already bound to another request")
            if row["status"] != "settled":
                raise AdmissionDenied("GRAPH_SEGMENT_UNSETTLED")
            return cast(GraphPosition, decode_graph_document(row["position"].encode("utf-8"),
                                                            expected_type=GraphPosition, expected_identity=identity))

    def set_pause(self, command: PauseCommand) -> ControlReceipt:
        with self.health.lifecycle.operation():
            return self._set_pause(command)

    def _set_pause(self, command: PauseCommand) -> ControlReceipt:
        with self.database.transaction() as tx:
            receipt = self._set_pause_in(tx, command)
            tx.commit()
            return receipt

    def _set_pause_in(self, tx: SqliteUnitOfWork, command: PauseCommand) -> ControlReceipt:
        validate("common.schema.json", command.run_id, "Id", version=2)
        validate("api.schema.json", {"expected_pause_generation": command.expected_pause_generation}, "PauseRequest", version=2)
        if command.action not in ("pause", "continue"):
            raise ValueError("Unsupported pause action")
        request = asdict(command)
        scope = f"pause:{command.run_id}"
        previous = tx.find_receipt(scope, command.idempotency_key, request)
        if previous is not None:
            return ControlReceipt(**previous.response_body)
        row = tx.execute("SELECT * FROM runs WHERE id=?", (command.run_id,)).fetchone()
        if row is None or row["status"] in ("succeeded", "failed", "cancelled"):
            raise AdmissionDenied("RUN_TERMINAL_OR_MISSING")
        if row["status"] == "cancelling" or row["cancel_requested_at"] is not None or row["stop_reason"] is not None:
            raise AdmissionDenied("RUN_STOPPING")
        if row["pause_generation"] != command.expected_pause_generation:
            raise AdmissionDenied("PAUSE_GENERATION_CONFLICT")
        changed = (row["pause_status"] == "active") == (command.action == "pause")
        now = _stamp(self.clock())
        generation = row["pause_generation"] + int(changed)
        status = row["pause_status"]
        if changed:
            status = "active" if command.action == "continue" else "requested"
            if command.action == "pause" and row["status"] == "queued":
                if tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (command.run_id,)).fetchone():
                    raise StorageError("Queued Run unexpectedly holds a claim")
                status = "paused"
            tx.execute("UPDATE runs SET pause_status=?,pause_generation=?,version=version+1,"
                       "pause_requested_at=?,paused_at=? WHERE id=?",
                       (status, generation, now if command.action == "pause" else None,
                        now if status == "paused" else None, command.run_id))
            kind = {"active": "run.continued", "requested": "run.pause_requested", "paused": "run.paused"}[status]
            payload: dict[str, Any] = {"pause_generation": generation, "pause_status": status}
            if status == "paused":
                payload["paused_at"] = now
            _event(tx, command.run_id, kind, payload, now)
        receipt = ControlReceipt(command.idempotency_key, command.run_id, row["version"] + int(changed),
                                 generation, cast(PauseStatus, status), changed)
        tx.store_receipt(scope, command.idempotency_key, request, 200, asdict(receipt), now)
        return receipt
