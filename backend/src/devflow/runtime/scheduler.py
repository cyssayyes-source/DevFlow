"""Transactional scheduling and one durable reservation per bounded graph segment."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
import sqlite3
from typing import TYPE_CHECKING, Any, cast

from devflow.application.common.time import utc_timestamp
from devflow.application.runs.schedule import schedule as schedule_run
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.infrastructure.sqlite.repositories.runs import SqliteSchedulingLedger
from contracts.validation import validate
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.runtime.owners import BackendOwner
from devflow.runtime.run_authorization import require_run_authorization
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs import segments
from devflow.application.runs.segments import (
    Operation as Operation, SegmentReservation as SegmentReservation,
)
from devflow.infrastructure.sqlite.repositories.graph_segments import SqliteSegmentLedger, read_segment
from devflow.application.runs.admission import PauseStatus, admit_graph
from devflow.application.runs.control import ControlReceipt, PauseCommand
from devflow.application.runs.graph import DrainEvidence, GraphIdentity, GraphPosition
from devflow.application.common.errors import AdmissionDenied, StorageError

if TYPE_CHECKING:
    from devflow.runtime.activity import RunActivityService
    from devflow.application.workspace_protection.service import WorkspaceProtectionService


# Compatibility for legacy scheduler imports.
_event = append_run_event
_stamp = utc_timestamp


def _utc() -> datetime:
    return datetime.now(timezone.utc)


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

    def activity_for(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> RunActivityService | None:
        """Verify active-time ownership when the Run has a configured clock."""
        if not SqliteSchedulingLedger(tx).tracks_activity(identity.run_id):
            return None
        if self.activity is None:
            raise AdmissionDenied("ACTIVE_TIME_OWNER_REQUIRED")
        self.activity.ledger.managed(tx, identity)
        return self.activity

    def require_ready(self) -> None:
        """Require the original lease and healthy storage before admitting work."""
        self.lease.require_held()
        health = self.health.snapshot()
        if health.status != "healthy" or health.maintenance_reasons:
            raise AdmissionDenied("BACKEND_NOT_READY")

    def schedule(self, run_id: str) -> GraphIdentity:
        """Acquire the Workspace claim once. A duplicate never increments epoch."""
        with self.health.lifecycle.operation():
            identity = self._schedule(run_id)
            return identity

    def authorize_run(self, tx: SqliteUnitOfWork, run_id: str, *, require_native: bool = False) -> None:
        """Check the original native grant in the current transaction."""
        try:
            require_run_authorization(tx, run_id, owner=self.owner, require_native=require_native)
        except (StorageError, sqlite3.DatabaseError):
            self.health.storage_fault("RUN_AUTHORIZATION_STORAGE_UNAVAILABLE")
            raise

    def _schedule(self, run_id: str) -> GraphIdentity:
        validate("common.schema.json", run_id, "Id", version=2)
        with self.database.transaction() as tx:
            self.require_ready()
            now = self.clock()
            facts = schedule_run(
                SqliteSchedulingLedger(tx), run_id, self.worker_id, now,
                authorize=lambda: self.authorize_run(tx, run_id),
                require_time=lambda: read_run_limits(tx, run_id).require_time(now),
                stamp=utc_timestamp,
            )
            append_run_event(tx, run_id, "run.status_changed", {"from": "queued", "to": "running"}, utc_timestamp(now))
            identity = GraphIdentity(run_id, facts.graph_thread_id, facts.execution_epoch + 1,
                                     facts.graph_version, facts.state_schema_version)
            if self.owner is not None:
                self.owner.bind_run(tx, identity, now=utc_timestamp(now))
            self.require_ready()
            tx.commit()
        if self.protection is not None:
            self.protection.baseline(run_id)
        return identity

    def admit(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, finishing_preparation: bool = False) -> None:
        self.authorize_run(tx, identity.run_id)
        if self.owner is not None:
            self.owner.require_current(tx)
        admit_graph(
            SqliteSchedulingLedger(tx), identity, self.worker_id,
            health=lambda: self.health.snapshot().admission, clock=self.clock,
            finishing_preparation=finishing_preparation,
        )
        activity = self.activity_for(tx, identity)
        if activity is not None:
            activity.ledger.require_available(tx, identity)

    def reserve(self, identity: GraphIdentity, *, segment_id: str, operation: Operation,
                request: dict[str, Any],
                reservation_check: Callable[[SqliteUnitOfWork], None] | None = None) -> SegmentReservation:
        reservation, document = segments.prepare_reservation(
            identity, segment_id, operation, request, self.worker_id, has_check=reservation_check is not None,
        )
        with self.database.transaction() as tx:
            self.require_ready()

            def before_insert() -> None:
                if reservation_check is not None:
                    reservation_check(tx)
                activity = self.activity_for(tx, identity)
                if activity is not None:
                    activity.before_reservation(tx, identity)

            segments.reserve_segment(
                SqliteSegmentLedger(tx), reservation, document, capacity=self.capacity,
                admit=lambda: self.admit(tx, identity), before_insert=before_insert,
                timestamp=lambda: utc_timestamp(self.clock()),
            )
            self.require_ready()
            tx.commit()
        return reservation

    def settle(self, reservation: SegmentReservation, position: GraphPosition, drain: DrainEvidence) -> None:
        """The coordinator supplies actual inspected position and explicit drain."""
        position_json = encode_graph_document(position).decode("utf-8")
        drain_json = encode_graph_document(drain).decode("utf-8")
        segments.verify_drain(reservation, position, drain)
        with self.database.transaction() as tx:
            self.lease.require_held()
            if not segments.settle_segment(
                SqliteSegmentLedger(tx), reservation, self.worker_id, position_json, drain_json,
                timestamp=lambda: utc_timestamp(self.clock()),
            ):
                return
            activity = self.activity_for(tx, reservation.identity)
            if activity is not None:
                activity.checkpoint_in(tx, reservation.identity)
            tx.commit()

    def mark_unknown(self, reservation: SegmentReservation, *, error_code: str) -> None:
        validate("common.schema.json", error_code, "ErrorCode", version=2)
        with self.database.transaction() as tx:
            self.lease.require_held()
            segments.mark_unknown(
                SqliteSegmentLedger(tx), reservation, self.worker_id, error_code,
                timestamp=lambda: utc_timestamp(self.clock()),
            )
            tx.commit()

    def completed(self, identity: GraphIdentity, *, segment_id: str, operation: Operation,
                  request: dict[str, Any]) -> GraphPosition | None:
        digest = segments.segment_digest(identity, operation, request)
        with self.database.snapshot() as connection:
            position = segments.completed_position(read_segment(connection, segment_id), digest)
        if position is None:
            return None
        return cast(GraphPosition, decode_graph_document(
            position.encode("utf-8"), expected_type=GraphPosition, expected_identity=identity,
        ))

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
        now = utc_timestamp(self.clock())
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
            append_run_event(tx, command.run_id, kind, payload, now)
        receipt = ControlReceipt(command.idempotency_key, command.run_id, row["version"] + int(changed),
                                 generation, cast(PauseStatus, status), changed)
        tx.store_receipt(scope, command.idempotency_key, request, 200, asdict(receipt), now)
        return receipt
