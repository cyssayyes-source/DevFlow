"""Desktop lifecycle facts from actual stores and the process owner."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from threading import RLock
from uuid import uuid4

from devflow.api.desktop import ActiveRun, DrainFacts, ShutdownEvidence, StartupEvidence
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.runtime.graph_retirement import UNRETIRED_GRAPH_SEGMENTS
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.scheduler import _event, _stamp


_ACTIVE = "status NOT IN ('succeeded','failed','cancelled')"


class DesktopLifecycle:
    """Composition-owned lifecycle, with no authority derived from client facts.

    Only never-dispatched queued Runs can terminate here. Started Runs retain
    their claims until the execution-specific recovery use cases prove safety.
    """

    def __init__(self, database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                 stop_local: Callable[[], Awaitable[DrainFacts]], *, instance_id: str) -> None:
        self.database, self.health, self.lease = database, health, lease
        self._stop_local = stop_local
        self._instance_id = instance_id
        self._loop = asyncio.get_running_loop()
        self._lock = RLock()
        self._initialized = False
        self._shutdown_id: str | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._drain = DrainFacts(False, False, False, False, False, False, False)
        self._evidence: tuple[str, ...] = ()

    def reconcile(self) -> None:
        with self.health.lifecycle.operation():
            self._reconcile()

    def _reconcile(self) -> None:
        revision = self.health.begin_reconcile()
        now = _stamp(datetime.now(timezone.utc))
        with self.database.transaction() as tx:
            self.lease.require_held()
            if tx.execute("PRAGMA quick_check").fetchall()[0][0] != "ok" or tx.execute("PRAGMA foreign_key_check").fetchall():
                raise StorageError("Business database integrity check failed")
            rows = tx.execute(f"SELECT * FROM runs WHERE {_ACTIVE}").fetchall()
            for row in rows:
                claim = tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (row["id"],)).fetchone()
                if row["status"] == "queued" and claim is None and row["execution_epoch"] == 0:
                    continue
                if row["status"] == "queued":
                    raise StorageError("Queued Run has inconsistent execution ownership")
                if row["status"] != "recovery_required":
                    if row["status"] != "recovering":
                        tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (row["id"],))
                        _event(tx, row["id"], "run.status_changed", {"from": row["status"], "to": "recovering"}, now)
                    tx.execute("UPDATE runs SET status='recovery_required',version=version+1,recovery_reason=? WHERE id=?",
                               ("RESTART_REQUIRES_EXECUTION_RECONCILIATION", row["id"]))
                    _event(tx, row["id"], "run.status_changed", {"from": "recovering", "to": "recovery_required"}, now)
            tx.execute("INSERT INTO backend_lifecycle_evidence VALUES (?,?,NULL,'startup',?,?)",
                       ("startup_" + uuid4().hex, self._instance_id,
                        json.dumps({"health_revision": revision, "examined_runs": [row["id"] for row in rows]}), now))
            tx.commit()
        with self._lock:
            if not self.health.finish_reconcile(revision):
                raise StorageError("Startup health changed during reconciliation")
            self._initialized = True

    def startup_evidence(self) -> StartupEvidence:
        self.lease.require_held()
        with self._lock:
            return StartupEvidence(self.health.snapshot().revision, True,
                                   self._initialized, self._initialized, self._initialized)

    def request_shutdown(self, request_id: str) -> None:
        with self.health.lifecycle.operation():
            self._request_shutdown(request_id)

    def _request_shutdown(self, request_id: str) -> None:
        with self._lock:
            if self._shutdown_id is not None:
                if self._shutdown_id != request_id:
                    raise StorageError("Shutdown request identity changed")
            self._shutdown_id = request_id
        self.health.hold("desktop_shutdown")
        self.health.lifecycle.schedule(self._loop, self._start_shutdown)

    def _start_shutdown(self) -> None:
        with self._lock:
            if self._evidence and all(asdict(self._drain).values()):
                return
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = self.health.lifecycle.spawn(self._shutdown)

    def _cancel_intents(self) -> None:
        now = _stamp(datetime.now(timezone.utc))
        messages = MessageRepository(self.database)
        with self.database.transaction() as tx:
            self.lease.require_held()
            for row in tx.execute(f"SELECT * FROM runs WHERE {_ACTIVE}").fetchall():
                never_started = row["status"] == "queued" and row["execution_epoch"] == 0
                if never_started:
                    for table in ("workspace_claims", "graph_segments", "model_steps", "tool_calls"):
                        if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (row["id"],)).fetchone():
                            never_started = False
                            break
                target = "cancelled" if never_started else "cancelling"
                if row["status"] == target and row["cancel_requested_at"] is not None:
                    continue
                tx.execute("UPDATE runs SET status=?,cancel_requested_at=coalesce(cancel_requested_at,?),"
                           "finished_at=?,version=version+1 WHERE id=?",
                           (target, now, now if never_started else None, row["id"]))
                if row["status"] != target:
                    _event(tx, row["id"], "run.status_changed", {"from": row["status"], "to": target}, now)
                if never_started:
                    inputs = tx.execute("SELECT id,input_seq FROM run_input_entries WHERE run_id=? AND status='received' ORDER BY input_seq",
                                        (row["id"],)).fetchall()
                    for entry in inputs:
                        reason = "RUN_CANCELLED_BEFORE_START"
                        tx.execute("UPDATE run_input_entries SET status='not_applied',not_applied_reason=? WHERE id=?",
                                   (reason, entry["id"]))
                        _event(tx, row["id"], "input.not_applied", {"input_id": entry["id"],
                               "input_seq": entry["input_seq"], "status": "not_applied", "reason": reason}, now)
                    content = "Cancelled before execution started."
                    message_id = "message_" + uuid4().hex
                    messages.create(tx, {
                        "id": message_id, "session_id": row["session_id"], "run_id": row["id"],
                        "role": "assistant", "status": "final", "version": 1, "content": content,
                        "content_offset": len(content), "content_hash": hashlib.sha256(content.encode()).hexdigest(),
                        "created_at": now, "source_model_step_id": None, "source_attempt_id": None,
                        "source_input_entry_id": None, "based_input_seq": row["applied_input_seq"],
                        "context_revision": row["context_revision"], "usage_class": "run_result", "superseded_reason": None,
                    })
                    tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, row["id"]))
                    _event(tx, row["id"], "run.finished", {"status": "cancelled", "validation_status": "not_run",
                           "finished_at": now, "result_message_id": message_id}, now)
            tx.commit()

    async def _shutdown(self) -> None:
        # Stop local activity even when persisting the cancellation intent fails.
        intents_saved = False
        try:
            await asyncio.to_thread(self._cancel_intents)
            intents_saved = True
        except Exception:
            self.health.storage_fault("SHUTDOWN_INTENT_NOT_DURABLE")
        try:
            facts = await self._stop_local()
            if not intents_saved:
                return
            await asyncio.to_thread(self._record_shutdown, facts)
        except Exception:
            self.health.storage_fault("SHUTDOWN_DRAIN_UNVERIFIED")

    def _record_shutdown(self, facts: DrainFacts) -> None:
        evidence_id = "shutdown_" + uuid4().hex
        with self.database.transaction() as tx:
            self.lease.require_held()
            unresolved = tx.execute(UNRETIRED_GRAPH_SEGMENTS + " LIMIT 1").fetchone()
            unresolved = unresolved or tx.execute("SELECT 1 FROM model_attempts WHERE local_retirement_ref IS NULL LIMIT 1").fetchone()
            unresolved = unresolved or tx.execute("SELECT 1 FROM tool_calls WHERE status IN ('planned','started','unknown') LIMIT 1").fetchone()
            active = tx.execute(f"SELECT 1 FROM runs WHERE {_ACTIVE} LIMIT 1").fetchone()
            facts = DrainFacts(facts.graph_writers_stopped, facts.model_requests_stopped, facts.processes_stopped,
                               facts.reservations_settled and not unresolved and not active,
                               facts.business_flushed, facts.checkpoint_flushed, facts.artifacts_flushed)
            tx.execute("INSERT INTO backend_lifecycle_evidence VALUES (?,?,?,'shutdown',?,?)",
                       (evidence_id, self._instance_id, self._shutdown_id, json.dumps(asdict(facts)),
                        _stamp(datetime.now(timezone.utc))))
            tx.commit()
        with self._lock:
            self._drain, self._evidence = facts, (evidence_id,)

    def shutdown_evidence(self, request_id: str) -> ShutdownEvidence:
        self.lease.require_held()
        with self.database.snapshot() as connection:
            rows = connection.execute(f"SELECT id,status,pause_status FROM runs WHERE {_ACTIVE} ORDER BY id").fetchall()
        with self._lock:
            return ShutdownEvidence(request_id, tuple(ActiveRun(*row) for row in rows), self._drain, self._evidence)

    async def wait_shutdown(self) -> None:
        await asyncio.sleep(0)
        if self._shutdown_task is not None:
            await asyncio.shield(self._shutdown_task)
